"""
Alert delivery: Slack and a signed webhook for case-management systems.

Every alert is written to a local outbox first, so nothing is lost when a
channel is down and an auditor can see exactly what was sent. Then it is
delivered to whichever channels are configured:

  SLACK_WEBHOOK_URL   Slack incoming webhook (Block Kit message)
  ALERT_WEBHOOK_URL   any HTTPS endpoint (case management, SIEM, ticketing),
                      JSON body signed with HMAC-SHA256 in X-Signature-256
                      when ALERT_WEBHOOK_SECRET is set

Before this, the Slack webhook URL was read and then ignored: every alert
went to the outbox and nothing was ever posted, while the dashboard reported
alerts as dispatched.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

from src.incidents.models import Incident

log = logging.getLogger("agent.alerts")

PLACEHOLDER = "replace/me"


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """HMAC-SHA256 over "<timestamp>.<body>", hex, prefixed like GitHub's."""
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return "sha256=" + mac.hexdigest()


def _status_label(incident: Incident) -> str:
    return {
        "escalated": "Escalated",
        "resolved": "Resolved (POS match)",
        "needs_review": "Needs review",
    }.get(incident.status.value, incident.status.value)


def slack_blocks(incident: Incident) -> dict[str, object]:
    value = f" · est. value {incident.item_value:.2f}" if incident.item_value else ""
    fields = [
        f"*Status*\n{_status_label(incident)}",
        f"*Confidence*\n{incident.confidence:.0%}",
        f"*Item*\n`{incident.observed_sku}`{value}",
        f"*Location*\n{incident.store_id} / {incident.camera_id}",
    ]
    return {
        "text": f"Loss-prevention alert {incident.incident_id}: {_status_label(incident)}",
        "blocks": [
            {"type": "header", "text": {"type": "plain_text",
                                        "text": f"Possible theft: {incident.observed_sku}"}},
            {"type": "section", "fields": [{"type": "mrkdwn", "text": f} for f in fields]},
            {"type": "section", "text": {"type": "mrkdwn",
                                         "text": (incident.decision_reason or "")[:2800]}},
            {"type": "context", "elements": [{"type": "mrkdwn",
                                              "text": f"`{incident.incident_id}` · review in the console"}]},
        ],
    }


class SlackNotifier:
    def __init__(self, outbox_path: str | None = None) -> None:
        self.webhook_url = os.getenv("SLACK_WEBHOOK_URL", "").strip()
        self.alert_webhook_url = os.getenv("ALERT_WEBHOOK_URL", "").strip()
        self.alert_webhook_secret = os.getenv("ALERT_WEBHOOK_SECRET", "").strip()
        self.timeout = float(os.getenv("ALERT_TIMEOUT_SECONDS", "3") or 3)
        self.outbox_path = Path(
            outbox_path or os.getenv("ALERT_OUTBOX_PATH", "data/slack_outbox.jsonl")
        )
        self.outbox_path.parent.mkdir(parents=True, exist_ok=True)

    def _configured(self, url: str) -> bool:
        return bool(url) and PLACEHOLDER not in url

    def notify(self, incident: Incident) -> str:
        payload = {
            "sent_at": datetime.now(UTC).isoformat(),
            "incident_id": incident.incident_id,
            "status": incident.status.value,
            "observed_sku": incident.observed_sku,
            "confidence": incident.confidence,
            "item_value": incident.item_value,
            "store_id": incident.store_id,
            "camera_id": incident.camera_id,
            "decision_reason": incident.decision_reason,
            "clip_path": incident.clip_path,
        }
        with self.outbox_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload) + "\n")

        results: list[str] = []
        if self._configured(self.webhook_url):
            results.append("slack:" + self._post(self.webhook_url, slack_blocks(incident)))
        if self._configured(self.alert_webhook_url):
            results.append("webhook:" + self._post_signed(payload))
        return ",".join(results) if results else "queued-local-outbox"

    def _post(self, url: str, body: dict[str, object], headers: dict[str, str] | None = None) -> str:
        try:
            r = httpx.post(url, json=body, headers=headers, timeout=self.timeout)
            r.raise_for_status()
            return "delivered"
        except httpx.HTTPError as exc:
            log.warning("alert delivery to %s failed: %s", url.split("?")[0][:60], exc)
            return "failed"

    def _post_signed(self, payload: dict[str, object]) -> str:
        body = json.dumps(payload, separators=(",", ":")).encode()
        ts = str(int(time.time()))
        headers = {"content-type": "application/json", "X-Signature-Timestamp": ts}
        if self.alert_webhook_secret:
            headers["X-Signature-256"] = sign(self.alert_webhook_secret, ts, body)
        try:
            r = httpx.post(self.alert_webhook_url, content=body, headers=headers,
                           timeout=self.timeout)
            r.raise_for_status()
            return "delivered"
        except httpx.HTTPError as exc:
            log.warning("signed webhook delivery failed: %s", exc)
            return "failed"
