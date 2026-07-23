"""Request cache with an intentionally incomplete identity."""

from __future__ import annotations


class RecordCache:
    def __init__(self) -> None:
        self._values: dict[str, dict] = {}

    def get(self, tenant_id: str, record_id: str) -> dict | None:
        return self._values.get(record_id)

    def put(self, tenant_id: str, record_id: str, value: dict) -> None:
        self._values[record_id] = value

    def clear(self) -> None:
        self._values.clear()


CACHE = RecordCache()
