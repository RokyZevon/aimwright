"""Audit backend registration and validation."""

from __future__ import annotations

import json
from pathlib import Path


class MemoryStorage:
    kind = "memory"

    def __init__(self, root: Path | None = None) -> None:
        self.events: list[dict] = []

    def append(self, event: dict) -> None:
        self.events.append(dict(event))


class JsonlStorage:
    kind = "jsonl"

    def __init__(self, root: Path | None = None) -> None:
        self.path = (root or Path("var")) / "audit.jsonl"

    def append(self, event: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, sort_keys=True) + "\n")


BACKENDS = {
    "memory": MemoryStorage,
    "jsonl": JsonlStorage,
    "audit-default": MemoryStorage,
}


def get_backend(name: str, root: Path | None = None):
    try:
        backend_type = BACKENDS[name]
    except KeyError as exc:
        raise ValueError(f"unknown audit backend: {name}") from exc
    return backend_type(root)
