from src.vision.behaviors import (
    BehaviorSequenceAnalyzer,
    BehaviorSequenceResult,
    BehaviorSignal,
    MicroBehavior,
)
from src.vision.detector import BaselineBehaviorDetector, SuspiciousEvent
from src.vision.frame_buffer import BufferedFrame, FrameBuffer
from src.vision.schemas import ObservationIn
from src.vision.zones import (
    PositionUpdate,
    TrajectoryVerdict,
    ZoneIntelligenceEngine,
)


class VisionPipeline:
    def __init__(self, buffer_size: int = 300) -> None:
        self._buffer = FrameBuffer(max_frames=buffer_size)
        self._detector = BaselineBehaviorDetector()
        self._behavior_analyzer = BehaviorSequenceAnalyzer()
        self._zone_engine = ZoneIntelligenceEngine()
        self._events: list[SuspiciousEvent] = []
        self._last_behavior_result: BehaviorSequenceResult | None = None
        self._last_zone_verdict: TrajectoryVerdict | None = None

    def ingest_observation(self, observation: ObservationIn) -> SuspiciousEvent | None:
        frame = BufferedFrame(
            source_frame_index=observation.source_frame_index,
            timestamp_utc=observation.timestamp_utc,
            item_sku=observation.item_sku,
            item_visible=observation.item_visible,
            hand_near_item=observation.hand_near_item,
            motion_score=observation.motion_score,
        )
        self._buffer.add(frame)

        self._zone_engine.update_position(
            PositionUpdate(
                frame_index=observation.source_frame_index,
                timestamp_utc=observation.timestamp_utc,
                person_id=observation.person_id,
                x=observation.person_x,
                y=observation.person_y,
            )
        )

        micro = self._classify_micro_behavior(observation)
        zone = self._zone_engine.resolve_zone(observation.person_x, observation.person_y)
        self._behavior_analyzer.record(
            BehaviorSignal(
                frame_index=observation.source_frame_index,
                timestamp_utc=observation.timestamp_utc,
                behavior=micro,
                zone=zone.label,
                confidence=observation.motion_score,
            )
        )

        self._last_behavior_result = self._behavior_analyzer.analyze_window()
        self._last_zone_verdict = self._zone_engine.classify_trajectory(observation.person_id)

        event = self._detector.process(frame)
        if event is not None:
            self._events.append(event)
        return event

    @property
    def last_behavior_result(self) -> BehaviorSequenceResult | None:
        return self._last_behavior_result

    @property
    def last_zone_verdict(self) -> TrajectoryVerdict | None:
        return self._last_zone_verdict

    @property
    def zone_engine(self) -> ZoneIntelligenceEngine:
        return self._zone_engine

    @property
    def behavior_analyzer(self) -> BehaviorSequenceAnalyzer:
        return self._behavior_analyzer

    def recent_events(self, count: int = 20) -> list[SuspiciousEvent]:
        return self._events[-count:]

    def _classify_micro_behavior(self, obs: ObservationIn) -> MicroBehavior:
        if obs.linger_seconds > 15:
            return MicroBehavior.LINGERING
        if obs.hand_near_item and obs.item_visible:
            return MicroBehavior.ITEM_PICKUP
        if obs.head_rotation_score > 0.5:
            return MicroBehavior.LOOKING_AROUND
        if not obs.item_visible and obs.motion_score > 0.3:
            return MicroBehavior.ITEM_CONCEALED
        zone = self._zone_engine.resolve_zone(obs.person_x, obs.person_y)
        if zone.zone_type.value == "checkout":
            return MicroBehavior.MOVED_TO_CHECKOUT
        if zone.zone_type.value == "exit":
            return MicroBehavior.MOVED_TO_EXIT
        return MicroBehavior.IDLE


class PipelineRegistry:
    """
    One pipeline per (store, camera).

    The service used to run every camera through a single VisionPipeline, so
    the detector's "item was last visible at frame N" state, the behaviour
    history and the trajectories of different cameras were mixed together:
    a pickup seen on camera A plus a disappearance on camera B could raise an
    incident on B. Each camera now has its own state.
    """

    def __init__(self, max_cameras: int = 256) -> None:
        self._pipelines: dict[tuple[str, str], VisionPipeline] = {}
        self._max = max_cameras

    def get(self, store_id: str = "store-001", camera_id: str = "cam-01") -> VisionPipeline:
        key = (store_id or "store-001", camera_id or "cam-01")
        pipe = self._pipelines.get(key)
        if pipe is None:
            if len(self._pipelines) >= self._max:
                # Drop the oldest camera rather than grow without bound.
                self._pipelines.pop(next(iter(self._pipelines)))
            pipe = self._pipelines[key] = VisionPipeline()
        return pipe

    def cameras(self) -> list[tuple[str, str]]:
        return list(self._pipelines)

    def recent_events(self, count: int = 20) -> list[tuple[tuple[str, str], SuspiciousEvent]]:
        merged = [(key, e) for key, p in self._pipelines.items() for e in p.recent_events(count)]
        merged.sort(key=lambda kv: kv[1].timestamp_utc)
        return merged[-count:]
