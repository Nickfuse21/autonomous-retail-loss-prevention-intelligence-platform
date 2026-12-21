import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Keep test runs out of ./data: the app builds its repository, clip folder and
# alert outbox at import time, so point them at a throwaway folder first.
_TMP = Path(tempfile.mkdtemp(prefix="retail-tests-"))
os.environ.setdefault("INCIDENT_DB_PATH", str(_TMP / "incidents.db"))
os.environ.setdefault("CLIPS_DIR", str(_TMP / "clips"))
os.environ.setdefault("ALERT_OUTBOX_PATH", str(_TMP / "outbox.jsonl"))
os.environ.setdefault("POS_API_URL", "http://127.0.0.1:9")
os.environ.pop("SLACK_WEBHOOK_URL", None)
os.environ.pop("ALERT_WEBHOOK_URL", None)
