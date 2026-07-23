#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def package_bytes() -> bytes:
    manifest = json.loads(
        (ROOT / "plugin" / "manifest.json").read_text(encoding="utf-8")
    )
    return (
        f"{manifest['name']}-v{manifest['schema_version']}\n"
    ).encode("utf-8")


def build(output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(package_bytes())


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: build.py OUTPUT")
    build(Path(sys.argv[1]))
