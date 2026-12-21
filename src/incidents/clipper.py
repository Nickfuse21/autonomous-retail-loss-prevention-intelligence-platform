import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path


def _parse(ts: str) -> datetime | None:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


class IncidentClipper:
    """
    Cuts the evidence clip around the event.

    Two fixes over the first version: the output folder honours `CLIPS_DIR`
    (it was documented in .env but ignored), and the clip is centred on the
    event when the recording's start time is known (`INCIDENT_SOURCE_VIDEO_START_UTC`)
    instead of always being the first few seconds of the file.
    """

    def __init__(self, output_dir: str | None = None) -> None:
        self.output_dir = Path(output_dir or os.getenv("CLIPS_DIR", "data/clips"))
        self.output_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def clip_start_offset(event_timestamp_utc: str, video_start_utc: str, seconds: int) -> float:
        """Seconds into the recording where a clip centred on the event begins."""
        event, start = _parse(event_timestamp_utc), _parse(video_start_utc)
        if event is None or start is None:
            return 0.0
        return max(0.0, (event - start).total_seconds() - seconds / 2)

    def create_clip(self, incident_id: str, event_timestamp_utc: str, seconds: int = 5) -> str:
        source_video = os.getenv("INCIDENT_SOURCE_VIDEO", "")
        video_start = os.getenv("INCIDENT_SOURCE_VIDEO_START_UTC", "")
        ffmpeg_path = shutil.which("ffmpeg")
        clip_mp4 = self.output_dir / f"{incident_id}.mp4"

        if source_video and Path(source_video).exists() and ffmpeg_path:
            offset = self.clip_start_offset(event_timestamp_utc, video_start, seconds)
            command = [
                ffmpeg_path, "-y", "-ss", f"{offset:.2f}", "-i", source_video,
                "-t", str(seconds), "-c:v", "libx264", "-preset", "veryfast",
                "-an", str(clip_mp4),
            ]
            try:
                subprocess.run(command, check=True, capture_output=True, text=True, timeout=60)
                return str(clip_mp4.resolve())
            except (subprocess.SubprocessError, OSError):
                pass

        clip_file = self.output_dir / f"{incident_id}.txt"
        clip_file.write_text(
            "\n".join(
                [
                    f"incident_id={incident_id}",
                    f"event_timestamp_utc={event_timestamp_utc}",
                    f"clip_seconds={seconds}",
                    "note=Placeholder artifact for simulated incident clip "
                    "(set INCIDENT_SOURCE_VIDEO + ffmpeg for a real mp4 clip).",
                ]
            ),
            encoding="utf-8",
        )
        return str(clip_file.resolve())
