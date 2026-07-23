"""Repository operations over the fixture catalog."""

from __future__ import annotations

CATALOG = [
    {"sku": "SKU-100", "name": "Red shirt", "rank": 50},
    {"sku": "SKU-200", "name": "Red hat", "rank": 90},
    {"sku": "ACC-900", "name": "Case for SKU-100", "rank": 99},
    {"sku": "SKU-300", "name": "Blue socks", "rank": 70},
]

RESULT_CACHE: dict[str, list[dict]] = {}


def lookup_exact_sku(query: str) -> dict | None:
    """Existing exact lookup; schema support is not yet documented here."""
    return next((item for item in CATALOG if item["sku"].lower() == query.lower()), None)


def search_candidates(query: str) -> list[dict]:
    normalized = query.lower()
    return [
        item
        for item in CATALOG
        if normalized in item["sku"].lower() or normalized in item["name"].lower()
    ]
