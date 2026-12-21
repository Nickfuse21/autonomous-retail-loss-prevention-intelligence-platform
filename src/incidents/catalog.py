"""
Item values, so the queue and the analytics speak in money, not just counts.

Loss-prevention teams prioritise by what walks out of the door: a phone
charger and a pack of gum are not the same incident. Prices come from a JSON
file (`SKU_CATALOG_PATH`, `{"sku": price}`) exported from the store's item
master; the demo SKUs have defaults so the console works out of the box.
Unknown SKUs fall back to `DEFAULT_ITEM_VALUE`.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

DEMO_PRICES: dict[str, float] = {
    "sku-apple-001": 1.20,
    "sku-electronics-042": 89.00,
    "sku-cosmetics-017": 34.50,
    "sku-spirits-008": 42.00,
    "sku-razor-blades-003": 24.99,
    "sku-baby-formula-011": 31.75,
}


@lru_cache(maxsize=1)
def _catalog() -> dict[str, float]:
    prices = dict(DEMO_PRICES)
    path = os.getenv("SKU_CATALOG_PATH", "").strip()
    if path and Path(path).is_file():
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        prices.update({str(k): float(v) for k, v in raw.items()})
    return prices


def item_value(sku: str) -> float:
    default = float(os.getenv("DEFAULT_ITEM_VALUE", "15") or 15)
    return round(_catalog().get(sku, default), 2)


def reload() -> None:
    _catalog.cache_clear()
