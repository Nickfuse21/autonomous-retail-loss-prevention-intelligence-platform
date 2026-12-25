"""Case files: grouping, evidence hashes, retention, and access."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from src.agent import main as agent_main
from src.incidents.cases import CaseError, CaseService
from src.incidents.models import Incident, IncidentStatus, ReviewStatus
from src.incidents.repository import IncidentRepository

client = TestClient(agent_main.app)
APPROVED = ReviewStatus.approved


def _incident(incident_id: str, review: ReviewStatus = APPROVED, days_ago: float = 1,
              clip: str = "x.txt", **extra) -> Incident:
    seen = datetime.now(UTC) - timedelta(days=days_ago)
    fields = {
        "incident_id": incident_id, "event_id": "e", "event_type": "x", "observed_sku": "sku-razor-blades-003",
        "observed_at_utc": seen.isoformat(), "confidence": 0.8, "pos_match": False, "transaction_id": None,
        "decision_reason": "no scan", "status": IncidentStatus.escalated, "clip_path": clip,
        "slack_delivery": "q", "review_status": review, "item_value": 20.0,
        "reviewed_at_utc": seen.isoformat(),
    }
    return Incident(**(fields | extra))


@pytest.fixture()
def repo(tmp_path, monkeypatch) -> IncidentRepository:
    """A clean database behind both the service and the API."""
    repo = IncidentRepository(db_path=str(tmp_path / "incidents.db"))
    monkeypatch.setattr(agent_main.incident_manager, "_repository", repo)
    monkeypatch.setattr(agent_main.incident_manager, "cases", CaseService(repo))
    for n, store in ((1, "store-001"), (2, "store-014"), (3, "store-001")):
        repo.upsert_incident(_incident(f"inc_{n}", days_ago=10 - n, store_id=store))
    repo.upsert_incident(_incident("inc_open", ReviewStatus.unreviewed))
    repo.upsert_incident(_incident("inc_false", ReviewStatus.dismissed))
    return repo


def _open_case(*ids: str, **extra) -> dict:
    r = client.post("/cases", json={"title": "Razor blades", "incident_ids": list(ids), **extra})
    assert r.status_code == 201, r.text
    return r.json()


def test_case_adds_up_its_incidents(repo):
    case = _open_case("inc_2", "inc_1", reference="CR/123", actor="Asha")
    assert case["incident_count"] == 2
    assert case["total_value"] == 40.0
    assert case["stores"] == ["store-001", "store-014"]
    assert [i["incident_id"] for i in case["incidents"]] == ["inc_1", "inc_2"], "oldest first"
    assert case["audit_timeline"][0]["actor"] == "Asha"
    assert client.get("/incidents/inc_1").json()["case_id"] == case["case_id"]
    assert client.get("/incidents/inc_3").json()["case_id"] is None


@pytest.mark.parametrize("bad", ["inc_open", "inc_false"])
def test_only_confirmed_incidents_can_be_added(repo, bad):
    r = client.post("/cases", json={"title": "t", "incident_ids": ["inc_1", bad]})
    assert r.status_code == 409
    assert r.json() == {"detail": "incident_not_confirmed", "incident_ids": [bad]}
    assert client.get("/cases").json() == {"items": [], "assigned": {}}, "nothing is half saved"


def test_incident_is_in_one_case_at_a_time(repo):
    first = _open_case("inc_1")
    second = _open_case("inc_2")
    r = client.post(f"/cases/{second['case_id']}/incidents", json={"incident_ids": ["inc_1"]})
    assert (r.status_code, r.json()["detail"]) == (409, "incident_in_other_case")
    # Adding it to its own case again changes nothing and writes no history.
    again = client.post(f"/cases/{first['case_id']}/incidents", json={"incident_ids": ["inc_1"]}).json()
    assert again["incident_count"] == 1 and len(again["audit_timeline"]) == 1
    assert client.delete(f"/cases/{first['case_id']}/incidents/inc_1").json()["incident_count"] == 0
    r = client.post(f"/cases/{second['case_id']}/incidents", json={"incident_ids": ["inc_1"]})
    assert r.json()["incident_count"] == 2


def test_unknown_ids(repo):
    case = _open_case()
    assert client.get("/cases/nope").status_code == 404
    assert client.post(f"/cases/{case['case_id']}/incidents", json={"incident_ids": ["nope"]}).status_code == 404
    assert client.delete(f"/cases/{case['case_id']}/incidents/inc_1").status_code == 404
    assert client.post("/cases", json={"title": "   "}).status_code == 422


def test_closed_case_is_locked_until_reopened(repo):
    url = f"/cases/{_open_case('inc_1')['case_id']}"
    closed = client.patch(url, json={"status": "closed", "notes": "Handed over"}).json()
    assert closed["status"] == "closed" and closed["closed_at_utc"] and closed["notes"] == "Handed over"
    assert client.patch(url, json={"notes": "x"}).status_code == 409
    assert client.post(f"{url}/incidents", json={"incident_ids": ["inc_2"]}).status_code == 409
    assert client.delete(f"{url}/incidents/inc_1").status_code == 409
    reopened = client.patch(url, json={"status": "open"}).json()
    assert reopened["closed_at_utc"] is None
    assert [a["event_type"] for a in reopened["audit_timeline"]] == [
        "case_opened", "case_edited", "case_closed", "case_reopened"]


def test_saving_unchanged_details_writes_no_history(repo):
    case = _open_case(reference="R1")
    same = client.patch(f"/cases/{case['case_id']}", json={"title": "Razor blades", "reference": "R1", "notes": ""})
    assert len(same.json()["audit_timeline"]) == 1
    cleared = client.patch(f"/cases/{case['case_id']}", json={"reference": ""}).json()
    assert cleared["reference"] is None


def test_report_hashes_can_be_recomputed(repo, tmp_path):
    clip = tmp_path / "inc_clip.mp4"
    clip.write_bytes(b"video bytes")
    repo.upsert_incident(_incident("inc_clip", clip=str(clip)))
    repo.upsert_incident(_incident("inc_lost", clip=str(tmp_path / "gone.mp4")))
    case = _open_case("inc_clip", "inc_lost", "inc_1")
    report = client.post(f"/cases/{case['case_id']}/report?format=json").json()

    clips = {e["incident_id"]: e["clip"] for e in report["manifest"]}
    assert clips["inc_clip"]["sha256"] == hashlib.sha256(b"video bytes").hexdigest()
    assert clips["inc_lost"]["sha256"] is None and "no longer" in clips["inc_lost"]["note"]
    assert clips["inc_1"]["file"] is None and "No video" in clips["inc_1"]["note"]
    for entry, record in zip(report["manifest"], report["incidents"], strict=True):
        canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        assert entry["record_sha256"] == hashlib.sha256(canonical.encode()).hexdigest()

    detail = client.get(f"/cases/{case['case_id']}").json()
    assert detail["audit_timeline"][-1]["event_type"] == "report_exported"
    assert detail["audit_timeline"][-1]["details"]["manifest_sha256"] == report["manifest_sha256"]


def test_changes_after_a_report_are_flagged(repo, tmp_path):
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"original")
    repo.upsert_incident(_incident("inc_clip", clip=str(clip)))
    url = f"/cases/{_open_case('inc_clip')['case_id']}"
    assert client.get(url).json()["changed_since_report"] is None
    client.post(f"{url}/report")
    assert client.get(url).json()["changed_since_report"] is False
    clip.write_bytes(b"edited")
    assert client.get(url).json()["changed_since_report"] is True
    client.post(f"{url}/report")
    client.post("/incidents/inc_clip/review", json={"action": "mark_reviewed", "notes": "Added later"})
    assert client.get(url).json()["changed_since_report"] is True


def test_html_report_escapes_free_text(repo):
    evil = "<script>alert(1)</script>"
    repo.upsert_incident(_incident("inc_evil", observed_sku=evil, review_notes=evil, store_id=evil))
    case = _open_case("inc_evil", notes=evil, reference=evil)
    client.patch(f"/cases/{case['case_id']}", json={"title": evil})
    r = client.post(f"/cases/{case['case_id']}/report")
    assert r.headers["content-type"].startswith("text/html")
    assert f'{case["case_id"]}.html' in r.headers["content-disposition"]
    assert "<script" not in r.text
    assert "&lt;script&gt;" in r.text


def test_report_says_when_the_till_was_not_checked(repo):
    repo.upsert_incident(_incident("inc_pos", pos_available=False))
    html = client.post(f"/cases/{_open_case('inc_pos')['case_id']}/report").text
    assert "was not checked" in html
    assert "No sale of this item was found" not in html


def test_empty_case_has_no_report(repo):
    assert client.post(f"/cases/{_open_case()['case_id']}/report").status_code == 409


def test_open_case_keeps_evidence_past_retention(repo):
    for name in ("inc_old_loose", "inc_old_open", "inc_old_closed"):
        repo.upsert_incident(_incident(name, days_ago=200))
    cases = CaseService(repo)
    kept = cases.create("open", ["inc_old_open"], "m")
    done = cases.create("closed", ["inc_old_closed"], "m")
    cases.update(done.case_id, {"status": "closed"}, "m")

    now = datetime.now(UTC)
    repo.delete_older_than((now - timedelta(days=90)).isoformat())
    assert repo.get_incident("inc_old_loose") is None
    assert repo.get_incident("inc_old_open") is not None
    assert repo.get_incident("inc_old_closed") is not None, "the period runs from the closing date"

    repo.delete_older_than((now + timedelta(days=1)).isoformat())  # a period later
    assert repo.get_incident("inc_old_closed") is None
    with pytest.raises(CaseError, match="case_not_found"):
        cases.detail(done.case_id)
    assert repo.get_incident("inc_old_open") is not None
    assert cases.detail(kept.case_id)["incident_count"] == 1


def test_database_from_an_older_version_gets_the_case_tables(tmp_path):
    path = str(tmp_path / "old.db")
    repo = IncidentRepository(db_path=path)
    repo.upsert_incident(_incident("inc_1"))
    with repo.connect() as conn:
        conn.execute("DROP TABLE cases")
        conn.execute("DROP TABLE case_incidents")
    upgraded = CaseService(IncidentRepository(db_path=path))
    assert upgraded.detail(upgraded.create("t", ["inc_1"], "m").case_id)["incident_count"] == 1


def test_roles_and_token_are_enforced_in_production(repo, monkeypatch):
    case = _open_case("inc_1")
    monkeypatch.setattr(agent_main, "APP_ENV", "production")
    monkeypatch.setattr(agent_main, "API_TOKEN", "t")
    url = f"/cases/{case['case_id']}"

    def as_role(role: str) -> dict:
        return {"X-API-Token": "t", "X-Actor-Role": role}

    assert client.get("/cases").status_code == 401
    assert client.get("/cases", headers=as_role("analyst")).status_code == 403
    assert client.get("/cases", headers=as_role("auditor")).status_code == 200
    assert client.post(f"{url}/report", headers=as_role("auditor")).status_code == 200
    assert client.patch(url, json={"notes": "x"}, headers=as_role("auditor")).status_code == 403
    assert client.delete(f"{url}/incidents/inc_1", headers=as_role("auditor")).status_code == 403
    assert client.patch(url, json={"notes": "x"}, headers=as_role("manager")).status_code == 200


def test_console_downloads_do_not_use_plain_links():
    """A link cannot send the role header, so the files came back as 401 or 403 in production."""
    html = client.get("/").text
    script = client.get("/static/console.js").text
    assert 'href="/incidents/export.csv"' not in html
    assert "api_token=" not in script
