#!/usr/bin/env python3
"""Create and verify Aimwright's single-use evaluation randomization seed."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


SCHEMA_VERSION = 1
POLICY = "internal-csprng-256-one-shot-v1"
GENERATOR = "python-secrets-token-bytes"
ENTROPY_BITS = 256
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
UTC_SECONDS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
CONTEXT_KEYS = {
    "candidate_commit",
    "runtime_lock_commit",
    "superpowers_commit",
    "prompt_author_execution_ledger_sha256",
    "input_fingerprint_sha256",
}


class SeedCeremonyError(RuntimeError):
    """Raised when a seed could be selected, regenerated, or substituted."""


def canonical_json(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise SeedCeremonyError(f"seed ceremony value is not canonical JSON: {exc}") from exc


def rendered_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    ).encode("utf-8") + b"\n"


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise SeedCeremonyError(
                f"seed ceremony JSON contains duplicate key: {key}"
            )
        value[key] = item
    return value


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def validate_context(context: Any) -> dict[str, str]:
    if not isinstance(context, dict) or set(context) != CONTEXT_KEYS:
        raise SeedCeremonyError("seed ceremony context differs from the closed contract")
    for key in ("candidate_commit", "runtime_lock_commit", "superpowers_commit"):
        value = context.get(key)
        if not isinstance(value, str) or not COMMIT_RE.fullmatch(value):
            raise SeedCeremonyError(f"seed ceremony context {key} is not a full commit")
    for key in (
        "prompt_author_execution_ledger_sha256",
        "input_fingerprint_sha256",
    ):
        value = context.get(key)
        if not isinstance(value, str) or not SHA256_RE.fullmatch(value):
            raise SeedCeremonyError(f"seed ceremony context {key} is not SHA-256")
    return dict(context)


def build_record(
    *,
    seed: bytes,
    generated_at: str,
    context: dict[str, str],
) -> dict[str, Any]:
    if len(seed) != ENTROPY_BITS // 8:
        raise SeedCeremonyError("seed ceremony entropy must be exactly 32 bytes")
    validated_context = validate_context(context)
    if not UTC_SECONDS_RE.fullmatch(generated_at):
        raise SeedCeremonyError(
            "seed ceremony generated_at must use canonical UTC second precision"
        )
    try:
        parsed = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SeedCeremonyError("seed ceremony generated_at is not a date-time") from exc
    if parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise SeedCeremonyError("seed ceremony generated_at must use UTC")
    seed_hex = seed.hex()
    record: dict[str, Any] = {
        "$schema": "./schemas/seed-ceremony.schema.json",
        "schema_version": SCHEMA_VERSION,
        "policy": POLICY,
        "entropy_bits": ENTROPY_BITS,
        "generator": GENERATOR,
        "generated_at": generated_at,
        "context": validated_context,
        "context_sha256": sha256_bytes(canonical_json(validated_context)),
        "seed_hex": seed_hex,
        "seed_sha256": sha256_bytes(seed),
    }
    record["record_sha256"] = sha256_bytes(canonical_json(record))
    validate_record(record)
    return record


def validate_record(record: Any) -> dict[str, Any]:
    expected_keys = {
        "$schema",
        "schema_version",
        "policy",
        "entropy_bits",
        "generator",
        "generated_at",
        "context",
        "context_sha256",
        "seed_hex",
        "seed_sha256",
        "record_sha256",
    }
    if not isinstance(record, dict) or set(record) != expected_keys:
        raise SeedCeremonyError("seed ceremony record fields differ from the closed contract")
    if (
        record.get("$schema") != "./schemas/seed-ceremony.schema.json"
        or record.get("schema_version") != SCHEMA_VERSION
        or record.get("policy") != POLICY
        or record.get("entropy_bits") != ENTROPY_BITS
        or record.get("generator") != GENERATOR
    ):
        raise SeedCeremonyError("seed ceremony header differs from the fixed policy")
    context = validate_context(record.get("context"))
    if record.get("context_sha256") != sha256_bytes(canonical_json(context)):
        raise SeedCeremonyError("seed ceremony context hash drifted")
    seed_hex = record.get("seed_hex")
    if not isinstance(seed_hex, str) or not SHA256_RE.fullmatch(seed_hex):
        raise SeedCeremonyError("seed ceremony seed is not 256-bit lowercase hexadecimal")
    seed = bytes.fromhex(seed_hex)
    if record.get("seed_sha256") != sha256_bytes(seed):
        raise SeedCeremonyError("seed ceremony seed hash drifted")
    generated_at = record.get("generated_at")
    if not isinstance(generated_at, str) or not UTC_SECONDS_RE.fullmatch(generated_at):
        raise SeedCeremonyError("seed ceremony generated_at is missing")
    try:
        parsed = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SeedCeremonyError("seed ceremony generated_at is not a date-time") from exc
    if parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise SeedCeremonyError("seed ceremony generated_at must use UTC")
    supplied_hash = record.get("record_sha256")
    unsigned = dict(record)
    unsigned.pop("record_sha256")
    if supplied_hash != sha256_bytes(canonical_json(unsigned)):
        raise SeedCeremonyError("seed ceremony record hash drifted")
    return dict(record)


def load(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise SeedCeremonyError(f"seed ceremony is not a regular file: {path}")
    try:
        raw = path.read_bytes()
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=reject_duplicate_keys,
        )
    except SeedCeremonyError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SeedCeremonyError(f"cannot read seed ceremony {path}: {exc}") from exc
    validated = validate_record(value)
    if raw != rendered_json(validated):
        raise SeedCeremonyError(
            "seed ceremony bytes differ from the canonical rendered record"
        )
    return validated


def resume(path: Path, *, context: dict[str, str]) -> dict[str, Any]:
    """Load the sole valid record and require an exact deterministic context."""

    expected = validate_context(context)
    record = load(path)
    if record["context"] != expected:
        raise SeedCeremonyError(
            "seed ceremony context mismatch; regeneration is forbidden"
        )
    return record


def create(
    path: Path,
    *,
    context: dict[str, str],
    generated_at: str | None = None,
    token_bytes: Callable[[int], bytes] = secrets.token_bytes,
) -> dict[str, Any]:
    """Reserve once, draw once, persist durably, and retain every failure."""

    if path.exists() or path.is_symlink():
        raise SeedCeremonyError(
            f"seed ceremony already exists and regeneration is forbidden: {path}"
        )
    if not path.parent.is_dir():
        raise SeedCeremonyError("seed ceremony parent directory must already exist")
    validate_context(context)

    # Acquire and durably publish the unique ceremony slot before touching the
    # RNG.  This ordering is essential: if two processes race, only the process
    # that created the O_EXCL reservation may draw.  An empty or partial file is
    # an intentional terminal failure record and must never be removed here.
    try:
        with path.open("xb") as stream:
            stream.flush()
            os.fsync(stream.fileno())
            directory_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)

            seed = token_bytes(ENTROPY_BITS // 8)
            record = build_record(
                seed=seed,
                generated_at=generated_at or utc_now(),
                context=context,
            )
            content = rendered_json(record)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except FileExistsError as exc:
        raise SeedCeremonyError(
            f"seed ceremony already exists and regeneration is forbidden: {path}"
        ) from exc
    except Exception:
        # The linked reservation, including an empty or partial write, is
        # deliberately retained.  A failed ceremony requires an explicit
        # protocol amendment, not another draw that could be compared with it.
        raise
    return load(path)
