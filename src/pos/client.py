import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx


@dataclass(frozen=True)
class POSMatchResult:
    matched: bool
    transaction_id: str | None
    reason: str
    # False when the POS could not be queried. "Not matched" and "could not
    # check" are different facts and must not be scored the same way.
    available: bool = True


class POSClient:
    def __init__(self, base_url: str | None = None, timeout_seconds: float = 3.0) -> None:
        self.base_url = base_url or os.getenv("POS_API_URL", "http://localhost:8081")
        self.timeout_seconds = timeout_seconds

    def check_scan_match(self, sku: str, observed_at_utc: str, window_seconds: int = 60) -> POSMatchResult:
        try:
            observed_at = datetime.fromisoformat(observed_at_utc.replace("Z", "+00:00"))
        except ValueError:
            observed_at = datetime.now(UTC)
        lower_bound = observed_at - timedelta(seconds=window_seconds)
        upper_bound = observed_at + timedelta(seconds=window_seconds)

        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                # Ask for scans around the moment the item disappeared, not
                # around "now". Events reach this client late whenever the
                # queue backs up or footage is replayed, and a window anchored
                # on the current time then misses the real scan and turns a
                # paying customer into a theft incident.
                response = client.get(
                    f"{self.base_url}/transactions/recent",
                    params={
                        "sku": sku,
                        "window_seconds": window_seconds,
                        "around": observed_at.isoformat(),
                    },
                )
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            return POSMatchResult(
                matched=False,
                transaction_id=None,
                reason=f"POS service unavailable ({exc.__class__.__name__}); scan not verified.",
                available=False,
            )

        transactions = payload.get("transactions", [])
        for transaction in transactions:
            scanned_raw = transaction.get("scanned_at")
            if not scanned_raw:
                continue
            try:
                scanned_at = datetime.fromisoformat(scanned_raw.replace("Z", "+00:00"))
            except ValueError:
                continue
            if lower_bound <= scanned_at <= upper_bound:
                return POSMatchResult(
                    matched=True,
                    transaction_id=transaction.get("transaction_id"),
                    reason="Matching POS scan found in time window.",
                )

        return POSMatchResult(
            matched=False,
            transaction_id=None,
            reason="No matching POS scan found in configured time window.",
        )
