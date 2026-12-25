import csv
import io
import json
import os
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from src.alerts.slack import SlackNotifier
from src.incidents.cases import CaseService
from src.incidents.catalog import item_value
from src.incidents.clipper import IncidentClipper
from src.incidents.models import (
    AuditEvent,
    EvidencePackage,
    Incident,
    IncidentStatus,
    ReviewAction,
    ReviewStatus,
)
from src.incidents.repository import IncidentRepository
from src.pos.client import POSClient
from src.vision.behaviors import BehaviorSequenceResult
from src.vision.detector import SuspiciousEvent
from src.vision.reasoning import ReasoningChainBuilder, decide_verdict
from src.vision.zones import TrajectoryVerdict


class ReviewError(Exception):
    """A review could not be applied. `code` is safe to return to clients."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class IncidentManager:
    def __init__(self) -> None:
        self._pos_client = POSClient()
        self._clipper = IncidentClipper()
        self._notifier = SlackNotifier()
        self._reasoning_builder = ReasoningChainBuilder()
        self._repository = IncidentRepository()
        self.cases = CaseService(self._repository)
        self._retention_days = max(7, int(os.getenv("INCIDENT_RETENTION_DAYS", "90")))

    def process_event(
        self,
        event: SuspiciousEvent,
        behavior_result: BehaviorSequenceResult | None = None,
        zone_verdict: TrajectoryVerdict | None = None,
        store_id: str | None = None,
        camera_id: str | None = None,
    ) -> Incident:
        incident_id = f"inc_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}"
        pos_match = self._pos_client.check_scan_match(
            sku=event.observed_sku,
            observed_at_utc=event.timestamp_utc,
        )

        behavior_conf = behavior_result.pattern_confidence if behavior_result else None
        zone_exit_prob = zone_verdict.exit_probability if zone_verdict else None
        final_confidence = self._compute_combined_confidence(
            event.confidence, behavior_conf, zone_exit_prob, pos_match.matched,
            pos_available=pos_match.available,
        )

        verdict = decide_verdict(pos_match.matched, pos_match.available, final_confidence)
        status = {
            "RESOLVED": IncidentStatus.resolved,
            "ESCALATED": IncidentStatus.escalated,
        }.get(verdict, IncidentStatus.needs_review)
        clip_path = self._clipper.create_clip(
            incident_id=incident_id,
            event_timestamp_utc=event.timestamp_utc,
            seconds=5,
        )

        chain = self._reasoning_builder.build(
            incident_id=incident_id,
            behavior_explanation=behavior_result.explanation if behavior_result else None,
            behavior_confidence=behavior_conf,
            zone_explanation=zone_verdict.explanation if zone_verdict else None,
            zone_exit_probability=zone_exit_prob,
            pos_matched=pos_match.matched,
            pos_reason=pos_match.reason,
            observed_sku=event.observed_sku,
            final_confidence=final_confidence,
            pos_available=pos_match.available,
        )

        incident = Incident(
            incident_id=incident_id,
            event_id=event.event_id,
            event_type=event.event_type,
            observed_sku=event.observed_sku,
            observed_at_utc=event.timestamp_utc,
            confidence=round(final_confidence, 3),
            pos_match=pos_match.matched,
            pos_available=pos_match.available,
            transaction_id=pos_match.transaction_id,
            decision_reason=chain.narrative,
            status=status,
            clip_path=clip_path,
            slack_delivery="pending",
            behavior_pattern=behavior_result.pattern_name if behavior_result else None,
            zone_heading=zone_verdict.heading_toward.value if zone_verdict else None,
            zone_exit_probability=round(zone_exit_prob, 3) if zone_exit_prob is not None else None,
            reasoning_narrative=chain.narrative,
            reasoning_chain=chain.to_dict(),
            store_id=(store_id or "store-001").strip() or "store-001",
            camera_id=(camera_id or "cam-01").strip() or "cam-01",
            item_value=item_value(event.observed_sku),
            evidence_package=EvidencePackage(
                clip_path=clip_path,
                detector_snapshot={
                    "event_type": event.event_type,
                    "detector_confidence": round(event.confidence, 3),
                    "source_frame_index": event.source_frame_index,
                },
                reasoning_chain=chain.to_dict(),
                pos_correlation={
                    "matched": pos_match.matched,
                    "available": pos_match.available,
                    "reason": pos_match.reason,
                    "transaction_id": pos_match.transaction_id,
                },
            ),
            audit_timeline=[
                AuditEvent(
                    event_type="incident_created",
                    actor="system",
                    timestamp_utc=datetime.now(UTC).isoformat(),
                    details={
                        "status": status.value,
                        "final_confidence": round(final_confidence, 3),
                    },
                )
            ],
        )
        delivery = self._notifier.notify(incident)
        incident.slack_delivery = delivery
        incident.audit_timeline.append(
            AuditEvent(
                event_type="alert_dispatched",
                actor="system",
                timestamp_utc=datetime.now(UTC).isoformat(),
                details={"delivery": delivery},
            )
        )
        self._repository.upsert_incident(incident)
        self._apply_retention()
        return incident

    def list_incidents(
        self,
        count: int = 50,
        status: str | None = None,
        sku: str | None = None,
        min_confidence: float | None = None,
        max_confidence: float | None = None,
        review_status: str | None = None,
        store_id: str | None = None,
        camera_id: str | None = None,
        zone_heading: str | None = None,
    ) -> list[Incident]:
        items = self._repository.list_incidents()
        if status:
            items = [i for i in items if i.status.value == status]
        if sku:
            items = [i for i in items if sku.lower() in i.observed_sku.lower()]
        if min_confidence is not None:
            items = [i for i in items if i.confidence >= min_confidence]
        if max_confidence is not None:
            items = [i for i in items if i.confidence <= max_confidence]
        if review_status:
            items = [i for i in items if i.review_status.value == review_status]
        if store_id:
            items = [i for i in items if i.store_id == store_id]
        if camera_id:
            items = [i for i in items if i.camera_id == camera_id]
        if zone_heading:
            items = [i for i in items if (i.zone_heading or "").lower() == zone_heading.lower()]
        return items[-count:]

    def update_review(
        self,
        incident_id: str,
        action: str,
        notes: str | None = None,
        reviewer: str | None = None,
    ) -> Incident:
        """
        Record a reviewer's decision. Raises ReviewError with a reason code.

        Two fixes: errors are now distinct (unknown incident, unknown action,
        already decided) instead of all reading "incident_not_found", and
        `mark_reviewed` on an incident that already has a decision no longer
        overwrites it. It used to replace "approved" or "dismissed" with plain
        "reviewed", which erased the outcome from every precision figure.
        """
        incident = self._repository.get_incident(incident_id)
        if incident is None:
            raise ReviewError("incident_not_found")
        normalized = action.strip().lower()
        action_map = {
            "approve": ReviewAction.approve,
            "false_positive": ReviewAction.false_positive,
            "escalate_security": ReviewAction.escalate_security,
            "mark_reviewed": ReviewAction.mark_reviewed,
        }
        selected = action_map.get(normalized)
        if selected is None:
            raise ReviewError("invalid_action")
        already_decided = incident.review_status != ReviewStatus.unreviewed
        if already_decided and selected != ReviewAction.mark_reviewed:
            raise ReviewError("already_reviewed")

        now = datetime.now(UTC).isoformat()
        if not already_decided:
            incident.review_action = selected
            incident.reviewed_at_utc = now
            if selected == ReviewAction.approve:
                incident.review_status = ReviewStatus.approved
                incident.status = IncidentStatus.escalated
            elif selected == ReviewAction.false_positive:
                incident.review_status = ReviewStatus.dismissed
                incident.status = IncidentStatus.resolved
            elif selected == ReviewAction.escalate_security:
                incident.review_status = ReviewStatus.escalated_security
                incident.status = IncidentStatus.escalated
            else:
                incident.review_status = ReviewStatus.reviewed
        if notes is not None:
            incident.review_notes = notes
        incident.audit_timeline.append(
            AuditEvent(
                event_type="review_updated" if not already_decided else "review_note_added",
                actor=(reviewer or "reviewer").strip()[:64] or "reviewer",
                timestamp_utc=now,
                details={
                    "review_action": selected.value,
                    "review_status": incident.review_status.value,
                    **({"notes": notes} if notes else {}),
                },
            )
        )
        if incident.evidence_package and notes is not None:
            incident.evidence_package.reviewer_notes = notes
        self._repository.upsert_incident(incident)
        return incident

    def export_incidents_csv(
        self,
        status: str | None = None,
        sku: str | None = None,
        review_status: str | None = None,
    ) -> str:
        rows = self.list_incidents(
            count=10000,
            status=status,
            sku=sku,
            review_status=review_status,
        )
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "incident_id",
                "status",
                "review_status",
                "observed_sku",
                "confidence",
                "pos_match",
                "behavior_pattern",
                "zone_heading",
                "observed_at_utc",
                "store_id",
                "camera_id",
                "item_value",
                "review_notes",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    _csv_safe(v)
                    for v in (
                        row.incident_id,
                        row.status.value,
                        row.review_status.value,
                        row.observed_sku,
                        row.confidence,
                        row.pos_match,
                        row.behavior_pattern or "",
                        row.zone_heading or "",
                        row.observed_at_utc,
                        row.store_id,
                        row.camera_id,
                        "" if row.item_value is None else row.item_value,
                        row.review_notes or "",
                    )
                ]
            )
        return output.getvalue()

    def metrics(self) -> dict[str, int]:
        items = self._repository.list_incidents()
        total = len(items)
        escalated = len([item for item in items if item.status == IncidentStatus.escalated])
        needs_review = sum(1 for item in items if item.status == IncidentStatus.needs_review)
        resolved = len([item for item in items if item.status == IncidentStatus.resolved])
        unreviewed = sum(1 for item in items if item.review_status == ReviewStatus.unreviewed)
        pos_mismatch = sum(1 for item in items if item.pos_available and not item.pos_match)
        # Queue priority: still needs human decision with strong model confidence
        high_risk_unreviewed = sum(
            1 for item in items if item.review_status == ReviewStatus.unreviewed and item.confidence >= 0.72
        )
        return {
            "total_incidents": total,
            "escalated_incidents": escalated,
            "resolved_incidents": resolved,
            "needs_review_incidents": needs_review,
            "unreviewed_incidents": unreviewed,
            "pos_mismatch_incidents": pos_mismatch,
            "high_risk_unreviewed": high_risk_unreviewed,
        }

    def theft_hot_spots(self, top_n: int = 8) -> list[dict[str, object]]:
        """Rank store/camera pairs by theft-ops load (escalations + open review queue)."""
        items = self._repository.list_incidents()
        buckets: dict[tuple[str, str], dict[str, int]] = defaultdict(
            lambda: {"incident_count": 0, "escalated_count": 0, "unreviewed_count": 0}
        )
        for item in items:
            key = (item.store_id, item.camera_id)
            buckets[key]["incident_count"] += 1
            if item.status == IncidentStatus.escalated:
                buckets[key]["escalated_count"] += 1
            if item.review_status == ReviewStatus.unreviewed:
                buckets[key]["unreviewed_count"] += 1
        ranked = sorted(
            buckets.items(),
            key=lambda kv: (
                kv[1]["escalated_count"] + kv[1]["unreviewed_count"],
                kv[1]["incident_count"],
            ),
            reverse=True,
        )
        out: list[dict[str, object]] = []
        for (store_id, camera_id), counts in ranked[: max(1, top_n)]:
            out.append(
                {
                    "store_id": store_id,
                    "camera_id": camera_id,
                    **counts,
                    "priority_score": counts["escalated_count"] + counts["unreviewed_count"],
                }
            )
        return out

    def export_incident_evidence_bundle(self, incident_id: str) -> str | None:
        incident = self._repository.get_incident(incident_id)
        if incident is None:
            return None
        payload = {
            "incident": incident.model_dump(),
            "exported_at_utc": datetime.now(UTC).isoformat(),
            "schema_version": "1.0",
        }
        return json.dumps(payload, indent=2)

    def _compute_combined_confidence(
        self,
        detection_conf: float,
        behavior_conf: float | None,
        zone_exit_prob: float | None,
        pos_matched: bool,
        pos_available: bool = True,
    ) -> float:
        score = detection_conf * 0.4
        if behavior_conf is not None:
            score += behavior_conf * 0.3
        else:
            score += detection_conf * 0.15
        if zone_exit_prob is not None:
            score += zone_exit_prob * 0.2
        else:
            score += 0.1
        if pos_matched:
            score *= 0.3
        elif pos_available:
            score += 0.1
        # POS down: no bonus either way. An unverified scan is not evidence.
        return min(0.99, max(0.0, score))

    def all_incidents(self) -> list[Incident]:
        return self._repository.list_incidents()

    def _apply_retention(self) -> None:
        cutoff = datetime.now(UTC) - timedelta(days=self._retention_days)
        self._repository.delete_older_than(cutoff.isoformat())


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(value: object) -> object:
    """
    Neutralise spreadsheet formula injection (CWE-1236).

    SKUs, store ids and reviewer notes are free text that ends up in Excel. A
    cell starting with = + - @ is executed as a formula when the export is
    opened, so a crafted SKU or note could run a formula on an auditor's
    machine. Prefix such cells with a quote; numbers pass through untouched.
    """
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value
