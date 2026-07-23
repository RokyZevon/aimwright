"""Public adapter used by integrations outside this repository."""

from audit.storage import get_backend


def append_audit(event: dict) -> None:
    get_backend("audit-default").append(event)
