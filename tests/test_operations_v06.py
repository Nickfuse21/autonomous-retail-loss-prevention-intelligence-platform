"""Regression tests for the 0.6 fixes and the review-operations features."""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from src.agent import main as agent_main
from src.agent.demo_data import build
from src.alerts import slack
from src.api.mock_pos_api import TRANSACTIONS
from src.api.mock_pos_api import app as pos_app
from src.incidents import analytics
from src.incidents.clipper import IncidentClipper
from src.incidents.manager import IncidentManager, ReviewError, _csv_safe
from src.incidents.models import Incident, IncidentStatus, ReviewStatus
from src.pos.client import POSClient
from src.vision.detector import SuspiciousEvent
from src.vision.reasoning import decide_verdict

client = TestClient(agent_main.app)


def _event(ts: str = "2026-03-20T12:00:03+00:00", conf: float = 0.8) -> SuspiciousEvent:
    return SuspiciousEvent("evt_x", "suspected_item_disappearance", "sku-electronics-042",
                           3, ts, conf, "test")


def _incident(n: int, conf: float, review: ReviewStatus = ReviewStatus.unreviewed,
              value: float = 10.0, cam: str = "cam-01", minutes_ago: int = 60,
              pos_available: bool = True) -> Incident:
    ts = (datetime.now(UTC) - timedelta(minutes=minutes_ago)).isoformat()
    return Incident(
        incident_id=f"inc_{n}", event_id=f"e{n}", event_type="x", observed_sku="sku",
        observed_at_utc=ts, confidence=conf, pos_match=False, pos_available=pos_available,
        transaction_id=None, decision_reason="r", status=IncidentStatus.escalated,
        clip_path="c", slack_delivery="q", review_status=review, camera_id=cam,
        item_value=value,
        reviewed_at_utc=(datetime.now(UTC) - timedelta(minutes=minutes_ago - 5)).isoformat()
        if review != ReviewStatus.unreviewed else None,
    )


# ---- POS correctness ---------------------------------------------------------

def test_verdict_is_decided_in_one_place():
    assert decide_verdict(True, True, 0.9) == "RESOLVED"
    assert decide_verdict(False, True, 0.9) == "ESCALATED"
    assert decide_verdict(False, True, 0.4) == "NEEDS REVIEW"
    assert decide_verdict(False, False, 0.99) == "NEEDS REVIEW"


def test_pos_down_means_needs_review_not_theft():
    mgr = IncidentManager()
    mgr._pos_client = POSClient(base_url="http://127.0.0.1:9", timeout_seconds=0.2)
    inc = mgr.process_event(_event())
    assert inc.pos_available is False
    assert inc.status == IncidentStatus.needs_review
    assert inc.reasoning_chain["final_verdict"] == "NEEDS REVIEW"
    assert "no POS scan match" not in str(inc.reasoning_chain)
    assert inc.item_value == 89.0


def test_low_confidence_mismatch_is_not_escalated():
    class Pos:
        def check_scan_match(self, **kw):
            from src.pos.client import POSMatchResult
            return POSMatchResult(False, None, "none", available=True)

    mgr = IncidentManager()
    mgr._pos_client = Pos()
    inc = mgr.process_event(_event(conf=0.2))
    assert inc.status == IncidentStatus.needs_review
    assert inc.reasoning_chain["final_verdict"] == "NEEDS REVIEW"


def test_mock_pos_window_is_anchored_on_the_event_time():
    pos = TestClient(pos_app)
    TRANSACTIONS.clear()
    event_time = datetime.now(UTC) - timedelta(minutes=10)
    pos.post("/transactions/scan", json={"item_sku": "sku-a",
                                         "scanned_at": event_time.isoformat()})
    now_window = pos.get("/transactions/recent", params={"sku": "sku-a"}).json()
    assert now_window["transactions"] == []
    around = pos.get("/transactions/recent",
                     params={"sku": "sku-a", "around": event_time.isoformat()}).json()
    assert len(around["transactions"]) == 1
    TRANSACTIONS.clear()


def test_pos_client_sends_event_time(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.url.params))
        return httpx.Response(200, json={"transactions": [
            {"transaction_id": "tx-1", "scanned_at": "2026-03-20T12:00:30+00:00"}]})

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    res = POSClient(base_url="http://pos").check_scan_match("sku-a", "2026-03-20T12:00:00Z")
    assert res.matched and res.available
    assert seen["around"].startswith("2026-03-20T12:00:00")


# ---- multi-camera isolation -------------------------------------------------

def test_cameras_do_not_share_detector_state():
    base = {"item_sku": "sku-iso", "store_id": "store-iso"}
    r1 = client.post("/vision/observations", json={**base, "camera_id": "A", "source_frame_index": 1,
                     "timestamp_utc": "2026-03-20T12:00:01Z", "item_visible": True,
                     "hand_near_item": True, "motion_score": 0.4})
    r2 = client.post("/vision/observations", json={**base, "camera_id": "B", "source_frame_index": 2,
                     "timestamp_utc": "2026-03-20T12:00:02Z", "item_visible": False,
                     "hand_near_item": False, "motion_score": 0.7})
    assert r1.status_code == r2.status_code == 200
    assert r2.json()["event"] is None


def test_observations_require_token_when_configured(monkeypatch):
    monkeypatch.setattr(agent_main, "API_TOKEN", "t-1")
    body = {"source_frame_index": 1, "timestamp_utc": "2026-03-20T12:00:01Z",
            "item_visible": True, "hand_near_item": False, "motion_score": 0.1}
    assert client.post("/vision/observations", json=body).status_code == 401
    ok = client.post("/vision/observations", json=body, headers={"X-API-Token": "t-1"})
    assert ok.status_code == 200


# ---- review workflow ---------------------------------------------------------

def test_review_errors_have_distinct_codes():
    inc = _incident(900, 0.8)
    agent_main.incident_manager._repository.upsert_incident(inc)
    url = f"/incidents/{inc.incident_id}/review"
    assert client.post("/incidents/nope/review", json={"action": "approve"}).status_code == 404
    assert client.post(url, json={"action": "maybe"}).status_code == 422
    assert client.post(url, json={"action": "false_positive"}).status_code == 200
    assert client.post(url, json={"action": "approve"}).status_code == 409


def test_mark_reviewed_keeps_the_decision():
    mgr = agent_main.incident_manager
    inc = _incident(901, 0.8)
    mgr._repository.upsert_incident(inc)
    mgr.update_review(inc.incident_id, "approve", reviewer="sam")
    after = mgr.update_review(inc.incident_id, "mark_reviewed", notes="case filed")
    assert after.review_status == ReviewStatus.approved
    assert after.review_notes == "case filed"
    assert after.audit_timeline[-1].event_type == "review_note_added"
    assert after.audit_timeline[-2].actor == "sam"
    with pytest.raises(ReviewError):
        mgr.update_review("missing", "approve")


def test_csv_export_neutralises_formulas():
    assert _csv_safe("=HYPERLINK(\"x\")") == "'=HYPERLINK(\"x\")"
    assert _csv_safe("@SUM(A1)") == "'@SUM(A1)"
    assert _csv_safe("sku-1") == "sku-1"
    assert _csv_safe(0.5) == 0.5


def test_incident_detail_endpoint():
    inc = _incident(902, 0.7)
    agent_main.incident_manager._repository.upsert_incident(inc)
    assert client.get(f"/incidents/{inc.incident_id}").json()["incident_id"] == inc.incident_id
    assert client.get("/incidents/does-not-exist").status_code == 404


# ---- analytics -------------------------------------------------------------

def test_queue_ranks_by_value_as_well_as_confidence():
    now = datetime.now(UTC)
    cheap = _incident(1, 0.95, value=1.2, minutes_ago=5)
    pricey = _incident(2, 0.82, value=89.0, minutes_ago=5)
    done = _incident(3, 0.99, review=ReviewStatus.approved)
    queue = analytics.review_queue([cheap, pricey, done], now=now)
    assert [q["incident_id"] for q in queue] == ["inc_2", "inc_1"]


def test_sla_breach_flag(monkeypatch):
    monkeypatch.setenv("REVIEW_SLA_MINUTES", "15")
    queue = analytics.review_queue([_incident(1, 0.8, minutes_ago=40),
                                    _incident(2, 0.8, minutes_ago=5)])
    flags = {q["incident_id"]: q["sla_breached"] for q in queue}
    assert flags == {"inc_1": True, "inc_2": False}


def test_precision_and_threshold_recommendation():
    items = ([_incident(i, 0.85 + i * 0.01, ReviewStatus.approved, value=50) for i in range(6)]
             + [_incident(10 + i, 0.55 + i * 0.02, ReviewStatus.dismissed, value=5)
                for i in range(5)])
    s = analytics.summary(items)
    assert s["confirmed"] == 6 and s["dismissed"] == 5
    assert s["alert_precision"] == pytest.approx(6 / 11, abs=1e-3)
    assert s["confirmed_value"] == 300.0
    rec = s["threshold_recommendation"]
    assert rec is not None
    assert rec["false_alarms_removed"] == 5 and rec["confirmed_lost"] <= 1
    assert rec["precision_after"] > rec["precision_now"]
    assert s["median_minutes_to_review"] == pytest.approx(5.0, abs=0.1)


def test_no_recommendation_without_enough_reviews():
    assert analytics.recommend_threshold([_incident(1, 0.9, ReviewStatus.approved)]) is None


def test_analytics_and_queue_endpoints():
    assert client.post("/demo/seed", params={"count": 30}).json()["seeded"] == 30
    summary = client.get("/analytics/summary").json()
    assert summary["incidents"] >= 30 and summary["cameras"]
    queue = client.get("/incidents/queue").json()
    prios = [q["priority"] for q in queue["items"]]
    assert prios == sorted(prios, reverse=True)


def test_demo_endpoints_disabled_outside_development(monkeypatch):
    monkeypatch.setattr(agent_main, "DEMO_ENABLED", False)
    assert client.post("/demo/run").status_code == 403
    assert client.post("/demo/seed").status_code == 403


def test_demo_history_is_deterministic():
    a, b = build(count=10, now=datetime(2026, 1, 1, tzinfo=UTC)), \
        build(count=10, now=datetime(2026, 1, 1, tzinfo=UTC))
    assert [x.model_dump() for x in a] == [x.model_dump() for x in b]


# ---- alerts and clips ------------------------------------------------------

def test_signed_webhook_and_slack_delivery(monkeypatch, tmp_path):
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.test/T/B/x")
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://cases.test/hook")
    monkeypatch.setenv("ALERT_WEBHOOK_SECRET", "s3cret")
    calls = []

    def fake_post(url, **kw):
        calls.append((url, kw))
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(slack.httpx, "post", fake_post)
    notifier = slack.SlackNotifier(outbox_path=str(tmp_path / "o.jsonl"))
    result = notifier.notify(_incident(5, 0.9, value=89.0))
    assert result == "slack:delivered,webhook:delivered"
    assert "blocks" in calls[0][1]["json"]
    hook = calls[1][1]
    ts, body = hook["headers"]["X-Signature-Timestamp"], hook["content"]
    expected = "sha256=" + hmac.new(b"s3cret", ts.encode() + b"." + body,
                                    hashlib.sha256).hexdigest()
    assert hook["headers"]["X-Signature-256"] == expected
    assert (tmp_path / "o.jsonl").read_text().count("\n") == 1


def test_placeholder_webhook_is_not_called(monkeypatch, tmp_path):
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/replace/me")
    monkeypatch.setattr(slack.httpx, "post", lambda *a, **k: pytest.fail("posted"))
    n = slack.SlackNotifier(outbox_path=str(tmp_path / "o.jsonl"))
    assert n.notify(_incident(6, 0.9)) == "queued-local-outbox"


def test_failed_delivery_is_reported(monkeypatch, tmp_path):
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.test/x")

    def boom(url, **kw):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(slack.httpx, "post", boom)
    n = slack.SlackNotifier(outbox_path=str(tmp_path / "o.jsonl"))
    assert n.notify(_incident(7, 0.9)) == "slack:failed"


def test_clip_is_centred_on_the_event(tmp_path, monkeypatch):
    off = IncidentClipper.clip_start_offset("2026-01-01T10:00:30Z", "2026-01-01T10:00:00Z", 5)
    assert off == 27.5
    assert IncidentClipper.clip_start_offset("bad", "2026-01-01T10:00:00Z", 5) == 0.0
    monkeypatch.setenv("CLIPS_DIR", str(tmp_path / "clips"))
    path = IncidentClipper().create_clip("inc_1", "2026-01-01T10:00:30Z")
    assert path.startswith(str(tmp_path / "clips"))
