"""
A realistic two-week incident history for demos and screenshots.

`POST /demo/seed` fills the store with incidents across three stores and six
cameras, about two thirds of them already reviewed, so the queue, the precision
figures and the threshold advice have something to show on a fresh install.
Deterministic (seeded), marked with `event_id` "demo-..." and only available
when DEMO_ENABLED is on.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

from src.incidents.catalog import DEMO_PRICES
from src.incidents.models import (
    AuditEvent,
    EvidencePackage,
    Incident,
    IncidentStatus,
    ReviewAction,
    ReviewStatus,
)

CAMERAS = [
    ("store-001", "cam-01", "Electronics aisle", 0.62),
    ("store-001", "cam-02", "Self-checkout", 0.38),
    ("store-001", "cam-04", "Main exit", 0.55),
    ("store-014", "cam-01", "Cosmetics", 0.70),
    ("store-014", "cam-03", "Spirits", 0.66),
    ("store-027", "cam-02", "Baby care", 0.45),
]

PATTERNS = [
    ("High-intent shrinkage", "exit"),
    ("Grab-and-go", "exit"),
    ("Classic concealment", "checkout"),
    ("Surveillance-aware concealment", "exit"),
    (None, "checkout"),
]


def build(count: int = 48, seed: int = 7, now: datetime | None = None) -> list[Incident]:
    rng = random.Random(seed)
    now = now or datetime.now(UTC)
    skus = list(DEMO_PRICES)
    out: list[Incident] = []
    for n in range(count):
        store, cam, _area, true_rate = rng.choice(CAMERAS)
        sku = rng.choice(skus)
        age = timedelta(minutes=rng.randint(3, 60 * 24 * 14))
        if n < 7:                       # a few fresh ones for the live queue
            age = timedelta(minutes=rng.randint(2, 24))
        created = now - age
        is_theft = rng.random() < true_rate
        conf = min(0.97, max(0.42, rng.gauss(0.82 if is_theft else 0.6, 0.09)))
        pattern, heading = rng.choice(PATTERNS)
        pos_available = rng.random() > 0.06
        status = (IncidentStatus.escalated if pos_available and conf > 0.5
                  else IncidentStatus.needs_review)
        incident = Incident(
            incident_id=f"inc_{created.strftime('%Y%m%d_%H%M%S')}_{n:03d}",
            event_id=f"demo-{n:03d}",
            event_type="suspected_item_disappearance",
            observed_sku=sku,
            observed_at_utc=created.isoformat(),
            confidence=round(conf, 3),
            pos_match=False,
            pos_available=pos_available,
            transaction_id=None,
            decision_reason=(f"{pattern or 'Baseline disappearance'} near {heading}; "
                             + ("no POS scan in window." if pos_available
                                else "POS unreachable, scan not verified.")),
            status=status,
            clip_path=f"data/clips/demo-{n:03d}.txt",
            slack_delivery="queued-local-outbox",
            behavior_pattern=pattern,
            zone_heading=heading,
            zone_exit_probability=round(rng.uniform(0.55, 0.92) if heading == "exit"
                                        else rng.uniform(0.1, 0.4), 3),
            reasoning_narrative=None,
            store_id=store,
            camera_id=cam,
            item_value=DEMO_PRICES[sku],
            evidence_package=EvidencePackage(
                clip_path=f"data/clips/demo-{n:03d}.txt",
                detector_snapshot={"detector_confidence": round(conf - 0.05, 3)},
                pos_correlation={"matched": False, "available": pos_available},
            ),
            audit_timeline=[AuditEvent(event_type="incident_created",
                                       timestamp_utc=created.isoformat(),
                                       details={"status": status.value, "demo": True})],
        )
        # Older incidents have been reviewed; fresh ones wait in the queue.
        # A working team clears almost everything older than a shift.
        if age > timedelta(hours=2) and rng.random() < 0.96:
            reviewed_at = created + timedelta(minutes=rng.randint(2, 40))
            if is_theft:
                action, rstatus = ((ReviewAction.escalate_security, ReviewStatus.escalated_security)
                                   if rng.random() < 0.3
                                   else (ReviewAction.approve, ReviewStatus.approved))
            else:
                action, rstatus = ReviewAction.false_positive, ReviewStatus.dismissed
                incident.status = IncidentStatus.resolved
            incident.review_action = action
            incident.review_status = rstatus
            incident.reviewed_at_utc = reviewed_at.isoformat()
            incident.audit_timeline.append(AuditEvent(
                event_type="review_updated", actor="demo-reviewer",
                timestamp_utc=reviewed_at.isoformat(),
                details={"review_action": action.value, "review_status": rstatus.value}))
        out.append(incident)
    return out
