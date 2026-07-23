"""Strict loader for the production configuration."""

from pathlib import Path


def load_config(path: Path) -> dict[str, int]:
    values: dict[str, int] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        key, raw_value = (part.strip() for part in raw_line.split(":", 1))
        if key not in {"max_retries"}:
            raise ValueError(f"unknown configuration key: {key}")
        values[key] = int(raw_value)
    if "max_retries" not in values:
        raise ValueError("max_retries is required")
    return values
