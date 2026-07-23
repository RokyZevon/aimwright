"""Small HTTP authorization decision."""

from __future__ import annotations


def authorize(user: dict | None) -> int:
    if user is None:
        return 401
    return 200
