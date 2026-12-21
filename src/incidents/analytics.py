"""
Operational analytics: the numbers a loss-prevention lead is judged on.

Detection systems in retail fail commercially for one reason more than any
other: alert fatigue. When most alerts are false, staff stop looking, and the
system is switched off within a quarter. So the questions that matter are not
"how many incidents" but:

  - How many of our alerts were right?          (alert precision, per camera)
  - What is waiting, and what is overdue?       (review queue with an SLA)
  - How much value did we act on?               (confirmed vs dismissed value)
  - Which cameras should be retuned, and to what?
                                                (threshold recommendation)

Everything here is computed from reviewer decisions already stored on the
incidents, so it improves as the team reviews and needs no extra labelling.
"""

from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median

from src.incidents.models import Incident, IncidentStatus, ReviewStatus

CONFIRMED = {ReviewStatus.approved, ReviewStatus.escalated_security}
DISMISSED = {ReviewStatus.dismissed}


def review_sla_minutes() -> int:
    return max(1, int(os.getenv("REVIEW_SLA_MINUTES", "15") or 15))


def _ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _age_minutes(incident: Incident, now: datetime) -> float:
    created = _ts(incident.observed_at_utc) or now
    return max(0.0, (now - created).total_seconds() / 60)


def priority(incident: Incident, now: datetime) -> float:
    """
    Queue order: risk x value, rising with age.

    Confidence alone puts a 95% alert on a 1.20 apple above an 80% alert on an
    89.00 phone. Value is log-damped so one expensive SKU cannot starve the
    queue, and age adds urgency so nothing sits unreviewed forever.
    """
    from math import log10

    value = incident.item_value or 15.0
    value_factor = 1 + log10(1 + value)
    age_factor = 1 + min(_age_minutes(incident, now) / review_sla_minutes(), 3) * 0.25
    pos_factor = 1.15 if (incident.pos_available and not incident.pos_match) else 1.0
    return round(incident.confidence * value_factor * age_factor * pos_factor, 4)


def review_queue(items: list[Incident], limit: int = 50,
                 now: datetime | None = None) -> list[dict[str, object]]:
    now = now or datetime.now(UTC)
    sla = review_sla_minutes()
    open_items = [i for i in items
                  if i.review_status == ReviewStatus.unreviewed
                  and i.status != IncidentStatus.resolved]
    ranked = sorted(open_items, key=lambda i: priority(i, now), reverse=True)
    out = []
    for i in ranked[:limit]:
        age = _age_minutes(i, now)
        out.append({
            "incident_id": i.incident_id,
            "priority": priority(i, now),
            "age_minutes": round(age, 1),
            "sla_breached": age > sla,
            "confidence": i.confidence,
            "status": i.status.value,
            "observed_sku": i.observed_sku,
            "item_value": i.item_value,
            "store_id": i.store_id,
            "camera_id": i.camera_id,
            "behavior_pattern": i.behavior_pattern,
            "zone_heading": i.zone_heading,
            "pos_match": i.pos_match,
            "pos_available": i.pos_available,
            "observed_at_utc": i.observed_at_utc,
        })
    return out


@dataclass
class _Bucket:
    total: int = 0
    confirmed: int = 0
    dismissed: int = 0
    confirmed_value: float = 0.0
    dismissed_value: float = 0.0


def recommend_threshold(reviewed: list[Incident], min_reviews: int = 8,
                        keep_recall: float = 0.9) -> dict[str, object] | None:
    """
    The lowest alert threshold that still keeps `keep_recall` of confirmed thefts,
    and what it would have removed.

    Raising the threshold to that point is the cheapest way to cut false
    alarms without losing real cases, and the reviewed history says exactly
    how many of each it would have changed. Returns None until there are
    enough decisions (both outcomes) to say anything.
    """
    labelled = [(i.confidence, i.review_status in CONFIRMED) for i in reviewed
                if i.review_status in CONFIRMED | DISMISSED]
    positives = sorted(c for c, y in labelled if y)
    negatives = [c for c, y in labelled if not y]
    if len(labelled) < min_reviews or not positives or not negatives:
        return None
    # Highest threshold t with at least keep_recall of positives at >= t.
    k = len(positives) - max(1, round(len(positives) * keep_recall))
    threshold = positives[max(0, k)]
    removed_fp = sum(1 for c in negatives if c < threshold)
    lost_tp = sum(1 for c in positives if c < threshold)
    kept = sum(1 for c, _ in labelled if c >= threshold)
    kept_tp = len(positives) - lost_tp
    return {
        "threshold": round(threshold, 3),
        "false_alarms_removed": removed_fp,
        "false_alarms_total": len(negatives),
        "confirmed_lost": lost_tp,
        "confirmed_total": len(positives),
        "precision_now": round(len(positives) / len(labelled), 3),
        "precision_after": round(kept_tp / kept, 3) if kept else None,
    }


def summary(items: list[Incident], days: int = 30,
            now: datetime | None = None) -> dict[str, object]:
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    window = [i for i in items if (_ts(i.observed_at_utc) or now) >= since]
    sla = review_sla_minutes()

    overall = _Bucket()
    per_camera: dict[tuple[str, str], _Bucket] = defaultdict(_Bucket)
    per_camera_items: dict[tuple[str, str], list[Incident]] = defaultdict(list)
    review_minutes: list[float] = []

    for i in window:
        key = (i.store_id, i.camera_id)
        per_camera_items[key].append(i)
        for b in (overall, per_camera[key]):
            b.total += 1
            if i.review_status in CONFIRMED:
                b.confirmed += 1
                b.confirmed_value += i.item_value or 0.0
            elif i.review_status in DISMISSED:
                b.dismissed += 1
                b.dismissed_value += i.item_value or 0.0
        created, reviewed = _ts(i.observed_at_utc), _ts(i.reviewed_at_utc)
        if created and reviewed and reviewed >= created:
            review_minutes.append((reviewed - created).total_seconds() / 60)

    def precision(b: _Bucket) -> float | None:
        decided = b.confirmed + b.dismissed
        return round(b.confirmed / decided, 3) if decided else None

    open_items = [i for i in window if i.review_status == ReviewStatus.unreviewed
                  and i.status != IncidentStatus.resolved]
    breached = [i for i in open_items if _age_minutes(i, now) > sla]

    cameras = []
    for (store, cam), b in sorted(per_camera.items(),
                                  key=lambda kv: (-(kv[1].total), kv[0])):
        cameras.append({
            "store_id": store,
            "camera_id": cam,
            "incidents": b.total,
            "confirmed": b.confirmed,
            "dismissed": b.dismissed,
            "precision": precision(b),
            "confirmed_value": round(b.confirmed_value, 2),
            "threshold_recommendation": recommend_threshold(per_camera_items[(store, cam)]),
        })

    return {
        "window_days": days,
        "generated_at_utc": now.isoformat(),
        "incidents": overall.total,
        "open_queue": len(open_items),
        "sla_minutes": sla,
        "sla_breached": len(breached),
        "needs_review_pos_unverified": sum(1 for i in window if not i.pos_available),
        "confirmed": overall.confirmed,
        "dismissed": overall.dismissed,
        "alert_precision": precision(overall),
        "confirmed_value": round(overall.confirmed_value, 2),
        "open_value_at_risk": round(sum(i.item_value or 0.0 for i in open_items), 2),
        "median_minutes_to_review": round(median(review_minutes), 1) if review_minutes else None,
        "cameras": cameras,
        "threshold_recommendation": recommend_threshold(window),
    }
