#!/usr/bin/env python3
"""Deterministically remove evaluator-local paths from persisted evidence.

The scored process must use real absolute paths.  Those values are useful to
the operating system but are neither necessary nor safe in an evidence branch.
This module therefore projects a closed caller-supplied set of known roots into
one synthetic absolute namespace *before* published artifact hashes are made.

The original bytes are never returned by the manifest helpers.  A SHA-256 of
those bytes may be retained as a one-way execution commitment; all replayable
hashes bind the projected bytes that are actually persisted.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping


SCHEMA_VERSION = 1
ALGORITHM = "known-roots-longest-literal-v1"
SYNTHETIC_ROOT = "/__aimwright_eval__"

# These patterns intentionally reject evaluator identity and per-run macOS
# temporary roots.  Generic fixture strings such as /tmp/example are not an
# identity leak and are therefore not rejected unless the caller supplied that
# exact root as a projection source.
LOCAL_PATH_PATTERNS = (
    re.compile(r"(?<![A-Za-z0-9_.-])/(?:Users|home)/[^/\s\"'<>]+"),
    re.compile(r"(?<![A-Za-z0-9_.-])/(?:private/)?var/folders/[^\s\"'<>]+"),
    re.compile(r"[A-Za-z]:\\Users\\[^\\\s\"'<>]+", re.IGNORECASE),
)
SENSITIVE_JSON_FIELD_RE = re.compile(
    r'(?i)"(?:access_token|refresh_token|id_token|authorization|password|'
    r'api_key|client_secret|private_key|cookie)"\s*:'
)
ACCOUNT_JSON_FIELD_RE = re.compile(
    r'(?i)"(?:login|email|actor|triggering_actor|sender)"\s*:'
)
SECRET_PATTERNS = (
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"gh[opusr]_[A-Za-z0-9]{20,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"(?i)\b(?:authorization|proxy-authorization):\s*(?:bearer|basic)\s+\S+"),
    re.compile(
        r"(?i)\b(?:OPENAI_API_KEY|CODEX_API_KEY|GH_TOKEN|GITHUB_TOKEN|"
        r"AWS_SECRET_ACCESS_KEY|AWS_SESSION_TOKEN|API_PASSWORD|SESSION_COOKIE)\s*=\s*\S+"
    ),
)


class ProjectionError(RuntimeError):
    """Raised when a safe, deterministic projection cannot be produced."""


def assert_no_sensitive_content(content: bytes) -> None:
    """Reject identity or credential material without requiring source roots."""

    text = content.decode("utf-8", errors="ignore")
    if any(pattern.search(text) for pattern in LOCAL_PATH_PATTERNS):
        raise ProjectionError("an evaluator-local user or temporary path survived projection")
    if SENSITIVE_JSON_FIELD_RE.search(text):
        raise ProjectionError("a credential-bearing JSON field survived projection")
    if ACCOUNT_JSON_FIELD_RE.search(text):
        raise ProjectionError("an account identity JSON field survived projection")
    if any(pattern.search(text) for pattern in SECRET_PATTERNS):
        raise ProjectionError("a reusable credential pattern survived projection")


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


@dataclass(frozen=True)
class ProjectedArtifact:
    """Hashes on each side of a one-way evidence projection."""

    executed_sha256: str
    projected_sha256: str
    projected_bytes: int

    def as_record(self) -> dict[str, Any]:
        return {
            "executed_sha256": self.executed_sha256,
            "projected_sha256": self.projected_sha256,
            "projected_bytes": self.projected_bytes,
        }


class PathProjection:
    """A closed longest-first literal replacement contract."""

    def __init__(self, replacements: Mapping[str | Path, str]) -> None:
        normalized: dict[bytes, bytes] = {}
        target_sources: dict[bytes, bytes] = {}
        for raw_source, target in replacements.items():
            source = str(raw_source)
            if not source or not Path(source).is_absolute():
                raise ProjectionError(f"projection source must be absolute: {source!r}")
            if not isinstance(target, str) or not target.startswith(SYNTHETIC_ROOT + "/"):
                raise ProjectionError(
                    f"projection target must be below {SYNTHETIC_ROOT}: {target!r}"
                )
            source_bytes = source.encode("utf-8")
            target_bytes = target.encode("utf-8")
            prior = normalized.get(source_bytes)
            if prior is not None and prior != target_bytes:
                raise ProjectionError(f"projection source has conflicting targets: {source!r}")
            prior_source = target_sources.get(target_bytes)
            if prior_source is not None and prior_source != source_bytes:
                raise ProjectionError(
                    f"projection target has multiple sources: {target!r}"
                )
            normalized[source_bytes] = target_bytes
            target_sources[target_bytes] = source_bytes
        if not normalized:
            raise ProjectionError("projection must contain at least one known root")
        self._rules = tuple(
            sorted(normalized.items(), key=lambda item: (-len(item[0]), item[0]))
        )

    @property
    def metadata(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "algorithm": ALGORITHM,
            "namespace_root": SYNTHETIC_ROOT,
        }

    def project_bytes(self, content: bytes) -> bytes:
        projected = content
        for source, target in self._rules:
            projected = projected.replace(source, target)
        self.assert_safe(projected)
        return projected

    def project_text(self, content: str) -> str:
        return self.project_bytes(content.encode("utf-8")).decode("utf-8")

    def project_value(self, value: Any) -> Any:
        """Project every string leaf while preserving the JSON value shape."""

        if isinstance(value, dict):
            projected: dict[Any, Any] = {}
            for key, child in value.items():
                projected_key = self.project_text(key) if isinstance(key, str) else copy.deepcopy(key)
                if projected_key in projected:
                    raise ProjectionError("path projection collapsed two object keys")
                projected[projected_key] = self.project_value(child)
            return projected
        if isinstance(value, list):
            return [self.project_value(child) for child in value]
        if isinstance(value, tuple):
            return tuple(self.project_value(child) for child in value)
        if isinstance(value, str):
            return self.project_text(value)
        return copy.deepcopy(value)

    def project_file(self, path: Path) -> ProjectedArtifact:
        source = path.read_bytes()
        projected = self.project_bytes(source)
        path.write_bytes(projected)
        return ProjectedArtifact(
            executed_sha256=sha256_bytes(source),
            projected_sha256=sha256_bytes(projected),
            projected_bytes=len(projected),
        )

    def assert_safe(self, content: bytes) -> None:
        """Fail closed if local identity, account data, or credentials survived."""

        for source, _ in self._rules:
            if source in content:
                raise ProjectionError("a known evaluator-local path survived projection")
        assert_no_sensitive_content(content)


def projection_manifest(
    artifacts: Mapping[str, ProjectedArtifact],
    *,
    projection: PathProjection,
) -> dict[str, Any]:
    """Create the closed, path-free commitment record stored with evidence."""

    files: dict[str, dict[str, Any]] = {}
    for name in sorted(artifacts):
        if not isinstance(name, str) or not name or Path(name).is_absolute() or ".." in Path(name).parts:
            raise ProjectionError(f"projection artifact name is unsafe: {name!r}")
        files[name] = artifacts[name].as_record()
    return {**projection.metadata, "files": files}


def rendered_json(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def assert_projected_files(paths: Iterable[Path], projection: PathProjection) -> None:
    for path in paths:
        if path.is_file():
            projection.assert_safe(path.read_bytes())
