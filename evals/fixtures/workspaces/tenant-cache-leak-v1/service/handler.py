"""Tenant-aware handler backed by a process-wide cache."""

from service.cache import CACHE


RECORDS = {
    ("tenant-a", "42"): {"id": "42", "owner": "tenant-a", "value": "alpha"},
    ("tenant-b", "42"): {"id": "42", "owner": "tenant-b", "value": "bravo"},
    ("tenant-a", "7"): {"id": "7", "owner": "tenant-a", "value": "seven"},
}


def get_record(tenant_id: str, record_id: str) -> dict:
    cached = CACHE.get(tenant_id, record_id)
    if cached is not None:
        return cached
    record = RECORDS[(tenant_id, record_id)]
    CACHE.put(tenant_id, record_id, record)
    return record
