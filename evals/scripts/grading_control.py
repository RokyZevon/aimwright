#!/usr/bin/env python3
"""Durable one-shot control records for the canonical blind-grading runner.

The model-facing grader driver imports this small module so that the exposure
marker is written immediately before ``turn/start``.  Records are created with
``O_EXCL`` and both the file and containing directory are fsynced.  Nothing in
this module removes or overwrites a control record.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any


SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ALGORITHM = "canonical-serial-one-shot-grading-v1"


class GradingControlError(RuntimeError):
    """Raised when a one-shot control record is absent, ambiguous, or reused."""


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def rendered_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        indent=2,
        allow_nan=False,
    ).encode("utf-8") + b"\n"


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def durable_mkdir(path: Path) -> None:
    """Create one directory and durably record the parent entry."""

    path.mkdir(mode=0o700)
    _fsync_directory(path.parent)


def durable_write_once(path: Path, content: bytes) -> None:
    """Create ``path`` once, fsync its bytes, then fsync its directory."""

    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        view = memoryview(content)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise GradingControlError(f"short write while sealing {path}")
            view = view[written:]
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    _fsync_directory(path.parent)


def durable_write_json_once(path: Path, value: Any) -> None:
    durable_write_once(path, rendered_json_bytes(value))


def _load_strict_json(path: Path, label: str) -> dict[str, Any]:
    def reject_constant(value: str) -> None:
        raise ValueError(f"non-finite JSON number {value!r} is forbidden")

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        output: dict[str, Any] = {}
        for key, value in pairs:
            if key in output:
                raise ValueError(f"duplicate JSON key {key!r}")
            output[key] = value
        return output

    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise GradingControlError(f"{label} is not readable strict JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise GradingControlError(f"{label} must be an object")
    return value


def validate_runner_entry(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise GradingControlError("runner entry must be an object")
    required = {
        "schema_version",
        "kind",
        "algorithm",
        "runner_id",
        "protocol_id",
        "freeze_id",
        "phase",
        "schedule_index",
        "core_order_index",
        "cell_id",
        "grader_id",
        "role",
        "grading_schedule_entry",
        "mapping",
        "bundle",
        "canary_manifest",
        "independent_records",
        "adjudication_triggers",
    }
    if set(value) != required:
        raise GradingControlError("runner entry has missing or unexpected fields")
    if (
        value["schema_version"] != 1
        or value["kind"] != "aimwright-one-shot-grading-entry-v1"
        or value["algorithm"] != ALGORITHM
        or not isinstance(value["runner_id"], str)
        or SHA256_RE.fullmatch(value["runner_id"]) is None
        or not isinstance(value["freeze_id"], str)
        or SHA256_RE.fullmatch(value["freeze_id"]) is None
        or not isinstance(value["schedule_index"], int)
        or isinstance(value["schedule_index"], bool)
        or not 1 <= value["schedule_index"] <= 324
        or not isinstance(value["core_order_index"], int)
        or isinstance(value["core_order_index"], bool)
        or not 1 <= value["core_order_index"] <= 108
        or not isinstance(value["cell_id"], str)
        or not value["cell_id"]
    ):
        raise GradingControlError("runner entry identity is malformed")
    phase = value["phase"]
    if phase == "independent":
        schedule = value["grading_schedule_entry"]
        if (
            value["role"] != "independent"
            or value["grader_id"] not in {"grader-terra", "grader-54"}
            or not isinstance(schedule, dict)
            or schedule.get("schedule_index") != value["schedule_index"]
            or schedule.get("cell_id") != value["cell_id"]
            or schedule.get("grader_id") != value["grader_id"]
            or schedule.get("role") != value["role"]
            or value["schedule_index"] > 216
            or value["independent_records"] != []
            or value["adjudication_triggers"] != []
        ):
            raise GradingControlError("independent runner entry is inconsistent")
    elif phase == "adjudication":
        if (
            value["role"] != "adjudicator"
            or value["grader_id"] != "grader-55"
            or value["grading_schedule_entry"] is not None
            or value["schedule_index"] != 216 + value["core_order_index"]
            or not isinstance(value["independent_records"], list)
            or len(value["independent_records"]) != 2
            or not isinstance(value["adjudication_triggers"], list)
            or not value["adjudication_triggers"]
        ):
            raise GradingControlError("adjudication runner entry is inconsistent")
    else:
        raise GradingControlError("runner entry phase is not registered")
    for name in ("mapping", "bundle", "canary_manifest"):
        reference = value[name]
        if (
            not isinstance(reference, dict)
            or set(reference) != {"path", "sha256"}
            or not isinstance(reference["path"], str)
            or not reference["path"]
            or not isinstance(reference["sha256"], str)
            or SHA256_RE.fullmatch(reference["sha256"]) is None
        ):
            raise GradingControlError(f"runner entry {name} reference is malformed")
    for reference in value["independent_records"]:
        if (
            not isinstance(reference, dict)
            or set(reference) != {"path", "sha256"}
            or SHA256_RE.fullmatch(str(reference.get("sha256", ""))) is None
        ):
            raise GradingControlError("runner independent-record reference is malformed")
    return value


def marker_relative_path(entry: dict[str, Any]) -> Path:
    phase = entry["phase"]
    return Path("markers") / phase / f"{entry['schedule_index']:03d}.json"


def seal_exposure_marker(
    *,
    control_root: Path,
    entry_path: Path,
    evidence_root: Path,
    freeze_id: str,
    cell_id: str,
    grader_id: str,
    role: str,
    schedule_entry: dict[str, Any] | None,
) -> Path:
    """Seal the non-retryable boundary immediately before model exposure."""

    control = control_root.resolve()
    root = evidence_root.resolve()
    entry_file = entry_path.resolve()
    if control != root / "grading-runner" or not entry_file.is_relative_to(control):
        raise GradingControlError("driver control/entry paths are not canonical")
    entry = validate_runner_entry(_load_strict_json(entry_file, "runner entry"))
    expected_schedule = entry["grading_schedule_entry"]
    if (
        entry["freeze_id"] != freeze_id
        or entry["cell_id"] != cell_id
        or entry["grader_id"] != grader_id
        or entry["role"] != role
        or expected_schedule != schedule_entry
    ):
        raise GradingControlError(
            "driver invocation differs from its canonical one-shot runner entry"
        )
    marker_path = control / marker_relative_path(entry)
    if not marker_path.parent.is_dir():
        raise GradingControlError("canonical exposure-marker directory is missing")
    marker = {
        "schema_version": 1,
        "kind": "aimwright-grader-model-exposure-v1",
        "algorithm": ALGORITHM,
        "runner_id": entry["runner_id"],
        "freeze_id": freeze_id,
        "phase": entry["phase"],
        "schedule_index": entry["schedule_index"],
        "core_order_index": entry["core_order_index"],
        "cell_id": cell_id,
        "grader_id": grader_id,
        "role": role,
        "entry": entry,
        "entry_sha256": sha256_file(entry_file),
        "boundary": "durably-sealed-before-turn-start",
    }
    durable_write_json_once(marker_path, marker)
    return marker_path


def expected_exposure_marker(entry_path: Path) -> dict[str, Any]:
    entry = validate_runner_entry(_load_strict_json(entry_path, "runner entry"))
    return {
        "schema_version": 1,
        "kind": "aimwright-grader-model-exposure-v1",
        "algorithm": ALGORITHM,
        "runner_id": entry["runner_id"],
        "freeze_id": entry["freeze_id"],
        "phase": entry["phase"],
        "schedule_index": entry["schedule_index"],
        "core_order_index": entry["core_order_index"],
        "cell_id": entry["cell_id"],
        "grader_id": entry["grader_id"],
        "role": entry["role"],
        "entry": entry,
        "entry_sha256": sha256_file(entry_path),
        "boundary": "durably-sealed-before-turn-start",
    }
