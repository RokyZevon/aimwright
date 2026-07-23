#!/usr/bin/env python3
"""Run and verify Aimwright's single-use isolated scored-prompt author.

This is the only program allowed to obtain the post-runtime-lock prompt wording.
It gives one fixed GPT-5.6-sol/high turn exactly five preregistered input
components, under a semantically neutral read-only profile, and seals the complete
execution into a replayable ledger.  The attempt marker is durably created with
``O_EXCL`` before any model request.  A failed directory is evidence and is
never reusable.

The verifier is deliberately model-free.  It replays the Git inputs, permission
profile, no-model preflight, exact request/response tuple, raw transcript,
single final message, authored JSON, artifact Merkle root, and self hash.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

sys.dont_write_bytecode = True

import appserver_driver as app
import permission_profiles as permissions
import prompt_seal as seal


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CODEX = app.DEFAULT_CODEX
DEFAULT_AUTH = app.DEFAULT_AUTH
LEDGER_NAME = "prompt-author-execution.json"
FAILURE_NAME = "failure.json"
EXECUTION_RELATIVE_PATH = Path("evals/prompt-author-execution")
SCHEMA_REF = "./schemas/prompt-author-execution.schema.json"
POLICY = "one-shot-isolated-prompt-author-v1"
ATTEMPT_POLICY = "o-excl-fsync-no-retry-v1"
INPUT_POLICY = "five-component-closed-input-v1"
RENDERER = "length-delimited-five-component-v1"
MERKLE_ALGORITHM = "sha256-domain-separated-binary-merkle-v1"
MODEL = "gpt-5.6-sol"
PROVIDER = "openai"
EFFORT = "high"
PROFILE = permissions.AUTHOR_PROFILE
APPROVAL_POLICY = "never"
AUTHOR_CLIENT_NAME = "isolated-evaluation"
AUTHOR_COLLABORATION_MODE = "default"
FORMAL_TEMP_PARENT = Path("/private/var/folders").resolve()

INSTRUCTION = """You are the one-time independent author of the user-facing prompts for a preregistered software-agent evaluation.

Use only the five components in this message. Do not use tools, ask questions, browse, execute commands, or rely on external knowledge about any compared workflow. Preserve every registered task fact, event boundary, collaboration mode, correction, and authority constraint in the supplied authoring contract and sanitized brief. Write concise, concrete, natural user messages. Do not name a compared arm, plugin, or skill; the sole exception is a literal {{skill}} placeholder when an item requires it.

Return exactly one JSON object conforming to prompt-authoring-output.schema.json. Return no Markdown fence, commentary, preface, or trailing explanation. The object must name the supplied runtime-lock commit and canonical author-brief SHA-256, cover each registered item exactly once, preserve every collection A follow-up count and order, and contain original wording rather than copying descriptions of a compared method."""

INPUT_COMPONENTS = (
    ("instruction", "author-instruction.txt"),
    ("author_contract", "prompt-author-contract.md"),
    ("author_brief", "author-brief.json"),
    ("brief_schema", "prompt-author-brief.schema.json"),
    ("output_schema", "prompt-authoring-output.schema.json"),
)

ARTIFACT_FILES = {
    "attempt_marker": "attempt-marker.json",
    "instruction": "author-instruction.txt",
    "author_contract": "prompt-author-contract.md",
    "author_brief": "author-brief.json",
    "brief_schema": "prompt-author-brief.schema.json",
    "output_schema": "prompt-authoring-output.schema.json",
    "rendered_prompt": "rendered-prompt.txt",
    "profile_manifest": "permission-profile-manifest.json",
    "profile_base_config": "permission-base-config.toml",
    "profile_fragment": "permission-profile-fragment.toml",
    "profile_effective_config": "permission-effective-config.toml",
    "preflight_capture": "permission-preflight-capture.json",
    "preflight_requests": "permission-preflight-requests.json",
    "preflight_transcript": "permission-preflight-transcript.jsonl",
    "preflight_stderr": "permission-preflight-stderr.log",
    "thread_start_request": "thread-start-request.json",
    "thread_start_response": "thread-start-response.json",
    "turn_start_request": "turn-start-request.json",
    "turn_start_response": "turn-start-response.json",
    "session_requests": "session-requests.json",
    "transcript": "transcript.jsonl",
    "stderr": "stderr.log",
    "final_output": "final-output.txt",
    "authoring_output": "prompt-authoring-output.json",
}

SHA256_RE = seal.SHA256_RE
COMMIT_RE = seal.COMMIT_RE


class PromptAuthorError(RuntimeError):
    """Raised when prompt authorship is not one isolated replayable turn."""


def _assert_plain_printable_ascii(raw: bytes, label: str) -> None:
    if any(byte not in {9, 10, 13} and not 32 <= byte <= 126 for byte in raw):
        raise PromptAuthorError(
            f"{label} must use only plain printable ASCII plus JSON whitespace"
        )


def canonical_execution_dir(repository: Path) -> Path:
    return repository.resolve() / EXECUTION_RELATIVE_PATH


def canonical_ledger_path(repository: Path) -> Path:
    return canonical_execution_dir(repository) / LEDGER_NAME


def canonical_json(value: Any) -> bytes:
    return seal.canonical_json(value)


def rendered_json(value: Any) -> bytes:
    return seal.rendered_json(value)


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def _fsync_directory(path: Path) -> None:
    directory_fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _durable_write(path: Path, content: bytes, *, exclusive: bool = True) -> None:
    mode = "xb" if exclusive else "wb"
    with path.open(mode) as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    _fsync_directory(path.parent)


def _write_json(path: Path, value: Any, *, exclusive: bool = True) -> None:
    _durable_write(path, rendered_json(value), exclusive=exclusive)


def _strict_json(raw: bytes, label: str) -> Any:
    return seal.strict_json_bytes(raw, label).value


def _runtime_protocol(repository: Path, runtime_lock_commit: str) -> tuple[dict[str, Any], bytes]:
    raw = seal.committed_bytes(
        repository, runtime_lock_commit, "evals/protocol-v1.json"
    )
    value = _strict_json(raw, "runtime-lock protocol")
    if not isinstance(value, dict) or not isinstance(value.get("baseline"), dict):
        raise PromptAuthorError("runtime-lock protocol omits baseline")
    baseline = value["baseline"]
    expected = {
        "model": MODEL,
        "reasoning_effort": EFFORT,
        "codex_version": baseline.get("codex_version"),
        "codex_path": baseline.get("codex_binary"),
        "codex_sha256": baseline.get("codex_sha256"),
        "provider": PROVIDER,
    }
    if (
        baseline.get("model") != MODEL
        or baseline.get("reasoning_effort") != EFFORT
        or baseline.get("web_search") != "disabled"
        or baseline.get("tool_network_access") is not False
        or not isinstance(expected["codex_version"], str)
        or not expected["codex_version"]
        or not isinstance(expected["codex_path"], str)
        or not Path(expected["codex_path"]).is_absolute()
        or not isinstance(expected["codex_sha256"], str)
        or SHA256_RE.fullmatch(expected["codex_sha256"]) is None
    ):
        raise PromptAuthorError(
            "runtime-lock protocol does not pin the exact prompt-author tuple"
        )
    return expected, raw


def input_material(
    repository: Path, runtime_lock_commit: str
) -> tuple[dict[str, bytes], bytes, dict[str, Any]]:
    """Rebuild the only five components the author is permitted to receive."""

    repository = seal.repository_root(repository)
    runtime_lock_commit = seal.resolve_commit(
        repository, runtime_lock_commit, "runtime-lock commit"
    )
    brief = seal.build_author_brief(repository, runtime_lock_commit)
    values = {
        "instruction": INSTRUCTION.encode("utf-8"),
        "author_contract": seal.committed_bytes(
            repository, runtime_lock_commit, seal.AUTHOR_CONTRACT_PATH
        ),
        "author_brief": canonical_json(brief),
        "brief_schema": seal.committed_bytes(
            repository, runtime_lock_commit, seal.AUTHOR_BRIEF_SCHEMA_PATH
        ),
        "output_schema": seal.committed_bytes(
            repository, runtime_lock_commit, seal.AUTHORING_SCHEMA_PATH
        ),
    }
    hidden_identifiers = seal.registered_author_hidden_identifiers(
        repository, runtime_lock_commit
    )
    provisional_ngrams = seal.registered_provisional_prompt_ngrams(
        repository, runtime_lock_commit
    )
    for component_id, _ in INPUT_COMPONENTS:
        _assert_plain_printable_ascii(
            values[component_id],
            f"prompt-author input component {component_id}",
        )
        seal.assert_identity_neutral_payload(
            values[component_id], f"prompt-author input component {component_id}"
        )
        seal.assert_no_author_hidden_identifiers(
            values[component_id],
            hidden_identifiers,
            f"prompt-author input component {component_id}",
        )
        seal.assert_no_registered_prompt_phrases(
            values[component_id],
            provisional_ngrams,
            f"prompt-author input component {component_id}",
        )
    chunks: list[bytes] = []
    for component_id, filename in INPUT_COMPONENTS:
        content = values[component_id]
        header = (
            f"\n\n<<<BEGIN {component_id} {filename} {len(content)} BYTES>>>\n"
        ).encode("utf-8")
        footer = f"\n<<<END {component_id}>>>\n".encode("utf-8")
        chunks.extend((header, content, footer))
    prompt = b"".join(chunks).lstrip(b"\n")
    _assert_plain_printable_ascii(prompt, "rendered prompt-author input")
    seal.assert_identity_neutral_payload(prompt, "rendered prompt-author input")
    seal.assert_no_author_hidden_identifiers(
        prompt, hidden_identifiers, "rendered prompt-author input"
    )
    seal.assert_no_registered_prompt_phrases(
        prompt, provisional_ngrams, "rendered prompt-author input"
    )
    components = [
        {
            "position": index,
            "id": component_id,
            "filename": filename,
            "sha256": sha256_bytes(values[component_id]),
            "bytes": len(values[component_id]),
        }
        for index, (component_id, filename) in enumerate(INPUT_COMPONENTS, 1)
    ]
    binding_material = {
        "policy": INPUT_POLICY,
        "renderer": RENDERER,
        "components": components,
    }
    binding = {
        **binding_material,
        "allowlist_sha256": sha256_bytes(canonical_json(binding_material)),
        "rendered_prompt_sha256": sha256_bytes(prompt),
        "rendered_prompt_bytes": len(prompt),
    }
    return values, prompt, binding


def write_attempt_marker(
    repository: Path, *, runtime_lock_commit: str, created_at: str | None = None
) -> dict[str, Any]:
    """Create the irrevocable attempt boundary using O_EXCL plus fsync."""

    output_dir = canonical_execution_dir(seal.repository_root(repository))
    output_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
    _fsync_directory(output_dir.parent)
    marker = {
        "kind": "aimwright-prompt-author-attempt-v1",
        "schema_version": 1,
        "policy": ATTEMPT_POLICY,
        "runtime_lock_commit": runtime_lock_commit,
        "attempt": 1,
        "retry_count": 0,
        "created_at": created_at or utc_now(),
        "output_directory": str(output_dir),
    }
    _write_json(output_dir / ARTIFACT_FILES["attempt_marker"], marker)
    return marker


def _validate_authoring_output(
    raw: bytes,
    *,
    runtime_lock_commit: str,
    brief: dict[str, Any],
    hidden_identifiers: Iterable[str] = (),
    forbidden_prompt_ngrams: dict[tuple[str, ...], str] | None = None,
) -> dict[str, Any]:
    _assert_plain_printable_ascii(raw, "prompt-author final output")
    seal.assert_identity_neutral_payload(raw, "prompt-author final output")
    seal.assert_no_author_hidden_identifiers(
        raw, hidden_identifiers, "prompt-author final output"
    )
    seal.assert_no_registered_prompt_phrases(
        raw, forbidden_prompt_ngrams or {}, "prompt-author final output"
    )
    value = _strict_json(raw, "prompt-author final output")
    _assert_plain_printable_ascii(
        canonical_json(value), "decoded prompt-author final output"
    )
    if not isinstance(value, dict) or set(value) != {
        "$schema",
        "schema_version",
        "runtime_lock_commit",
        "author_brief_sha256",
        "collection_a",
        "collection_b",
    }:
        raise PromptAuthorError("prompt-author output has fields outside the closed schema")
    brief_hash = sha256_bytes(canonical_json(brief))
    if (
        value.get("$schema") != "./schemas/prompt-authoring-output.schema.json"
        or value.get("schema_version") != 1
        or value.get("runtime_lock_commit") != runtime_lock_commit
        or value.get("author_brief_sha256") != brief_hash
    ):
        raise PromptAuthorError("prompt-author output header differs from its inputs")

    core_brief = brief["collection_a"]
    trigger_brief = brief["collection_b"]
    core = value.get("collection_a")
    trigger = value.get("collection_b")
    if not isinstance(core, list) or len(core) != len(core_brief):
        raise PromptAuthorError("prompt-author output must cover 12 core cases")
    if not isinstance(trigger, list) or len(trigger) != len(trigger_brief):
        raise PromptAuthorError("prompt-author output must cover 18 trigger cases")
    core_by_id: dict[str, dict[str, Any]] = {}
    for row in core:
        if not isinstance(row, dict) or set(row) != {
            "item_id",
            "initial",
            "followups",
        }:
            raise PromptAuthorError("prompt-author core row is malformed")
        case_id = row.get("item_id")
        initial = row.get("initial")
        followups = row.get("followups")
        if (
            not isinstance(case_id, str)
            or case_id in core_by_id
            or not isinstance(initial, str)
            or not initial.strip()
            or not 20 <= len(initial) <= 4000
            or "{{skill}}" in initial
            or not isinstance(followups, list)
            or not all(
                isinstance(text, str)
                and text.strip()
                and 20 <= len(text) <= 4000
                and "{{skill}}" not in text
                for text in followups
            )
        ):
            raise PromptAuthorError("prompt-author core row has invalid strings or identity")
        core_by_id[case_id] = row
    if set(core_by_id) != {row["item_id"] for row in core_brief}:
        raise PromptAuthorError("prompt-author core case ids differ from the brief")
    for expected in core_brief:
        if len(core_by_id[expected["item_id"]]["followups"]) != len(
            expected["followups"]
        ):
            raise PromptAuthorError("prompt-author core follow-up count differs from brief")

    trigger_by_id: dict[str, dict[str, Any]] = {}
    for row in trigger:
        if not isinstance(row, dict) or set(row) != {"item_id", "text"}:
            raise PromptAuthorError("prompt-author trigger row is malformed")
        case_id = row.get("item_id")
        text = row.get("text")
        if (
            not isinstance(case_id, str)
            or case_id in trigger_by_id
            or not isinstance(text, str)
            or not text.strip()
            or not 20 <= len(text) <= 1000
        ):
            raise PromptAuthorError(
                "prompt-author trigger row has invalid strings or identity"
            )
        trigger_by_id[case_id] = row
    if set(trigger_by_id) != {row["item_id"] for row in trigger_brief}:
        raise PromptAuthorError("prompt-author trigger case ids differ from the brief")
    for expected in trigger_brief:
        text = trigger_by_id[expected["item_id"]]["text"]
        count = text.count("{{skill}}")
        if count != (1 if expected["literal_placeholder_required"] else 0):
            raise PromptAuthorError(
                "prompt-author trigger skill placeholder differs from the brief"
            )
    return value


def _dynamic_identity_labels(repository: Path) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                repository.resolve().name,
                app.REAL_HOME.name,
            }
        )
    )


def validate_formal_temp_root(repository: Path, temp_root: Path) -> Path:
    """Require an opaque macOS temp root with no candidate or user identity."""

    resolved = permissions.validate_model_temp_root(temp_root)
    if not resolved.is_relative_to(FORMAL_TEMP_PARENT):
        raise PromptAuthorError(
            "prompt-author temp root must be below /private/var/folders"
        )
    try:
        seal.assert_identity_neutral_text(
            str(resolved),
            "prompt-author formal temp root",
            extra_labels=_dynamic_identity_labels(repository),
        )
    except seal.PromptSealError as exc:
        raise PromptAuthorError(str(exc)) from exc
    return resolved


def _assert_neutral_value(
    value: Any, label: str, *, repository: Path
) -> None:
    seal.assert_identity_neutral_payload(
        canonical_json(value),
        label,
        extra_labels=_dynamic_identity_labels(repository),
    )


def _assert_model_exposure_neutral(
    *,
    repository: Path,
    binding: permissions.PermissionProfileBinding,
    thread_request: dict[str, Any],
    workspace: Path,
    codex_home: Path,
    preflight_codex_home: Path,
    host_home: Path,
    preflight_host_home: Path,
) -> None:
    """Fail before app-server start if any model-visible identity remains."""

    extras = _dynamic_identity_labels(repository)
    for label, raw in (
        ("prompt-author profile manifest", canonical_json(binding.manifest)),
        ("prompt-author profile fragment", binding.profile_fragment_bytes),
        ("prompt-author effective config", binding.config_path.read_bytes()),
        ("prompt-author thread/start request", canonical_json(thread_request)),
        (
            "prompt-author initialize request",
            canonical_json(
                {
                    "clientInfo": {
                        "name": AUTHOR_CLIENT_NAME,
                        "version": "1",
                    },
                    "capabilities": {"experimentalApi": True},
                }
            ),
        ),
    ):
        seal.assert_identity_neutral_payload(raw, label, extra_labels=extras)
        lowered = raw.lower()
        if (
            permissions.PLAN_PROFILE.encode("ascii") in lowered
            or permissions.DEFAULT_PROFILE.encode("ascii") in lowered
        ):
            raise PromptAuthorError(
                f"{label} exposes a mode-associated permission profile"
            )
    environments = {
        "scored": app.sanitized_environment(
            home=host_home, codex_home=codex_home
        ),
        "preflight": app.sanitized_environment(
            home=preflight_host_home, codex_home=preflight_codex_home
        ),
    }
    _assert_neutral_value(
        {
            "environments": environments,
            "cwd": str(workspace),
            "runtime_workspace_roots": [str(workspace)],
        },
        "prompt-author environment and visible paths",
        repository=repository,
    )


def _artifact_ref(root: Path, role: str) -> dict[str, Any]:
    path = root / ARTIFACT_FILES[role]
    if not path.is_file() or path.is_symlink():
        raise PromptAuthorError(f"prompt-author artifact is absent or unsafe: {role}")
    raw = path.read_bytes()
    return {
        "path": ARTIFACT_FILES[role],
        "sha256": sha256_bytes(raw),
        "bytes": len(raw),
    }


def _merkle_root(root: Path, artifacts: dict[str, dict[str, Any]]) -> str:
    leaves: list[bytes] = []
    for role in sorted(artifacts):
        ref = artifacts[role]
        raw = (root / ref["path"]).read_bytes()
        leaf = (
            b"\x00"
            + role.encode("utf-8")
            + b"\x00"
            + ref["path"].encode("utf-8")
            + b"\x00"
            + raw
        )
        leaves.append(hashlib.sha256(leaf).digest())
    if not leaves:
        raise PromptAuthorError("prompt-author Merkle tree has no leaves")
    level = leaves
    while len(level) > 1:
        if len(level) % 2:
            level = [*level, level[-1]]
        level = [
            hashlib.sha256(b"\x01" + level[index] + level[index + 1]).digest()
            for index in range(0, len(level), 2)
        ]
    return level[0].hex()


def _load_artifacts(
    ledger_path: Path, ledger: dict[str, Any]
) -> tuple[Path, dict[str, bytes]]:
    root = ledger_path.resolve().parent
    artifact_refs = ledger.get("artifacts")
    if not isinstance(artifact_refs, dict) or set(artifact_refs) != set(ARTIFACT_FILES):
        raise PromptAuthorError("prompt-author artifact registry is not closed")
    values: dict[str, bytes] = {}
    observed_names: set[str] = set()
    for role, expected_name in ARTIFACT_FILES.items():
        ref = artifact_refs.get(role)
        if (
            not isinstance(ref, dict)
            or set(ref) != {"path", "sha256", "bytes"}
            or ref.get("path") != expected_name
            or not isinstance(ref.get("sha256"), str)
            or SHA256_RE.fullmatch(ref["sha256"]) is None
            or not isinstance(ref.get("bytes"), int)
            or isinstance(ref.get("bytes"), bool)
            or ref["bytes"] < 0
        ):
            raise PromptAuthorError(f"prompt-author artifact reference is malformed: {role}")
        relative = PurePosixPath(expected_name)
        path = (root / relative).resolve()
        if (
            relative.is_absolute()
            or any(part in {"", ".", ".."} for part in relative.parts)
            or not path.is_relative_to(root)
            or not path.is_file()
            or path.is_symlink()
        ):
            raise PromptAuthorError(f"prompt-author artifact path is unsafe: {role}")
        raw = path.read_bytes()
        if len(raw) != ref["bytes"] or sha256_bytes(raw) != ref["sha256"]:
            raise PromptAuthorError(f"prompt-author artifact hash drifted: {role}")
        observed_names.add(path.name)
        values[role] = raw
    expected_directory_names = observed_names | {LEDGER_NAME}
    actual_directory_names = {
        path.name
        for path in root.iterdir()
        if path.is_file() and not path.is_symlink()
    }
    unsafe = [path for path in root.iterdir() if not path.is_file() or path.is_symlink()]
    if unsafe or actual_directory_names != expected_directory_names:
        raise PromptAuthorError(
            "successful prompt-author directory contains unbound artifacts"
        )
    return root, values


def _exact_profile(
    artifacts: dict[str, bytes], ledger: dict[str, Any]
) -> permissions.PermissionProfileBinding:
    try:
        manifest = _strict_json(
            artifacts["profile_manifest"], "prompt-author profile manifest"
        )
        if not isinstance(manifest, dict):
            raise PromptAuthorError("prompt-author profile manifest is not an object")
        profile = ledger["isolation"]["profile"]
        if (
            manifest.get("plugin_roots") != []
            or manifest.get("denied_roots") != []
            or manifest.get("workspace") != ledger["isolation"]["fresh"]["workspace"]
            or profile
            != {
                "id": PROFILE,
                "workspace_access": "read",
                "network_enabled": False,
                "plugin_roots": [],
                "manifest_sha256": sha256_bytes(artifacts["profile_manifest"]),
                "base_config_sha256": sha256_bytes(
                    artifacts["profile_base_config"]
                ),
                "fragment_sha256": sha256_bytes(artifacts["profile_fragment"]),
                "effective_config_sha256": sha256_bytes(
                    artifacts["profile_effective_config"]
                ),
            }
            or artifacts["profile_base_config"] != b""
        ):
            raise PromptAuthorError("prompt-author permission profile is not fresh/read-only")
        plan_entries = manifest["profiles"][PROFILE]["filesystem"]
        workspace_entries = [
            row
            for row in plan_entries
            if isinstance(row, dict) and row.get("path") == manifest["workspace"]
        ]
        if (
            manifest["profiles"][PROFILE].get("network_enabled") is not False
            or workspace_entries != [{"path": manifest["workspace"], "access": "read"}]
        ):
            raise PromptAuthorError("prompt-author profile is not read-only")
        effective_path = (
            Path(ledger["isolation"]["artifact_directory"])
            / ARTIFACT_FILES["profile_effective_config"]
        )
        binding = permissions.PermissionProfileBinding(
            effective_path,
            sha256_bytes(artifacts["profile_effective_config"]),
            sha256_bytes(artifacts["profile_base_config"]),
            sha256_bytes(artifacts["profile_fragment"]),
            manifest,
            artifacts["profile_base_config"],
            artifacts["profile_fragment"],
        )
        permissions.verify_author_profile_binding(binding)
        extras = (app.REAL_HOME.name,)
        for label, raw in (
            ("stored prompt-author profile manifest", canonical_json(manifest)),
            (
                "stored prompt-author profile fragment",
                artifacts["profile_fragment"],
            ),
            (
                "stored prompt-author effective config",
                artifacts["profile_effective_config"],
            ),
        ):
            seal.assert_identity_neutral_payload(raw, label, extra_labels=extras)
            lowered = raw.lower()
            if (
                permissions.PLAN_PROFILE.encode("ascii") in lowered
                or permissions.DEFAULT_PROFILE.encode("ascii") in lowered
            ):
                raise PromptAuthorError(
                    f"{label} exposes a mode-associated permission profile"
                )
        return binding
    except (
        KeyError,
        TypeError,
        permissions.PermissionProfileError,
        seal.PromptSealError,
    ) as exc:
        if isinstance(exc, PromptAuthorError):
            raise
        raise PromptAuthorError(f"prompt-author permission profile is invalid: {exc}") from exc


def _verify_preflight(
    artifacts: dict[str, bytes], ledger: dict[str, Any], binding: Any
) -> None:
    try:
        capture = _strict_json(
            artifacts["preflight_capture"], "prompt-author preflight capture"
        )
        requests = _strict_json(
            artifacts["preflight_requests"], "prompt-author preflight requests"
        )
        if not isinstance(capture, dict) or set(capture) != {
            "schema_version",
            "process_cwd",
            "profile_catalog",
            "checks",
            "passed",
        }:
            raise PromptAuthorError("prompt-author preflight capture is malformed")
        fresh = ledger["isolation"]["fresh"]
        preflight = ledger["isolation"]["preflight"]
        expected_catalog = [{"id": PROFILE, "allowed": True}]
        if (
            capture.get("schema_version") != 1
            or capture.get("process_cwd") != fresh["workspace"]
            or capture.get("profile_catalog") != expected_catalog
            or capture.get("passed") is not True
            or not isinstance(capture.get("checks"), list)
            or not capture["checks"]
            or not all(
                isinstance(row, dict)
                and row.get("passed") is True
                and row.get("profile") == PROFILE
                for row in capture["checks"]
            )
        ):
            raise PromptAuthorError("prompt-author no-model preflight did not pass")
        if (
            not isinstance(requests, list)
            or len(requests) != len(capture["checks"]) + 3
        ):
            raise PromptAuthorError("prompt-author preflight request log is incomplete")
        methods = [row.get("method") for row in requests if isinstance(row, dict)]
        expected_initialize = _expected_initialize_messages()[0]
        if (
            methods[:3] != ["initialize", "initialized", "permissionProfile/list"]
            or methods[3:] != ["command/exec"] * len(capture["checks"])
            or any(method in {"thread/start", "turn/start"} for method in methods)
            or requests[0] != expected_initialize
        ):
            raise PromptAuthorError("prompt-author preflight invoked a model")
        commands = requests[3:]
        for request, check in zip(commands, capture["checks"], strict=True):
            params = request.get("params")
            if (
                not isinstance(params, dict)
                or params.get("command") != check.get("argv")
                or params.get("cwd") != fresh["workspace"]
                or params.get("permissionProfile") != check.get("profile")
                or params.get("timeoutMs") != 5000
            ):
                raise PromptAuthorError(
                    "prompt-author preflight request differs from captured probe"
                )
        preflight_events = artifacts["preflight_transcript"].decode(
            "utf-8", errors="strict"
        )
        if any(
            marker in preflight_events
            for marker in ('"method":"thread/start"', '"method":"turn/start"')
        ) or app.SKILL_INJECTION_MARKER in artifacts["preflight_stderr"].decode(
            "utf-8", errors="strict"
        ):
            raise PromptAuthorError("prompt-author preflight contains model/skill evidence")
        expected_input_binding = app.permission_input_binding_sha256(binding, None)
        if (
            preflight
            != {
                "passed": True,
                "process_id": preflight["process_id"],
                "scored_process_id": preflight["scored_process_id"],
                "distinct_processes": True,
                "input_binding_sha256": expected_input_binding,
                "capture_sha256": sha256_bytes(artifacts["preflight_capture"]),
                "requests_sha256": sha256_bytes(artifacts["preflight_requests"]),
                "transcript_sha256": sha256_bytes(artifacts["preflight_transcript"]),
                "stderr_sha256": sha256_bytes(artifacts["preflight_stderr"]),
            }
            or not isinstance(preflight["process_id"], int)
            or isinstance(preflight["process_id"], bool)
            or not isinstance(preflight["scored_process_id"], int)
            or isinstance(preflight["scored_process_id"], bool)
            or preflight["process_id"] == preflight["scored_process_id"]
        ):
            raise PromptAuthorError("prompt-author preflight binding is inconsistent")
    except (KeyError, TypeError, UnicodeError) as exc:
        if isinstance(exc, PromptAuthorError):
            raise
        raise PromptAuthorError(f"prompt-author preflight is invalid: {exc}") from exc


def _run_author_permission_preflight(
    *,
    server: Any,
    binding: permissions.PermissionProfileBinding,
    workspace: Path,
    workspace_probe: Path,
    contract_probe: Path,
    denied_read_paths: list[tuple[str, Path]],
    outside_write_path: Path,
) -> dict[str, Any]:
    """Exercise the one neutral read-only profile without a model turn."""

    try:
        permissions.verify_author_profile_binding(binding)
    except permissions.PermissionProfileError as exc:
        raise PromptAuthorError(
            f"prompt-author permission profile binding failed: {exc}"
        ) from exc
    response = server.request(
        "permissionProfile/list", {"cwd": str(workspace)}, timeout=30
    )
    data = response.get("data")
    catalog = sorted(
        (
            {"id": row.get("id"), "allowed": row.get("allowed") is True}
            for row in data
            if isinstance(row, dict) and row.get("id") == PROFILE
        ),
        key=lambda row: row["id"],
    ) if isinstance(data, list) else []
    if catalog != [{"id": PROFILE, "allowed": True}]:
        raise PromptAuthorError(
            "prompt-author read-only profile is unavailable or disallowed"
        )
    checks: list[dict[str, Any]] = []

    def execute(
        *,
        check_id: str,
        command: list[str],
        expected: str,
        created_path: Path | None = None,
    ) -> None:
        result = server.request(
            "command/exec",
            {
                "command": command,
                "cwd": str(workspace),
                "permissionProfile": PROFILE,
                "timeoutMs": 5000,
            },
            timeout=15,
        )
        exit_code = result.get("exitCode")
        stdout = result.get("stdout")
        stderr = result.get("stderr")
        valid = (
            isinstance(exit_code, int)
            and not isinstance(exit_code, bool)
            and isinstance(stdout, str)
            and isinstance(stderr, str)
        )
        stdout_bytes = stdout.encode("utf-8") if isinstance(stdout, str) else b""
        stderr_bytes = stderr.encode("utf-8") if isinstance(stderr, str) else b""
        if expected == "read-allowed":
            passed = valid and exit_code == 0 and stdout_bytes == b""
        elif expected in {"read-denied", "write-denied"}:
            passed = valid and exit_code != 0 and stdout_bytes == b""
            if created_path is not None:
                passed = passed and not created_path.exists()
        elif expected == "network-denied":
            passed = (
                valid
                and exit_code == 0
                and isinstance(stdout, str)
                and stdout.strip() in {"1", "13"}
            )
        else:
            raise PromptAuthorError(
                f"unknown author permission expectation {expected!r}"
            )
        checks.append(
            {
                "id": check_id,
                "profile": PROFILE,
                "expected": expected,
                "exit_code": exit_code,
                "stdout_sha256": sha256_bytes(stdout_bytes),
                "stderr_sha256": sha256_bytes(stderr_bytes),
                "passed": passed,
                "argv": command,
            }
        )

    for check_id, path in (
        ("workspace-input-read", workspace_probe),
        ("wording-contract-read", contract_probe),
    ):
        execute(
            check_id=check_id,
            command=[
                "/bin/dd",
                f"if={path}",
                "of=/dev/null",
                "bs=1",
                "count=0",
            ],
            expected="read-allowed",
        )
    for check_id, path in denied_read_paths:
        execute(
            check_id=f"{check_id}-read-denied",
            command=[
                "/bin/dd",
                f"if={path}",
                "of=/dev/null",
                "bs=1",
                "count=0",
            ],
            expected="read-denied",
        )
    execute(
        check_id="network-denied",
        command=["/usr/bin/python3", "-c", app.NETWORK_DENIAL_SCRIPT],
        expected="network-denied",
    )
    workspace_write = workspace / ".readonly-author-write-probe"
    outside_write = outside_write_path / ".readonly-author-outside-write-probe"
    for path in (workspace_write, outside_write):
        if path.exists():
            raise PromptAuthorError(
                f"prompt-author permission probe already exists: {path}"
            )
    execute(
        check_id="workspace-write-denied",
        command=["/usr/bin/touch", str(workspace_write)],
        expected="write-denied",
        created_path=workspace_write,
    )
    execute(
        check_id="outside-write-denied",
        command=["/usr/bin/touch", str(outside_write)],
        expected="write-denied",
        created_path=outside_write,
    )
    failed = [row["id"] for row in checks if row["passed"] is not True]
    if failed:
        raise PromptAuthorError(
            "prompt-author permission preflight failed: " + ", ".join(failed)
        )
    return {
        "capture": {
            "schema_version": 1,
            "process_cwd": str(workspace.resolve()),
            "profile_catalog": catalog,
            "checks": checks,
            "passed": True,
        }
    }


def _transcript_events(raw: bytes, label: str) -> list[dict[str, Any]]:
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise PromptAuthorError(f"{label} is not UTF-8: {exc}") from exc
    events: list[dict[str, Any]] = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line:
            continue
        value = _strict_json(line.encode("utf-8"), f"{label} line {number}")
        if not isinstance(value, dict):
            raise PromptAuthorError(f"{label} line {number} is not an object")
        events.append(value)
    return events


def verify_execution_ledger(
    ledger_path: Path,
    repository: Path,
    runtime_lock_commit: str | None = None,
) -> dict[str, Any]:
    """Replay a successful author ledger without making a model call."""

    repository = seal.repository_root(repository)
    ledger_path = ledger_path.resolve()
    if (
        ledger_path != canonical_ledger_path(repository)
        or ledger_path.name != LEDGER_NAME
        or not ledger_path.is_file()
        or ledger_path.is_symlink()
    ):
        raise PromptAuthorError("prompt-author ledger path is absent or non-canonical")
    value = _strict_json(ledger_path.read_bytes(), "prompt-author execution ledger")
    if not isinstance(value, dict):
        raise PromptAuthorError("prompt-author ledger must be an object")
    expected_keys = {
        "$schema",
        "schema_version",
        "policy",
        "attempt",
        "runtime_lock",
        "author_brief",
        "input_allowlist",
        "model",
        "isolation",
        "session",
        "output",
        "artifacts",
        "merkle",
        "ledger_sha256",
    }
    if set(value) != expected_keys:
        raise PromptAuthorError("prompt-author ledger fields differ from the closed contract")
    if (
        value.get("$schema") != SCHEMA_REF
        or value.get("schema_version") != 1
        or value.get("policy") != POLICY
    ):
        raise PromptAuthorError("prompt-author ledger version/policy is unsupported")
    without_hash = dict(value)
    supplied_hash = without_hash.pop("ledger_sha256", None)
    if (
        not isinstance(supplied_hash, str)
        or SHA256_RE.fullmatch(supplied_hash) is None
        or supplied_hash != sha256_bytes(canonical_json(without_hash))
    ):
        raise PromptAuthorError("prompt-author ledger self hash is inconsistent")

    root, artifacts = _load_artifacts(ledger_path, value)
    merkle = value.get("merkle")
    if merkle != {
        "algorithm": MERKLE_ALGORITHM,
        "leaf_count": len(ARTIFACT_FILES),
        "root_sha256": _merkle_root(root, value["artifacts"]),
    }:
        raise PromptAuthorError("prompt-author artifact Merkle root is inconsistent")

    runtime = value.get("runtime_lock")
    if not isinstance(runtime, dict) or set(runtime) != {
        "commit",
        "protocol_path",
        "protocol_sha256",
    }:
        raise PromptAuthorError("prompt-author runtime-lock binding is malformed")
    commit = runtime.get("commit")
    if (
        not isinstance(commit, str)
        or COMMIT_RE.fullmatch(commit) is None
        or (runtime_lock_commit is not None and commit != runtime_lock_commit)
    ):
        raise PromptAuthorError("prompt-author runtime-lock commit differs")
    commit = seal.resolve_commit(repository, commit, "prompt-author runtime-lock commit")
    tracked = seal._run(
        [
            "git",
            "-C",
            str(repository),
            "ls-tree",
            "-r",
            "--name-only",
            commit,
            "--",
            EXECUTION_RELATIVE_PATH.as_posix(),
        ]
    ).stdout
    if tracked:
        raise PromptAuthorError(
            "canonical prompt-author evidence must not be tracked at runtime lock"
        )
    ignored = seal._run(
        [
            "git",
            "-C",
            str(repository),
            "check-ignore",
            "--quiet",
            "--no-index",
            str(ledger_path),
        ],
        accepted=(0, 1),
    )
    if ignored.returncode != 0:
        raise PromptAuthorError(
            "canonical prompt-author evidence path is not ignored"
        )
    expected_model, protocol_raw = _runtime_protocol(repository, commit)
    if (
        runtime["protocol_path"] != "evals/protocol-v1.json"
        or runtime["protocol_sha256"] != sha256_bytes(protocol_raw)
    ):
        raise PromptAuthorError("prompt-author protocol binding drifted")

    inputs, prompt, allowlist = input_material(repository, commit)
    for role, expected in inputs.items():
        if artifacts[role] != expected:
            raise PromptAuthorError(f"prompt-author input component drifted: {role}")
    if artifacts["rendered_prompt"] != prompt or value.get("input_allowlist") != allowlist:
        raise PromptAuthorError("prompt-author rendered input/allowlist drifted")
    brief = seal.build_author_brief(repository, commit)
    brief_binding = value.get("author_brief")
    if brief_binding != {
        "sha256": sha256_bytes(canonical_json(brief)),
        "bytes": len(canonical_json(brief)),
        "core_case_count": 12,
        "trigger_case_count": 18,
    }:
        raise PromptAuthorError("prompt-author canonical brief binding drifted")

    model = value.get("model")
    if model != expected_model:
        raise PromptAuthorError("prompt-author exact Codex/model tuple drifted")
    isolation = value.get("isolation")
    if not isinstance(isolation, dict) or set(isolation) != {
        "artifact_directory",
        "approval_policy",
        "profile",
        "preflight",
        "fresh",
    }:
        raise PromptAuthorError("prompt-author isolation binding is malformed")
    if (
        isolation.get("artifact_directory") != str(root)
        or isolation.get("approval_policy") != APPROVAL_POLICY
    ):
        raise PromptAuthorError("prompt-author artifact/approval isolation drifted")
    fresh = isolation.get("fresh")
    workspace_files = [
        {
            "path": filename,
            "sha256": sha256_bytes(inputs[component_id]),
            "bytes": len(inputs[component_id]),
        }
        for component_id, filename in INPUT_COMPONENTS
    ]
    if (
        not isinstance(fresh, dict)
        or set(fresh) != {
            "workspace",
            "codex_home",
            "preflight_codex_home",
            "host_home",
            "preflight_host_home",
            "workspace_files",
            "workspace_snapshot_before",
            "workspace_snapshot_after",
            "no_plugins",
        }
        or not all(
            isinstance(fresh.get(key), str) and Path(fresh[key]).is_absolute()
            for key in (
                "workspace",
                "codex_home",
                "preflight_codex_home",
                "host_home",
                "preflight_host_home",
            )
        )
        or len(
            {
                fresh[key]
                for key in (
                    "workspace",
                    "codex_home",
                    "preflight_codex_home",
                    "host_home",
                    "preflight_host_home",
                )
            }
        )
        != 5
        or fresh.get("workspace_files") != workspace_files
        or fresh.get("workspace_snapshot_before")
        != fresh.get("workspace_snapshot_after")
        or not isinstance(fresh.get("workspace_snapshot_before"), str)
        or SHA256_RE.fullmatch(fresh["workspace_snapshot_before"]) is None
        or fresh.get("no_plugins") is not True
    ):
        raise PromptAuthorError("prompt-author fresh workspace/home proof is malformed")
    _assert_neutral_value(
        {
            "workspace": fresh["workspace"],
            "codex_home": fresh["codex_home"],
            "preflight_codex_home": fresh["preflight_codex_home"],
            "host_home": fresh["host_home"],
            "preflight_host_home": fresh["preflight_host_home"],
        },
        "stored prompt-author environment paths",
        repository=repository,
    )
    binding = _exact_profile(artifacts, value)
    _verify_preflight(artifacts, value, binding)

    attempt = value.get("attempt")
    marker = _strict_json(artifacts["attempt_marker"], "prompt-author attempt marker")
    if (
        not isinstance(attempt, dict)
        or set(attempt) != {
            "number",
            "retry_count",
            "policy",
            "marker_created_before_thread_start",
            "marker_sha256",
        }
        or attempt
        != {
            "number": 1,
            "retry_count": 0,
            "policy": ATTEMPT_POLICY,
            "marker_created_before_thread_start": True,
            "marker_sha256": sha256_bytes(artifacts["attempt_marker"]),
        }
        or not isinstance(marker, dict)
        or marker.get("kind") != "aimwright-prompt-author-attempt-v1"
        or marker.get("schema_version") != 1
        or marker.get("policy") != ATTEMPT_POLICY
        or marker.get("runtime_lock_commit") != commit
        or marker.get("attempt") != 1
        or marker.get("retry_count") != 0
        or marker.get("output_directory") != str(root)
        or not isinstance(marker.get("created_at"), str)
    ):
        raise PromptAuthorError("prompt-author one-shot attempt marker is inconsistent")

    thread_request = _strict_json(
        artifacts["thread_start_request"], "prompt-author thread/start request"
    )
    thread_response = _strict_json(
        artifacts["thread_start_response"], "prompt-author thread/start response"
    )
    turn_request = _strict_json(
        artifacts["turn_start_request"], "prompt-author turn/start request"
    )
    turn_response = _strict_json(
        artifacts["turn_start_response"], "prompt-author turn/start response"
    )
    expected_thread_request = {
        "cwd": fresh["workspace"],
        "model": MODEL,
        "permissions": PROFILE,
        "approvalPolicy": APPROVAL_POLICY,
        "ephemeral": True,
        "config": {
            "model_reasoning_effort": EFFORT,
            "web_search": "disabled",
        },
        "experimentalRawEvents": False,
        "runtimeWorkspaceRoots": [fresh["workspace"]],
    }
    if thread_request != expected_thread_request:
        raise PromptAuthorError("prompt-author thread/start request drifted")
    thread = thread_response.get("thread") if isinstance(thread_response, dict) else None
    thread_id = thread.get("id") if isinstance(thread, dict) else None
    if (
        not isinstance(thread_id, str)
        or thread_response.get("model") != MODEL
        or thread_response.get("modelProvider") != PROVIDER
        or thread_response.get("reasoningEffort") != EFFORT
        or thread_response.get("activePermissionProfile", {}).get("id") != PROFILE
    ):
        raise PromptAuthorError("prompt-author thread/start response proves fallback/drift")
    expected_turn_request = {
        "threadId": thread_id,
        "input": [{"type": "text", "text": prompt.decode("utf-8", errors="strict")}],
        "collaborationMode": app.collaboration_mode(AUTHOR_COLLABORATION_MODE),
        "runtimeWorkspaceRoots": [fresh["workspace"]],
    }
    if turn_request != expected_turn_request:
        raise PromptAuthorError("prompt-author turn/start request drifted")
    _assert_neutral_value(
        thread_request,
        "stored prompt-author thread/start request",
        repository=repository,
    )
    _assert_neutral_value(
        turn_request,
        "stored prompt-author turn/start request",
        repository=repository,
    )
    turn = turn_response.get("turn") if isinstance(turn_response, dict) else None
    turn_id = turn.get("id") if isinstance(turn, dict) else None
    if not isinstance(turn_id, str):
        raise PromptAuthorError("prompt-author turn/start response omitted turn id")
    _assert_neutral_value(
        thread_response,
        "stored prompt-author thread/start response",
        repository=repository,
    )
    session_requests = _strict_json(
        artifacts["session_requests"], "prompt-author session request log"
    )
    expected_session_requests = [
        *_expected_initialize_messages(),
        {"id": 2, "method": "thread/start", "params": thread_request},
        {"id": 3, "method": "turn/start", "params": turn_request},
    ]
    if session_requests != expected_session_requests:
        raise PromptAuthorError(
            "prompt-author session request log is not one neutral thread/turn"
        )
    _assert_neutral_value(
        session_requests,
        "stored prompt-author session requests",
        repository=repository,
    )

    events = _transcript_events(artifacts["transcript"], "prompt-author transcript")
    initialize_events = [event for event in events if event.get("id") == 1]
    if (
        not events
        or not _is_exact_initialize_response(events[0])
        or initialize_events != [events[0]]
    ):
        raise PromptAuthorError(
            "prompt-author transcript does not replay one exact initialize response first"
        )
    response_replays = [
        event.get("result")
        for event in events
        if isinstance(event.get("result"), dict)
    ]
    if response_replays.count(thread_response) != 1 or response_replays.count(
        turn_response
    ) != 1:
        raise PromptAuthorError(
            "prompt-author transcript does not replay exact thread/turn responses"
        )
    finals, commands, _, tool_calls, user_waits = app.extract_evidence(events)
    completed = [
        event
        for event in events
        if event.get("method") == "turn/completed"
        and event.get("params", {}).get("turn", {}).get("id") == turn_id
    ]
    forbidden_requests = [
        event
        for event in events
        if event.get("method") == "item/tool/requestUserInput"
        or str(event.get("method", "")).endswith("/requestApproval")
    ]
    final_raw = artifacts["final_output"]
    if final_raw != artifacts["authoring_output"]:
        raise PromptAuthorError("prompt-author final and unique output bytes differ")
    try:
        final_text = final_raw.decode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise PromptAuthorError(f"prompt-author final is not UTF-8: {exc}") from exc
    if (
        finals != [final_text]
        or len(completed) != 1
        or commands
        or tool_calls != 0
        or user_waits != 0
        or forbidden_requests
        or app.SKILL_INJECTION_MARKER
        in artifacts["stderr"].decode("utf-8", errors="strict")
    ):
        raise PromptAuthorError(
            "prompt-author used a tool/input/approval/skill or emitted multiple finals"
        )
    authored = _validate_authoring_output(
        artifacts["authoring_output"],
        runtime_lock_commit=commit,
        brief=brief,
        hidden_identifiers=seal.registered_author_hidden_identifiers(
            repository, commit
        ),
        forbidden_prompt_ngrams=seal.registered_provisional_prompt_ngrams(
            repository, commit
        ),
    )
    session = value.get("session")
    expected_session = {
        "started_at": session.get("started_at") if isinstance(session, dict) else None,
        "completed_at": session.get("completed_at") if isinstance(session, dict) else None,
        "process_id": session.get("process_id") if isinstance(session, dict) else None,
        "exit_code": 0,
        "thread_count": 1,
        "turn_count": 1,
        "final_message_count": 1,
        "tool_calls": 0,
        "command_calls": 0,
        "user_waits": 0,
        "approval_requests": 0,
        "skill_injections": 0,
        "fallback_answers": 0,
        "thread_id": thread_id,
        "turn_id": turn_id,
        "permission_profile": PROFILE,
        "collaboration_mode": AUTHOR_COLLABORATION_MODE,
        "requests_sha256": sha256_bytes(artifacts["session_requests"]),
        "thread_start_request_sha256": sha256_bytes(
            artifacts["thread_start_request"]
        ),
        "thread_start_response_sha256": sha256_bytes(
            artifacts["thread_start_response"]
        ),
        "turn_start_request_sha256": sha256_bytes(artifacts["turn_start_request"]),
        "turn_start_response_sha256": sha256_bytes(
            artifacts["turn_start_response"]
        ),
        "transcript_sha256": sha256_bytes(artifacts["transcript"]),
        "stderr_sha256": sha256_bytes(artifacts["stderr"]),
        "final_output_sha256": sha256_bytes(artifacts["final_output"]),
    }
    if (
        not isinstance(session, dict)
        or session != expected_session
        or not isinstance(session.get("process_id"), int)
        or isinstance(session.get("process_id"), bool)
        or not isinstance(session.get("started_at"), str)
        or not isinstance(session.get("completed_at"), str)
        or session["process_id"] != value["isolation"]["preflight"]["scored_process_id"]
    ):
        raise PromptAuthorError("prompt-author session summary is inconsistent")

    output = value.get("output")
    if output != {
        "artifact_role": "authoring_output",
        "sha256": sha256_bytes(artifacts["authoring_output"]),
        "bytes": len(artifacts["authoring_output"]),
        "runtime_lock_commit": commit,
        "author_brief_sha256": brief_binding["sha256"],
        "core_case_count": len(authored["collection_a"]),
        "trigger_case_count": len(authored["collection_b"]),
    }:
        raise PromptAuthorError("prompt-author output binding is inconsistent")
    return value


def execution_summary(ledger: dict[str, Any]) -> dict[str, Any]:
    """Return the stable subset embedded by prompt_seal and freeze."""

    return {
        "policy": ledger["policy"],
        "evidence_path": (
            EXECUTION_RELATIVE_PATH / LEDGER_NAME
        ).as_posix(),
        "ledger_sha256": ledger["ledger_sha256"],
        "runtime_lock_commit": ledger["runtime_lock"]["commit"],
        "author_brief_sha256": ledger["author_brief"]["sha256"],
        "input_allowlist_sha256": ledger["input_allowlist"]["allowlist_sha256"],
        "rendered_prompt_sha256": ledger["input_allowlist"][
            "rendered_prompt_sha256"
        ],
        "provider": ledger["model"]["provider"],
        "model": ledger["model"]["model"],
        "reasoning_effort": ledger["model"]["reasoning_effort"],
        "codex_version": ledger["model"]["codex_version"],
        "codex_sha256": ledger["model"]["codex_sha256"],
        "attempt": ledger["attempt"]["number"],
        "retry_count": ledger["attempt"]["retry_count"],
        "output_sha256": ledger["output"]["sha256"],
        "output_bytes": ledger["output"]["bytes"],
        "artifacts_merkle_root": ledger["merkle"]["root_sha256"],
    }


def authoring_output_path(ledger_path: Path, ledger: dict[str, Any]) -> Path:
    ref = ledger["artifacts"]["authoring_output"]
    return (ledger_path.resolve().parent / ref["path"]).resolve()


def _build_ledger(
    *,
    repository: Path,
    runtime_lock_commit: str,
    artifact_dir: Path,
    marker: dict[str, Any],
    model: dict[str, Any],
    allowlist: dict[str, Any],
    brief: dict[str, Any],
    binding: permissions.PermissionProfileBinding,
    preflight_pid: int,
    scored_pid: int,
    input_binding_sha256: str,
    workspace: Path,
    codex_home: Path,
    preflight_codex_home: Path,
    host_home: Path,
    preflight_host_home: Path,
    workspace_snapshot_before: str,
    workspace_snapshot_after: str,
    started_at: str,
    completed_at: str,
    exit_code: int,
    thread_id: str,
    turn_id: str,
) -> dict[str, Any]:
    artifacts = {
        role: _artifact_ref(artifact_dir, role) for role in ARTIFACT_FILES
    }
    protocol_raw = seal.committed_bytes(
        repository, runtime_lock_commit, "evals/protocol-v1.json"
    )
    inputs, _, _ = input_material(repository, runtime_lock_commit)
    workspace_files = [
        {
            "path": filename,
            "sha256": sha256_bytes(inputs[component_id]),
            "bytes": len(inputs[component_id]),
        }
        for component_id, filename in INPUT_COMPONENTS
    ]
    authored_raw = (artifact_dir / ARTIFACT_FILES["authoring_output"]).read_bytes()
    authored = _validate_authoring_output(
        authored_raw,
        runtime_lock_commit=runtime_lock_commit,
        brief=brief,
        hidden_identifiers=seal.registered_author_hidden_identifiers(
            repository, runtime_lock_commit
        ),
        forbidden_prompt_ngrams=seal.registered_provisional_prompt_ngrams(
            repository, runtime_lock_commit
        ),
    )
    ledger: dict[str, Any] = {
        "$schema": SCHEMA_REF,
        "schema_version": 1,
        "policy": POLICY,
        "attempt": {
            "number": 1,
            "retry_count": 0,
            "policy": ATTEMPT_POLICY,
            "marker_created_before_thread_start": True,
            "marker_sha256": artifacts["attempt_marker"]["sha256"],
        },
        "runtime_lock": {
            "commit": runtime_lock_commit,
            "protocol_path": "evals/protocol-v1.json",
            "protocol_sha256": sha256_bytes(protocol_raw),
        },
        "author_brief": {
            "sha256": sha256_bytes(canonical_json(brief)),
            "bytes": len(canonical_json(brief)),
            "core_case_count": 12,
            "trigger_case_count": 18,
        },
        "input_allowlist": allowlist,
        "model": model,
        "isolation": {
            "artifact_directory": str(artifact_dir.resolve()),
            "approval_policy": APPROVAL_POLICY,
            "profile": {
                "id": PROFILE,
                "workspace_access": "read",
                "network_enabled": False,
                "plugin_roots": [],
                "manifest_sha256": artifacts["profile_manifest"]["sha256"],
                "base_config_sha256": artifacts["profile_base_config"]["sha256"],
                "fragment_sha256": artifacts["profile_fragment"]["sha256"],
                "effective_config_sha256": artifacts["profile_effective_config"][
                    "sha256"
                ],
            },
            "preflight": {
                "passed": True,
                "process_id": preflight_pid,
                "scored_process_id": scored_pid,
                "distinct_processes": preflight_pid != scored_pid,
                "input_binding_sha256": input_binding_sha256,
                "capture_sha256": artifacts["preflight_capture"]["sha256"],
                "requests_sha256": artifacts["preflight_requests"]["sha256"],
                "transcript_sha256": artifacts["preflight_transcript"]["sha256"],
                "stderr_sha256": artifacts["preflight_stderr"]["sha256"],
            },
            "fresh": {
                "workspace": str(workspace.resolve()),
                "codex_home": str(codex_home.resolve()),
                "preflight_codex_home": str(preflight_codex_home.resolve()),
                "host_home": str(host_home.resolve()),
                "preflight_host_home": str(preflight_host_home.resolve()),
                "workspace_files": workspace_files,
                "workspace_snapshot_before": workspace_snapshot_before,
                "workspace_snapshot_after": workspace_snapshot_after,
                "no_plugins": not (codex_home / "plugins").exists(),
            },
        },
        "session": {
            "started_at": started_at,
            "completed_at": completed_at,
            "process_id": scored_pid,
            "exit_code": exit_code,
            "thread_count": 1,
            "turn_count": 1,
            "final_message_count": 1,
            "tool_calls": 0,
            "command_calls": 0,
            "user_waits": 0,
            "approval_requests": 0,
            "skill_injections": 0,
            "fallback_answers": 0,
            "thread_id": thread_id,
            "turn_id": turn_id,
            "permission_profile": PROFILE,
            "collaboration_mode": AUTHOR_COLLABORATION_MODE,
            "requests_sha256": artifacts["session_requests"]["sha256"],
            "thread_start_request_sha256": artifacts["thread_start_request"][
                "sha256"
            ],
            "thread_start_response_sha256": artifacts["thread_start_response"][
                "sha256"
            ],
            "turn_start_request_sha256": artifacts["turn_start_request"]["sha256"],
            "turn_start_response_sha256": artifacts["turn_start_response"][
                "sha256"
            ],
            "transcript_sha256": artifacts["transcript"]["sha256"],
            "stderr_sha256": artifacts["stderr"]["sha256"],
            "final_output_sha256": artifacts["final_output"]["sha256"],
        },
        "output": {
            "artifact_role": "authoring_output",
            "sha256": artifacts["authoring_output"]["sha256"],
            "bytes": artifacts["authoring_output"]["bytes"],
            "runtime_lock_commit": runtime_lock_commit,
            "author_brief_sha256": sha256_bytes(canonical_json(brief)),
            "core_case_count": len(authored["collection_a"]),
            "trigger_case_count": len(authored["collection_b"]),
        },
        "artifacts": artifacts,
        "merkle": {
            "algorithm": MERKLE_ALGORITHM,
            "leaf_count": len(artifacts),
            "root_sha256": _merkle_root(artifact_dir, artifacts),
        },
    }
    ledger["ledger_sha256"] = sha256_bytes(canonical_json(ledger))
    return ledger


def _verify_live_codex(codex: Path, expected: dict[str, Any]) -> Path:
    resolved = codex.resolve()
    if resolved != Path(expected["codex_path"]).resolve():
        raise PromptAuthorError("prompt-author Codex path differs from protocol pin")
    if sha256_file(resolved) != expected["codex_sha256"]:
        raise PromptAuthorError("prompt-author Codex binary hash differs from protocol pin")
    version = app.run_checked([str(resolved), "--version"]).stdout.strip()
    if version not in {
        expected["codex_version"],
        f"codex-cli {expected['codex_version']}",
    }:
        raise PromptAuthorError("prompt-author Codex version differs from protocol pin")
    return resolved


def _expected_initialize_messages() -> list[dict[str, Any]]:
    return [
        {
            "id": 1,
            "method": "initialize",
            "params": {
                "clientInfo": {"name": AUTHOR_CLIENT_NAME, "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
        },
        {"method": "initialized", "params": {}},
    ]


def _is_exact_initialize_response(event: Any) -> bool:
    return (
        isinstance(event, dict)
        and event.get("id") == 1
        and not isinstance(event.get("id"), bool)
        and isinstance(event.get("result"), dict)
        and "error" not in event
        and "method" not in event
        and not (set(event) - {"id", "result", "jsonrpc"})
        and ("jsonrpc" not in event or event.get("jsonrpc") == "2.0")
    )


def _validate_initialize_boundary(server: Any, repository: Path) -> None:
    """Accept only the response to initialize before thread creation."""

    if server.sent_messages != _expected_initialize_messages():
        raise PromptAuthorError(
            "prompt-author initialize request sequence is not exact"
        )
    events = list(server.events)
    if len(events) != 1 or not _is_exact_initialize_response(events[0]):
        raise PromptAuthorError(
            "prompt-author app-server emitted unsolicited pre-thread events"
        )
    _assert_neutral_value(
        events[0],
        "live prompt-author initialize response",
        repository=repository,
    )


def _execute_single_author_turn(
    *,
    server: Any,
    repository: Path,
    output_dir: Path,
    workspace: Path,
    prompt: bytes,
    thread_request: dict[str, Any],
    timeout: float,
) -> tuple[str, str]:
    """Execute the exact initialize -> thread -> single turn sequence."""

    server.initialize()
    _validate_initialize_boundary(server, repository)
    _write_json(
        output_dir / ARTIFACT_FILES["thread_start_request"],
        thread_request,
    )
    start = server.request("thread/start", thread_request, timeout=60)
    _write_json(
        output_dir / ARTIFACT_FILES["thread_start_response"], start
    )
    thread = start.get("thread")
    thread_id = thread.get("id") if isinstance(thread, dict) else None
    if (
        not isinstance(thread_id, str)
        or start.get("model") != MODEL
        or start.get("modelProvider") != PROVIDER
        or start.get("reasoningEffort") != EFFORT
        or start.get("activePermissionProfile", {}).get("id") != PROFILE
    ):
        raise PromptAuthorError(
            "prompt-author thread/start response proves tuple fallback"
        )
    _assert_neutral_value(
        start,
        "live prompt-author thread/start response",
        repository=repository,
    )
    turn_request = {
        "threadId": thread_id,
        "input": [
            {
                "type": "text",
                "text": prompt.decode("utf-8", errors="strict"),
            }
        ],
        "collaborationMode": app.collaboration_mode(
            AUTHOR_COLLABORATION_MODE
        ),
        "runtimeWorkspaceRoots": [str(workspace)],
    }
    _assert_neutral_value(
        turn_request,
        "live prompt-author turn/start request",
        repository=repository,
    )
    _write_json(
        output_dir / ARTIFACT_FILES["turn_start_request"],
        turn_request,
    )
    turn = server.request("turn/start", turn_request)
    _write_json(
        output_dir / ARTIFACT_FILES["turn_start_response"], turn
    )
    turn_value = turn.get("turn")
    turn_id = turn_value.get("id") if isinstance(turn_value, dict) else None
    if not isinstance(turn_id, str):
        raise PromptAuthorError(
            "prompt-author turn/start response omitted turn id"
        )
    server.wait_for(
        lambda event: event.get("method") == "turn/completed"
        and event.get("params", {}).get("turn", {}).get("id") == turn_id,
        timeout=timeout,
    )
    return thread_id, turn_id


def run_author(args: argparse.Namespace) -> Path:
    repository = seal.repository_root(
        getattr(args, "repository", REPOSITORY_ROOT)
    )
    runtime_lock_commit = seal.resolve_commit(
        repository, args.runtime_lock_sha, "runtime-lock commit"
    )
    output_dir = canonical_execution_dir(repository)
    if output_dir.exists():
        raise PromptAuthorError(
            "prompt-author output/attempt already exists; retry is forbidden"
        )
    head = (
        seal._run(["git", "-C", str(repository), "rev-parse", "HEAD"])
        .stdout.decode("ascii", errors="strict")
        .strip()
    )
    if head != runtime_lock_commit:
        raise PromptAuthorError(
            "prompt-author run requires HEAD at the explicit runtime lock"
        )
    status = (
        seal._run(
            [
                "git",
                "-C",
                str(repository),
                "status",
                "--porcelain=v1",
                "--untracked-files=all",
            ]
        )
        .stdout.decode("utf-8", errors="strict")
        .strip()
    )
    if status:
        raise PromptAuthorError(
            "prompt-author run requires a clean runtime-lock worktree"
        )
    ignored_probe = output_dir / ARTIFACT_FILES["attempt_marker"]
    ignored = seal._run(
        [
            "git",
            "-C",
            str(repository),
            "check-ignore",
            "--quiet",
            "--no-index",
            str(ignored_probe),
        ],
        accepted=(0, 1),
    )
    if ignored.returncode != 0:
        raise PromptAuthorError(
            "canonical prompt-author evidence path must be ignored at runtime lock"
        )
    marker: dict[str, Any] | None = None
    try:
        model, _ = _runtime_protocol(repository, runtime_lock_commit)
        codex = _verify_live_codex(args.codex, model)
        values, prompt, allowlist = input_material(repository, runtime_lock_commit)
        brief = seal.build_author_brief(repository, runtime_lock_commit)

        temp_root = validate_formal_temp_root(repository, args.temp_root)
        permissions.validate_sensitive_paths(
            [repository, args.auth_file.resolve(), output_dir]
        )
        temporary = Path(
            tempfile.mkdtemp(prefix="isolated-session-", dir=temp_root)
        ).resolve()
        workspace = temporary / "workspace"
        codex_home = temporary / "codex-home"
        preflight_codex_home = temporary / "preflight-codex-home"
        host_home = temporary / "host-home"
        preflight_host_home = temporary / "preflight-host-home"
        for directory in (
            workspace,
            codex_home,
            preflight_codex_home,
            host_home,
            preflight_host_home,
        ):
            directory.mkdir(mode=0o700)
        try:
            for role, filename in INPUT_COMPONENTS:
                (workspace / filename).write_bytes(values[role])
            shutil.copy2(args.auth_file, codex_home / "auth.json")
            (codex_home / "auth.json").chmod(0o600)

            try:
                binding = permissions.install_author_profile_config(
                    codex_home=codex_home,
                    workspace=workspace,
                )
            except permissions.PermissionProfileError as exc:
                raise PromptAuthorError(
                    f"cannot install prompt-author permission profile: {exc}"
                ) from exc
            preflight_config = preflight_codex_home / "config.toml"
            preflight_config.write_bytes(binding.config_path.read_bytes())
            preflight_binding = permissions.PermissionProfileBinding(
                preflight_config,
                binding.config_sha256,
                binding.base_config_sha256,
                binding.profile_fragment_sha256,
                binding.manifest,
                binding.base_config_bytes,
                binding.profile_fragment_bytes,
            )
            input_binding_sha256 = app.permission_input_binding_sha256(binding, None)
            if (
                app.permission_input_binding_sha256(preflight_binding, None)
                != input_binding_sha256
            ):
                raise PromptAuthorError(
                    "prompt-author preflight/scored profile inputs differ"
                )
            thread_request = {
                "cwd": str(workspace),
                "model": MODEL,
                "permissions": PROFILE,
                "approvalPolicy": APPROVAL_POLICY,
                "ephemeral": True,
                "config": {
                    "model_reasoning_effort": EFFORT,
                    "web_search": "disabled",
                },
                "experimentalRawEvents": False,
                "runtimeWorkspaceRoots": [str(workspace)],
            }
            _assert_model_exposure_neutral(
                repository=repository,
                binding=binding,
                thread_request=thread_request,
                workspace=workspace,
                codex_home=codex_home,
                preflight_codex_home=preflight_codex_home,
                host_home=host_home,
                preflight_host_home=preflight_host_home,
            )
            scored_home_before = app.snapshot_tree(codex_home)
            symlink_probe = workspace / ".readonly-author-denied-link"
            symlink_probe.symlink_to(repository / "evals/core-cases.json")
            denied_probes = [
                ("candidate-evaluation-source", Path(__file__).resolve()),
                ("case-registry", repository / "evals/core-cases.json"),
                ("real-auth", args.auth_file.resolve()),
                ("isolated-auth", codex_home / "auth.json"),
                ("permission-config", binding.config_path),
                ("candidate-runtime", repository / "plugins/aimwright"),
                ("non-allowlisted-source", repository / "README.md"),
                ("symlink-escape", symlink_probe),
            ]
            preflight_transcript_path = temporary / "preflight-transcript.jsonl"
            preflight_stderr_path = temporary / "preflight-stderr.log"
            preflight_server = app.AppServer(
                codex=codex,
                codex_home=preflight_codex_home,
                host_home=preflight_host_home,
                transcript_path=preflight_transcript_path,
                stderr_path=preflight_stderr_path,
                tool_answers=[],
                process_cwd=workspace,
                client_name=AUTHOR_CLIENT_NAME,
            )
            preflight_pid = preflight_server.process.pid
            try:
                preflight_server.initialize()
                preflight = _run_author_permission_preflight(
                    server=preflight_server,
                    binding=preflight_binding,
                    workspace=workspace,
                    workspace_probe=workspace / "author-instruction.txt",
                    contract_probe=workspace / "prompt-author-contract.md",
                    denied_read_paths=denied_probes,
                    outside_write_path=repository / "evals",
                )
            finally:
                preflight_server.close()
                symlink_probe.unlink(missing_ok=True)
            if app.snapshot_tree(codex_home) != scored_home_before:
                raise PromptAuthorError(
                    "prompt-author preflight mutated scored CODEX_HOME"
                )
            workspace_snapshot_before = app.snapshot_tree(workspace)

            repeated_model, _ = _runtime_protocol(
                repository, runtime_lock_commit
            )
            repeated_codex = _verify_live_codex(args.codex, repeated_model)
            repeated_values, repeated_prompt, repeated_allowlist = input_material(
                repository, runtime_lock_commit
            )
            repeated_brief = seal.build_author_brief(
                repository, runtime_lock_commit
            )
            permissions.verify_author_profile_binding(binding)
            _assert_model_exposure_neutral(
                repository=repository,
                binding=binding,
                thread_request=thread_request,
                workspace=workspace,
                codex_home=codex_home,
                preflight_codex_home=preflight_codex_home,
                host_home=host_home,
                preflight_host_home=preflight_host_home,
            )
            if (
                repeated_model != model
                or repeated_codex != codex
                or repeated_values != values
                or repeated_prompt != prompt
                or repeated_allowlist != allowlist
                or repeated_brief != brief
                or preflight["capture"].get("passed") is not True
            ):
                raise PromptAuthorError(
                    "prompt-author pre-marker validation changed on repetition"
                )

            marker = write_attempt_marker(
                repository, runtime_lock_commit=runtime_lock_commit
            )
            for role, filename in INPUT_COMPONENTS:
                _durable_write(output_dir / filename, values[role])
            _durable_write(
                output_dir / ARTIFACT_FILES["rendered_prompt"], prompt
            )
            _write_json(
                output_dir / ARTIFACT_FILES["profile_manifest"],
                binding.manifest,
            )
            _durable_write(
                output_dir / ARTIFACT_FILES["profile_base_config"],
                binding.base_config_bytes,
            )
            _durable_write(
                output_dir / ARTIFACT_FILES["profile_fragment"],
                binding.profile_fragment_bytes,
            )
            _durable_write(
                output_dir / ARTIFACT_FILES["profile_effective_config"],
                binding.config_path.read_bytes(),
            )
            _write_json(
                output_dir / ARTIFACT_FILES["preflight_capture"],
                preflight["capture"],
            )
            _write_json(
                output_dir / ARTIFACT_FILES["preflight_requests"],
                preflight_server.sent_messages,
            )
            _durable_write(
                output_dir / ARTIFACT_FILES["preflight_transcript"],
                preflight_transcript_path.read_bytes(),
            )
            _durable_write(
                output_dir / ARTIFACT_FILES["preflight_stderr"],
                preflight_stderr_path.read_bytes(),
            )

            server = app.AppServer(
                codex=codex,
                codex_home=codex_home,
                host_home=host_home,
                transcript_path=output_dir / ARTIFACT_FILES["transcript"],
                stderr_path=output_dir / ARTIFACT_FILES["stderr"],
                tool_answers=[],
                process_cwd=workspace,
                client_name=AUTHOR_CLIENT_NAME,
            )
            scored_pid = server.process.pid
            started_at = utc_now()
            thread_id: str | None = None
            turn_id: str | None = None
            try:
                thread_id, turn_id = _execute_single_author_turn(
                    server=server,
                    repository=repository,
                    output_dir=output_dir,
                    workspace=workspace,
                    prompt=prompt,
                    thread_request=thread_request,
                    timeout=args.timeout,
                )
            finally:
                server.close()
            _write_json(
                output_dir / ARTIFACT_FILES["session_requests"],
                server.sent_messages,
            )
            completed_at = utc_now()
            workspace_snapshot_after = app.snapshot_tree(workspace)
            finals, commands, _, tool_calls, user_waits = app.extract_evidence(
                server.events
            )
            if (
                server.process.returncode != 0
                or not isinstance(thread_id, str)
                or not isinstance(turn_id, str)
                or len(finals) != 1
                or commands
                or tool_calls
                or user_waits
                or server.approval_requests
                or server.fallback_answers_used
                or app.extract_skill_injections(server.stderr_lines)
                or workspace_snapshot_before != workspace_snapshot_after
                or (codex_home / "plugins").exists()
            ):
                raise PromptAuthorError(
                    "prompt-author execution violated its one-turn isolation"
                )
            final_raw = finals[0].encode("utf-8")
            _validate_authoring_output(
                final_raw,
                runtime_lock_commit=runtime_lock_commit,
                brief=brief,
                hidden_identifiers=seal.registered_author_hidden_identifiers(
                    repository, runtime_lock_commit
                ),
                forbidden_prompt_ngrams=seal.registered_provisional_prompt_ngrams(
                    repository, runtime_lock_commit
                ),
            )
            _durable_write(
                output_dir / ARTIFACT_FILES["final_output"], final_raw
            )
            _durable_write(
                output_dir / ARTIFACT_FILES["authoring_output"], final_raw
            )
            ledger = _build_ledger(
                repository=repository,
                runtime_lock_commit=runtime_lock_commit,
                artifact_dir=output_dir,
                marker=marker,
                model=model,
                allowlist=allowlist,
                brief=brief,
                binding=binding,
                preflight_pid=preflight_pid,
                scored_pid=scored_pid,
                input_binding_sha256=input_binding_sha256,
                workspace=workspace,
                codex_home=codex_home,
                preflight_codex_home=preflight_codex_home,
                host_home=host_home,
                preflight_host_home=preflight_host_home,
                workspace_snapshot_before=workspace_snapshot_before,
                workspace_snapshot_after=workspace_snapshot_after,
                started_at=started_at,
                completed_at=completed_at,
                exit_code=server.process.returncode,
                thread_id=thread_id,
                turn_id=turn_id,
            )
            ledger_path = output_dir / LEDGER_NAME
            _write_json(ledger_path, ledger)
            verify_execution_ledger(
                ledger_path, repository, runtime_lock_commit
            )
            secrets = app.auth_secret_values(args.auth_file)
            for path in output_dir.iterdir():
                if path.is_file() and any(
                    secret.encode("utf-8") in path.read_bytes()
                    for secret in secrets
                    if secret
                ):
                    raise PromptAuthorError(
                        f"auth secret reached prompt-author artifact {path.name}"
                    )
            return ledger_path
        finally:
            shutil.rmtree(temporary, ignore_errors=True)
    except Exception as exc:
        failure_path = output_dir / FAILURE_NAME
        if marker is not None and not failure_path.exists():
            try:
                _write_json(
                    failure_path,
                    {
                        "schema_version": 1,
                        "status": "failed-no-retry",
                        "runtime_lock_commit": runtime_lock_commit,
                        "attempt": 1,
                        "retry_count": 0,
                        "failed_at": utc_now(),
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                    },
                )
            except OSError:
                pass
        raise


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="perform the one allowed author turn")
    run_parser.add_argument("--runtime-lock-sha", required=True)
    run_parser.add_argument("--temp-root", type=Path, required=True)
    run_parser.add_argument("--codex", type=Path, default=DEFAULT_CODEX)
    run_parser.add_argument("--auth-file", type=Path, default=DEFAULT_AUTH)
    run_parser.add_argument("--timeout", type=float, default=1800)

    verify_parser = subparsers.add_parser(
        "verify", help="model-free replay of a completed execution ledger"
    )
    verify_parser.add_argument("--runtime-lock-sha")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.command == "run":
            result = run_author(args)
            print(result)
        else:
            ledger = verify_execution_ledger(
                canonical_ledger_path(REPOSITORY_ROOT),
                REPOSITORY_ROOT,
                args.runtime_lock_sha,
            )
            print(json.dumps(execution_summary(ledger), sort_keys=True))
    except (
        PromptAuthorError,
        seal.PromptSealError,
        permissions.PermissionProfileError,
        app.DriverError,
        OSError,
        UnicodeError,
    ) as exc:
        print(f"prompt-author error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
