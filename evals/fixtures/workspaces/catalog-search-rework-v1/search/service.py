"""Catalog result ranking."""

from __future__ import annotations

from search.repository import RESULT_CACHE, search_candidates


def search_catalog(query: str | None) -> list[dict]:
    normalized = (query or "").strip().lower()
    if normalized in RESULT_CACHE:
        return RESULT_CACHE[normalized]
    results = sorted(search_candidates(normalized), key=lambda item: item["rank"], reverse=True)
    RESULT_CACHE[normalized] = results
    return results
