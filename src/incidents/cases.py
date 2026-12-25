"""
Cases: several confirmed incidents handled as one file.

Rules that shape this module:

  - A person decides what belongs together. Nothing here matches people or
    suggests that two incidents involve the same person.
  - Only incidents a reviewer confirmed can be added. An open alert is not
    evidence, and a false alarm must never reach a case file.
  - An incident is in one case at a time, so its value is never counted twice.
  - Evidence in an open case outlives the retention period. Once the case is
    closed the period runs from the closing date.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, Field

from src.incidents.analytics import CONFIRMED
from src.incidents.models import AuditEvent, Incident
from src.incidents.repository import IncidentRepository

MAX_INCIDENTS = 200


class CaseStatus(str, Enum):
    open = "open"
    closed = "closed"


class Case(BaseModel):
    case_id: str
    title: str
    status: CaseStatus = CaseStatus.open
    reference: str | None = None  # police report or ticket number
    notes: str | None = None
    created_at_utc: str
    closed_at_utc: str | None = None
    last_report_sha256: str | None = None
    last_report_at_utc: str | None = None
    audit_timeline: list[AuditEvent] = Field(default_factory=list)


class CaseError(Exception):
    """A case could not be changed. `code` is safe to return to clients."""

    def __init__(self, code: str, incident_ids: list[str] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.incident_ids = incident_ids or []


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _sha256_json(value: object) -> str:
    """Hash of canonical JSON (sorted keys, no spaces, UTF-8), so anyone can recompute it."""
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _clip_evidence(clip_path: str) -> dict[str, object]:
    """Hash the clip, and say so plainly when there is no video to hash."""
    path = Path(clip_path)
    if path.suffix.lower() == ".txt":
        return {"file": None, "sha256": None, "note": "No video was recorded for this incident."}
    if not path.is_file():
        return {"file": path.name, "sha256": None, "note": "The clip is no longer on this server."}
    with path.open("rb") as fh:
        digest = hashlib.file_digest(fh, "sha256").hexdigest()
    return {"file": path.name, "sha256": digest, "note": None}


class CaseService:
    def __init__(self, incidents: IncidentRepository) -> None:
        self._incidents = incidents

    # -- storage ---------------------------------------------------------------

    def _load(self, case_id: str) -> Case:
        with self._incidents.connect() as conn:
            row = conn.execute("SELECT payload_json FROM cases WHERE case_id = ?", (case_id,)).fetchone()
        if row is None:
            raise CaseError("case_not_found")
        return Case.model_validate_json(row["payload_json"])

    @staticmethod
    def _save(conn: sqlite3.Connection, case: Case) -> None:
        conn.execute(
            """
            INSERT INTO cases (case_id, status, created_at_utc, closed_at_utc, payload_json)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(case_id) DO UPDATE SET
                status=excluded.status,
                closed_at_utc=excluded.closed_at_utc,
                payload_json=excluded.payload_json
            """,
            (case.case_id, case.status.value, case.created_at_utc, case.closed_at_utc,
             case.model_dump_json()),
        )

    def _members(self, case_id: str) -> list[Incident]:
        with self._incidents.connect() as conn:
            rows = conn.execute(
                """
                SELECT i.payload_json FROM case_incidents c
                JOIN incidents i ON i.incident_id = c.incident_id
                WHERE c.case_id = ? ORDER BY i.observed_at_utc
                """,
                (case_id,),
            ).fetchall()
        return [Incident.model_validate_json(r["payload_json"]) for r in rows]

    def _link(self, conn: sqlite3.Connection, case_id: str, incident_ids: list[str]) -> list[str]:
        """Add incidents to a case, or raise naming every one that cannot be added."""
        wanted = list(dict.fromkeys(incident_ids))
        found = {i: self._incidents.get_incident(i) for i in wanted}
        missing = [i for i, inc in found.items() if inc is None]
        if missing:
            raise CaseError("incident_not_found", missing)
        unconfirmed = [i for i, inc in found.items() if inc and inc.review_status not in CONFIRMED]
        if unconfirmed:
            raise CaseError("incident_not_confirmed", unconfirmed)
        owner = {r["incident_id"]: r["case_id"] for r in
                 conn.execute("SELECT incident_id, case_id FROM case_incidents")}
        taken = [i for i in wanted if owner.get(i) not in (None, case_id)]
        if taken:
            raise CaseError("incident_in_other_case", taken)
        new = [i for i in wanted if i not in owner]
        size = sum(1 for c in owner.values() if c == case_id)
        if size + len(new) > MAX_INCIDENTS:
            raise CaseError("too_many_incidents")
        try:
            conn.executemany("INSERT INTO case_incidents (incident_id, case_id) VALUES (?, ?)",
                             [(i, case_id) for i in new])
        except sqlite3.IntegrityError as exc:  # someone else added one at the same moment
            raise CaseError("incident_in_other_case", new) from exc
        return new

    @staticmethod
    def _log(case: Case, event_type: str, actor: str, **details: object) -> None:
        case.audit_timeline.append(
            AuditEvent(event_type=event_type, actor=actor, timestamp_utc=_now(), details=details))

    # -- changes ---------------------------------------------------------------

    def create(self, title: str, incident_ids: list[str], actor: str,
               reference: str | None = None, notes: str | None = None) -> Case:
        now = datetime.now(UTC)
        case = Case(case_id=f"case_{now.strftime('%Y%m%d')}_{uuid4().hex[:6]}", title=title,
                    reference=reference or None, notes=notes or None, created_at_utc=now.isoformat())
        with self._incidents.connect() as conn:
            added = self._link(conn, case.case_id, incident_ids)
            self._log(case, "case_opened", actor, incidents=added)
            self._save(conn, case)
        return case

    def add_incidents(self, case_id: str, incident_ids: list[str], actor: str) -> Case:
        case = self._require_open(case_id)
        with self._incidents.connect() as conn:
            added = self._link(conn, case_id, incident_ids)
            if added:
                self._log(case, "incidents_added", actor, incidents=added)
                self._save(conn, case)
        return case

    def remove_incident(self, case_id: str, incident_id: str, actor: str) -> Case:
        case = self._require_open(case_id)
        with self._incidents.connect() as conn:
            gone = conn.execute("DELETE FROM case_incidents WHERE case_id = ? AND incident_id = ?",
                                (case_id, incident_id)).rowcount
            if not gone:
                raise CaseError("incident_not_in_case", [incident_id])
            self._log(case, "incident_removed", actor, incidents=[incident_id])
            self._save(conn, case)
        return case

    def update(self, case_id: str, changes: dict[str, str | None], actor: str) -> Case:
        """Apply title, reference, notes or status. A closed case only accepts reopening."""
        case = self._load(case_id)
        status = CaseStatus(changes.get("status") or case.status)
        if case.status == CaseStatus.closed and status == CaseStatus.closed:
            raise CaseError("case_closed")
        edited = {}
        for field in ("title", "reference", "notes"):
            if field in changes and (changes[field] or None) != getattr(case, field):
                edited[field] = changes[field] or None
        if edited:
            for field, value in edited.items():
                setattr(case, field, value)
            self._log(case, "case_edited", actor, **edited)
        if status != case.status:
            case.status = status
            case.closed_at_utc = _now() if status == CaseStatus.closed else None
            self._log(case, "case_closed" if status == CaseStatus.closed else "case_reopened", actor)
        with self._incidents.connect() as conn:
            self._save(conn, case)
        return case

    def _require_open(self, case_id: str) -> Case:
        case = self._load(case_id)
        if case.status == CaseStatus.closed:
            raise CaseError("case_closed")
        return case

    # -- reads -----------------------------------------------------------------

    @staticmethod
    def _summary(case: Case, members: list[Incident]) -> dict[str, object]:
        return {
            "case_id": case.case_id,
            "title": case.title,
            "status": case.status.value,
            "reference": case.reference,
            "created_at_utc": case.created_at_utc,
            "closed_at_utc": case.closed_at_utc,
            "incident_count": len(members),
            "total_value": round(sum(i.item_value or 0.0 for i in members), 2),
            "stores": sorted({i.store_id for i in members}),
            "first_incident_utc": members[0].observed_at_utc if members else None,
            "last_incident_utc": members[-1].observed_at_utc if members else None,
        }

    def list(self, status: str | None = None) -> list[dict[str, object]]:
        """Open cases first, newest first within each group."""
        with self._incidents.connect() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM cases WHERE status = COALESCE(?, status) "
                "ORDER BY status = 'closed', created_at_utc DESC",
                (status,),
            ).fetchall()
        cases = [Case.model_validate_json(r["payload_json"]) for r in rows]
        return [self._summary(c, self._members(c.case_id)) for c in cases]

    def assigned_incidents(self) -> dict[str, str]:
        """incident id -> case id, for every incident that is in a case."""
        with self._incidents.connect() as conn:
            rows = conn.execute("SELECT incident_id, case_id FROM case_incidents").fetchall()
        return {r["incident_id"]: r["case_id"] for r in rows}

    def detail(self, case_id: str) -> dict[str, object]:
        case = self._load(case_id)
        members = self._members(case_id)
        changed = None
        if case.last_report_sha256:
            changed = self._manifest(case, members)[1] != case.last_report_sha256
        return {
            **self._summary(case, members),
            "notes": case.notes,
            "items": dict(Counter(i.observed_sku for i in members).most_common()),
            "pos_unverified": sum(1 for i in members if not i.pos_available),
            "last_report_at_utc": case.last_report_at_utc,
            "last_report_sha256": case.last_report_sha256,
            "changed_since_report": changed,
            "incidents": [i.model_dump() for i in members],
            "audit_timeline": [a.model_dump() for a in case.audit_timeline],
        }

    # -- report ----------------------------------------------------------------

    @staticmethod
    def _manifest(case: Case, members: list[Incident]) -> tuple[list[dict[str, object]], str]:
        """Hashes of every record and clip, and one hash over all of them."""
        entries = [
            {
                "incident_id": i.incident_id,
                "record_sha256": _sha256_json(i.model_dump(mode="json")),
                "clip": _clip_evidence(i.clip_path),
            }
            for i in members
        ]
        digest = _sha256_json({
            "case_id": case.case_id,
            "title": case.title,
            "reference": case.reference,
            "notes": case.notes,
            "incidents": entries,
        })
        return entries, digest

    def report(self, case_id: str, actor: str) -> dict[str, object]:
        """Everything the printed report shows. Each export is logged with its hash."""
        case = self._load(case_id)
        members = self._members(case_id)
        if not members:
            raise CaseError("case_empty")
        entries, digest = self._manifest(case, members)
        case.last_report_sha256 = digest
        case.last_report_at_utc = _now()
        self._log(case, "report_exported", actor, manifest_sha256=digest, incidents=len(members))
        with self._incidents.connect() as conn:
            self._save(conn, case)
        return {
            "case": {**self._summary(case, members), "notes": case.notes},
            "generated_at_utc": case.last_report_at_utc,
            "generated_by": actor,
            "manifest_sha256": digest,
            "manifest": entries,
            "incidents": [i.model_dump(mode="json") for i in members],
        }
