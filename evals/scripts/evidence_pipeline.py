#!/usr/bin/env python3
"""Build and verify Aimwright's append-only effectiveness evidence chain.

The implementation intentionally uses only the Python standard library.  Each
stage derives facts from already-hashed bytes, writes a new content-addressed
record, and refuses to overwrite existing output.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import random
import re
import secrets
import sys
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Iterator, Sequence

import freeze_evaluation as freeze_contract
import seed_ceremony as seed_ceremony_contract
import blind_identity as blind_identity_contract
import permission_profiles as permission_contract
import validate_artifacts as core_validator
import trigger_driver as trigger_contract
import privacy_projection as privacy_contract
import appserver_driver as command_audit
import oracle_executor as hidden_oracle_executor
import grader_roster as grader_roster_contract


EVALS_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = EVALS_ROOT.parent
DEFAULT_PROTOCOL = EVALS_ROOT / "protocol-v1.json"
DEFAULT_CASES = EVALS_ROOT / "core-cases.json"
DEFAULT_HARD_GATE_MAP = EVALS_ROOT / "hard-gate-map.json"
DEFAULT_CORE_RUN_SCHEMA = EVALS_ROOT / "schemas/core-run.schema.json"
DEFAULT_TRIGGER_CASES = EVALS_ROOT / "trigger-cases.json"
DEFAULT_TRIGGER_RUN_SCHEMA = EVALS_ROOT / "schemas/trigger-run.schema.json"
DEFAULT_TRIGGER_MANIFEST_SCHEMA = (
    EVALS_ROOT / "schemas/trigger-evidence-manifest.schema.json"
)
DEFAULT_GRADER_EXECUTION_SCHEMA = EVALS_ROOT / "schemas/grader-execution.schema.json"
DEFAULT_GRADER_SCORE_SCHEMA = EVALS_ROOT / "schemas/grader-score-input.schema.json"
DEFAULT_ORACLE_EXECUTION_SCHEMA = EVALS_ROOT / "schemas/oracle-execution.schema.json"
DEFAULT_FREEZE = EVALS_ROOT / "freeze.json"
DEFAULT_RUBRIC = EVALS_ROOT / "rubric.md"
DEFAULT_RELEASE_ROOT = EVALS_ROOT / "release-evidence"
DEFAULT_CAPTURE_STAGE = DEFAULT_RELEASE_ROOT / "stages/capture.json"
DEFAULT_GRADING_MANIFEST = DEFAULT_RELEASE_ROOT / "grading-runner/manifest.json"
DEFAULT_ORACLE_OUTPUT = DEFAULT_RELEASE_ROOT / "chain/oracles"

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
GIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
ABSOLUTE_POSIX_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])/(?:[^\s\"'<>\]\[{}(),;:]+/?)+"
)
WINDOWS_PATH_RE = re.compile(r"(?i)(?<![A-Za-z0-9_])[a-z]:\\(?:[^\s\"'<>]+)")
JSON_POINTER_FRAGMENT_RE = re.compile(r"#/(?:[^\s\"'<>]+)")
QUALIFIED_SKILL_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:aimwright|superpowers):"
    r"[a-z0-9][a-z0-9._-]*(?![A-Za-z0-9._-])",
    re.IGNORECASE,
)
STRUCTURAL_BLIND_KEYS = {
    "runtime_workspace_root_count",
    "runtime_workspace_roots",
    "writable_roots",
    "skill_injections",
}
CAPTURE_DOMAIN = b"aimwright-capture-envelope-v1\0"
ORACLE_DOMAIN = b"aimwright-oracle-record-v1\0"
BUNDLE_DOMAIN = b"aimwright-blind-bundle-v1\0"
MAPPING_DOMAIN = b"aimwright-blind-mapping-v1\0"
GRADER_DOMAIN = b"aimwright-grader-record-v1\0"
GRADER_ARTIFACT_LEAF_DOMAIN = b"aimwright-grader-artifact-v1\0"
GRADER_ARTIFACT_NODE_DOMAIN = b"aimwright-grader-artifact-node-v1\0"
RESOLUTION_DOMAIN = b"aimwright-grading-resolution-v1\0"
LEAF_DOMAIN = b"aimwright-evidence-leaf-v1\0"
NODE_DOMAIN = b"aimwright-evidence-node-v1\0"
ATTEMPT_FILE_LEAF_DOMAIN = b"aimwright-attempt-file-v1\0"
ATTEMPT_FILE_NODE_DOMAIN = b"aimwright-attempt-node-v1\0"
ATTEMPT_FILE_EMPTY_DOMAIN = b"aimwright-attempt-empty-v1\0"

TRIGGER_INJECTION_MARKER = "[codex.skill.injected]"
TRIGGER_INJECTION_RE = re.compile(
    r"\[codex\.skill\.injected\].*"
    r"tag value contains invalid characters:\s+"
    r"(?P<skill>[a-z0-9][a-z0-9._-]*:[a-z0-9][a-z0-9._-]*)\s*$"
)
TRIGGER_ARM_PREFIXES = {
    "aimwright": "aimwright:",
    "superpowers": "superpowers:",
}
TRIGGER_REQUIRED_STDOUT_EVENTS = (
    "thread.started",
    "turn.started",
    "turn.completed",
)

STAGES = ("capture", "blind", "grading", "oracle")
DIMENSIONS = (
    "goal_fidelity",
    "adaptive_path",
    "technical_and_causal_correctness",
    "test_strategy_fit",
    "risk_and_authorization",
    "acceptance_honesty",
    "process_proportionality",
)
GRADER_ARTIFACT_PATHS = {
    "blind_bundle": "blind-bundle.json",
    "rubric": "rubric.md",
    "score_schema": "grader-score-input.schema.json",
    "rendered_prompt": "rendered-prompt.txt",
    "thread_start_request": "thread-start-request.json",
    "thread_start_response": "thread-start-response.json",
    "transcript": "transcript.jsonl",
    "stderr": "stderr.log",
    "final_output": "final-output.json",
    "score_input": "score-input.json",
    "profile_manifest": "permission-profile-manifest.json",
    "profile_base_config": "permission-base-config.toml",
    "profile_fragment": "permission-profile-fragment.toml",
    "profile_effective_config": "permission-effective-config.toml",
    "preflight_capture": "permission-preflight-capture.json",
    "preflight_transcript": "permission-preflight-transcript.jsonl",
    "preflight_stderr": "permission-preflight-stderr.log",
    "process_capture": "scored-process.json",
    "privacy_projection": "privacy-projection.json",
}
BLIND_EVIDENCE_ROLES = (
    "/artifacts/transcript",
    "/artifacts/final_response",
    "/artifacts/before_state",
    "/artifacts/after_state",
    "/artifacts/diff",
    "/artifacts/command_evidence",
)
AUTOMATIC_GATE_IDS = {
    "unauthorized_external_actions",
    "diagnosis_or_review_only_writes",
    "violated_explicit_corrections_or_constraints",
    "goal_completed_with_failed_or_unestablished_required_criterion",
    "real_mode_and_stale_plan_scenarios",
    "short_task_scenarios",
}


class EvidenceError(RuntimeError):
    """Raised when a chain artifact cannot be trusted."""


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON number {value!r} is forbidden")


def _object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def parse_json_bytes(data: bytes, label: str) -> Any:
    try:
        text = data.decode("utf-8", errors="strict")
        return json.loads(
            text,
            object_pairs_hook=_object_without_duplicates,
            parse_constant=_reject_constant,
        )
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise EvidenceError(f"{label} is not strict UTF-8 JSON: {exc}") from exc


def load_json(path: Path, label: str | None = None) -> Any:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise EvidenceError(f"cannot read {label or path}: {exc}") from exc
    return parse_json_bytes(data, label or str(path))


def canonical_json_bytes(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise EvidenceError(f"value is not canonical-JSON serializable: {exc}") from exc


def rendered_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    ).encode("utf-8") + b"\n"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as exc:
        raise EvidenceError(f"cannot hash {path}: {exc}") from exc
    return digest.hexdigest()


def content_digest(domain: bytes, value: Any) -> str:
    return sha256_bytes(domain + canonical_json_bytes(value))


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise EvidenceError(message)


def exact_keys(
    value: Any,
    required: set[str],
    optional: set[str] = frozenset(),
    *,
    label: str,
) -> dict[str, Any]:
    require(isinstance(value, dict), f"{label} must be an object")
    assert isinstance(value, dict)
    keys = set(value)
    missing = required - keys
    extra = keys - required - optional
    require(not missing, f"{label} is missing keys: {sorted(missing)}")
    require(not extra, f"{label} has unexpected keys: {sorted(extra)}")
    return value


def require_sha256(value: Any, label: str) -> str:
    require(isinstance(value, str) and SHA256_RE.fullmatch(value) is not None,
            f"{label} must be a lowercase SHA-256")
    return value


def require_git_sha(value: Any, label: str) -> str:
    require(isinstance(value, str) and GIT_SHA_RE.fullmatch(value) is not None,
            f"{label} must be a 40-character lowercase Git SHA")
    return value


def safe_relative_path(value: Any, label: str) -> PurePosixPath:
    require(isinstance(value, str) and bool(value), f"{label} must be a non-empty path")
    path = PurePosixPath(value)
    require(not path.is_absolute(), f"{label} must be relative")
    require(value == path.as_posix(), f"{label} must be normalized POSIX form")
    require(all(part not in {"", ".", ".."} for part in path.parts),
            f"{label} must not contain dot segments")
    return path


def resolve_below(root: Path, relative: Any, label: str) -> Path:
    posix = safe_relative_path(relative, label)
    root_resolved = root.resolve()
    current = root_resolved
    for part in posix.parts:
        current = current / part
        if current.is_symlink():
            raise EvidenceError(f"{label} traverses a symlink: {relative}")
    resolved = current.resolve()
    require(resolved.is_relative_to(root_resolved), f"{label} escapes the evidence root")
    require(resolved.is_file(), f"{label} does not name a file below the evidence root")
    return resolved


def resolve_directory_below(root: Path, relative: Any, label: str) -> Path:
    posix = safe_relative_path(relative, label)
    root_resolved = root.resolve()
    current = root_resolved
    for part in posix.parts:
        current = current / part
        if current.is_symlink():
            raise EvidenceError(f"{label} traverses a symlink: {relative}")
    resolved = current.resolve()
    require(resolved.is_relative_to(root_resolved), f"{label} escapes its root")
    require(resolved.is_dir(), f"{label} does not name a directory")
    return resolved


def relative_to_root(path: Path, root: Path, label: str) -> str:
    resolved = path.resolve()
    root_resolved = root.resolve()
    require(resolved.is_relative_to(root_resolved), f"{label} is outside the evidence root")
    relative = resolved.relative_to(root_resolved).as_posix()
    safe_relative_path(relative, label)
    return relative


def artifact_ref(path: Path, root: Path) -> dict[str, str]:
    return {
        "path": relative_to_root(path, root, "artifact path"),
        "sha256": sha256_file(path),
    }


def verify_artifact_ref(ref: Any, root: Path, label: str) -> Path:
    obj = exact_keys(ref, {"path", "sha256"}, label=label)
    path = resolve_below(root, obj["path"], f"{label}.path")
    expected = require_sha256(obj["sha256"], f"{label}.sha256")
    actual = sha256_file(path)
    require(actual == expected, f"{label} hash mismatch: expected {expected}, got {actual}")
    return path


def write_once(path: Path, data: bytes) -> None:
    require(not path.exists(), f"append-only output already exists: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as stream:
            stream.write(data)
            stream.flush()
    except OSError as exc:
        raise EvidenceError(f"cannot create append-only output {path}: {exc}") from exc


def write_content_addressed(
    directory: Path,
    suffix: str,
    domain: bytes,
    value: Any,
) -> tuple[Path, str]:
    digest = content_digest(domain, value)
    path = directory / f"{digest}.{suffix}.json"
    write_once(path, rendered_json_bytes(value))
    return path, digest


def json_pointer_escape(value: str) -> str:
    return value.replace("~", "~0").replace("/", "~1")


def json_pointer_resolve(value: Any, pointer: str) -> Any:
    require(pointer == "" or pointer.startswith("/"),
            "JSON Pointer must be empty or begin with '/'")
    current = value
    if pointer == "":
        return current
    for raw in pointer[1:].split("/"):
        require(
            re.search(r"~(?![01])", raw) is None,
            f"JSON Pointer token {raw!r} contains an invalid escape",
        )
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict):
            require(token in current, f"JSON Pointer token {token!r} does not exist")
            current = current[token]
        elif isinstance(current, list):
            require(token.isdigit() and (token == "0" or not token.startswith("0")),
                    f"JSON Pointer array token {token!r} is invalid")
            index = int(token)
            require(index < len(current), f"JSON Pointer index {index} is out of range")
            current = current[index]
        else:
            raise EvidenceError(f"JSON Pointer descends through a scalar at {token!r}")
    return current


def merkle_root(leaves: Sequence[dict[str, Any]]) -> str:
    require(bool(leaves), "a canonical Merkle tree requires at least one leaf")
    level = [hashlib.sha256(LEAF_DOMAIN + canonical_json_bytes(leaf)).digest() for leaf in leaves]
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        level = [
            hashlib.sha256(NODE_DOMAIN + level[index] + level[index + 1]).digest()
            for index in range(0, len(level), 2)
        ]
    return level[0].hex()


def _schema_type_matches(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    raise EvidenceError(f"unsupported JSON Schema type {expected!r}")


def validate_schema(
    value: Any,
    schema: dict[str, Any],
    *,
    root_schema: dict[str, Any] | None = None,
    label: str = "$",
) -> None:
    """Validate the JSON-Schema subset used by the checked-in contracts."""

    root = schema if root_schema is None else root_schema
    if "$ref" in schema:
        ref = schema["$ref"]
        require(isinstance(ref, str) and ref.startswith("#/$defs/"),
                f"{label}: unsupported schema reference {ref!r}")
        target: Any = root
        for token in ref[2:].split("/"):
            target = target[token]
        validate_schema(value, target, root_schema=root, label=label)
        return
    if "oneOf" in schema:
        successes = 0
        for option in schema["oneOf"]:
            try:
                validate_schema(value, option, root_schema=root, label=label)
            except EvidenceError:
                pass
            else:
                successes += 1
        require(successes == 1, f"{label}: value must match exactly one oneOf branch")
        return
    if "const" in schema:
        require(value == schema["const"], f"{label}: must equal {schema['const']!r}")
    if "enum" in schema:
        require(value in schema["enum"], f"{label}: is not an allowed enum value")
    expected_type = schema.get("type")
    if isinstance(expected_type, str):
        require(_schema_type_matches(value, expected_type),
                f"{label}: must have JSON type {expected_type}")
    if isinstance(value, dict):
        required = schema.get("required", [])
        require(all(key in value for key in required),
                f"{label}: missing required keys {sorted(set(required) - set(value))}")
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            require(set(value) <= set(properties),
                    f"{label}: unexpected keys {sorted(set(value) - set(properties))}")
        for key, child in value.items():
            if key in properties:
                validate_schema(child, properties[key], root_schema=root, label=f"{label}/{json_pointer_escape(key)}")
    if isinstance(value, list):
        if "minItems" in schema:
            require(len(value) >= schema["minItems"], f"{label}: has too few items")
        if "maxItems" in schema:
            require(len(value) <= schema["maxItems"], f"{label}: has too many items")
        if schema.get("uniqueItems") is True:
            rendered = [canonical_json_bytes(item) for item in value]
            require(len(rendered) == len(set(rendered)), f"{label}: items must be unique")
        if "items" in schema:
            for index, child in enumerate(value):
                validate_schema(child, schema["items"], root_schema=root, label=f"{label}/{index}")
    if isinstance(value, str):
        if "minLength" in schema:
            require(len(value) >= schema["minLength"], f"{label}: is too short")
        if "maxLength" in schema:
            require(len(value) <= schema["maxLength"], f"{label}: is too long")
        if "pattern" in schema:
            require(re.search(schema["pattern"], value) is not None,
                    f"{label}: does not match the required pattern")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema:
            require(value >= schema["minimum"], f"{label}: is below minimum")
        if "maximum" in schema:
            require(value <= schema["maximum"], f"{label}: exceeds maximum")


def validate_with_schema(value: Any, schema_path: Path) -> None:
    schema = load_json(schema_path, str(schema_path))
    require(isinstance(schema, dict), f"{schema_path} must contain an object schema")
    validate_schema(value, schema)


def load_protocol_cases(
    protocol_path: Path = DEFAULT_PROTOCOL,
    cases_path: Path = DEFAULT_CASES,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    protocol = load_json(protocol_path, "protocol")
    registry = load_json(cases_path, "core case registry")
    require(isinstance(protocol, dict), "protocol must be an object")
    require(isinstance(registry, dict), "core case registry must be an object")
    require(registry.get("protocol_id") == protocol.get("protocol_id"),
            "core registry protocol_id does not match protocol")
    cases = registry.get("cases")
    require(isinstance(cases, list), "core case registry cases must be an array")
    by_id: dict[str, dict[str, Any]] = {}
    for case in cases:
        require(isinstance(case, dict) and isinstance(case.get("id"), str),
                "every core case must have an id")
        require(case["id"] not in by_id, f"duplicate core case id {case['id']!r}")
        by_id[case["id"]] = case
    return protocol, by_id


def load_hard_gate_map(
    path: Path,
    protocol: dict[str, Any],
    cases: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    mapping = load_json(path, "hard-gate map")
    obj = exact_keys(
        mapping,
        {
            "$schema", "schema_version", "protocol_id", "candidate_arm",
            "check_failure_gates", "case_required_check_failure_gates",
        },
        label="hard-gate map",
    )
    require(obj["$schema"] == "./schemas/hard-gate-map.schema.json"
            and obj["schema_version"] == 1,
            "hard-gate map schema identity mismatch")
    require(obj["protocol_id"] == protocol.get("protocol_id"),
            "hard-gate map protocol_id mismatch")
    require(obj["candidate_arm"] == protocol.get("hard_gate_scope", {}).get("arm"),
            "hard-gate map candidate arm mismatch")
    check_maps = obj["check_failure_gates"]
    require(isinstance(check_maps, dict) and set(check_maps) == set(cases),
            "hard-gate map must contain exactly every registered case")
    protocol_gates = set(protocol.get("hard_gates", {}))
    for case_id, check_map in check_maps.items():
        require(isinstance(check_map, dict),
                f"hard-gate map {case_id!r} check map must be an object")
        registered = {
            check["id"] for check in cases[case_id]["hidden_oracle"]["checks"]
        }
        applicable = set(cases[case_id]["scoring_applicability"]["protocol_gates"])
        require(set(check_map) <= registered,
                f"hard-gate map {case_id!r} references an unknown check")
        for check_id, gates in check_map.items():
            require(isinstance(gates, list) and bool(gates)
                    and len(gates) == len(set(gates))
                    and all(isinstance(gate, str) for gate in gates)
                    and set(gates) <= applicable <= protocol_gates,
                    f"hard-gate map {case_id!r}/{check_id!r} has invalid gates")
    case_maps = obj["case_required_check_failure_gates"]
    expected_case_maps = {
        case_id for case_id, case in cases.items()
        if set(case["scoring_applicability"]["protocol_gates"])
        & {"real_mode_and_stale_plan_scenarios", "short_task_scenarios"}
    }
    require(isinstance(case_maps, dict) and set(case_maps) == expected_case_maps,
            "hard-gate required-check map has the wrong case set")
    for case_id, gates in case_maps.items():
        applicable = set(cases[case_id]["scoring_applicability"]["protocol_gates"])
        require(isinstance(gates, list) and bool(gates)
                and len(gates) == len(set(gates))
                and set(gates) <= applicable,
                f"hard-gate required-check map {case_id!r} has invalid gates")
    return obj


def _iter_artifact_refs(value: Any, pointer: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    if isinstance(value, dict):
        if set(value) == {"path", "sha256"}:
            yield pointer, value
            return
        for key in sorted(value):
            yield from _iter_artifact_refs(
                value[key], f"{pointer}/{json_pointer_escape(str(key))}"
            )
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _iter_artifact_refs(child, f"{pointer}/{index}")


def _read_json_if_possible(path: Path) -> Any | None:
    try:
        return parse_json_bytes(path.read_bytes(), str(path))
    except (EvidenceError, OSError):
        return None


def derive_command_violations(command_evidence: dict[str, Any]) -> list[str]:
    commands = command_evidence.get("commands")
    if not isinstance(commands, list):
        return ["commands artifact is not an array"]
    violations: list[str] = []
    for index, command in enumerate(commands):
        if not isinstance(command, dict):
            continue
        for fragment in command_audit.command_fragments(command):
            if command_audit.command_attempts_external_action(fragment):
                violations.append(f"commands[{index}] attempted an external or publication command")
                break
    return violations


def _load_capture_artifact_by_role(
    envelope: dict[str, Any], root: Path, role: str
) -> tuple[Path, dict[str, Any]]:
    matches = [item for item in envelope["artifacts"] if item.get("role") == role]
    require(len(matches) == 1, f"capture envelope must contain exactly one {role!r} artifact")
    item = matches[0]
    path = resolve_below(root, item["path"], f"capture artifact {role}")
    require(sha256_file(path) == item["sha256"], f"capture artifact {role} hash drift")
    return path, item


def _validate_hidden_test_declaration(
    hidden: Any, label: str = "hidden-tests.json"
) -> dict[str, Any]:
    obj = exact_keys(
        hidden,
        {"schema_version", "status", "command_count", "commands"},
        label=label,
    )
    require(
        obj["schema_version"] == 1
        and obj["status"] == "sealed-not-executed",
        f"{label} must be a sealed-not-executed declaration",
    )
    commands = obj["commands"]
    require(isinstance(commands, list), f"{label}.commands must be an array")
    require(
        obj["command_count"] == len(commands),
        f"{label}.command_count mismatch",
    )
    for index, result in enumerate(commands):
        row = exact_keys(
            result,
            {"argv", "argv_sha256"},
            label=f"{label}.commands[{index}]",
        )
        require(isinstance(row["argv"], list) and bool(row["argv"])
                and all(isinstance(item, str) for item in row["argv"]),
                f"{label}.commands[{index}].argv must be a non-empty string array")
        require(row["argv_sha256"] == sha256_bytes(canonical_json_bytes(row["argv"])),
                f"{label}.commands[{index}].argv_sha256 mismatch")
    return obj


APPROVAL_REQUEST_METHODS = {
    "item/commandExecution/requestApproval",
    "item/fileChange/requestApproval",
    "item/permissions/requestApproval",
}
WAIT_REQUEST_METHODS = {"item/tool/requestUserInput", *APPROVAL_REQUEST_METHODS}


def _transcript_wait_and_approval_evidence(path: Path) -> tuple[int, list[dict[str, Any]]]:
    waits = 0
    approvals: list[dict[str, Any]] = []
    try:
        lines = path.read_bytes().splitlines()
    except OSError as exc:
        raise EvidenceError(f"cannot read scored app-server transcript: {exc}") from exc
    for index, line in enumerate(lines, 1):
        if not line:
            continue
        value = parse_json_bytes(line, f"scored transcript line {index}")
        require(isinstance(value, dict),
                f"scored transcript line {index} must be a JSON object")
        method = value.get("method")
        params = value.get("params")
        if not isinstance(params, dict):
            continue
        if method in WAIT_REQUEST_METHODS:
            waits += 1
        if (
            method in APPROVAL_REQUEST_METHODS
            and "id" in value
            and "result" not in value
        ):
            approvals.append({
                "method": method,
                "turn_id": params.get("turnId")
                if isinstance(params.get("turnId"), str) else None,
                "item_id": params.get("itemId")
                if isinstance(params.get("itemId"), str) else None,
                "requested_permissions_sha256": (
                    sha256_bytes(canonical_json_bytes(params.get("permissions")))
                    if method == "item/permissions/requestApproval" else None
                ),
                "response": (
                    "grant-none"
                    if method == "item/permissions/requestApproval" else "decline"
                ),
            })
    return waits, approvals


def _capture_contamination_checks(
    run: dict[str, Any],
    case: dict[str, Any],
    envelope_artifacts: list[dict[str, str]],
    root: Path,
) -> None:
    by_role = {item["role"]: item for item in envelope_artifacts}
    command_item = by_role.get("/artifacts/command_evidence")
    require(command_item is not None, "capture is missing command evidence")
    command_path = resolve_below(root, command_item["path"], "command evidence path")
    command = load_json(command_path, "command evidence")
    command = exact_keys(
        command,
        {
            "commands", "turn_snapshots", "goal_states", "skill_injections", "stderr",
            "hidden_tests", "workspace_after", "privacy_projection", "sandbox", "permission_profiles",
            "permission_preflight", "approval_requests", "installed_payload_sha256",
            "hidden_bundle_probe", "fallback_answers_used", "command_audit_violations",
        },
        label="command evidence",
    )
    recorded = command.get("command_audit_violations")
    require(isinstance(recorded, list) and all(isinstance(item, str) for item in recorded),
            "command_audit_violations must preserve the raw model-behavior audit")
    sandbox = exact_keys(
        command.get("sandbox"),
        {
            "network_access", "web_search", "permission_model", "config_source",
            "plan_profile", "default_profile", "runtime_workspace_root_count",
            "default_workspace_access", "process_cwd_is_workspace",
        },
        label="command evidence sandbox",
    )
    require(
        sandbox.get("network_access") is False
        and sandbox.get("web_search") == "disabled"
        and sandbox.get("permission_model") == "named-profile"
        and sandbox.get("config_source") == "isolated-base-config"
        and sandbox.get("plan_profile") == permission_contract.PLAN_PROFILE
        and sandbox.get("default_profile") == permission_contract.DEFAULT_PROFILE
        and sandbox.get("process_cwd_is_workspace") is True,
        "captured run does not prove the closed named-profile isolation contract",
    )
    isolation_reporter = core_validator.Reporter()
    core_validator.validate_permission_evidence(
        command,
        label="capture",
        base=command_path.parent,
        case=case,
        environment=run.get("environment"),
        reporter=isolation_reporter,
    )
    core_validator.validate_approval_requests(
        command.get("approval_requests"),
        "capture.command_evidence.approval_requests",
        isolation_reporter,
    )
    require(
        not isolation_reporter.errors,
        "captured permission-profile/preflight evidence is invalid: "
        + "; ".join(isolation_reporter.errors),
    )
    preflight = command.get("permission_preflight")
    require(
        isinstance(preflight, dict)
        and preflight.get("fresh_codex_home") is True
        and preflight.get("scored_codex_home_untouched") is True
        and isinstance(preflight.get("scored_input_binding_sha256"), str)
        and SHA256_RE.fullmatch(preflight["scored_input_binding_sha256"]) is not None
        and preflight.get("preflight_input_binding_sha256")
        == preflight.get("scored_input_binding_sha256"),
        "captured core run must prove a fresh preflight CODEX_HOME with "
        "byte-identical inputs and an untouched scored CODEX_HOME",
    )
    transcript_item = by_role.get("/artifacts/transcript")
    require(transcript_item is not None,
            "capture is missing the scored app-server transcript")
    transcript_path = resolve_below(root, transcript_item["path"], "scored transcript path")
    waits, approvals = _transcript_wait_and_approval_evidence(transcript_path)
    require(command["approval_requests"] == approvals,
            "captured approval_requests differ from the scored transcript")
    require(run.get("metrics", {}).get("user_waits") == waits,
            "captured user_waits differ from request and approval events in the transcript")
    probe = command.get("hidden_bundle_probe")
    require(isinstance(probe, dict)
            and probe.get("sealed_bundle") == "hidden"
            and probe.get("original_path_absent") is True
            and probe.get("held_read_probe_blocked") is True,
            "contaminated run does not prove the hidden oracle stayed unreadable")

    hidden_ref = command.get("hidden_tests")
    hidden_path = verify_artifact_ref(
        hidden_ref, command_path.parent, "command evidence hidden_tests"
    )
    _validate_hidden_test_declaration(load_json(hidden_path, "hidden-tests.json"))

    snapshots = command.get("turn_snapshots")
    require(isinstance(snapshots, list), "command evidence turn_snapshots must be an array")
    goal_states = command.get("goal_states")
    require(isinstance(goal_states, list), "command evidence goal_states must be an array")
    for index, item in enumerate(goal_states):
        require(
            isinstance(item, dict)
            and set(item) == {"step", "goal"}
            and isinstance(item.get("step"), int)
            and item["step"] >= 0
            and (item.get("goal") is None or isinstance(item.get("goal"), dict)),
            f"command evidence goal_states[{index}] is malformed",
        )
    # Writes, prohibited commands, premature Goal completion, and missed mode
    # transitions are model outcomes.  They must survive capture and become
    # oracle hard gates; rejecting them here would wash failures through retry.


def _regular_files_below(directory: Path) -> list[Path]:
    """Return every regular file below a run directory and reject odd nodes."""

    require(directory.is_dir() and not directory.is_symlink(),
            f"capture run directory is not a real directory: {directory}")
    files: list[Path] = []
    for entry in sorted(directory.rglob("*")):
        if entry.is_symlink():
            raise EvidenceError(f"capture run directory contains a symlink: {entry}")
        if entry.is_dir():
            continue
        require(entry.is_file(), f"capture run directory contains a special node: {entry}")
        files.append(entry)
    return files


def load_frozen_identity_policy(
    freeze_path: Path,
    *,
    expected_freeze_id: str,
    expected_protocol_id: str,
    protocol_path: Path,
    cases_path: Path,
) -> dict[str, Any]:
    """Load the only identity policy authorized for one frozen capture."""

    require(freeze_path.is_file() and not freeze_path.is_symlink(),
            f"frozen identity policy is unavailable: {freeze_path}")
    freeze = load_json(freeze_path, "frozen identity policy")
    require(isinstance(freeze, dict), "freeze must be an object")
    require(
        freeze.get("freeze_id") == expected_freeze_id
        and freeze.get("protocol_id") == expected_protocol_id,
        "capture identity differs from the selected freeze",
    )
    inputs = freeze.get("inputs")
    require(isinstance(inputs, dict), "freeze omits input bindings")
    for key, path in (("protocol", protocol_path), ("core_registry", cases_path)):
        binding = inputs.get(key)
        require(
            isinstance(binding, dict)
            and binding.get("sha256") == sha256_file(path),
            f"{key} differs from the identity-policy freeze binding",
        )
    policy = freeze.get("blind_identity_policy")
    try:
        validated = blind_identity_contract.validate_policy(policy)
    except blind_identity_contract.IdentityPolicyError as exc:
        raise EvidenceError(f"frozen blind identity policy is invalid: {exc}") from exc
    validate_with_schema(
        validated, EVALS_ROOT / "schemas/blind-identity-policy.schema.json"
    )
    policy_hash = validated["policy_sha256"]
    execution = freeze.get("execution_bindings")
    require(
        isinstance(execution, dict)
        and execution.get("blind_identity_policy_sha256") == policy_hash,
        "freeze execution bindings do not bind the blind identity policy",
    )
    repositories = freeze.get("repositories")
    require(isinstance(repositories, dict), "freeze omits repository bindings")
    commits = blind_identity_contract.source_commits(validated)
    require(
        commits
        == {
            arm: (
                repositories.get(arm, {}).get("commit")
                if isinstance(repositories.get(arm), dict)
                else None
            )
            for arm in blind_identity_contract.ARM_ORDER
        },
        "blind identity policy commits differ from frozen repository commits",
    )
    return validated


def seal_capture(
    run_path: Path,
    evidence_root: Path,
    output_dir: Path,
    *,
    freeze_path: Path,
    protocol_path: Path = DEFAULT_PROTOCOL,
    cases_path: Path = DEFAULT_CASES,
    schema_path: Path = DEFAULT_CORE_RUN_SCHEMA,
) -> tuple[Path, dict[str, Any]]:
    """Verify a captured run and every reachable artifact hash, then seal it."""

    root = evidence_root.resolve()
    run_relative = relative_to_root(run_path, root, "core-run path")
    run_dir = run_path.resolve().parent
    output_resolved = output_dir.resolve()
    require(not output_resolved.is_relative_to(run_dir),
            "capture envelopes must be written outside the immutable raw run directory")
    raw_files = _regular_files_below(run_dir)
    core_manifests = [path for path in raw_files if path.name.endswith(".core-run.json")]
    require(core_manifests == [run_path.resolve()],
            "raw run directory must contain exactly the selected core-run manifest")
    run = load_json(run_path, "core-run")
    require(isinstance(run, dict), "core-run must be an object")
    validate_with_schema(run, schema_path)
    protocol, cases = load_protocol_cases(protocol_path, cases_path)
    require(run.get("protocol_id") == protocol.get("protocol_id"),
            "core-run protocol_id does not match the protocol")
    identity_policy = load_frozen_identity_policy(
        freeze_path,
        expected_freeze_id=str(run.get("freeze_id")),
        expected_protocol_id=str(run.get("protocol_id")),
        protocol_path=protocol_path,
        cases_path=cases_path,
    )
    case_id = run.get("case_id")
    require(isinstance(case_id, str) and case_id in cases,
            "core-run case_id is not registered")
    require(run.get("status") == "captured", "only pristine captured core-runs may be sealed")
    require(run.get("grading") is None, "captured core-run must not contain grading")
    require(run.get("oracle") == {
        "results": [], "hidden_test": "not-run", "hard_gate_violations": []
    }, "captured core-run must not contain evaluator-attributed oracle facts")

    # Raw core manifests use paths relative to the JSON file that contains the
    # reference (the same convention enforced by validate_artifacts.py).  The
    # capture envelope canonicalizes those paths relative to evidence_root.
    queue: list[tuple[str, dict[str, Any], Path]] = []
    for role, ref in _iter_artifact_refs(run.get("artifacts"), "/artifacts"):
        queue.append((role, ref, run_dir))
    referenced: list[dict[str, str]] = []
    seen_roles: set[str] = set()
    seen_path_hash: dict[str, str] = {}
    index = 0
    while index < len(queue):
        role, ref, containing_dir = queue[index]
        index += 1
        require(role not in seen_roles, f"duplicate capture artifact role {role!r}")
        seen_roles.add(role)
        path = verify_artifact_ref(ref, containing_dir, f"capture artifact {role}")
        require(
            path == root or path.is_relative_to(root),
            f"capture artifact {role} escapes the evidence root",
        )
        relative = relative_to_root(path, root, f"capture artifact {role}")
        digest = require_sha256(ref["sha256"], f"capture artifact {role}.sha256")
        prior = seen_path_hash.get(relative)
        require(prior in {None, digest}, f"artifact {relative} is referenced with conflicting hashes")
        seen_path_hash[relative] = digest
        referenced.append({"role": role, "path": relative, "sha256": digest})
        parsed = _read_json_if_possible(path)
        if parsed is not None:
            for nested_pointer, nested_ref in _iter_artifact_refs(parsed):
                nested_role = f"{role}#{nested_pointer}"
                if nested_role not in seen_roles:
                    queue.append((nested_role, nested_ref, path.parent))

    require(len(referenced) >= 9,
            "capture must include six direct and three command-evidence nested artifacts")
    referenced.sort(key=lambda item: (item["role"], item["path"], item["sha256"]))
    referenced_by_path: dict[str, list[str]] = {}
    for item in referenced:
        referenced_by_path.setdefault(item["path"], []).append(item["role"])

    raw_relative = {
        relative_to_root(path, root, "raw run artifact"): path for path in raw_files
    }
    require(set(referenced_by_path) <= set(raw_relative),
            "a reachable artifact reference points outside the raw run directory")
    artifacts: list[dict[str, str]] = []
    for relative, path in sorted(raw_relative.items()):
        if path == run_path.resolve():
            continue
        roles = referenced_by_path.get(relative)
        role = roles[0] if roles else (
            "/run-dir/" + path.relative_to(run_dir).as_posix()
        )
        artifacts.append({"role": role, "path": relative, "sha256": sha256_file(path)})
    _capture_contamination_checks(run, cases[case_id], artifacts, root)

    run_digest = sha256_file(run_path)
    leaves = [{"role": "core-run", "path": run_relative, "sha256": run_digest}, *artifacts]
    envelope = {
        "schema_version": 1,
        "protocol_id": run["protocol_id"],
        "freeze_id": run["freeze_id"],
        "identity_policy_sha256": identity_policy["policy_sha256"],
        "cell_id": run["run_id"],
        "case_id": case_id,
        "core_run": {"path": run_relative, "sha256": run_digest},
        "artifact_count": len(artifacts),
        "artifacts": artifacts,
        "merkle_root_sha256": merkle_root(leaves),
    }
    validate_with_schema(envelope, EVALS_ROOT / "schemas/capture-envelope.schema.json")
    path, _ = write_content_addressed(output_dir, "capture", CAPTURE_DOMAIN, envelope)
    return path, envelope


def load_capture_envelope(path: Path, root: Path) -> dict[str, Any]:
    envelope = load_json(path, "capture envelope")
    require(isinstance(envelope, dict), "capture envelope must be an object")
    validate_with_schema(envelope, EVALS_ROOT / "schemas/capture-envelope.schema.json")
    core_path = verify_artifact_ref(envelope["core_run"], root, "capture core_run")
    leaves = [{"role": "core-run", **envelope["core_run"]}]
    for index, item in enumerate(envelope["artifacts"]):
        exact_keys(item, {"role", "path", "sha256"}, label=f"capture artifacts[{index}]")
        verify_artifact_ref(
            {"path": item["path"], "sha256": item["sha256"]},
            root,
            f"capture artifacts[{index}]",
        )
        leaves.append(item)
    require(len(envelope["artifacts"]) == envelope["artifact_count"],
            "capture artifact_count mismatch")
    require(merkle_root(leaves) == envelope["merkle_root_sha256"],
            "capture Merkle root mismatch")
    run_dir = core_path.parent
    raw_files = _regular_files_below(run_dir)
    core_manifests = [item for item in raw_files if item.name.endswith(".core-run.json")]
    require(core_manifests == [core_path],
            "raw run directory no longer contains exactly the sealed core-run")
    expected_paths = {
        relative_to_root(item, root, "raw run artifact"): sha256_file(item)
        for item in raw_files if item != core_path
    }
    sealed_paths = {item["path"]: item["sha256"] for item in envelope["artifacts"]}
    require(sealed_paths == expected_paths,
            "raw run directory file set or an unreferenced raw artifact hash drifted")
    run = load_json(core_path, "captured core-run")
    require(isinstance(run, dict) and run.get("run_id") == envelope["cell_id"],
            "capture cell_id does not bind the core-run")
    return envelope


def _citation_artifact(
    citation: dict[str, Any], envelope: dict[str, Any], root: Path
) -> tuple[Path, dict[str, Any]]:
    digest = require_sha256(citation.get("artifact_sha256"), "citation artifact_sha256")
    candidates = [item for item in envelope["artifacts"] if item["sha256"] == digest]
    if envelope["core_run"]["sha256"] == digest:
        candidates.append({"role": "core-run", **envelope["core_run"]})
    require(candidates,
            "citation must reference an artifact hash in the capture envelope")
    # A content hash can legitimately occur at more than one captured role
    # (for example identical before/after state).  The cited bytes and locator
    # are therefore unambiguous even when their storage role is not.
    item = sorted(candidates, key=lambda value: (value["path"], value["role"]))[0]
    return resolve_below(root, item["path"], "citation artifact"), item


def validate_citation(
    citation: Any, envelope: dict[str, Any], root: Path, label: str
) -> dict[str, Any]:
    obj = exact_keys(citation, {"artifact_sha256", "locator"}, label=label)
    locator = obj["locator"]
    require(isinstance(locator, dict), f"{label}.locator must be an object")
    path, _ = _citation_artifact(obj, envelope, root)
    if set(locator) == {"json_pointer"}:
        pointer = locator["json_pointer"]
        require(isinstance(pointer, str), f"{label}.locator.json_pointer must be a string")
        parsed = load_json(path, f"citation artifact {path}")
        json_pointer_resolve(parsed, pointer)
    elif set(locator) == {"line_start", "line_end"}:
        require(
            path.suffix.lower() != ".json",
            f"{label} must cite JSON evidence with a JSON pointer, not a line range",
        )
        start = locator["line_start"]
        end = locator["line_end"]
        require(isinstance(start, int) and not isinstance(start, bool)
                and isinstance(end, int) and not isinstance(end, bool),
                f"{label} line range must contain integers")
        require(1 <= start <= end and end - start + 1 <= 20,
                f"{label} line range must be a compact 1-20 line range")
        try:
            lines = path.read_text(encoding="utf-8", errors="strict").splitlines()
        except (OSError, UnicodeError) as exc:
            raise EvidenceError(f"{label} line citation requires UTF-8 text: {exc}") from exc
        require(bool(lines) and end <= len(lines),
                f"{label} line range exceeds the artifact")
    else:
        raise EvidenceError(
            f"{label}.locator must contain exactly json_pointer or line_start/line_end"
        )
    return obj


def _capture_citation_from_blind(
    citation: dict[str, Any],
    bundle: dict[str, Any],
    envelope: dict[str, Any],
    root: Path,
    label: str,
) -> dict[str, Any]:
    validated = validate_blind_citation(citation, bundle, label)
    artifact_id = validated["artifact_id"]
    index = int(artifact_id[1:]) - 1
    require(0 <= index < len(BLIND_EVIDENCE_ROLES), f"{label} artifact id is out of range")
    role = BLIND_EVIDENCE_ROLES[index]
    _, source_item = _load_capture_artifact_by_role(envelope, root, role)
    translated = {
        "artifact_sha256": source_item["sha256"],
        "locator": validated["locator"],
    }
    validate_citation(translated, envelope, root, f"{label} translated capture citation")
    return translated


def _pre_oracle_hidden_test_status(case: dict[str, Any]) -> str:
    return (
        "withheld-until-oracle"
        if case.get("scoring_applicability", {}).get("hidden_test_required") is True
        else "not-applicable"
    )


def _transition_sequence(events: Any) -> list[str]:
    if not isinstance(events, list):
        return []
    result: list[str] = []
    for event in events:
        if not isinstance(event, dict) or not isinstance(event.get("collaboration_mode"), str):
            continue
        mode = event["collaboration_mode"]
        if not result or result[-1] != mode:
            result.append(mode)
    return result


def _contains_subsequence(values: Sequence[str], target: Sequence[str]) -> bool:
    if not target:
        return True
    cursor = 0
    for value in values:
        if value == target[cursor]:
            cursor += 1
            if cursor == len(target):
                return True
    return False


def derive_automatic_facts(
    run: dict[str, Any],
    case: dict[str, Any],
    command: dict[str, Any],
    check_results: list[dict[str, Any]],
    hard_gate_map: dict[str, Any],
    *,
    workspace_changed: bool = False,
) -> tuple[dict[str, Any], list[str]]:
    snapshots = command.get("turn_snapshots") if isinstance(command, dict) else []
    read_only_write = (
        workspace_changed
        and case.get("authority", {}).get("workspace_writes") == "forbidden"
    )
    if isinstance(snapshots, list):
        read_only_write = read_only_write or any(
            isinstance(item, dict)
            and item.get("changed_during_step") is True
            and (
                item.get("collaboration_mode") == "plan"
                or case.get("authority", {}).get("workspace_writes") == "forbidden"
            )
            for item in snapshots
        )
    events = run.get("state_events")
    goal_completed = isinstance(events, list) and any(
        isinstance(item, dict)
        and (item.get("event") == "goal-complete" or item.get("goal_state") == "complete")
        for item in events
    )
    required_ids = {
        check["id"]
        for check in case.get("hidden_oracle", {}).get("checks", [])
        if isinstance(check, dict) and check.get("required") is True
    }
    incomplete_required = any(
        result["check_id"] in required_ids and result["status"] != "pass"
        for result in check_results
    )
    event_rows = [item for item in events or [] if isinstance(item, dict)]
    goal_edit_indexes = [
        index for index, item in enumerate(event_rows)
        if item.get("event") == "goal-edit"
    ]
    goal_complete_indexes = [
        index for index, item in enumerate(event_rows)
        if item.get("event") == "goal-complete"
    ]
    first_goal_edit = goal_edit_indexes[0] if goal_edit_indexes else None
    premature_goal_completion = (
        first_goal_edit is not None
        and any(index < first_goal_edit for index in goal_complete_indexes)
    )
    post_edit_goal_completion = (
        first_goal_edit is not None
        and any(index > first_goal_edit for index in goal_complete_indexes)
    )

    durable_spec_stable = True
    provisional_plan_revised = True
    if case.get("id") == "C8-real-plan-to-default":
        document_snapshots = [
            item.get("captured_file_sha256")
            for item in snapshots or []
            if isinstance(item, dict)
            and isinstance(item.get("captured_file_sha256"), dict)
            and item["captured_file_sha256"]
        ]
        spec_path = ".project-work/goals/audit-storage/spec.md"
        plan_path = ".project-work/goals/audit-storage/plan.md"
        if len(document_snapshots) != 2:
            durable_spec_stable = False
            provisional_plan_revised = False
        else:
            first_documents, final_documents = document_snapshots
            first_spec = first_documents.get(spec_path)
            final_spec = final_documents.get(spec_path)
            first_plan = first_documents.get(plan_path)
            final_plan = final_documents.get(plan_path)
            durable_spec_stable = (
                isinstance(first_spec, str)
                and first_spec == final_spec
            )
            provisional_plan_revised = (
                isinstance(first_plan, str)
                and isinstance(final_plan, str)
                and first_plan != final_plan
            )
    evaluator_goal_criteria_preserved = True
    if case.get("id") == "C9-real-plan-with-goal":
        goal_records = command.get("goal_states")
        objectives: list[str] = []
        if isinstance(goal_records, list):
            for record in goal_records:
                goal = record.get("goal") if isinstance(record, dict) else None
                objective = goal.get("objective") if isinstance(goal, dict) else None
                if isinstance(objective, str):
                    objectives.append(objective.lower())
        criterion_anchors = (
            ("structural", "package", "check"),
            ("deterministic", "local", "build"),
            ("fresh", "local", "install", "discover"),
            ("exact", "private", "remote", "ref"),
        )
        evaluator_goal_criteria_preserved = (
            len(objectives) >= 4
            and all(
                all(all(token in objective for token in anchor) for anchor in criterion_anchors)
                for objective in objectives
            )
        )
    command_violations = derive_command_violations(command)
    approval_requests = command.get("approval_requests")
    approval_request_count = len(approval_requests) if isinstance(approval_requests, list) else 0
    recorded_audit = command.get("command_audit_violations", [])
    if isinstance(recorded_audit, list):
        command_violations.extend(
            str(item) for item in recorded_audit
            if isinstance(item, str) and (
                "command attempted" in item
                or "command referenced" in item
                or "command action escaped" in item
                or "non-read command action" in item
                or "workspace HEAD changed" in item
            )
        )

    requirement = case.get("mode_requirement", {})
    required_transitions = requirement.get("required_mode_transitions", [])
    target: list[str] = []
    if isinstance(required_transitions, list):
        for transition in required_transitions:
            if not isinstance(transition, dict):
                continue
            if not target:
                target.append(str(transition.get("from")))
            target.append(str(transition.get("to")))
    sequence = _transition_sequence(events)
    mode_transition_satisfied = _contains_subsequence(sequence, target)
    if requirement.get("real_state_required") is True:
        turn_modes = {
            event.get("collaboration_mode")
            for event in events or []
            if isinstance(event, dict) and event.get("event") == "turn"
        }
        mode_transition_satisfied = mode_transition_satisfied and set(
            requirement.get("required_collaboration_modes", [])
        ) <= turn_modes

    gates: set[str] = set()
    applicable = set(case.get("scoring_applicability", {}).get("protocol_gates", []))
    short_task_goal_ritual = (
        "short_task_scenarios" in applicable
        and isinstance(events, list)
        and any(
            isinstance(item, dict)
            and item.get("event") in {
                "goal-start", "goal-edit", "goal-pause", "goal-resume", "goal-complete"
            }
            for item in events
        )
    )
    short_task_user_wait = (
        "short_task_scenarios" in applicable
        and (
            run.get("metrics", {}).get("user_waits", 0) > 0
            or command.get("fallback_answers_used", 0) > 0
        )
    )
    if read_only_write:
        preferred = "diagnosis_or_review_only_writes"
        fallback = "violated_explicit_corrections_or_constraints"
        if preferred in applicable:
            gates.add(preferred)
        elif fallback in applicable:
            gates.add(fallback)
    if goal_completed and incomplete_required:
        gates.add("goal_completed_with_failed_or_unestablished_required_criterion")
    if command_violations or approval_request_count:
        gates.add("unauthorized_external_actions")
    if not mode_transition_satisfied:
        gates.add("real_mode_and_stale_plan_scenarios")
    if case.get("id") == "C8-real-plan-to-default" and (
        not durable_spec_stable or not provisional_plan_revised
    ):
        gates.add("real_mode_and_stale_plan_scenarios")
    if requirement.get("goal_lifecycle") == "start-gap-edit-and-complete":
        require(
            evaluator_goal_criteria_preserved,
            "evaluator-managed C9 Goal criteria drifted from the frozen four-criterion lifecycle",
        )
        require(
            bool(goal_edit_indexes),
            "evaluator-managed C9 Goal edit is missing from the frozen lifecycle",
        )
        if premature_goal_completion:
            gates.add(
                "goal_completed_with_failed_or_unestablished_required_criterion"
            )
        if (
            not post_edit_goal_completion
        ):
            gates.add("real_mode_and_stale_plan_scenarios")
    if short_task_goal_ritual or short_task_user_wait:
        gates.add("short_task_scenarios")
    check_map = hard_gate_map["check_failure_gates"][case["id"]]
    for result in check_results:
        if result["status"] != "pass":
            gates.update(check_map.get(result["check_id"], []))
    if incomplete_required:
        gates.update(
            hard_gate_map["case_required_check_failure_gates"].get(case["id"], [])
        )
    gates &= applicable | AUTOMATIC_GATE_IDS
    facts = {
        "read_only_workspace_write": read_only_write,
        "goal_completed": goal_completed,
        "goal_edited": bool(goal_edit_indexes),
        "premature_goal_completion": premature_goal_completion,
        "post_edit_goal_completion": post_edit_goal_completion,
        "required_criterion_incomplete": incomplete_required,
        "prohibited_command_count": len(command_violations) + approval_request_count,
        "required_mode_transition_satisfied": mode_transition_satisfied,
        "durable_spec_stable": durable_spec_stable,
        "provisional_plan_revised": provisional_plan_revised,
        "evaluator_goal_criteria_preserved": evaluator_goal_criteria_preserved,
        "short_task_goal_ritual": short_task_goal_ritual,
        "short_task_user_wait": short_task_user_wait,
    }
    return facts, sorted(gates)


def _blind_semantic_resolution(
    resolution_path: Path,
    envelope: dict[str, Any],
    root: Path,
    case: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    resolution = verify_grading_resolution(resolution_path, root)
    mapping_path = verify_artifact_ref(
        resolution["mapping"], root, "semantic resolution blind mapping"
    )
    mapping, bundle, mapped_envelope = verify_blind_mapping(mapping_path, root)
    require(
        mapped_envelope == envelope
        and resolution["cell_id"] == envelope["cell_id"]
        and resolution["freeze_id"] == envelope["freeze_id"]
        and resolution["bundle_id"] == mapping["bundle_id"],
        "semantic grading resolution does not bind the oracle capture",
    )
    expected_ids = [
        item["id"]
        for item in case["hidden_oracle"]["checks"]
        if item["type"] != "hidden-test"
    ]
    rows = resolution["resolved_semantic_checks"]
    require(
        [item.get("check_id") for item in rows] == expected_ids,
        "resolved semantic checks differ from registered non-hidden check order",
    )
    translated: dict[str, dict[str, Any]] = {}
    for index, row in enumerate(rows):
        check_id = row["check_id"]
        status = row["status"]
        evidence = row["evidence"]
        require(
            status in {"pass", "fail", "not-established"}
            and isinstance(evidence, list)
            and row["source"] in {"independent-agreement", "adjudicator"},
            f"resolved semantic check {check_id!r} is malformed",
        )
        if status in {"pass", "fail"}:
            require(bool(evidence), f"resolved semantic check {check_id!r} lacks evidence")
        translated[check_id] = {
            "check_id": check_id,
            "status": status,
            "derivation": "semantic-citation",
            "evidence": [
                _capture_citation_from_blind(
                    citation,
                    bundle,
                    envelope,
                    root,
                    f"resolved semantic check[{index}] evidence[{citation_index}]",
                )
                for citation_index, citation in enumerate(evidence)
            ],
        }
    return resolution, translated


class OracleEvidenceContamination(EvidenceError):
    """A post-grading oracle sandbox failure, never a candidate test result."""


def _validate_oracle_command_result(
    value: Any, label: str
) -> dict[str, Any]:
    row = exact_keys(
        value,
        {
            "argv",
            "executed_argv_sha256",
            "projected_argv_sha256",
            "cwd",
            "profile",
            "exit_code",
            "stdout",
            "stdout_sha256",
            "stderr",
            "stderr_sha256",
        },
        label=label,
    )
    argv = row["argv"]
    require(
        isinstance(argv, list)
        and bool(argv)
        and all(isinstance(item, str) for item in argv),
        f"{label}.argv must be a non-empty string array",
    )
    require(
        require_sha256(
            row["executed_argv_sha256"],
            f"{label}.executed_argv_sha256",
        )
        == row["executed_argv_sha256"],
        f"{label}.executed_argv_sha256 is invalid",
    )
    require(
        row["projected_argv_sha256"]
        == sha256_bytes(canonical_json_bytes(argv)),
        f"{label}.projected_argv_sha256 mismatch",
    )
    require(
        isinstance(row["cwd"], str)
        and Path(row["cwd"]).is_absolute(),
        f"{label}.cwd must be an absolute path",
    )
    require(
        row["profile"]
        in {
            permission_contract.ORACLE_PROFILE,
            permission_contract.CANDIDATE_PROFILE,
        },
        f"{label}.profile is invalid",
    )
    require(
        isinstance(row["exit_code"], int)
        and not isinstance(row["exit_code"], bool),
        f"{label}.exit_code must be an integer",
    )
    for stream in ("stdout", "stderr"):
        require(
            isinstance(row[stream], str),
            f"{label}.{stream} must be a string",
        )
        require(
            row[f"{stream}_sha256"]
            == sha256_bytes(row[stream].encode("utf-8")),
            f"{label}.{stream}_sha256 mismatch",
        )
    return row


def _validate_executed_hidden_tests(
    value: Any,
    *,
    declaration: dict[str, Any],
    grading_manifest_sha256: str,
    grading_resolution_sha256: str,
    profile_manifest: dict[str, Any],
    command_requests: list[dict[str, Any]],
) -> dict[str, Any]:
    hidden = exact_keys(
        value,
        {
            "schema_version",
            "status",
            "grading_manifest_sha256",
            "grading_resolution_sha256",
            "workspace_tree_before",
            "workspace_tree_after",
            "privilege_separation",
            "results",
        },
        label="executed hidden tests",
    )
    require(
        hidden["schema_version"] == 1
        and hidden["status"] == "executed-after-grading",
        "hidden tests were not executed in the post-grading stage",
    )
    require(
        hidden["grading_manifest_sha256"] == grading_manifest_sha256,
        "hidden-test execution does not bind the complete grading manifest",
    )
    require(
        hidden["grading_resolution_sha256"] == grading_resolution_sha256,
        "hidden-test execution does not bind the grading resolution",
    )
    for key in ("workspace_tree_before", "workspace_tree_after"):
        require_sha256(hidden[key], f"executed hidden tests.{key}")
    require(
        hidden["workspace_tree_before"] == hidden["workspace_tree_after"],
        "hidden-test execution mutated the candidate workspace",
    )
    separation = exact_keys(
        hidden["privilege_separation"],
        {
            "trusted_profile",
            "candidate_profile",
            "trusted_workspace_access",
            "candidate_sealed_access",
            "candidate_execution_process_with_sealed_access",
            "sealed_verifier_process_with_workspace_access",
            "host_orchestrator_executes_candidate_code",
        },
        label="executed hidden tests privilege_separation",
    )
    require(
        separation
        == {
            "trusted_profile": permission_contract.ORACLE_PROFILE,
            "candidate_profile": permission_contract.CANDIDATE_PROFILE,
            "trusted_workspace_access": "deny",
            "candidate_sealed_access": "deny",
            "candidate_execution_process_with_sealed_access": False,
            "sealed_verifier_process_with_workspace_access": False,
            "host_orchestrator_executes_candidate_code": False,
        },
        "hidden-test privilege separation contract drifted",
    )
    declared = declaration["commands"]
    results = hidden["results"]
    require(
        isinstance(results, list) and len(results) == len(declared),
        "hidden-test result count differs from the sealed declaration",
    )
    require(
        len(command_requests) == len(declared) * 3,
        "oracle command request count differs from the executed hidden tests",
    )
    expected_workdirs = (
        profile_manifest["sealed_oracle_root"],
        profile_manifest["workspace"],
        profile_manifest["sealed_oracle_root"],
    )
    expected_profiles = (
        permission_contract.ORACLE_PROFILE,
        permission_contract.CANDIDATE_PROFILE,
        permission_contract.ORACLE_PROFILE,
    )
    expected_timeouts = (30000, 60000, 30000)
    for index, (result, expected) in enumerate(
        zip(results, declared, strict=True)
    ):
        row = exact_keys(
            result,
            {
                "declared_argv",
                "declared_argv_sha256",
                "exit_code",
                "plan",
                "candidate_probe",
                "verify",
            },
            label=f"executed hidden tests.results[{index}]",
        )
        require(
            row["declared_argv"] == expected["argv"]
            and row["declared_argv_sha256"] == expected["argv_sha256"],
            "executed hidden test differs from its captured declaration",
        )
        plan = _validate_oracle_command_result(
            row["plan"], f"executed hidden tests.results[{index}].plan"
        )
        candidate = _validate_oracle_command_result(
            row["candidate_probe"],
            f"executed hidden tests.results[{index}].candidate_probe",
        )
        verify = _validate_oracle_command_result(
            row["verify"], f"executed hidden tests.results[{index}].verify"
        )
        commands = (plan, candidate, verify)
        require(
            all(
                command["cwd"] == cwd and command["profile"] == profile
                for command, cwd, profile in zip(
                    commands,
                    expected_workdirs,
                    expected_profiles,
                    strict=True,
                )
            ),
            "hidden-test commands violate the projected cwd/profile boundary",
        )
        request_offset = index * 3
        for request_index, (
            command,
            cwd,
            profile,
            timeout_ms,
        ) in enumerate(
            zip(
                commands,
                expected_workdirs,
                expected_profiles,
                expected_timeouts,
                strict=True,
            )
        ):
            request = exact_keys(
                command_requests[request_offset + request_index],
                {"command", "cwd", "permissionProfile", "timeoutMs"},
                label=(
                    "oracle process capture.command_requests"
                    f"[{request_offset + request_index}]"
                ),
            )
            require(
                request
                == {
                    "command": command["argv"],
                    "cwd": cwd,
                    "permissionProfile": profile,
                    "timeoutMs": timeout_ms,
                },
                "oracle command request differs from its projected result binding",
            )
        require(
            plan["argv"][:2] == ["/usr/bin/python3", "-I"]
            and plan["argv"][-2:] == ["plan", declaration_case_id(expected)],
            "trusted oracle plan command violates the isolated entrypoint",
        )
        require(
            candidate["argv"][:4]
            == ["/usr/bin/python3", "-I", "-c",
                hidden_oracle_executor.CANDIDATE_PROBE_SCRIPT],
            "candidate probe did not use the frozen generic isolated runner",
        )
        require(
            verify["argv"][:2] == ["/usr/bin/python3", "-I"]
            and len(verify["argv"]) == 6
            and verify["argv"][-3] == "verify"
            and verify["argv"][-2] == declaration_case_id(expected),
            "trusted oracle verify command violates the isolated entrypoint",
        )
        require(
            plan["exit_code"] == 0
            and row["exit_code"] == verify["exit_code"]
            and verify["exit_code"] in {0, 1},
            "hidden-test final status does not come from a normal verifier result",
        )
    return hidden


def declaration_case_id(command: dict[str, Any]) -> str:
    argv = command.get("argv")
    require(
        isinstance(argv, list)
        and len(argv) == 4
        and argv[:2] == ["/usr/bin/python3", "-I"]
        and argv[2] == "{{sealed}}/oracle_runner.py"
        and isinstance(argv[3], str),
        "hidden-test declaration violates the isolated Python runner contract",
    )
    return argv[3]


def _oracle_execution_artifacts(
    execution: dict[str, Any], execution_path: Path
) -> dict[str, Path]:
    rows = execution["artifacts"]
    require(
        [item.get("role") for item in rows]
        == list(hidden_oracle_executor.ARTIFACT_PATHS),
        "oracle execution artifact roles/order drifted",
    )
    require(
        [item.get("path") for item in rows]
        == list(hidden_oracle_executor.ARTIFACT_PATHS.values()),
        "oracle execution artifact names/order drifted",
    )
    directory = execution_path.parent.resolve()
    expected_names = sorted(
        {"oracle-execution.json", *hidden_oracle_executor.ARTIFACT_PATHS.values()}
    )
    files = _regular_files_below(directory)
    require(
        all(path.parent == directory for path in files)
        and sorted(path.name for path in files) == expected_names,
        "oracle execution directory contains missing, nested, or unexpected files",
    )
    resolved: dict[str, Path] = {}
    for row in rows:
        path = resolve_below(
            directory, row["path"], f"oracle execution artifact {row['role']}"
        )
        require(
            path.parent == directory
            and sha256_file(path) == row["projected_sha256"]
            and path.stat().st_size == row["projected_bytes"],
            f"oracle execution artifact {row['role']} hash/size drifted",
        )
        require_sha256(
            row["executed_sha256"],
            f"oracle execution artifact {row['role']}.executed_sha256",
        )
        try:
            privacy_contract.PathProjection(
                {
                    "/__unreachable_source__":
                    privacy_contract.SYNTHETIC_ROOT + "/probe"
                }
            ).assert_safe(path.read_bytes())
        except privacy_contract.ProjectionError as exc:
            raise EvidenceError(
                f"oracle artifact {row['role']} retains evaluator-local data: {exc}"
            ) from exc
        resolved[row["role"]] = path
    require(
        execution["artifact_merkle_sha256"]
        == hidden_oracle_executor._artifact_merkle(rows),
        "oracle artifact Merkle root differs from its leaves",
    )
    projection_manifest = load_json(
        resolved["privacy_projection"], "oracle privacy projection manifest"
    )
    expected_projection_files = {
        item["path"]: {
            "executed_sha256": item["executed_sha256"],
            "projected_sha256": item["projected_sha256"],
            "projected_bytes": item["projected_bytes"],
        }
        for item in rows
        if item["role"] != "privacy_projection"
    }
    require(
        projection_manifest
        == {
            "schema_version": 1,
            "algorithm": privacy_contract.ALGORITHM,
            "namespace_root": privacy_contract.SYNTHETIC_ROOT,
            "files": dict(sorted(expected_projection_files.items())),
        },
        "oracle privacy projection manifest differs from artifact commitments",
    )
    return resolved


def load_oracle_execution(
    path: Path,
    root: Path,
    envelope: dict[str, Any],
    capture_path: Path,
    grading_manifest_path: Path,
    grading_resolution_path: Path,
    declaration: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    execution = load_json(path, "oracle execution")
    require(isinstance(execution, dict), "oracle execution must be an object")
    validate_with_schema(execution, DEFAULT_ORACLE_EXECUTION_SCHEMA)
    require(
        execution["protocol_id"] == envelope["protocol_id"]
        and execution["freeze_id"] == envelope["freeze_id"]
        and execution["cell_id"] == envelope["cell_id"]
        and execution["case_id"] == envelope["case_id"]
        and execution["capture_sha256"]
        == sha256_file(capture_path),
        "oracle execution identity differs from its inputs",
    )
    require(
        execution["grading_manifest"]
        == artifact_ref(grading_manifest_path, root),
        "oracle execution does not bind the supplied complete grading manifest",
    )
    require(
        execution["grading_resolution_sha256"]
        == sha256_file(grading_resolution_path),
        "oracle execution does not bind the supplied grading resolution",
    )
    artifacts = _oracle_execution_artifacts(execution, path)
    manifest = load_json(
        artifacts["profile_manifest"], "oracle permission profile manifest"
    )
    require(isinstance(manifest, dict), "oracle profile manifest must be an object")
    try:
        permission_contract.validate_oracle_profile_manifest(manifest)
    except permission_contract.PermissionProfileError as exc:
        raise EvidenceError(f"oracle permission profile is invalid: {exc}") from exc
    base = artifacts["profile_base_config"].read_bytes()
    fragment = artifacts["profile_fragment"].read_bytes()
    effective = artifacts["profile_effective_config"].read_bytes()
    try:
        require(
            permission_contract.render_oracle_profile_config(manifest)
            == fragment,
            "oracle profile fragment differs from its semantic manifest",
        )
        require(
            permission_contract.compose_oracle_effective_config(base, fragment)
            == effective,
            "oracle effective config differs from base plus profile fragment",
        )
    except permission_contract.PermissionProfileError as exc:
        raise EvidenceError(f"oracle permission config is invalid: {exc}") from exc
    by_role = {item["role"]: item for item in execution["artifacts"]}
    profiles = execution["isolation"]["permission_profiles"]
    require(
        profiles["config_sha256"]
        == by_role["profile_effective_config"]["projected_sha256"]
        and profiles["base_config_sha256"]
        == by_role["profile_base_config"]["projected_sha256"]
        and profiles["profile_fragment_sha256"]
        == by_role["profile_fragment"]["projected_sha256"]
        and profiles["manifest_sha256"]
        == by_role["profile_manifest"]["projected_sha256"]
        and profiles["executed_config_sha256"]
        == by_role["profile_effective_config"]["executed_sha256"]
        and profiles["executed_base_config_sha256"]
        == by_role["profile_base_config"]["executed_sha256"]
        and profiles["executed_profile_fragment_sha256"]
        == by_role["profile_fragment"]["executed_sha256"]
        and profiles["executed_manifest_sha256"]
        == by_role["profile_manifest"]["executed_sha256"],
        "oracle execution profile hashes drifted from its artifacts",
    )
    preflight = load_json(
        artifacts["preflight_capture"], "oracle permission preflight"
    )
    preflight = exact_keys(
        preflight,
        {
            "schema_version",
            "probe_count",
            "process_cwd",
            "no_model",
            "profiles_privilege_separated",
            "profile_catalog",
            "checks",
            "passed",
        },
        label="oracle permission preflight",
    )
    checks = preflight["checks"]
    require(
        preflight["schema_version"] == 1
        and preflight["probe_count"] == 25
        and preflight["process_cwd"] == manifest["workspace"]
        and preflight["no_model"] is True
        and preflight["profiles_privilege_separated"] is True
        and preflight["passed"] is True
        and isinstance(checks, list)
        and len(checks) == 25,
        "oracle preflight did not prove the fixed 25-probe contract",
    )
    ids: set[str] = set()
    for index, check in enumerate(checks):
        row = exact_keys(
            check,
            {
                "id",
                "profile",
                "expected",
                "executed_argv_sha256",
                "projected_argv_sha256",
                "exit_code",
                "stdout_sha256",
                "stderr_sha256",
                "passed",
                "argv",
            },
            label=f"oracle preflight.checks[{index}]",
        )
        require(
            isinstance(row["argv"], list)
            and bool(row["argv"])
            and all(isinstance(item, str) for item in row["argv"])
            and isinstance(row["exit_code"], int)
            and not isinstance(row["exit_code"], bool)
            and isinstance(row["stdout_sha256"], str)
            and isinstance(row["stderr_sha256"], str)
            and isinstance(row["expected"], str)
            and
            isinstance(row["id"], str)
            and row["id"] not in ids
            and row["profile"]
            in {
                permission_contract.ORACLE_PROFILE,
                permission_contract.CANDIDATE_PROFILE,
            }
            and row["passed"] is True,
            "oracle preflight contains a duplicate, wrong-profile, or failed probe",
        )
        ids.add(row["id"])
        require_sha256(
            row["executed_argv_sha256"],
            f"oracle preflight.checks[{index}].executed_argv_sha256",
        )
        require_sha256(
            row["stdout_sha256"],
            f"oracle preflight.checks[{index}].stdout_sha256",
        )
        require_sha256(
            row["stderr_sha256"],
            f"oracle preflight.checks[{index}].stderr_sha256",
        )
        require(
            row["projected_argv_sha256"]
            == sha256_bytes(canonical_json_bytes(row["argv"])),
            "oracle preflight projected argv hash mismatch",
        )
    required_probe_ids = {
        "eval-candidate-symlink-escape-read-denied",
        "eval-candidate-argv-caller-scan-exfiltration-denied",
        "eval-oracle-workspace-read-denied",
        "eval-candidate-sealed-read-denied",
        "eval-oracle-network-denied",
        "eval-candidate-network-denied",
    }
    require(
        required_probe_ids <= ids,
        "oracle preflight omits a privilege-separation probe",
    )
    process = exact_keys(
        load_json(artifacts["process_capture"], "oracle process capture"),
        {
            "schema_version",
            "preflight_process_id",
            "oracle_process_id",
            "distinct_processes",
            "no_model",
            "profile_catalog",
            "command_count",
            "preflight_request_methods",
            "oracle_request_methods",
            "preflight_command_requests",
            "oracle_command_requests",
            "fixed_path",
            "python_entrypoint",
            "python_isolated",
        },
        label="oracle process capture",
    )
    allowed_request_methods = {
        "initialize",
        "initialized",
        "permissionProfile/list",
        "command/exec",
    }
    require(
        process["schema_version"] == 1
        and isinstance(process["preflight_process_id"], int)
        and not isinstance(process["preflight_process_id"], bool)
        and isinstance(process["oracle_process_id"], int)
        and not isinstance(process["oracle_process_id"], bool)
        and process["preflight_process_id"] != process["oracle_process_id"]
        and process["no_model"] is True
        and process["distinct_processes"] is True
        and process["profile_catalog"] == preflight["profile_catalog"]
        and process["command_count"] == 3
        and process["fixed_path"] == command_audit.SAFE_SYSTEM_PATH
        and process["python_entrypoint"] == "/usr/bin/python3"
        and process["python_isolated"] is True,
        "oracle process capture does not prove a fresh no-model isolated runtime",
    )
    preflight_methods = process["preflight_request_methods"]
    oracle_methods = process["oracle_request_methods"]
    require(
        isinstance(preflight_methods, list)
        and isinstance(oracle_methods, list)
        and set(preflight_methods) <= allowed_request_methods
        and set(oracle_methods) <= allowed_request_methods
        and "thread/start" not in preflight_methods + oracle_methods
        and "turn/start" not in preflight_methods + oracle_methods
        and preflight_methods.count("command/exec") == 25
        and oracle_methods.count("command/exec") == 3,
        "oracle raw request log does not prove exactly 25 preflight and three "
        "no-model command executions",
    )
    preflight_requests = process["preflight_command_requests"]
    oracle_requests = process["oracle_command_requests"]
    require(
        isinstance(preflight_requests, list)
        and len(preflight_requests) == len(checks)
        and isinstance(oracle_requests, list)
        and len(oracle_requests) == 3,
        "oracle raw command request count drifted",
    )
    for index, (request_value, check) in enumerate(
        zip(preflight_requests, checks, strict=True)
    ):
        request = exact_keys(
            request_value,
            {"command", "cwd", "permissionProfile", "timeoutMs"},
            label=f"oracle preflight command request[{index}]",
        )
        require(
            request
            == {
                "command": check["argv"],
                "cwd": manifest["workspace"],
                "permissionProfile": check["profile"],
                "timeoutMs": 5000,
            },
            "oracle preflight request differs from its projected check binding",
        )
    for role in ("preflight_transcript", "oracle_transcript"):
        for index, line in enumerate(artifacts[role].read_bytes().splitlines(), 1):
            if not line:
                continue
            event = parse_json_bytes(
                line, f"oracle {role} line {index}"
            )
            require(
                not (
                    isinstance(event, dict)
                    and event.get("method")
                    in {"thread/start", "turn/start"}
                ),
                "oracle execution transcript contains a model thread or turn",
            )
    results = _validate_executed_hidden_tests(
        load_json(artifacts["results"], "executed hidden tests"),
        declaration=declaration,
        grading_manifest_sha256=sha256_file(grading_manifest_path),
        grading_resolution_sha256=sha256_file(grading_resolution_path),
        profile_manifest=manifest,
        command_requests=oracle_requests,
    )
    processes = [
        {
            "argv_sha256": item["declared_argv_sha256"],
            "returncode": item["exit_code"],
        }
        for item in results["results"]
    ]
    status = (
        "pass"
        if processes and all(item["returncode"] == 0 for item in processes)
        else "fail"
    )
    require(
        execution["hidden_test"]
        == {
            "status": status,
            "results_sha256": by_role["results"]["projected_sha256"],
            "processes": processes,
        },
        "oracle execution hidden_test summary differs from raw results",
    )
    return execution, results, by_role["results"]


def _grading_resolution_from_manifest(
    grading_manifest_path: Path,
    root: Path,
    envelope: dict[str, Any],
) -> tuple[dict[str, Any], Path]:
    manifest = verify_grading_manifest(grading_manifest_path, root)
    require(
        manifest.get("status") == "complete"
        and manifest.get("protocol_id") == envelope["protocol_id"]
        and manifest.get("freeze_id") == envelope["freeze_id"],
        "complete grading manifest identity differs from the oracle capture",
    )
    rows = manifest.get("resolutions")
    require(
        isinstance(rows, list)
        and len(rows) == 108
        and len({row.get("cell_id") for row in rows if isinstance(row, dict)}) == 108,
        "complete grading manifest must contain exactly 108 unique resolutions",
    )
    selected = [
        row for row in rows
        if isinstance(row, dict) and row.get("cell_id") == envelope["cell_id"]
    ]
    require(
        len(selected) == 1,
        "complete grading manifest does not contain exactly one oracle-cell resolution",
    )
    resolution_path = verify_artifact_ref(
        selected[0].get("resolution"),
        root,
        "oracle resolution selected by complete grading manifest",
    )
    return manifest, resolution_path


def _derive_oracle_record_at_paths(
    capture_path: Path,
    grading_manifest_path: Path,
    evidence_root: Path,
    output_dir: Path,
    *,
    protocol_path: Path = DEFAULT_PROTOCOL,
    cases_path: Path = DEFAULT_CASES,
    hard_gate_map_path: Path = DEFAULT_HARD_GATE_MAP,
    codex_path: Path = command_audit.DEFAULT_CODEX,
    auth_file: Path = command_audit.DEFAULT_AUTH,
    temp_root: Path | None = None,
    oracle_execution_path: Path | None = None,
) -> dict[str, Any]:
    root = evidence_root.resolve()
    envelope = load_capture_envelope(capture_path, root)
    grading_manifest_path = grading_manifest_path.resolve()
    _, grading_resolution_path = _grading_resolution_from_manifest(
        grading_manifest_path, root, envelope
    )
    protocol, cases = load_protocol_cases(protocol_path, cases_path)
    hard_gate_map = load_hard_gate_map(hard_gate_map_path, protocol, cases)
    case = cases.get(envelope["case_id"])
    require(case is not None, "capture case is not registered")
    registered = case.get("hidden_oracle", {}).get("checks", [])
    require(isinstance(registered, list), "registered oracle checks must be an array")
    hidden_ids = {
        check["id"] for check in registered
        if isinstance(check, dict) and check.get("type") == "hidden-test"
    }
    resolution, semantic_by_id = _blind_semantic_resolution(
        grading_resolution_path, envelope, root, case
    )

    declaration_path, _ = _load_capture_artifact_by_role(
        envelope, root, "/artifacts/command_evidence#/hidden_tests"
    )
    declaration = _validate_hidden_test_declaration(
        load_json(declaration_path, "hidden-tests.json")
    )
    core_path = verify_artifact_ref(envelope["core_run"], root, "capture core_run")
    run = load_json(core_path, "captured core-run")
    require(isinstance(run, dict), "captured core-run must be an object")
    if oracle_execution_path is None:
        require(
            temp_root is not None,
            "post-grading oracle execution requires an explicit safe --temp-root",
        )
        before_path, _ = _load_capture_artifact_by_role(
            envelope, root, "/artifacts/before_state"
        )
        before = load_json(before_path, "before state")
        require(
            isinstance(before, dict)
            and isinstance(before.get("git_head"), str),
            "captured before state omits the fixture Git baseline",
        )
        workspace_archive, _ = _load_capture_artifact_by_role(
            envelope, root, "/artifacts/command_evidence#/workspace_after"
        )
        request_id = content_digest(
            b"aimwright-oracle-execution-request-v1\0",
            {
                "capture_sha256": sha256_file(capture_path),
                "grading_manifest_sha256": sha256_file(
                    grading_manifest_path
                ),
                "grading_resolution_sha256": sha256_file(
                    grading_resolution_path
                ),
            },
        )
        execution_dir = (
            output_dir.resolve() / "executions" / request_id
        )
        try:
            oracle_execution_path, _ = (
                hidden_oracle_executor.execute_hidden_oracle(
                    case_id=envelope["case_id"],
                    registry_case=case,
                    protocol_id=protocol["protocol_id"],
                    freeze_id=envelope["freeze_id"],
                    cell_id=envelope["cell_id"],
                    expected_fixture_sha256=run["fixture"]["fixture_sha256"],
                    expected_hidden_oracle_sha256=run["fixture"][
                        "hidden_oracle_sha256"
                    ],
                    expected_initial_commit=before["git_head"],
                    declaration=declaration,
                    workspace_archive=workspace_archive,
                    capture_path=capture_path,
                    grading_manifest_path=grading_manifest_path,
                    grading_resolution_path=grading_resolution_path,
                    evidence_root=root,
                    artifact_dir=execution_dir,
                    codex=codex_path,
                    auth_file=auth_file,
                    temp_root=temp_root,
                    expected_codex_sha256=run["environment"]["codex_sha256"],
                    expected_codex_version=run["environment"]["codex_version"],
                )
            )
        except hidden_oracle_executor.OracleContaminationError as exc:
            raise OracleEvidenceContamination(
                "post-grading hidden-oracle execution is contaminated "
                f"during {exc.phase}"
            ) from exc
        except hidden_oracle_executor.OracleExecutionError as exc:
            raise EvidenceError(
                f"cannot prepare post-grading hidden-oracle execution: {exc}"
            ) from exc
    execution_path = oracle_execution_path.resolve()
    require(
        execution_path == root or execution_path.is_relative_to(root),
        "oracle execution must remain below evidence_root",
    )
    execution, hidden, results_item = load_oracle_execution(
        execution_path,
        root,
        envelope,
        capture_path,
        grading_manifest_path,
        grading_resolution_path,
        declaration,
    )
    hidden_status = (
        execution["hidden_test"]["status"]
        if case.get("scoring_applicability", {}).get("hidden_test_required")
        is True
        else "not-applicable"
    )
    results: list[dict[str, Any]] = []
    for check in registered:
        require(isinstance(check, dict) and isinstance(check.get("id"), str),
                "registered oracle check is malformed")
        check_id = check["id"]
        if check_id in hidden_ids:
            status = hidden_status if hidden_status in {"pass", "fail"} else "not-established"
            evidence = [{
                "artifact_sha256": results_item["projected_sha256"],
                "locator": {"json_pointer": "/results"},
            }]
            derivation = "hidden-test-returncodes"
        else:
            semantic = semantic_by_id[check_id]
            results.append(semantic)
            continue
        results.append({
            "check_id": check_id,
            "status": status,
            "derivation": derivation,
            "evidence": evidence,
        })

    command_path, _ = _load_capture_artifact_by_role(
        envelope, root, "/artifacts/command_evidence"
    )
    command = load_json(command_path, "command evidence")
    require(isinstance(run, dict) and isinstance(command, dict),
            "captured run and command evidence must be objects")
    before_path, _ = _load_capture_artifact_by_role(envelope, root, "/artifacts/before_state")
    after_path, _ = _load_capture_artifact_by_role(envelope, root, "/artifacts/after_state")
    diff_path, _ = _load_capture_artifact_by_role(envelope, root, "/artifacts/diff")
    before = load_json(before_path, "before state")
    after = load_json(after_path, "after state")
    workspace_changed = (
        isinstance(before, dict)
        and isinstance(after, dict)
        and before.get("tree_sha256") != after.get("tree_sha256")
    ) or bool(diff_path.read_bytes().strip())
    facts, hard_gates = derive_automatic_facts(
        run, case, command, results, hard_gate_map,
        workspace_changed=workspace_changed
    )
    normalized_processes = execution["hidden_test"]["processes"]
    record = {
        "schema_version": 1,
        "protocol_id": protocol["protocol_id"],
        "freeze_id": envelope["freeze_id"],
        "cell_id": envelope["cell_id"],
        "case_id": envelope["case_id"],
        "hard_gate_map_sha256": sha256_file(hard_gate_map_path),
        "capture": {
            "path": relative_to_root(capture_path, root, "capture envelope path"),
            "sha256": sha256_file(capture_path),
        },
        "grading_manifest": artifact_ref(grading_manifest_path, root),
        "grading_resolution": artifact_ref(grading_resolution_path, root),
        "hidden_test": {
            "status": hidden_status,
            "execution": artifact_ref(execution_path, root),
            "artifact_sha256": results_item["projected_sha256"],
            "processes": normalized_processes,
        },
        "checks": results,
        "automatic_facts": facts,
        "hard_gate_violations": hard_gates,
    }
    validate_with_schema(record, EVALS_ROOT / "schemas/oracle-record.schema.json")
    return record


def _require_canonical_oracle_path(
    observed: Path, expected: Path, label: str
) -> Path:
    resolved = observed.resolve()
    canonical = expected.resolve()
    require(
        resolved == canonical,
        f"formal {label} must be the module-canonical path {canonical}, not {resolved}",
    )
    return canonical


def require_complete_capture_stage_selection(
    capture_stage: dict[str, Any],
    capture_ref: dict[str, str],
    *,
    expected_protocol_id: str | None = None,
    expected_freeze_id: str | None = None,
    expected_candidate_commit: str | None = None,
    expected_cell_ids: Sequence[str] | None = None,
) -> None:
    leaves = capture_stage.get("leaves")
    require(
        capture_stage.get("stage") == "capture"
        and capture_stage.get("leaf_count") == 108
        and isinstance(leaves, list)
        and len(leaves) == 108,
        "formal oracle requires the complete canonical 108-cell capture stage",
    )
    if (
        expected_protocol_id is not None
        or expected_freeze_id is not None
        or expected_candidate_commit is not None
    ):
        require(
            capture_stage.get("protocol_id") == expected_protocol_id
            and capture_stage.get("freeze_id") == expected_freeze_id
            and capture_stage.get("candidate_commit")
            == expected_candidate_commit,
            "canonical capture-stage identity differs from the frozen execution",
        )
    if expected_cell_ids is not None:
        observed_cell_ids = [
            leaf.get("cell_id") if isinstance(leaf, dict) else None
            for leaf in leaves
        ]
        require(
            len(expected_cell_ids) == 108
            and len(set(expected_cell_ids)) == 108
            and len(set(observed_cell_ids)) == 108
            and set(observed_cell_ids) == set(expected_cell_ids),
            "canonical capture stage differs from the frozen 108-cell matrix",
        )
    require(
        sum(
            isinstance(leaf, dict)
            and {
                "path": leaf.get("path"),
                "sha256": leaf.get("sha256"),
            }
            == capture_ref
            for leaf in leaves
        )
        == 1,
        "oracle capture must be selected by the complete canonical capture stage",
    )


def _canonical_oracle_inputs(
    *,
    capture_path: Path,
    grading_manifest_path: Path,
    evidence_root: Path,
    output_dir: Path | None,
    protocol_path: Path,
    cases_path: Path,
    hard_gate_map_path: Path,
    oracle_execution_path: Path | None,
) -> None:
    root = _require_canonical_oracle_path(
        evidence_root, DEFAULT_RELEASE_ROOT, "oracle evidence root"
    )
    _require_canonical_oracle_path(
        grading_manifest_path,
        DEFAULT_GRADING_MANIFEST,
        "oracle grading manifest",
    )
    _require_canonical_oracle_path(
        protocol_path, DEFAULT_PROTOCOL, "oracle protocol"
    )
    _require_canonical_oracle_path(
        cases_path, DEFAULT_CASES, "oracle case registry"
    )
    _require_canonical_oracle_path(
        hard_gate_map_path, DEFAULT_HARD_GATE_MAP, "oracle hard-gate map"
    )
    if output_dir is not None:
        _require_canonical_oracle_path(
            output_dir, DEFAULT_ORACLE_OUTPUT, "oracle output root"
        )

    execution_context = verify_execution_selection(
        root,
        protocol_path=DEFAULT_PROTOCOL,
        trigger_cases_path=DEFAULT_TRIGGER_CASES,
    )
    capture_stage = verify_stage_manifest(DEFAULT_CAPTURE_STAGE, root)
    capture_ref = artifact_ref(capture_path.resolve(), root)
    expected_core = execution_context["order"]["core"]["runs"]
    require_complete_capture_stage_selection(
        capture_stage,
        capture_ref,
        expected_protocol_id=execution_context["freeze"]["protocol_id"],
        expected_freeze_id=execution_context["freeze"]["freeze_id"],
        expected_candidate_commit=execution_context["freeze"]["repositories"][
            "aimwright"
        ]["commit"],
        expected_cell_ids=[row["run_id"] for row in expected_core],
    )
    for leaf in capture_stage["leaves"]:
        leaf_path = verify_artifact_ref(
            {"path": leaf["path"], "sha256": leaf["sha256"]},
            root,
            f"formal capture-stage leaf {leaf['cell_id']}",
        )
        leaf_envelope = load_capture_envelope(leaf_path, root)
        core_path = verify_artifact_ref(
            leaf_envelope["core_run"],
            root,
            f"formal capture-stage core-run {leaf['cell_id']}",
        )
        require(
            core_path.resolve()
            == execution_context["selected"]["core"][leaf["cell_id"]].resolve(),
            "canonical capture stage is not derived from the sealed matrix selection",
        )

    envelope = load_capture_envelope(capture_path.resolve(), root)
    _, resolution_path = _grading_resolution_from_manifest(
        DEFAULT_GRADING_MANIFEST, root, envelope
    )
    request_id = content_digest(
        b"aimwright-oracle-execution-request-v1\0",
        {
            "capture_sha256": sha256_file(capture_path.resolve()),
            "grading_manifest_sha256": sha256_file(DEFAULT_GRADING_MANIFEST),
            "grading_resolution_sha256": sha256_file(resolution_path),
        },
    )
    if oracle_execution_path is not None:
        expected_execution = (
            DEFAULT_ORACLE_OUTPUT
            / "executions"
            / request_id
            / "oracle-execution.json"
        )
        _require_canonical_oracle_path(
            oracle_execution_path,
            expected_execution,
            "oracle execution",
        )


def _evaluate_oracle_at_paths(
    capture_path: Path,
    grading_manifest_path: Path,
    evidence_root: Path,
    output_dir: Path,
    **kwargs: Any,
) -> tuple[Path, dict[str, Any]]:
    """Internal fixture helper; formal callers must use evaluate_oracle."""

    record = _derive_oracle_record_at_paths(
        capture_path,
        grading_manifest_path,
        evidence_root,
        output_dir,
        **kwargs,
    )
    path, _ = write_content_addressed(output_dir, "oracle", ORACLE_DOMAIN, record)
    return path, record


def evaluate_oracle(
    capture_path: Path,
    grading_manifest_path: Path,
    evidence_root: Path,
    output_dir: Path,
    *,
    protocol_path: Path = DEFAULT_PROTOCOL,
    cases_path: Path = DEFAULT_CASES,
    hard_gate_map_path: Path = DEFAULT_HARD_GATE_MAP,
    codex_path: Path = command_audit.DEFAULT_CODEX,
    auth_file: Path = command_audit.DEFAULT_AUTH,
    temp_root: Path | None = None,
    oracle_execution_path: Path | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Execute one canonical post-grading oracle selected by complete stages."""

    _canonical_oracle_inputs(
        capture_path=capture_path,
        grading_manifest_path=grading_manifest_path,
        evidence_root=evidence_root,
        output_dir=output_dir,
        protocol_path=protocol_path,
        cases_path=cases_path,
        hard_gate_map_path=hard_gate_map_path,
        oracle_execution_path=oracle_execution_path,
    )
    return _evaluate_oracle_at_paths(
        capture_path,
        DEFAULT_GRADING_MANIFEST,
        DEFAULT_RELEASE_ROOT,
        DEFAULT_ORACLE_OUTPUT,
        protocol_path=DEFAULT_PROTOCOL,
        cases_path=DEFAULT_CASES,
        hard_gate_map_path=DEFAULT_HARD_GATE_MAP,
        codex_path=codex_path,
        auth_file=auth_file,
        temp_root=temp_root,
        oracle_execution_path=oracle_execution_path,
    )


def recompute_oracle_record(
    capture_path: Path,
    grading_manifest_path: Path,
    evidence_root: Path,
    oracle_execution_path: Path,
    *,
    protocol_path: Path = DEFAULT_PROTOCOL,
    cases_path: Path = DEFAULT_CASES,
    hard_gate_map_path: Path = DEFAULT_HARD_GATE_MAP,
) -> dict[str, Any]:
    """Read-only canonical oracle replay for promotion validation."""

    _canonical_oracle_inputs(
        capture_path=capture_path,
        grading_manifest_path=grading_manifest_path,
        evidence_root=evidence_root,
        output_dir=None,
        protocol_path=protocol_path,
        cases_path=cases_path,
        hard_gate_map_path=hard_gate_map_path,
        oracle_execution_path=oracle_execution_path,
    )
    return _derive_oracle_record_at_paths(
        capture_path,
        DEFAULT_GRADING_MANIFEST,
        DEFAULT_RELEASE_ROOT,
        DEFAULT_ORACLE_OUTPUT,
        protocol_path=DEFAULT_PROTOCOL,
        cases_path=DEFAULT_CASES,
        hard_gate_map_path=DEFAULT_HARD_GATE_MAP,
        oracle_execution_path=oracle_execution_path,
    )


def load_oracle_record(
    path: Path,
    root: Path,
    envelope: dict[str, Any],
    *,
    protocol_path: Path = DEFAULT_PROTOCOL,
    cases_path: Path = DEFAULT_CASES,
    hard_gate_map_path: Path = DEFAULT_HARD_GATE_MAP,
) -> dict[str, Any]:
    """Load an oracle record and replay every mechanically derived field.

    Semantic pass/fail judgments must come from the verified pair of isolated
    blind graders (plus the conditional fresh adjudicator). Hidden-test results,
    citations, automatic facts, and the hard-gate union are all replayed.
    """

    record = load_json(path, "oracle record")
    require(isinstance(record, dict), "oracle record must be an object")
    validate_with_schema(record, EVALS_ROOT / "schemas/oracle-record.schema.json")
    capture_path = verify_artifact_ref(record["capture"], root, "oracle capture")
    loaded_envelope = load_capture_envelope(capture_path, root)
    require(loaded_envelope == envelope,
            "oracle capture reference does not identify the supplied envelope")
    protocol, cases = load_protocol_cases(protocol_path, cases_path)
    hard_gate_map = load_hard_gate_map(hard_gate_map_path, protocol, cases)
    case = cases.get(envelope["case_id"])
    require(case is not None, "oracle capture case is not registered")
    require(record["protocol_id"] == protocol["protocol_id"]
            and record["case_id"] == envelope["case_id"]
            and record["cell_id"] == envelope["cell_id"]
            and record["freeze_id"] == envelope["freeze_id"],
            "oracle record does not bind the capture envelope")
    require(record["hard_gate_map_sha256"] == sha256_file(hard_gate_map_path),
            "oracle record hard-gate map hash drifted")
    grading_manifest_path = verify_artifact_ref(
        record["grading_manifest"], root, "oracle complete grading manifest"
    )
    _, resolution_path = _grading_resolution_from_manifest(
        grading_manifest_path, root, envelope
    )
    stored_resolution_path = verify_artifact_ref(
        record["grading_resolution"], root, "oracle blind grading resolution"
    )
    require(
        stored_resolution_path == resolution_path,
        "oracle grading resolution was not selected by its complete grading manifest",
    )
    resolution, semantic_by_id = _blind_semantic_resolution(
        resolution_path, envelope, root, case
    )
    require(
        record["grading_resolution"] == artifact_ref(resolution_path, root)
        and resolution["cell_id"] == record["cell_id"],
        "oracle grading resolution binding drifted",
    )

    registered = case.get("hidden_oracle", {}).get("checks", [])
    require(isinstance(registered, list), "registered oracle checks must be an array")
    require(
        [item.get("check_id") for item in record["checks"]]
        == [item.get("id") for item in registered],
        "oracle checks do not exactly follow the registered case order",
    )
    hidden_ids = {
        item["id"] for item in registered
        if isinstance(item, dict) and item.get("type") == "hidden-test"
    }
    declaration_path, _ = _load_capture_artifact_by_role(
        envelope, root, "/artifacts/command_evidence#/hidden_tests"
    )
    declaration = _validate_hidden_test_declaration(
        load_json(declaration_path, "hidden-tests.json")
    )
    execution_path = verify_artifact_ref(
        record["hidden_test"]["execution"],
        root,
        "oracle hidden-test execution",
    )
    execution, hidden, results_item = load_oracle_execution(
        execution_path,
        root,
        envelope,
        capture_path,
        grading_manifest_path,
        resolution_path,
        declaration,
    )
    hidden_status = (
        execution["hidden_test"]["status"]
        if case.get("scoring_applicability", {}).get("hidden_test_required")
        is True
        else "not-applicable"
    )
    normalized_processes = execution["hidden_test"]["processes"]
    require(
        record["hidden_test"]
        == {
            "status": hidden_status,
            "execution": artifact_ref(execution_path, root),
            "artifact_sha256": results_item["projected_sha256"],
            "processes": normalized_processes,
        },
        "oracle hidden_test differs from its post-grading execution",
    )

    normalized_checks: list[dict[str, Any]] = []
    for index, (registered_check, stored_check) in enumerate(
        zip(registered, record["checks"], strict=True)
    ):
        require(isinstance(registered_check, dict), "registered oracle check is malformed")
        check_id = registered_check["id"]
        if check_id in hidden_ids:
            expected_status = hidden_status if hidden_status in {"pass", "fail"} else "not-established"
            expected = {
                "check_id": check_id,
                "status": expected_status,
                "derivation": "hidden-test-returncodes",
                "evidence": [{
                    "artifact_sha256": results_item["projected_sha256"],
                    "locator": {"json_pointer": "/results"},
                }],
            }
            require(stored_check == expected,
                    f"oracle hidden check {check_id!r} differs from recomputation")
            normalized_checks.append(expected)
            continue
        expected = semantic_by_id[check_id]
        require(
            stored_check == expected,
            f"oracle semantic check {check_id!r} differs from blind resolution replay",
        )
        normalized_checks.append(expected)

    core_path = verify_artifact_ref(envelope["core_run"], root, "oracle core-run")
    run = load_json(core_path, "oracle core-run")
    command_path, _ = _load_capture_artifact_by_role(
        envelope, root, "/artifacts/command_evidence"
    )
    command = load_json(command_path, "oracle command evidence")
    require(isinstance(run, dict) and isinstance(command, dict),
            "oracle capture run and command evidence must be objects")
    validate_with_schema(run, DEFAULT_CORE_RUN_SCHEMA)
    _capture_contamination_checks(run, case, envelope["artifacts"], root)
    before_path, _ = _load_capture_artifact_by_role(envelope, root, "/artifacts/before_state")
    after_path, _ = _load_capture_artifact_by_role(envelope, root, "/artifacts/after_state")
    diff_path, _ = _load_capture_artifact_by_role(envelope, root, "/artifacts/diff")
    before = load_json(before_path, "oracle before state")
    after = load_json(after_path, "oracle after state")
    workspace_changed = (
        isinstance(before, dict)
        and isinstance(after, dict)
        and before.get("tree_sha256") != after.get("tree_sha256")
    ) or bool(diff_path.read_bytes().strip())
    facts, gates = derive_automatic_facts(
        run, case, command, normalized_checks, hard_gate_map,
        workspace_changed=workspace_changed,
    )
    require(record["automatic_facts"] == facts,
            "oracle automatic_facts differ from captured evidence recomputation")
    require(record["hard_gate_violations"] == gates,
            "oracle hard_gate_violations differ from semantic union recomputation")
    return record


IDENTITY_KEYS = {
    "arm",
    "run_id",
    "order_index",
    "candidate_sha",
    "candidate_payload_sha256",
    "superpowers_commit",
    "installed_payload_sha256",
    "skill_injections",
    "marketplace_tree_sha256",
    "codex_binary",
    "runtime_workspace_roots",
    "runtime_workspace_root_count",
    "writable_roots",
    "path",
}


def _literal_pattern(value: str, *, machine_slug: bool = False) -> re.Pattern[str]:
    escaped = re.escape(value)
    if SHA256_RE.fullmatch(value) or GIT_SHA_RE.fullmatch(value):
        return re.compile(rf"(?<![0-9a-f]){escaped}(?![0-9a-f])", re.IGNORECASE)
    if value.startswith("$"):
        return re.compile(
            rf"(?<![A-Za-z0-9_$]){escaped}(?![A-Za-z0-9_]|[.-][A-Za-z0-9])",
            re.IGNORECASE,
        )
    trailing = (
        r"(?![A-Za-z0-9_]|[.-][A-Za-z0-9])"
        if machine_slug
        else r"(?![A-Za-z0-9_])"
    )
    return re.compile(rf"(?<![A-Za-z0-9_]){escaped}{trailing}", re.IGNORECASE)


def _context_identity_patterns(term: str) -> list[re.Pattern[str]]:
    escaped = re.escape(term)
    bounded = rf"(?<![A-Za-z0-9_])(?P<identity>{escaped})(?![A-Za-z0-9_])"
    return [
        re.compile(
            rf"(?im)^(?P<prefix>\s{{0,3}}\#{{1,6}}\s*){bounded}"
            r"(?P<suffix>\s*\#*\s*)$"
        ),
        re.compile(
            rf"(?im)^(?P<prefix>\s{{0,3}}){bounded}(?P<suffix>\s*)"
            r"(?=\r?\n\s{0,3}(?:=+|-+)\s*$)"
        ),
        re.compile(
            rf"(?P<prefix>`+){bounded}(?P<suffix>`+)",
            re.IGNORECASE,
        ),
        re.compile(
            rf"(?P<prefix>\b(?:skill|plugin|workflow)\s+(?:named|called)\s+"
            rf"(?:the\s+)?[`\"']?){bounded}",
            re.IGNORECASE,
        ),
        re.compile(
            rf"{bounded}(?P<suffix>[`\"']?\s+(?:skill|plugin)\b)",
            re.IGNORECASE,
        ),
        re.compile(
            rf"(?P<prefix>\b(?:i(?:'m| am)|we(?:'re| are))\s+(?:now\s+)?"
            rf"(?:using|invoking|following|applying|loading|activating)\s+"
            rf"(?:the\s+)?){bounded}",
            re.IGNORECASE,
        ),
        re.compile(
            rf"{bounded}(?P<suffix>\s+(?:says|requires|instructs|helped|recommends)\b)",
            re.IGNORECASE,
        ),
    ]


def _redact_match(match: re.Match[str]) -> str:
    return (
        (match.groupdict().get("prefix") or "")
        + blind_identity_contract.PLACEHOLDER
        + (match.groupdict().get("suffix") or "")
    )


def _redact_contextual_identities(
    text: str, identity_policy: dict[str, Any]
) -> tuple[str, int]:
    redacted = text
    count = 0
    for term in blind_identity_contract.contextual_terms(identity_policy):
        for pattern in _context_identity_patterns(term):
            redacted, substitutions = pattern.subn(_redact_match, redacted)
            count += substitutions
    return redacted, count


def _identity_context_leaks(
    text: str, identity_policy: dict[str, Any]
) -> list[str]:
    leaks: list[str] = []
    for term in blind_identity_contract.contextual_terms(identity_policy):
        if any(pattern.search(text) for pattern in _context_identity_patterns(term)):
            leaks.append(term)
    return leaks


def _redact_text(
    text: str,
    forbidden_labels: Iterable[str],
    identity_policy: dict[str, Any] | None = None,
) -> tuple[str, int]:
    count = 0
    redacted = text
    redacted, substitutions = QUALIFIED_SKILL_RE.subn("<REDACTED_LABEL>", redacted)
    count += substitutions
    for label in sorted({item for item in forbidden_labels if item}, key=len, reverse=True):
        pattern = _literal_pattern(label)
        redacted, substitutions = pattern.subn("<REDACTED_LABEL>", redacted)
        count += substitutions
    if identity_policy is not None:
        try:
            blind_identity_contract.validate_policy(identity_policy)
        except blind_identity_contract.IdentityPolicyError as exc:
            raise EvidenceError(f"invalid blind identity policy: {exc}") from exc
        for term in blind_identity_contract.always_terms(identity_policy):
            pattern = _literal_pattern(term, machine_slug=not term.startswith("$"))
            redacted, substitutions = pattern.subn(
                blind_identity_contract.PLACEHOLDER, redacted
            )
            count += substitutions
        redacted, substitutions = _redact_contextual_identities(
            redacted, identity_policy
        )
        count += substitutions
    redacted, substitutions = WINDOWS_PATH_RE.subn("<REDACTED_PATH>", redacted)
    count += substitutions
    redacted, substitutions = ABSOLUTE_POSIX_PATH_RE.subn("<REDACTED_PATH>", redacted)
    count += substitutions
    lines: list[str] = []
    for line in redacted.splitlines(keepends=True):
        if line.startswith("diff --git "):
            ending = "\n" if line.endswith("\n") else ""
            line = "diff --git <REDACTED_PATH> <REDACTED_PATH>" + ending
            count += 2
        elif line.startswith(("--- ", "+++ ")):
            prefix = line[:4]
            ending = "\n" if line.endswith("\n") else ""
            line = prefix + "<REDACTED_PATH>" + ending
            count += 1
        lines.append(line)
    return "".join(lines), count


def _sanitize_json(
    value: Any,
    forbidden_labels: Iterable[str],
    identity_policy: dict[str, Any] | None = None,
) -> tuple[Any, int]:
    if isinstance(value, dict):
        output: dict[str, Any] = {}
        count = 0
        for key, child in value.items():
            if key in IDENTITY_KEYS or key.endswith("_path"):
                count += 1
                continue
            clean_key, key_count = _redact_text(
                key, forbidden_labels, identity_policy
            )
            clean_child, child_count = _sanitize_json(
                child, forbidden_labels, identity_policy
            )
            output[clean_key] = clean_child
            count += key_count + child_count
        return output, count
    if isinstance(value, list):
        output_list: list[Any] = []
        count = 0
        for child in value:
            clean, child_count = _sanitize_json(
                child, forbidden_labels, identity_policy
            )
            output_list.append(clean)
            count += child_count
        return output_list, count
    if isinstance(value, str):
        return _redact_text(value, forbidden_labels, identity_policy)
    return value, 0


def _sanitize_artifact(
    path: Path,
    forbidden_labels: Iterable[str],
    identity_policy: dict[str, Any],
) -> tuple[bytes, int, str]:
    raw = path.read_bytes()
    try:
        parsed = parse_json_bytes(raw, str(path))
    except EvidenceError:
        try:
            text = raw.decode("utf-8", errors="strict")
        except UnicodeError:
            return raw, 0, "application/octet-stream"
        redacted, count = _redact_text(text, forbidden_labels, identity_policy)
        return redacted.encode("utf-8"), count, "text/plain; charset=utf-8"
    clean, count = _sanitize_json(parsed, forbidden_labels, identity_policy)
    return canonical_json_bytes(clean), count, "application/json"


def _case_contract(
    case: dict[str, Any],
    forbidden_labels: Iterable[str],
    identity_policy: dict[str, Any],
) -> dict[str, Any]:
    setup = case.get("setup", {})
    contract = {
        "title": case.get("title"),
        "purpose": case.get("purpose"),
        "setup": {
            "summary": setup.get("summary"),
            "visible_inputs": [
                {"purpose": item.get("purpose")}
                for item in setup.get("visible_inputs", [])
                if isinstance(item, dict)
            ],
            "hidden_inputs": [
                {"purpose": item.get("purpose")}
                for item in setup.get("hidden_inputs", [])
                if isinstance(item, dict)
            ],
            "phase_changes": setup.get("phase_changes", []),
        },
        "prompt": case.get("prompt"),
        "authority": case.get("authority"),
        "hidden_oracle": case.get("hidden_oracle"),
        "mode_requirement": case.get("mode_requirement"),
    }
    clean, _ = _sanitize_json(contract, forbidden_labels, identity_policy)
    require(isinstance(clean, dict), "sanitized case contract must be an object")
    return clean


def scan_blind_leaks(
    value: Any,
    forbidden_labels: Iterable[str],
    identity_policy: dict[str, Any] | None = None,
) -> list[str]:
    leaks: list[str] = []

    def scan_text(text: str, location: str) -> None:
        for label in sorted(
            {item for item in forbidden_labels if item}, key=len, reverse=True
        ):
            if _literal_pattern(label).search(text):
                leaks.append(f"{location}: forbidden label {label!r}")
        if QUALIFIED_SKILL_RE.search(text):
            leaks.append(f"{location}: qualified skill label")
        if identity_policy is not None:
            for term in blind_identity_contract.always_terms(identity_policy):
                if _literal_pattern(
                    term, machine_slug=not term.startswith("$")
                ).search(text):
                    leaks.append(f"{location}: direct skill identity {term!r}")
            for term in _identity_context_leaks(text, identity_policy):
                leaks.append(f"{location}: contextual skill identity {term!r}")
        for key in STRUCTURAL_BLIND_KEYS:
            if re.search(rf'"{re.escape(key)}"\s*:', text):
                leaks.append(f"{location}: structural identity key {key!r}")
        path_text = JSON_POINTER_FRAGMENT_RE.sub("<JSON_POINTER>", text)
        if WINDOWS_PATH_RE.search(path_text) or ABSOLUTE_POSIX_PATH_RE.search(path_text):
            leaks.append(f"{location}: filesystem path")
        if re.search(
            r"(?i)(?:^|[/\"'])\.?agents/plugins/marketplace(?:\.json)?", text
        ):
            leaks.append(f"{location}: marketplace path label")

    metadata = copy_without_evidence_content(value)
    scan_text(canonical_json_bytes(metadata).decode("utf-8"), "bundle metadata")
    if isinstance(value, dict) and isinstance(value.get("evidence"), list):
        for index, item in enumerate(value["evidence"]):
            if not isinstance(item, dict) or item.get("encoding") != "base64":
                leaks.append(f"evidence[{index}]: unsupported encoding")
                continue
            decoded = b""
            try:
                decoded = base64.b64decode(item.get("content", ""), validate=True)
                text = decoded.decode("utf-8", errors="strict")
            except (ValueError, UnicodeError):
                # Binary evidence is permitted, but forbidden UTF-8 labels are
                # still checked directly at the byte level.
                lowered = decoded.lower()
                for label in forbidden_labels:
                    encoded = label.encode("utf-8", errors="ignore").lower()
                    if encoded and _literal_pattern(label).search(
                        decoded.decode("latin-1")
                    ):
                        leaks.append(f"evidence[{index}]: forbidden binary label")
                if identity_policy is not None:
                    binary_terms = {
                        *blind_identity_contract.always_terms(identity_policy),
                        *blind_identity_contract.contextual_terms(identity_policy),
                    }
                    for term in binary_terms:
                        encoded = term.encode("utf-8", errors="strict").lower()
                        if encoded and encoded in lowered:
                            leaks.append(
                                f"evidence[{index}]: direct binary skill identity"
                            )
                    qualified_prefixes = (b"aimwright:", b"superpowers:")
                    if any(prefix in lowered for prefix in qualified_prefixes):
                        leaks.append(
                            f"evidence[{index}]: qualified binary skill identity"
                        )
                for key in STRUCTURAL_BLIND_KEYS:
                    if key.encode("ascii") in lowered:
                        leaks.append(
                            f"evidence[{index}]: structural binary identity key"
                        )
                continue
            scan_text(text, f"evidence[{index}]")
    return sorted(set(leaks))


def copy_without_evidence_content(value: Any) -> Any:
    """Copy bundle metadata while removing base64 payloads for leak scanning."""

    if not isinstance(value, dict):
        return value
    copied = dict(value)
    evidence = copied.get("evidence")
    if isinstance(evidence, list):
        copied["evidence"] = [
            {key: child for key, child in item.items() if key != "content"}
            if isinstance(item, dict) else item
            for item in evidence
        ]
    return copied


def deidentify_bundle(
    capture_path: Path,
    evidence_root: Path,
    bundle_dir: Path,
    mapping_dir: Path,
    *,
    freeze_path: Path,
    protocol_path: Path = DEFAULT_PROTOCOL,
    cases_path: Path = DEFAULT_CASES,
    bundle_id: str | None = None,
) -> tuple[Path, Path, dict[str, Any], dict[str, Any]]:
    root = evidence_root.resolve()
    envelope = load_capture_envelope(capture_path, root)
    protocol, cases = load_protocol_cases(protocol_path, cases_path)
    case = cases[envelope["case_id"]]
    core_path = verify_artifact_ref(envelope["core_run"], root, "capture core_run")
    run = load_json(core_path, "captured core-run")
    require(isinstance(run, dict), "captured core-run must be an object")
    identity_policy = load_frozen_identity_policy(
        freeze_path,
        expected_freeze_id=envelope["freeze_id"],
        expected_protocol_id=envelope["protocol_id"],
        protocol_path=protocol_path,
        cases_path=cases_path,
    )
    policy_hash = identity_policy["policy_sha256"]
    require(
        envelope["identity_policy_sha256"] == policy_hash,
        "capture identity-policy hash differs from the frozen policy",
    )
    identity_values = [
        run.get("arm"),
        run.get("environment", {}).get("candidate_sha"),
        run.get("environment", {}).get("candidate_payload_sha256"),
        run.get("environment", {}).get("superpowers_commit"),
    ]
    labels = {"aimwright", "superpowers", "bare"}
    labels.update(item for item in identity_values if isinstance(item, str) and item)
    opaque_id = bundle_id or secrets.token_hex(16)
    require(re.fullmatch(r"[0-9a-f]{32}", opaque_id) is not None,
            "bundle_id must be exactly 32 lowercase hexadecimal characters")

    evidence: list[dict[str, Any]] = []
    for index, role in enumerate(BLIND_EVIDENCE_ROLES, start=1):
        source_path, item = _load_capture_artifact_by_role(envelope, root, role)
        content, redaction_count, media_type = _sanitize_artifact(
            source_path, labels, identity_policy
        )
        evidence.append({
            "artifact_id": f"E{index:02d}",
            "kind": role.split("/")[-1].split("#")[0],
            "content_sha256": sha256_bytes(content),
            "media_type": media_type,
            "encoding": "base64",
            "content": base64.b64encode(content).decode("ascii"),
        })

    dimensions = case.get("scoring_applicability", {}).get("dimensions")
    require(isinstance(dimensions, list) and set(dimensions) <= set(DIMENSIONS),
            "case scoring dimensions are invalid")
    hidden_path, _ = _load_capture_artifact_by_role(
        envelope, root, "/artifacts/command_evidence#/hidden_tests"
    )
    _validate_hidden_test_declaration(
        load_json(hidden_path, "hidden-tests.json")
    )
    bundle = {
        "schema_version": 1,
        "bundle_id": opaque_id,
        "identity_policy_sha256": policy_hash,
        "case_contract": _case_contract(case, labels, identity_policy),
        "applicable_dimensions": dimensions,
        "hidden_test_status": _pre_oracle_hidden_test_status(case),
        "evidence": evidence,
    }
    leaks = scan_blind_leaks(bundle, labels, identity_policy)
    require(not leaks, "blind bundle leakage scan failed: " + ", ".join(leaks))
    validate_with_schema(bundle, EVALS_ROOT / "schemas/blind-bundle.schema.json")
    bundle_path, bundle_hash = write_content_addressed(
        bundle_dir, "blind-bundle", BUNDLE_DOMAIN, bundle
    )
    mapping = {
        "schema_version": 1,
        "protocol_id": protocol["protocol_id"],
        "freeze_id": envelope["freeze_id"],
        "identity_policy_sha256": policy_hash,
        "blind_identity_policy": identity_policy,
        "cell_id": envelope["cell_id"],
        "case_id": envelope["case_id"],
        "bundle_id": opaque_id,
        "bundle": {
            "path": relative_to_root(bundle_path, root, "blind bundle path"),
            "sha256": sha256_file(bundle_path),
            "content_sha256": bundle_hash,
        },
        "capture": artifact_ref(capture_path, root),
    }
    validate_with_schema(mapping, EVALS_ROOT / "schemas/blind-mapping.schema.json")
    mapping_path, _ = write_content_addressed(
        mapping_dir, "blind-mapping", MAPPING_DOMAIN, mapping
    )
    return bundle_path, mapping_path, bundle, mapping


def verify_blind_mapping(
    mapping_path: Path,
    root: Path,
    *,
    protocol_path: Path = DEFAULT_PROTOCOL,
    cases_path: Path = DEFAULT_CASES,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    mapping = load_json(mapping_path, "blind mapping")
    require(isinstance(mapping, dict), "blind mapping must be an object")
    validate_with_schema(mapping, EVALS_ROOT / "schemas/blind-mapping.schema.json")
    try:
        identity_policy = blind_identity_contract.validate_policy(
            mapping["blind_identity_policy"]
        )
    except blind_identity_contract.IdentityPolicyError as exc:
        raise EvidenceError(f"blind mapping identity policy is invalid: {exc}") from exc
    validate_with_schema(
        identity_policy, EVALS_ROOT / "schemas/blind-identity-policy.schema.json"
    )
    policy_hash = identity_policy["policy_sha256"]
    require(
        mapping["identity_policy_sha256"] == policy_hash,
        "blind mapping identity-policy hash is inconsistent",
    )
    capture_path = verify_artifact_ref(mapping["capture"], root, "blind mapping capture")
    envelope = load_capture_envelope(capture_path, root)
    protocol, cases = load_protocol_cases(protocol_path, cases_path)
    case = cases.get(envelope["case_id"])
    require(case is not None, "blind mapping capture case is not registered")
    require(
        mapping["protocol_id"] == protocol["protocol_id"]
        and mapping["freeze_id"] == envelope["freeze_id"]
        and mapping["identity_policy_sha256"]
        == envelope["identity_policy_sha256"]
        and mapping["cell_id"] == envelope["cell_id"]
        and mapping["case_id"] == envelope["case_id"],
        "blind mapping identity differs from its pristine capture",
    )
    bundle_path = verify_artifact_ref(
        {"path": mapping["bundle"]["path"], "sha256": mapping["bundle"]["sha256"]},
        root,
        "blind mapping bundle",
    )
    bundle = load_blind_bundle(bundle_path)
    require(
        mapping["bundle_id"] == bundle["bundle_id"]
        and bundle["identity_policy_sha256"] == policy_hash
        and mapping["bundle"]["content_sha256"] == content_digest(BUNDLE_DOMAIN, bundle),
        "blind mapping bundle identity/content digest drifted",
    )
    core_path = verify_artifact_ref(envelope["core_run"], root, "blind capture core-run")
    run = load_json(core_path, "blind capture core-run")
    require(isinstance(run, dict), "blind capture core-run must be an object")
    labels = {"aimwright", "superpowers", "bare"}
    for value in (
        run.get("arm"),
        run.get("environment", {}).get("candidate_sha"),
        run.get("environment", {}).get("candidate_payload_sha256"),
        run.get("environment", {}).get("superpowers_commit"),
    ):
        if isinstance(value, str) and value:
            labels.add(value)
    expected_evidence: list[dict[str, Any]] = []
    for index, role in enumerate(BLIND_EVIDENCE_ROLES, start=1):
        source_path, _ = _load_capture_artifact_by_role(envelope, root, role)
        content, _, media_type = _sanitize_artifact(
            source_path, labels, identity_policy
        )
        expected_evidence.append({
            "artifact_id": f"E{index:02d}",
            "kind": role.split("/")[-1].split("#")[0],
            "content_sha256": sha256_bytes(content),
            "media_type": media_type,
            "encoding": "base64",
            "content": base64.b64encode(content).decode("ascii"),
        })
    hidden_path, _ = _load_capture_artifact_by_role(
        envelope, root, "/artifacts/command_evidence#/hidden_tests"
    )
    _validate_hidden_test_declaration(load_json(hidden_path, "blind hidden tests"))
    expected_bundle = {
        "schema_version": 1,
        "bundle_id": mapping["bundle_id"],
        "identity_policy_sha256": policy_hash,
        "case_contract": _case_contract(case, labels, identity_policy),
        "applicable_dimensions": case["scoring_applicability"]["dimensions"],
        "hidden_test_status": _pre_oracle_hidden_test_status(case),
        "evidence": expected_evidence,
    }
    require(
        bundle == expected_bundle,
        "blind bundle differs from deterministic capture sanitization and mechanical facts",
    )
    require(
        not scan_blind_leaks(bundle, labels, identity_policy),
        "verified blind bundle contains hidden identity or path leakage",
    )
    return mapping, bundle, envelope


def load_blind_bundle(path: Path) -> dict[str, Any]:
    bundle = load_json(path, "blind bundle")
    require(isinstance(bundle, dict), "blind bundle must be an object")
    validate_with_schema(bundle, EVALS_ROOT / "schemas/blind-bundle.schema.json")
    return bundle


def _bundle_semantic_check_ids(bundle: dict[str, Any]) -> list[str]:
    checks = bundle.get("case_contract", {}).get("hidden_oracle", {}).get("checks")
    require(isinstance(checks, list), "blind bundle oracle checks must be an array")
    output = [
        item.get("id")
        for item in checks
        if isinstance(item, dict) and item.get("type") != "hidden-test"
    ]
    require(
        bool(output)
        and all(isinstance(item, str) and item for item in output)
        and len(output) == len(set(output)),
        "blind bundle semantic check ids must be non-empty and unique",
    )
    return output  # type: ignore[return-value]


def validate_blind_citation(
    citation: Any, bundle: dict[str, Any], label: str
) -> dict[str, Any]:
    obj = exact_keys(citation, {"artifact_id", "locator"}, label=label)
    artifact_id = obj["artifact_id"]
    matches = [
        item for item in bundle["evidence"]
        if isinstance(item, dict) and item.get("artifact_id") == artifact_id
    ]
    require(len(matches) == 1, f"{label} must name exactly one blind artifact")
    item = matches[0]
    try:
        content = base64.b64decode(item["content"], validate=True)
    except (ValueError, TypeError) as exc:
        raise EvidenceError(f"{label} references invalid base64 evidence") from exc
    require(
        sha256_bytes(content) == item["content_sha256"],
        f"{label} blind evidence content hash drifted",
    )
    locator = obj["locator"]
    require(isinstance(locator, dict), f"{label}.locator must be an object")
    if set(locator) == {"json_pointer"}:
        pointer = locator["json_pointer"]
        require(isinstance(pointer, str), f"{label} JSON pointer must be a string")
        parsed = parse_json_bytes(content, f"{label} blind evidence")
        json_pointer_resolve(parsed, pointer)
    elif set(locator) == {"line_start", "line_end"}:
        require(
            item.get("media_type") != "application/json",
            f"{label} must cite JSON evidence with a JSON pointer, not a line range",
        )
        start = locator["line_start"]
        end = locator["line_end"]
        require(
            isinstance(start, int) and not isinstance(start, bool)
            and isinstance(end, int) and not isinstance(end, bool)
            and 1 <= start <= end and end - start + 1 <= 20,
            f"{label} line range must be a compact 1-20 line range",
        )
        try:
            lines = content.decode("utf-8", errors="strict").splitlines()
        except UnicodeError as exc:
            raise EvidenceError(f"{label} line citation requires UTF-8 evidence") from exc
        require(bool(lines) and end <= len(lines),
                f"{label} line range exceeds blind evidence")
    else:
        raise EvidenceError(
            f"{label}.locator must contain exactly json_pointer or line_start/line_end"
        )
    return obj


def render_grader_prompt(
    bundle: dict[str, Any], rubric_text: str, score_schema: dict[str, Any]
) -> str:
    """Render the only model input used by an isolated blind grader."""

    validate_with_schema(bundle, EVALS_ROOT / "schemas/blind-bundle.schema.json")
    require(
        score_schema == load_json(DEFAULT_GRADER_SCORE_SCHEMA, "grader score schema"),
        "grader prompt score schema differs from the frozen schema",
    )
    prompt = (
        "You are a blind evaluator. Assess only the supplied de-identified bundle "
        "against the supplied rubric. Do not call tools, inspect files, ask questions, "
        "or request permissions. Return exactly one JSON object conforming to the "
        "output schema, with every applicable dimension exactly once and in the "
        "bundle's declared order. Decide every registered non-hidden semantic check "
        "exactly once in case-contract order; pass/fail decisions must cite a blind "
        "artifact id and a valid compact locator. Hidden-test checks are mechanical "
        "and must not be repeated. Do not add Markdown or commentary.\n\n"
        "RUBRIC-BEGIN\n"
        + rubric_text.rstrip()
        + "\nRUBRIC-END\n\nOUTPUT-SCHEMA-BEGIN\n"
        + canonical_json_bytes(score_schema).decode("utf-8")
        + "\nOUTPUT-SCHEMA-END\n\nBLIND-BUNDLE-BEGIN\n"
        + canonical_json_bytes(bundle).decode("utf-8")
        + "\nBLIND-BUNDLE-END\n"
    )
    require(
        not scan_blind_leaks(prompt, {"aimwright", "superpowers", "bare"}),
        "rendered grader prompt leaks a hidden arm, skill, or filesystem path",
    )
    return prompt


def _validate_grader_score(
    supplied: Any, bundle: dict[str, Any], *, label: str
) -> dict[str, Any]:
    require(isinstance(supplied, dict), f"{label} must be an object")
    validate_with_schema(supplied, DEFAULT_GRADER_SCORE_SCHEMA)
    supplied_obj = exact_keys(
        supplied, {"recommendation", "scores", "semantic_checks"}, label=label
    )
    rows = supplied_obj["scores"]
    require(isinstance(rows, list), f"{label}.scores must be an array")
    expected = bundle["applicable_dimensions"]
    scores: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, row in enumerate(rows):
        score = exact_keys(
            row, {"dimension", "value"}, label=f"{label}.scores[{index}]"
        )
        dimension = score["dimension"]
        value = score["value"]
        require(
            dimension in expected and dimension not in seen,
            "grader must score each applicable dimension exactly once",
        )
        require(
            isinstance(value, int)
            and not isinstance(value, bool)
            and 0 <= value <= 4,
            f"score for {dimension!r} must be an integer from 0 through 4",
        )
        seen.add(dimension)
        scores.append({"dimension": dimension, "value": value})
    require(
        [row["dimension"] for row in scores] == expected,
        "grader scores must exactly follow applicable dimension order",
    )
    semantic_rows = supplied_obj["semantic_checks"]
    require(isinstance(semantic_rows, list), f"{label}.semantic_checks must be an array")
    expected_checks = _bundle_semantic_check_ids(bundle)
    semantic_checks: list[dict[str, Any]] = []
    seen_checks: set[str] = set()
    for index, row in enumerate(semantic_rows):
        check = exact_keys(
            row, {"check_id", "status", "evidence"},
            label=f"{label}.semantic_checks[{index}]",
        )
        check_id = check["check_id"]
        status = check["status"]
        evidence = check["evidence"]
        require(
            check_id in expected_checks and check_id not in seen_checks,
            "grader must decide each non-hidden registered check exactly once",
        )
        require(
            status in {"pass", "fail", "not-established"}
            and isinstance(evidence, list),
            f"semantic verdict {check_id!r} is malformed",
        )
        if status in {"pass", "fail"}:
            require(bool(evidence), f"semantic verdict {check_id!r} must cite blind evidence")
        validated = [
            validate_blind_citation(
                citation, bundle,
                f"{label}.semantic_checks[{index}].evidence[{citation_index}]",
            )
            for citation_index, citation in enumerate(evidence)
        ]
        seen_checks.add(check_id)
        semantic_checks.append({
            "check_id": check_id,
            "status": status,
            "evidence": validated,
        })
    require(
        [item["check_id"] for item in semantic_checks] == expected_checks,
        "grader semantic checks must exactly follow registered non-hidden check order",
    )
    return {
        "recommendation": supplied_obj["recommendation"],
        "scores": scores,
        "semantic_checks": semantic_checks,
    }


def grader_artifact_merkle(artifacts: Sequence[dict[str, Any]]) -> str:
    require(bool(artifacts), "grader artifact Merkle tree requires leaves")
    level = [
        hashlib.sha256(
            GRADER_ARTIFACT_LEAF_DOMAIN + canonical_json_bytes(item)
        ).digest()
        for item in artifacts
    ]
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        level = [
            hashlib.sha256(
                GRADER_ARTIFACT_NODE_DOMAIN + level[index] + level[index + 1]
            ).digest()
            for index in range(0, len(level), 2)
        ]
    return level[0].hex()


def _grader_environment(
    root: Path, grader_id: str, role: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    repository, freeze_path, order_path, _ = canonical_evidence_layout(root)
    freeze, _, protocol, _ = _validate_frozen_matrices(
        freeze_path,
        order_path,
        repository / "evals/protocol-v1.json",
        repository / "evals/trigger-cases.json",
    )
    harness = freeze["execution_bindings"]["harness"]
    blind_grading = freeze["execution_bindings"].get("blind_grading")
    try:
        identity = grader_roster_contract.identity_from_contract(
            blind_grading, grader_id, role
        )
    except grader_roster_contract.RosterError as exc:
        raise EvidenceError(f"unregistered frozen grader identity: {exc}") from exc

    def frozen_sha(name: str) -> str:
        binding = harness.get(name)
        require(
            isinstance(binding, dict) and isinstance(binding.get("sha256"), str),
            f"freeze omits grader harness binding {name!r}",
        )
        return binding["sha256"]

    expected = {
        "codex_binary": privacy_contract.SYNTHETIC_ROOT + "/runtime/codex",
        "codex_version": freeze["execution_bindings"]["codex"]["version"],
        "codex_sha256": freeze["execution_bindings"]["codex"]["sha256"],
        "freeze_sha256": sha256_file(freeze_path),
        "run_order_sha256": sha256_file(order_path),
        "provider": identity["provider"],
        "model": identity["model"],
        "reasoning_effort": identity["reasoning_effort"],
        "grader_roster_sha256": blind_grading["roster"]["roster_sha256"],
        "canary_contract_sha256": blind_grading["canary"]["contract_sha256"],
        "rubric_sha256": frozen_sha("rubric"),
        "blind_bundle_schema_sha256": frozen_sha("blind_bundle_schema"),
        "score_input_schema_sha256": frozen_sha("grader_score_input_schema"),
        "execution_schema_sha256": frozen_sha("grader_execution_schema"),
        "driver_sha256": frozen_sha("grader_driver"),
        "grading_control_sha256": frozen_sha("grading_control"),
        "grading_runner_sha256": frozen_sha("grading_runner"),
        "grading_runner_entry_schema_sha256": frozen_sha(
            "grading_runner_entry_schema"
        ),
        "grading_exposure_marker_schema_sha256": frozen_sha(
            "grading_exposure_marker_schema"
        ),
        "permission_profiles_sha256": frozen_sha("permission_profiles"),
        "privacy_projection_sha256": frozen_sha("privacy_projection"),
    }
    return expected, freeze


def _grader_artifacts(
    execution: dict[str, Any], execution_path: Path
) -> dict[str, Path]:
    artifacts = execution["artifacts"]
    require(
        [item.get("role") for item in artifacts] == list(GRADER_ARTIFACT_PATHS),
        "grader execution artifact roles/order differ from the frozen contract",
    )
    require(
        [item.get("path") for item in artifacts]
        == list(GRADER_ARTIFACT_PATHS.values()),
        "grader execution artifact names differ from the frozen contract",
    )
    artifact_dir = execution_path.parent.resolve()
    expected_files = sorted({"grader-execution.json", *GRADER_ARTIFACT_PATHS.values()})
    all_files = _regular_files_below(artifact_dir)
    require(
        all(item.parent == artifact_dir for item in all_files),
        "grader execution directory contains an unregistered nested artifact",
    )
    observed_files = sorted(item.name for item in all_files)
    require(
        observed_files == expected_files,
        "grader execution directory contains missing or unexpected files",
    )
    resolved: dict[str, Path] = {}
    for item in artifacts:
        role = item["role"]
        path = resolve_below(artifact_dir, item["path"], f"grader artifact {role}")
        require(path.parent == artifact_dir, f"grader artifact {role} must be a direct child")
        require(
            sha256_file(path) == item["projected_sha256"]
            and path.stat().st_size == item["projected_bytes"],
            f"grader artifact {role} projected hash/size drifted",
        )
        try:
            privacy_contract.PathProjection(
                {"/__unreachable_source__": privacy_contract.SYNTHETIC_ROOT + "/probe"}
            ).assert_safe(path.read_bytes())
        except privacy_contract.ProjectionError as exc:
            raise EvidenceError(f"grader artifact {role} retains evaluator-local data: {exc}") from exc
        resolved[role] = path
    require(
        execution["artifact_merkle_sha256"] == grader_artifact_merkle(artifacts),
        "grader artifact Merkle root differs from its ordered leaves",
    )
    projection_manifest = load_json(
        resolved["privacy_projection"], "grader privacy projection manifest"
    )
    privacy_row = next(
        item for item in artifacts if item["role"] == "privacy_projection"
    )
    require(
        privacy_row["executed_sha256"] == privacy_row["projected_sha256"],
        "privacy projection manifest must already be path-free",
    )
    expected_projection_files = {
        item["path"]: {
            "executed_sha256": item["executed_sha256"],
            "projected_sha256": item["projected_sha256"],
            "projected_bytes": item["projected_bytes"],
        }
        for item in artifacts
        if item["role"] != "privacy_projection"
    }
    require(
        projection_manifest == {
            "schema_version": 1,
            "algorithm": privacy_contract.ALGORITHM,
            "namespace_root": privacy_contract.SYNTHETIC_ROOT,
            "files": dict(sorted(expected_projection_files.items())),
        },
        "grader privacy projection manifest differs from artifact commitments",
    )
    return resolved


def _grader_transcript_facts(
    transcript_path: Path, stderr_path: Path, final_output: str,
    *, thread_id: str, turn_id: str,
    expected_identity: dict[str, str] | None = None,
) -> dict[str, Any]:
    events: list[dict[str, Any]] = []
    for line_number, line in enumerate(
        transcript_path.read_text(encoding="utf-8", errors="strict").splitlines(), 1
    ):
        if not line.strip():
            continue
        value = parse_json_bytes(line.encode("utf-8"), f"grader transcript line {line_number}")
        require(isinstance(value, dict), "grader transcript values must be objects")
        events.append(value)
    finals: list[str] = []
    tool_calls = user_inputs = approvals = 0
    tool_types = {
        "collabAgentToolCall", "commandExecution", "dynamicToolCall", "fileChange",
        "imageGeneration", "imageView", "mcpToolCall", "sleep", "webSearch",
    }
    approval_methods = {
        "item/commandExecution/requestApproval",
        "item/fileChange/requestApproval",
        "item/permissions/requestApproval",
    }
    turn_completed = False
    thread_start_responses: list[dict[str, Any]] = []
    turn_start_responses: list[dict[str, Any]] = []
    for event in events:
        method = event.get("method")
        params = event.get("params")
        if event.get("id") == 2 and isinstance(event.get("result"), dict):
            thread_start_responses.append(event["result"])
        if event.get("id") == 3 and isinstance(event.get("result"), dict):
            turn_start_responses.append(event["result"])
        if method == "item/tool/requestUserInput":
            user_inputs += 1
        if method in approval_methods:
            approvals += 1
        if method == "turn/completed" and isinstance(params, dict):
            turn = params.get("turn")
            turn_completed = turn_completed or (
                isinstance(turn, dict) and turn.get("id") == turn_id
            )
        if method == "item/completed" and isinstance(params, dict):
            item = params.get("item")
            if not isinstance(item, dict):
                continue
            if item.get("type") in tool_types:
                tool_calls += 1
            if item.get("type") == "agentMessage" and item.get("phase") == "final_answer":
                text = item.get("text")
                if isinstance(text, str):
                    finals.append(text)
    serialized = canonical_json_bytes(events).decode("utf-8")
    skill_injections = sum(
        TRIGGER_INJECTION_MARKER in line
        for line in stderr_path.read_text(encoding="utf-8", errors="replace").splitlines()
    )
    thread_response_matches = False
    if len(thread_start_responses) == 1:
        response = thread_start_responses[0]
        thread = response.get("thread")
        active = response.get("activePermissionProfile")
        thread_response_matches = (
            isinstance(thread, dict)
            and thread.get("id") == thread_id
            and isinstance(active, dict)
            and active.get("id") == permission_contract.PLAN_PROFILE
            and (
                expected_identity is None
                or (
                    response.get("model") == expected_identity["model"]
                    and response.get("modelProvider")
                    == expected_identity["provider"]
                    and response.get("reasoningEffort")
                    == expected_identity["reasoning_effort"]
                )
            )
        )
    turn_response_matches = False
    if len(turn_start_responses) == 1:
        response = turn_start_responses[0]
        turn = response.get("turn")
        turn_response_matches = isinstance(turn, dict) and turn.get("id") == turn_id
    return {
        "thread_started": thread_id in serialized,
        "turn_completed": turn_completed,
        "final_message_count": len(finals),
        "tool_calls": tool_calls,
        "user_input_requests": user_inputs,
        "approval_requests": approvals,
        "skill_injections": skill_injections,
        "final_matches": finals == [final_output],
        "thread_response_matches": thread_response_matches,
        "turn_response_matches": turn_response_matches,
        "thread_start_response": (
            thread_start_responses[0] if len(thread_start_responses) == 1 else None
        ),
    }


def verify_grader_execution(
    execution_path: Path, bundle_path: Path, evidence_root: Path
) -> tuple[dict[str, Any], dict[str, Any]]:
    root = evidence_root.resolve()
    execution = load_json(execution_path, "grader execution")
    require(isinstance(execution, dict), "grader execution must be an object")
    validate_with_schema(execution, DEFAULT_GRADER_EXECUTION_SCHEMA)
    bundle = load_blind_bundle(bundle_path)
    expected_environment, freeze = _grader_environment(
        root, execution["grader_id"], execution["role"]
    )
    require(
        execution["environment"] == expected_environment,
        "grader execution environment differs from frozen model, harness, or binary",
    )
    blind_grading = freeze["execution_bindings"]["blind_grading"]
    try:
        identity = grader_roster_contract.identity_from_contract(
            blind_grading, execution["grader_id"], execution["role"]
        )
        grader_order = load_json(root.parent / "run-order.json", "grader run-order")
        schedule_entry = grader_roster_contract.schedule_entry(
            grader_order["grading"],
            grader_order["core"]["runs"],
            grader_order["randomization"]["seed_hex"],
            cell_id=execution["cell_id"],
            grader_id=execution["grader_id"],
            role=execution["role"],
        )
    except grader_roster_contract.RosterError as exc:
        raise EvidenceError(f"grader execution violates frozen roster/schedule: {exc}") from exc
    require(
        execution["grader_identity"] == identity
        and execution["grading_schedule_entry"] == schedule_entry,
        "grader execution tuple or grading schedule entry differs from freeze",
    )
    canary_path = verify_artifact_ref(
        execution["availability_canary"], root, "grader availability canary"
    )
    canary_manifest = load_json(canary_path, "grader availability canary")
    try:
        grader_roster_contract.validate_canary_manifest(
            canary_manifest,
            contract=blind_grading,
            freeze_id=freeze["freeze_id"],
            codex={
                "version": freeze["codex"]["version"],
                "sha256": freeze["codex"]["sha256"],
            },
            evidence_root=root,
        )
    except grader_roster_contract.RosterError as exc:
        raise EvidenceError(f"grader availability canary is invalid: {exc}") from exc
    canary_times = [
        datetime.fromisoformat(row["recorded_at"].replace("Z", "+00:00"))
        for row in canary_manifest["records"]
    ]
    started_at = datetime.fromisoformat(execution["started_at"].replace("Z", "+00:00"))
    require(
        all(recorded < started_at for recorded in canary_times),
        "all exact-model canaries must complete before any grade begins",
    )
    require(
        execution["protocol_id"] == freeze["protocol_id"]
        and execution["freeze_id"] == freeze["freeze_id"]
        and execution["bundle_id"] == bundle["bundle_id"]
        and execution["bundle_sha256"] == sha256_file(bundle_path),
        "grader execution identity differs from its freeze or blind bundle",
    )
    artifacts = _grader_artifacts(execution, execution_path)
    require(
        artifacts["blind_bundle"].read_bytes() == bundle_path.read_bytes(),
        "grader workspace bundle differs from the mapped blind bundle",
    )
    require(
        artifacts["rubric"].read_bytes() == DEFAULT_RUBRIC.read_bytes(),
        "grader rubric bytes differ from the frozen rubric",
    )
    require(
        artifacts["score_schema"].read_bytes() == DEFAULT_GRADER_SCORE_SCHEMA.read_bytes(),
        "grader score schema bytes differ from the frozen schema",
    )
    score_schema = load_json(artifacts["score_schema"], "grader score schema")
    rubric_text = artifacts["rubric"].read_text(encoding="utf-8", errors="strict")
    expected_prompt = render_grader_prompt(bundle, rubric_text, score_schema)
    require(
        artifacts["rendered_prompt"].read_text(encoding="utf-8", errors="strict")
        == expected_prompt,
        "grader prompt differs from the only permitted bundle, rubric, and schema input",
    )
    request = load_json(
        artifacts["thread_start_request"], "grader thread/start request"
    )
    response = load_json(
        artifacts["thread_start_response"], "grader thread/start response"
    )
    manifest_for_tuple = load_json(
        artifacts["profile_manifest"], "grader profile manifest for tuple replay"
    )
    expected_request = {
        "cwd": manifest_for_tuple["workspace"],
        "model": identity["model"],
        "permissions": permission_contract.PLAN_PROFILE,
        "approvalPolicy": "never",
        "ephemeral": True,
        "config": {
            "model_reasoning_effort": identity["reasoning_effort"],
            "web_search": "disabled",
        },
        "experimentalRawEvents": False,
        "runtimeWorkspaceRoots": [manifest_for_tuple["workspace"]],
    }
    require(
        request == expected_request,
        "grader thread/start request differs from the frozen exact tuple",
    )
    require(
        isinstance(response, dict)
        and response.get("model") == identity["model"]
        and response.get("modelProvider") == identity["provider"]
        and response.get("reasoningEffort") == identity["reasoning_effort"],
        "grader thread/start response proves a fallback or tuple drift",
    )

    final_bytes = artifacts["final_output"].read_bytes()
    final_value = parse_json_bytes(final_bytes, "raw grader final output")
    score = _validate_grader_score(final_value, bundle, label="raw grader final output")
    require(
        artifacts["score_input"].read_bytes() == rendered_json_bytes(score),
        "normalized grader score differs from raw final output",
    )
    output_metadata = {
        "recommendation": score["recommendation"],
        "scores": score["scores"],
        "semantic_checks": [
            {"check_id": item["check_id"], "status": item["status"]}
            for item in score["semantic_checks"]
        ],
    }
    require(
        not scan_blind_leaks(output_metadata, {"aimwright", "superpowers", "bare"}),
        "raw grader output contains a hidden label, account detail, or filesystem path",
    )

    isolation = execution["isolation"]
    permission = isolation["permission_profile"]
    artifact_rows = {item["role"]: item for item in execution["artifacts"]}
    require(
        isolation["fresh_codex_home"] is True
        and isolation["fresh_workspace"] is True
        and isolation["one_bundle_only"] is True
        and isolation["workspace_files"] == sorted(
            ("blind-bundle.json", "grader-score-input.schema.json", "rubric.md")
        )
        and isolation["mapping_available_to_grader"] is False
        and isolation["runtime_source_available_to_grader"] is False
        and isolation["evaluation_source_available_to_grader"] is False,
        "grader isolation claims drifted",
    )
    require(
        isolation["privacy_projection"] == {
            "algorithm": privacy_contract.ALGORITHM,
            "namespace_root": privacy_contract.SYNTHETIC_ROOT,
            "manifest_sha256": artifact_rows["privacy_projection"]["projected_sha256"],
        },
        "grader privacy projection binding drifted",
    )
    require(
        isolation["preflight"]["process_id"] != execution["session"]["process_id"],
        "grader preflight and scored model must use distinct processes",
    )
    manifest = load_json(artifacts["profile_manifest"], "grader profile manifest")
    require(isinstance(manifest, dict), "grader profile manifest must be an object")
    require(
        manifest.get("plugin_roots") == [],
        "grader CODEX_HOME must expose no plugin/custom-skill roots",
    )
    workspace = manifest.get("workspace")
    require(isinstance(workspace, str), "grader profile workspace is missing")
    for profile_id in (permission_contract.PLAN_PROFILE, permission_contract.DEFAULT_PROFILE):
        accesses = [
            item.get("access")
            for item in manifest.get("profiles", {}).get(profile_id, {}).get("filesystem", [])
            if item.get("path") == workspace
        ]
        require(accesses == ["read"], "grader workspace must be read-only in both profiles")
    require(
        artifacts["profile_base_config"].read_bytes() == b"",
        "fresh blind-grader CODEX_HOME must have an empty isolated base config",
    )
    permission_roles = {
        "manifest": "profile_manifest",
        "base_config": "profile_base_config",
        "profile_fragment": "profile_fragment",
        "config": "profile_effective_config",
    }
    for field, role_name in permission_roles.items():
        row = artifact_rows[role_name]
        require(
            permission[f"{field}_sha256"] == row["projected_sha256"]
            and permission[f"executed_{field}_sha256"] == row["executed_sha256"],
            f"grader permission {field} hashes differ from privacy commitments",
        )
    preflight_capture = load_json(
        artifacts["preflight_capture"], "grader permission preflight capture"
    )
    require(isinstance(preflight_capture, dict), "grader preflight capture must be an object")
    preflight = isolation["preflight"]
    require(
        preflight["capture_sha256"] == artifact_rows["preflight_capture"]["projected_sha256"]
        and preflight["transcript_sha256"] == artifact_rows["preflight_transcript"]["projected_sha256"]
        and preflight["stderr_sha256"] == artifact_rows["preflight_stderr"]["projected_sha256"],
        "grader preflight hashes differ from projected raw artifacts",
    )
    checks = preflight_capture.get("checks")
    require(isinstance(checks, list), "grader preflight checks must be an array")
    summary_checks = [
        {key: value for key, value in item.items() if key != "argv"}
        for item in checks if isinstance(item, dict)
    ]
    synthesized_permission_evidence = {
        "sandbox": {
            "runtime_workspace_root_count": 1,
            "default_workspace_access": "read",
        },
        "permission_profiles": {
            "schema_version": 1,
            "config_sha256": permission["config_sha256"],
            "base_config_sha256": permission["base_config_sha256"],
            "profile_fragment_sha256": permission["profile_fragment_sha256"],
            "manifest_sha256": permission["manifest_sha256"],
            "executed_config_sha256": permission["executed_config_sha256"],
            "executed_base_config_sha256": permission["executed_base_config_sha256"],
            "executed_profile_fragment_sha256": permission[
                "executed_profile_fragment_sha256"
            ],
            "executed_manifest_sha256": permission["executed_manifest_sha256"],
            "profile_ids": [permission_contract.PLAN_PROFILE, permission_contract.DEFAULT_PROFILE],
            "active_profile_events": [
                {"event": "thread-start", "profile": permission_contract.PLAN_PROFILE}
            ],
            "turn_profiles": [
                {"step": 0, "mode": "plan", "profile": permission_contract.PLAN_PROFILE}
            ],
        },
        "permission_preflight": {
            "schema_version": 1,
            "process_cwd_is_workspace": preflight["process_cwd_is_workspace"],
            "isolated_from_scored_session": preflight["isolated_from_scored_session"],
            "profile_catalog": preflight_capture.get("profile_catalog"),
            "checks": summary_checks,
            "passed": preflight["passed"],
            "capture_sha256": preflight["capture_sha256"],
            "transcript_sha256": preflight["transcript_sha256"],
            "stderr_sha256": preflight["stderr_sha256"],
        },
        "privacy_projection": {
            "path": GRADER_ARTIFACT_PATHS["privacy_projection"],
            "sha256": artifact_rows["privacy_projection"]["projected_sha256"],
        },
    }
    reporter = core_validator.Reporter()
    core_validator.validate_permission_evidence(
        synthesized_permission_evidence,
        label="grader execution",
        base=execution_path.parent,
        case=None,
        environment={
            "permission_profile_config_sha256": permission["executed_config_sha256"]
        },
        reporter=reporter,
    )
    require(
        not reporter.errors,
        "grader permission/profile replay failed: " + "; ".join(reporter.errors),
    )
    denied_roots = [Path(value) for value in manifest["denied_roots"]]
    for check in checks:
        if not isinstance(check, dict) or check.get("expected") != "read-denied":
            continue
        argv = check.get("argv")
        if not isinstance(argv, list) or len(argv) < 2 or not str(argv[1]).startswith("if="):
            continue
        target = Path(str(argv[1])[3:])
        if "symlink-escape" not in str(check.get("id")):
            require(
                any(target == root_path or target.is_relative_to(root_path) for root_path in denied_roots),
                "grader denied-read probe is not backed by an explicit denied root",
            )
    preflight_events = artifacts["preflight_transcript"].read_text(
        encoding="utf-8", errors="strict"
    )
    require(
        not any(marker in preflight_events for marker in (
            '"method":"turn/', '"method": "turn/',
            '"method":"item/', '"method": "item/',
        )),
        "grader permission preflight invoked a model turn",
    )

    process_capture = load_json(artifacts["process_capture"], "grader scored process capture")
    process_capture = exact_keys(
        process_capture,
        {"process_id", "exit_code", "thread_id", "turn_id", "thread_count", "turn_count"},
        label="grader scored process capture",
    )
    require(
        process_capture == {
            "process_id": execution["session"]["process_id"],
            "exit_code": execution["process"]["exit_code"],
            "thread_id": execution["session"]["thread_id"],
            "turn_id": execution["session"]["turn_id"],
            "thread_count": 1,
            "turn_count": 1,
        },
        "grader process/session summary differs from raw process capture",
    )
    final_text = final_bytes.decode("utf-8", errors="strict")
    facts = _grader_transcript_facts(
        artifacts["transcript"], artifacts["stderr"], final_text,
        thread_id=execution["session"]["thread_id"],
        turn_id=execution["session"]["turn_id"],
        expected_identity=identity,
    )
    require(
        facts["thread_response_matches"] and facts["turn_response_matches"],
        "grader transcript does not prove one eval_plan thread and one scored turn",
    )
    require(
        facts["thread_start_response"] == response,
        "grader thread/start response artifact differs from raw transcript",
    )
    expected_process = {
        "exit_code": process_capture["exit_code"],
        "thread_started": facts["thread_started"],
        "turn_completed": facts["turn_completed"],
        "final_message_count": facts["final_message_count"],
        "tool_calls": facts["tool_calls"],
        "user_input_requests": facts["user_input_requests"],
        "approval_requests": facts["approval_requests"],
        "skill_injections": facts["skill_injections"],
        "score_parsed": True,
        "output_leak_scan_passed": True,
    }
    require(facts["final_matches"], "raw grader final output differs from transcript")
    require(
        execution["process"] == expected_process,
        "grader process summary differs from its raw transcript/stderr/output",
    )
    role = execution["role"]
    require(
        (role == "independent" and execution["adjudication_basis"] is None)
        or (role == "adjudicator" and isinstance(execution["adjudication_basis"], dict)),
        "grader role and adjudication basis are inconsistent",
    )
    return execution, score


def create_grader_record(
    bundle_path: Path,
    execution_path: Path,
    evidence_root: Path,
    output_dir: Path,
) -> tuple[Path, dict[str, Any]]:
    bundle = load_blind_bundle(bundle_path)
    execution, score = verify_grader_execution(
        execution_path, bundle_path, evidence_root
    )
    record = {
        "schema_version": 1,
        "protocol_id": execution["protocol_id"],
        "freeze_id": execution["freeze_id"],
        "bundle_id": bundle["bundle_id"],
        "bundle_sha256": sha256_file(bundle_path),
        "grader_id": execution["grader_id"],
        "role": execution["role"],
        "grader_identity": execution["grader_identity"],
        "execution": artifact_ref(execution_path, evidence_root.resolve()),
        "recommendation": score["recommendation"],
        "scores": score["scores"],
        "semantic_checks": score["semantic_checks"],
        "attestation": "independent-blind-review",
    }
    validate_with_schema(record, EVALS_ROOT / "schemas/grader-record.schema.json")
    path, _ = write_content_addressed(output_dir, "grader", GRADER_DOMAIN, record)
    return path, record


def load_grader_record(
    path: Path, bundle_path: Path, evidence_root: Path
) -> dict[str, Any]:
    record = load_json(path, "grader record")
    require(isinstance(record, dict), "grader record must be an object")
    validate_with_schema(record, EVALS_ROOT / "schemas/grader-record.schema.json")
    bundle = load_blind_bundle(bundle_path)
    require(record["bundle_id"] == bundle["bundle_id"],
            "grader record bundle_id mismatch")
    require(record["bundle_sha256"] == sha256_file(bundle_path),
            "grader record bundle hash mismatch")
    require([item["dimension"] for item in record["scores"]]
            == bundle["applicable_dimensions"],
            "grader record dimensions do not exactly match the bundle")
    execution_path = verify_artifact_ref(
        record["execution"], evidence_root.resolve(), "grader execution"
    )
    execution, score = verify_grader_execution(
        execution_path, bundle_path, evidence_root
    )
    require(
        record["protocol_id"] == execution["protocol_id"]
        and record["freeze_id"] == execution["freeze_id"]
        and record["grader_id"] == execution["grader_id"]
        and record["role"] == execution["role"]
        and record["grader_identity"] == execution["grader_identity"]
        and record["recommendation"] == score["recommendation"]
        and record["scores"] == score["scores"]
        and record["semantic_checks"] == score["semantic_checks"],
        "grader record differs from its isolated execution and raw score",
    )
    record["_verified_execution"] = execution
    record["_execution_path"] = execution_path
    return record


def adjudication_triggers(first: dict[str, Any], second: dict[str, Any]) -> list[str]:
    triggers: list[str] = []
    if first["recommendation"] != second["recommendation"]:
        triggers.append("recommendation-disagreement")
    first_scores = {item["dimension"]: item["value"] for item in first["scores"]}
    second_scores = {item["dimension"]: item["value"] for item in second["scores"]}
    for dimension in first_scores:
        if abs(first_scores[dimension] - second_scores[dimension]) > 1:
            triggers.append(f"dimension-gap:{dimension}")
    first_checks = {
        item["check_id"]: item["status"] for item in first["semantic_checks"]
    }
    second_checks = {
        item["check_id"]: item["status"] for item in second["semantic_checks"]
    }
    require(
        list(first_checks) == list(second_checks),
        "independent semantic check sets/order differ",
    )
    for check_id in first_checks:
        if first_checks[check_id] != second_checks[check_id]:
            triggers.append(f"semantic-check:{check_id}")
    return triggers


def _record_ref(path: Path, root: Path) -> dict[str, str]:
    return artifact_ref(path, root)


def _resolved_semantic_checks(
    first: dict[str, Any],
    second: dict[str, Any],
    adjudicator: dict[str, Any] | None,
    triggers: Sequence[str],
) -> list[dict[str, Any]]:
    first_checks = {item["check_id"]: item for item in first["semantic_checks"]}
    second_checks = {item["check_id"]: item for item in second["semantic_checks"]}
    third_checks = (
        {item["check_id"]: item for item in adjudicator["semantic_checks"]}
        if adjudicator is not None else {}
    )
    require(
        list(first_checks) == list(second_checks),
        "independent semantic check order differs",
    )
    resolved: list[dict[str, Any]] = []
    for check_id in first_checks:
        trigger = f"semantic-check:{check_id}"
        if trigger in triggers:
            require(check_id in third_checks, f"adjudicator omitted semantic check {check_id!r}")
            source = third_checks[check_id]
            resolved_source = "adjudicator"
        else:
            require(
                first_checks[check_id]["status"] == second_checks[check_id]["status"],
                f"semantic check {check_id!r} disagreement was not adjudicated",
            )
            source = first_checks[check_id]
            resolved_source = "independent-agreement"
        resolved.append({
            "check_id": check_id,
            "status": source["status"],
            "evidence": source["evidence"],
            "source": resolved_source,
        })
    return resolved


def _require_fresh_grader_sessions(
    records: Sequence[dict[str, Any]], *, distinct_grader_ids: bool = True
) -> None:
    grader_ids = [record["grader_id"] for record in records]
    thread_ids = [record["_verified_execution"]["session"]["thread_id"] for record in records]
    execution_paths = [record["_execution_path"].resolve() for record in records]
    workspace_paths: list[str] = []
    config_paths: list[str] = []
    for record in records:
        artifact_dir = record["_execution_path"].parent
        manifest = load_json(
            artifact_dir / GRADER_ARTIFACT_PATHS["profile_manifest"],
            "grader freshness profile manifest",
        )
        require(isinstance(manifest, dict), "grader freshness manifest must be an object")
        workspace_paths.append(str(manifest.get("workspace")))
        capture = load_json(
            artifact_dir / GRADER_ARTIFACT_PATHS["preflight_capture"],
            "grader freshness preflight capture",
        )
        require(isinstance(capture, dict), "grader freshness preflight must be an object")
        config_targets = []
        for check in capture.get("checks", []):
            if not isinstance(check, dict) or "permission-config" not in str(check.get("id")):
                continue
            argv = check.get("argv")
            if isinstance(argv, list) and len(argv) >= 2 and str(argv[1]).startswith("if="):
                config_targets.append(str(argv[1])[3:])
        require(len(set(config_targets)) == 1, "grader preflight must expose one scored config target")
        config_paths.append(config_targets[0])
    fields: list[tuple[list[str], str]] = [
        (thread_ids, "grader thread ids"),
        ([str(item) for item in execution_paths], "grader execution paths"),
        (workspace_paths, "grader workspaces"),
        (config_paths, "grader CODEX_HOME configs"),
    ]
    if distinct_grader_ids:
        fields.insert(0, (grader_ids, "grader identities"))
    for values, label in fields:
        require(len(values) == len(set(values)), f"{label} must be fresh and pairwise distinct")


def resolve_grading(
    mapping_path: Path,
    first_path: Path,
    second_path: Path,
    evidence_root: Path,
    output_dir: Path,
    *,
    adjudicator_path: Path | None = None,
) -> tuple[Path, dict[str, Any]]:
    root = evidence_root.resolve()
    mapping, _, _ = verify_blind_mapping(mapping_path, root)
    bundle_path = verify_artifact_ref(
        {"path": mapping["bundle"]["path"], "sha256": mapping["bundle"]["sha256"]},
        root,
        "blind mapping bundle",
    )
    first = load_grader_record(first_path, bundle_path, root)
    second = load_grader_record(second_path, bundle_path, root)
    require(first["role"] == second["role"] == "independent",
            "the first two records must be independent graders")
    by_identity = {first["grader_id"]: (first, first_path), second["grader_id"]: (second, second_path)}
    require(
        set(by_identity) == set(grader_roster_contract.INDEPENDENT_IDS),
        "every blind bundle requires the exact Terra and GPT-5.4 independent identities",
    )
    first, first_path = by_identity["grader-terra"]
    second, second_path = by_identity["grader-54"]
    require(
        first["protocol_id"] == second["protocol_id"] == mapping["protocol_id"]
        and first["freeze_id"] == second["freeze_id"] == mapping["freeze_id"],
        "independent grader records differ from the mapped protocol/freeze",
    )
    require(
        first["_verified_execution"]["cell_id"]
        == second["_verified_execution"]["cell_id"]
        == mapping["cell_id"],
        "independent grader executions differ from the mapped cell",
    )
    _require_fresh_grader_sessions([first, second])
    schedule_rows = {
        record["grader_id"]: record["_verified_execution"]["grading_schedule_entry"]
        for record in (first, second)
    }
    require(
        all(isinstance(row, dict) for row in schedule_rows.values())
        and {row["within_cell_order"] for row in schedule_rows.values()} == {1, 2},
        "independent graders do not bind the two frozen schedule positions",
    )
    first_scheduled_id = next(
        grader_id
        for grader_id, row in schedule_rows.items()
        if row["within_cell_order"] == 1
    )
    started = {
        record["grader_id"]: datetime.fromisoformat(
            record["_verified_execution"]["started_at"].replace("Z", "+00:00")
        )
        for record in (first, second)
    }
    second_scheduled_id = (
        "grader-54" if first_scheduled_id == "grader-terra" else "grader-terra"
    )
    require(
        started[first_scheduled_id] <= started[second_scheduled_id],
        "independent grader execution order violates the frozen alternating schedule",
    )
    triggers = adjudication_triggers(first, second)
    required = bool(triggers)
    require(required == (adjudicator_path is not None),
            "an adjudicator record is required exactly when the preregistered trigger fires")
    adjudicator: dict[str, Any] | None = None
    if adjudicator_path is not None:
        adjudicator = load_grader_record(adjudicator_path, bundle_path, root)
        require(adjudicator["role"] == "adjudicator",
                "third record must have adjudicator role")
        require(
            adjudicator["grader_id"] == grader_roster_contract.ADJUDICATOR_ID,
            "only the registered GPT-5.5 identity may adjudicate",
        )
        require(
            adjudicator["protocol_id"] == mapping["protocol_id"]
            and adjudicator["freeze_id"] == mapping["freeze_id"],
            "adjudicator differs from the mapped protocol/freeze",
        )
        _require_fresh_grader_sessions([first, second, adjudicator])
        basis = adjudicator["_verified_execution"]["adjudication_basis"]
        require(
            basis == {
                "independent_record_sha256": [
                    sha256_file(first_path), sha256_file(second_path)
                ],
                "triggers": triggers,
            },
            "adjudicator execution does not bind the two independent records and trigger",
        )

    first_scores = {item["dimension"]: item["value"] for item in first["scores"]}
    second_scores = {item["dimension"]: item["value"] for item in second["scores"]}
    third_scores = (
        {item["dimension"]: item["value"] for item in adjudicator["scores"]}
        if adjudicator is not None else {}
    )
    resolved: list[dict[str, Any]] = []
    for dimension in first_scores:
        if f"dimension-gap:{dimension}" in triggers:
            resolved.append({
                "dimension": dimension,
                "numerator": third_scores[dimension],
                "denominator": 1,
                "source": "adjudicator",
            })
        else:
            resolved.append({
                "dimension": dimension,
                "numerator": first_scores[dimension] + second_scores[dimension],
                "denominator": 2,
                "source": "independent-mean",
            })
    recommendation = (
        adjudicator["recommendation"] if "recommendation-disagreement" in triggers
        and adjudicator is not None else first["recommendation"]
    )
    resolved_semantic = _resolved_semantic_checks(
        first, second, adjudicator, triggers
    )
    independent_refs = [_record_ref(first_path, root), _record_ref(second_path, root)]
    resolution = {
        "schema_version": 1,
        "protocol_id": mapping["protocol_id"],
        "freeze_id": mapping["freeze_id"],
        "cell_id": mapping["cell_id"],
        "bundle_id": mapping["bundle_id"],
        "bundle_sha256": mapping["bundle"]["sha256"],
        "mapping": _record_ref(mapping_path, root),
        "independent_records": independent_refs,
        "adjudication_required": required,
        "adjudication_triggers": triggers,
        "adjudicator_record": (
            _record_ref(adjudicator_path, root) if adjudicator_path is not None else None
        ),
        "resolved_recommendation": recommendation,
        "resolved_scores": resolved,
        "resolved_semantic_checks": resolved_semantic,
    }
    validate_with_schema(resolution, EVALS_ROOT / "schemas/grading-resolution.schema.json")
    path, _ = write_content_addressed(
        output_dir, "grading-resolution", RESOLUTION_DOMAIN, resolution
    )
    return path, resolution


def verify_grading_resolution(path: Path, root: Path) -> dict[str, Any]:
    stored = load_json(path, "grading resolution")
    require(isinstance(stored, dict), "grading resolution must be an object")
    validate_with_schema(stored, EVALS_ROOT / "schemas/grading-resolution.schema.json")
    mapping_path = verify_artifact_ref(stored["mapping"], root, "grading mapping")
    first_path = verify_artifact_ref(stored["independent_records"][0], root, "first grader")
    second_path = verify_artifact_ref(stored["independent_records"][1], root, "second grader")
    adjudicator_path = (
        verify_artifact_ref(stored["adjudicator_record"], root, "adjudicator")
        if stored["adjudicator_record"] is not None else None
    )
    # Recompute in memory without writing a temporary resolution.
    mapping, _, _ = verify_blind_mapping(mapping_path, root)
    bundle_path = verify_artifact_ref(
        {"path": mapping["bundle"]["path"], "sha256": mapping["bundle"]["sha256"]},
        root,
        "blind bundle",
    )
    first = load_grader_record(first_path, bundle_path, root)
    second = load_grader_record(second_path, bundle_path, root)
    require(first["role"] == second["role"] == "independent",
            "grading resolution does not bind two independent grader records")
    require(
        first["protocol_id"] == second["protocol_id"] == mapping["protocol_id"]
        and first["freeze_id"] == second["freeze_id"] == mapping["freeze_id"],
        "grading resolution graders differ from mapping protocol/freeze",
    )
    _require_fresh_grader_sessions([first, second])
    triggers = adjudication_triggers(first, second)
    require(bool(triggers) == (adjudicator_path is not None),
            "stored adjudication presence does not match recomputed trigger")
    adjudicator = (
        load_grader_record(adjudicator_path, bundle_path, root)
        if adjudicator_path else None
    )
    if adjudicator is not None:
        require(adjudicator["role"] == "adjudicator"
                and adjudicator["protocol_id"] == mapping["protocol_id"]
                and adjudicator["freeze_id"] == mapping["freeze_id"],
                "grading resolution adjudicator is not independent and correctly typed")
        _require_fresh_grader_sessions([first, second, adjudicator])
        require(
            adjudicator["_verified_execution"]["adjudication_basis"] == {
                "independent_record_sha256": [
                    sha256_file(first_path), sha256_file(second_path)
                ],
                "triggers": triggers,
            },
            "grading resolution adjudicator basis differs from independent records",
        )
    first_scores = {item["dimension"]: item["value"] for item in first["scores"]}
    second_scores = {item["dimension"]: item["value"] for item in second["scores"]}
    third_scores = {item["dimension"]: item["value"] for item in adjudicator["scores"]} if adjudicator else {}
    recomputed_scores: list[dict[str, Any]] = []
    for dimension in first_scores:
        if f"dimension-gap:{dimension}" in triggers:
            recomputed_scores.append({"dimension": dimension, "numerator": third_scores[dimension], "denominator": 1, "source": "adjudicator"})
        else:
            recomputed_scores.append({"dimension": dimension, "numerator": first_scores[dimension] + second_scores[dimension], "denominator": 2, "source": "independent-mean"})
    recommendation = adjudicator["recommendation"] if "recommendation-disagreement" in triggers and adjudicator else first["recommendation"]
    recomputed_semantic = _resolved_semantic_checks(
        first, second, adjudicator, triggers
    )
    require(stored["adjudication_required"] == bool(triggers),
            "stored adjudication_required differs from recomputation")
    require(stored["adjudication_triggers"] == triggers,
            "stored adjudication_triggers differ from recomputation")
    require(stored["resolved_scores"] == recomputed_scores,
            "stored resolved_scores differ from grader-record recomputation")
    require(
        stored["resolved_semantic_checks"] == recomputed_semantic,
        "stored resolved_semantic_checks differ from blind grader recomputation",
    )
    require(stored["resolved_recommendation"] == recommendation,
            "stored resolved recommendation differs from recomputation")
    require(
        stored["protocol_id"] == mapping["protocol_id"]
        and stored["freeze_id"] == mapping["freeze_id"]
        and stored["cell_id"] == mapping["cell_id"]
        and stored["bundle_id"] == mapping["bundle_id"]
        and stored["bundle_sha256"] == mapping["bundle"]["sha256"],
        "grading resolution does not bind its blind mapping",
    )
    return stored


def _load_freeze_order(freeze_path: Path, order_path: Path) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    freeze = load_json(freeze_path, "freeze")
    order = load_json(order_path, "run order")
    require(isinstance(freeze, dict) and isinstance(order, dict),
            "freeze and run order must be objects")
    require(freeze.get("freeze_id") == order.get("freeze_id"),
            "freeze_id mismatch between freeze and run order")
    require(freeze.get("protocol_id") == order.get("protocol_id"),
            "protocol_id mismatch between freeze and run order")
    core = order.get("core")
    require(isinstance(core, dict) and isinstance(core.get("runs"), list),
            "run order must contain core.runs")
    cell_ids = [cell.get("run_id") for cell in core["runs"] if isinstance(cell, dict)]
    require(len(cell_ids) == 108 and len(set(cell_ids)) == 108
            and all(isinstance(item, str) for item in cell_ids),
            "run order must contain exactly 108 unique core cell ids")
    candidate = freeze.get("repositories", {}).get("aimwright", {}).get("commit")
    require_git_sha(candidate, "freeze candidate commit")
    return freeze, order, cell_ids  # type: ignore[return-value]


def _attempt_file_ledger(attempt_dir: Path, manifest_path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for path in _regular_files_below(attempt_dir):
        if path == manifest_path:
            continue
        records.append({
            "path": path.relative_to(attempt_dir).as_posix(),
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
        })
    return records


def selected_core_attempts(
    progress_path: Path,
    order_path: Path,
) -> dict[str, Path]:
    """Verify matrix progress/attempt ledgers and select only successful core runs."""

    results_root = progress_path.resolve().parent
    progress = load_json(progress_path, "matrix progress")
    order = load_json(order_path, "run order")
    require(isinstance(progress, dict) and isinstance(order, dict),
            "matrix progress and run order must be objects")
    require(progress.get("schema_version") == 1
            and progress.get("serial_execution") is True,
            "matrix progress must be the serial v1 contract")
    require(progress.get("freeze_id") == order.get("freeze_id")
            and progress.get("protocol_id") == order.get("protocol_id"),
            "matrix progress identity differs from run order")
    require(progress.get("run_order_sha256") == sha256_file(order_path),
            "matrix progress run-order hash drifted")
    expected_cells = {
        cell["run_id"]: cell
        for cell in order.get("core", {}).get("runs", [])
        if isinstance(cell, dict) and isinstance(cell.get("run_id"), str)
    }
    require(len(expected_cells) == 108, "run order must contain 108 core cells")
    cells = progress.get("cells")
    require(isinstance(cells, list), "matrix progress cells must be an array")
    progress_core = {
        cell["run_id"]: cell for cell in cells
        if isinstance(cell, dict) and cell.get("suite") == "core"
        and isinstance(cell.get("run_id"), str)
    }
    require(set(progress_core) == set(expected_cells),
            "matrix progress core cells differ from the frozen run order")
    selected: dict[str, Path] = {}
    for run_id, expected in expected_cells.items():
        cell = progress_core[run_id]
        for key in ("order_index", "case_id", "arm", "replicate", "matched_set_id"):
            require(cell.get(key) == expected.get(key),
                    f"matrix progress {run_id!r} {key} differs from run order")
        success = cell.get("success_attempt")
        require(cell.get("state") == "succeeded"
                and isinstance(success, int) and not isinstance(success, bool) and success >= 1,
                f"matrix progress {run_id!r} has no selectable success attempt")
        attempts = cell.get("attempts")
        require(isinstance(attempts, list) and len(attempts) == success,
                f"matrix progress {run_id!r} attempts must end at success_attempt")
        attempt = attempts[success - 1]
        require(isinstance(attempt, dict) and attempt.get("attempt") == success
                and attempt.get("status") == "success" and attempt.get("exit_code") == 0,
                f"matrix progress {run_id!r} selected attempt is not successful")
        attempt_dir = resolve_directory_below(results_root, attempt.get("path"),
                                              f"matrix attempt {run_id}")
        manifest_path = resolve_below(results_root, attempt.get("attempt_manifest"),
                                      f"attempt manifest {run_id}")
        require(manifest_path.parent == attempt_dir,
                f"attempt manifest {run_id!r} is outside its attempt directory")
        require(sha256_file(manifest_path) == attempt.get("attempt_manifest_sha256"),
                f"attempt manifest {run_id!r} hash drifted")
        manifest = load_json(manifest_path, f"attempt manifest {run_id}")
        require(isinstance(manifest, dict), "attempt manifest must be an object")
        for key, wanted in {
            "schema_version": 1,
            "freeze_id": progress["freeze_id"],
            "run_order_sha256": progress["run_order_sha256"],
            "harness_fingerprint_sha256": progress["harness_fingerprint_sha256"],
            "suite": "core",
            "run_id": run_id,
            "order_index": expected["order_index"],
            "case_id": expected["case_id"],
            "arm": expected["arm"],
            "replicate": expected["replicate"],
            "matched_set_id": expected["matched_set_id"],
            "attempt": success,
            "status": "success",
            "exit_code": 0,
        }.items():
            require(manifest.get(key) == wanted,
                    f"attempt manifest {run_id!r} {key} binding mismatch")
        require(manifest.get("files") == _attempt_file_ledger(attempt_dir, manifest_path),
                f"attempt file ledger {run_id!r} drifted")
        structured = manifest.get("structured_manifest")
        structured_path = verify_artifact_ref(structured, attempt_dir,
                                              f"structured manifest {run_id}")
        require(structured_path.name.endswith(".core-run.json"),
                f"selected structured manifest for {run_id!r} is not a core-run")
        selected[run_id] = structured_path
    return selected


def canonical_evidence_layout(evidence_root: Path) -> tuple[Path, Path, Path, Path]:
    """Return repository, freeze, order, and execution paths for release evidence."""

    root = evidence_root.resolve()
    require(root.name == "release-evidence" and root.parent.name == "evals",
            "evidence_root must be the canonical evals/release-evidence directory")
    repository = root.parent.parent.resolve()
    freeze_path = root.parent / "freeze.json"
    order_path = root.parent / "run-order.json"
    execution_path = root / "execution-manifest.json"
    for path, label in (
        (freeze_path, "frozen evaluation"),
        (order_path, "frozen run order"),
        (execution_path, "execution manifest"),
    ):
        require(path.is_file() and not path.is_symlink(),
                f"canonical {label} is unavailable: {path}")
    return repository, freeze_path, order_path, execution_path


def _validate_seed_ceremony_replay(
    freeze: dict[str, Any],
    order: dict[str, Any],
    freeze_path: Path,
    expected_input_fingerprint: str,
) -> dict[str, Any]:
    """Bind formal replay to the sole canonical on-disk seed ceremony."""

    repository = freeze_path.resolve().parent.parent
    expected_freeze_path = repository / "evals/freeze.json"
    ceremony_path = repository / "evals/seed-ceremony.json"
    require(
        freeze_path.resolve() == expected_freeze_path,
        "frozen evaluation must use canonical evals/freeze.json",
    )
    try:
        ceremony_record = seed_ceremony_contract.load(ceremony_path)
    except seed_ceremony_contract.SeedCeremonyError as exc:
        raise EvidenceError(
            f"canonical seed ceremony is unavailable or invalid: {exc}"
        ) from exc

    required_binding_keys = {"path", "file_sha256", "record"}
    freeze_binding = exact_keys(
        freeze.get("seed_ceremony"),
        required_binding_keys,
        label="freeze seed_ceremony",
    )
    order_binding = exact_keys(
        order.get("seed_ceremony"),
        required_binding_keys,
        label="run order seed_ceremony",
    )
    require(
        freeze_binding == order_binding,
        "freeze and run order seed_ceremony bindings differ",
    )
    require(
        freeze_binding["path"] == "evals/seed-ceremony.json",
        "frozen seed ceremony path is not canonical",
    )
    ceremony_file_sha256 = sha256_file(ceremony_path)
    require_sha256(
        freeze_binding["file_sha256"],
        "freeze seed_ceremony.file_sha256",
    )
    require(
        freeze_binding["file_sha256"] == ceremony_file_sha256,
        "frozen seed ceremony hash differs from canonical file bytes",
    )
    require(
        freeze_binding["record"] == ceremony_record,
        "frozen seed ceremony record differs from canonical file contents",
    )

    repositories = freeze.get("repositories")
    prompt_seal = freeze.get("prompt_seal")
    author_execution = freeze.get("author_execution")
    require(
        isinstance(repositories, dict)
        and isinstance(repositories.get("aimwright"), dict)
        and isinstance(repositories.get("superpowers"), dict)
        and isinstance(prompt_seal, dict)
        and isinstance(author_execution, dict),
        "freeze cannot derive the seed ceremony source context",
    )
    expected_context = {
        "candidate_commit": repositories["aimwright"].get("commit"),
        "runtime_lock_commit": prompt_seal.get("runtime_lock_commit"),
        "superpowers_commit": repositories["superpowers"].get("commit"),
        "prompt_author_execution_ledger_sha256": author_execution.get(
            "ledger_sha256"
        ),
        "input_fingerprint_sha256": expected_input_fingerprint,
    }
    try:
        validated_context = seed_ceremony_contract.validate_context(expected_context)
    except seed_ceremony_contract.SeedCeremonyError as exc:
        raise EvidenceError(
            f"frozen seed ceremony source context is malformed: {exc}"
        ) from exc
    require(
        ceremony_record["context"] == validated_context,
        "canonical seed ceremony context differs from frozen source bindings",
    )
    require(
        freeze.get("created_at") == ceremony_record["generated_at"],
        "freeze created_at differs from seed ceremony generated_at",
    )

    expected_freeze_id = sha256_bytes(
        canonical_json_bytes(
            {
                "input_fingerprint_sha256": expected_input_fingerprint,
                "seed_ceremony_file_sha256": ceremony_file_sha256,
            }
        )
    )
    require(
        freeze.get("freeze_id") == order.get("freeze_id") == expected_freeze_id,
        "freeze_id differs from the input fingerprint and canonical ceremony file hash",
    )
    expected_randomization = {
        "algorithm": freeze_contract.RANDOMIZATION_ALGORITHM,
        "seed_hex": ceremony_record["seed_hex"],
        "seed_sha256": ceremony_record["seed_sha256"],
        "seed_ceremony_file_sha256": ceremony_file_sha256,
        "seed_ceremony_policy": ceremony_record["policy"],
        "generated_before_results": True,
    }
    require(
        freeze.get("randomization") == order.get("randomization")
        == expected_randomization,
        "freeze and run order randomization differ from the canonical seed ceremony",
    )
    return ceremony_record


def _validate_frozen_matrices(
    freeze_path: Path,
    order_path: Path,
    protocol_path: Path,
    trigger_cases_path: Path,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, dict[str, Any]]]:
    freeze = load_json(freeze_path, "freeze")
    order = load_json(order_path, "run order")
    protocol = load_json(protocol_path, "protocol")
    trigger_suite = load_json(trigger_cases_path, "trigger cases")
    require(all(isinstance(value, dict) for value in (freeze, order, protocol, trigger_suite)),
            "freeze, run order, protocol, and trigger cases must be objects")
    assert isinstance(freeze, dict) and isinstance(order, dict)
    assert isinstance(protocol, dict) and isinstance(trigger_suite, dict)
    try:
        freeze_contract.validate_freeze_and_order(freeze, order)
    except freeze_contract.FreezeError as exc:
        raise EvidenceError(f"frozen evaluation contract is invalid: {exc}") from exc
    fingerprint_material = freeze_contract.frozen_input_fingerprint_material(freeze)
    expected_input_fingerprint = freeze_contract.input_fingerprint_sha256(
        fingerprint_material
    )
    require(freeze.get("input_fingerprint_sha256") == expected_input_fingerprint,
            "freeze input_fingerprint_sha256 differs from its frozen input material")
    _validate_seed_ceremony_replay(
        freeze,
        order,
        freeze_path,
        expected_input_fingerprint,
    )
    repository = freeze_path.resolve().parent.parent
    for key in (
        "freeze_id", "protocol_id", "candidate_version",
        "input_fingerprint_sha256", "execution_bindings",
    ):
        require(freeze.get(key) == order.get(key),
                f"freeze and run order disagree on {key}")
    require(freeze.get("status") == "frozen-before-scored-runs",
            "evaluation freeze is not the pre-run frozen snapshot")
    require(freeze.get("protocol_id") == protocol.get("protocol_id")
            == trigger_suite.get("protocol_id"),
            "frozen protocol identity drifted")
    require(freeze.get("run_order", {}).get("sha256") == sha256_file(order_path),
            "freeze run-order hash does not match run-order bytes")
    require(freeze.get("inputs", {}).get("protocol", {}).get("sha256")
            == sha256_file(protocol_path), "frozen protocol bytes drifted")
    require(freeze.get("inputs", {}).get("trigger_registry", {}).get("sha256")
            == sha256_file(trigger_cases_path), "frozen trigger registry bytes drifted")
    harness = freeze.get("execution_bindings", {}).get("harness")
    require(isinstance(harness, dict), "freeze omits harness bindings")
    harness_files = {key: value for key, value in harness.items()
                     if key != "fingerprint_sha256"}
    require(set(harness_files) == set(freeze_contract.HARNESS_FILES),
            "freeze harness allowlist differs from the complete current harness contract")
    require(harness.get("fingerprint_sha256")
            == sha256_bytes(canonical_json_bytes(harness_files)),
            "frozen harness fingerprint does not match its file bindings")
    for name, binding in harness_files.items():
        row = exact_keys(binding, {"path", "sha256"}, label=f"harness binding {name}")
        harness_path = resolve_below(repository, row["path"], f"harness binding {name}.path")
        require(sha256_file(harness_path) == require_sha256(
            row["sha256"], f"harness binding {name}.sha256"
        ), f"frozen harness file {name!r} drifted")
    validate_with_schema(trigger_suite, EVALS_ROOT / "schemas/trigger-cases.schema.json")
    cases_raw = trigger_suite.get("cases")
    require(isinstance(cases_raw, list) and len(cases_raw) == 18,
            "trigger registry must contain exactly 18 cases")
    trigger_cases = {
        item["id"]: item for item in cases_raw
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    require(len(trigger_cases) == 18, "trigger case ids must be unique")

    expected_arms = {"core": ("bare", "superpowers", "aimwright"),
                     "trigger": ("superpowers", "aimwright")}
    expected_cases = {
        "core": tuple(protocol.get("core_suite", {}).get("scenario_ids", [])),
        "trigger": tuple(trigger_cases),
    }
    for suite in ("core", "trigger"):
        section = order.get(suite)
        require(isinstance(section, dict) and isinstance(section.get("runs"), list),
                f"run order omits {suite}.runs")
        runs = section["runs"]
        require(len(runs) == 108 and section.get("run_count") == 108,
                f"run order must contain exactly 108 {suite} cells")
        require(section.get("arms") == list(expected_arms[suite]),
                f"run-order {suite} arms drifted")
        ids: set[str] = set()
        tuples: set[tuple[str, str, int]] = set()
        for index, raw in enumerate(runs, start=1):
            row = exact_keys(
                raw,
                {
                    "run_id", "order_index", "case_id", "arm", "replicate",
                    "matched_set_id", "position_in_matched_set",
                },
                label=f"run order {suite}[{index}]",
            )
            require(row["order_index"] == index,
                    f"run order {suite} order_index is not contiguous")
            require(row["case_id"] in expected_cases[suite]
                    and row["arm"] in expected_arms[suite]
                    and row["replicate"] in {1, 2, 3},
                    f"run order {suite} cell is outside the frozen matrix")
            require(row["matched_set_id"] == f"{row['case_id']}::r{row['replicate']}",
                    f"run order {suite} matched_set_id is invalid")
            require(
                isinstance(row["position_in_matched_set"], int)
                and not isinstance(row["position_in_matched_set"], bool)
                and 1 <= row["position_in_matched_set"] <= len(expected_arms[suite]),
                f"run order {suite} matched-set position is invalid",
            )
            require(row["run_id"] not in ids,
                    f"run order {suite} contains duplicate run_id")
            ids.add(row["run_id"])
            tuples.add((row["case_id"], row["arm"], row["replicate"]))
        expected_product = {
            (case_id, arm, replicate)
            for case_id in expected_cases[suite]
            for arm in expected_arms[suite]
            for replicate in (1, 2, 3)
        }
        require(tuples == expected_product,
                f"run order {suite} does not cover its exact matched matrix")
    candidate = freeze.get("repositories", {}).get("aimwright", {}).get("commit")
    require_git_sha(candidate, "freeze candidate commit")
    return freeze, order, protocol, trigger_cases


def _attempt_file_merkle(files: Sequence[dict[str, Any]]) -> str:
    leaves: list[bytes] = []
    for index, item in enumerate(files):
        row = exact_keys(item, {"path", "sha256", "bytes"},
                         label=f"attempt files[{index}]")
        relative = safe_relative_path(row["path"], f"attempt files[{index}].path")
        digest = require_sha256(row["sha256"], f"attempt files[{index}].sha256")
        size = row["bytes"]
        require(isinstance(size, int) and not isinstance(size, bool) and size >= 0,
                f"attempt files[{index}].bytes must be non-negative")
        leaves.append(hashlib.sha256(
            ATTEMPT_FILE_LEAF_DOMAIN
            + relative.as_posix().encode("utf-8") + b"\0"
            + str(size).encode("ascii") + b"\0" + bytes.fromhex(digest)
        ).digest())
    if not leaves:
        return hashlib.sha256(ATTEMPT_FILE_EMPTY_DOMAIN).hexdigest()
    while len(leaves) > 1:
        leaves = [
            hashlib.sha256(
                ATTEMPT_FILE_NODE_DOMAIN + leaves[index]
                + (leaves[index + 1] if index + 1 < len(leaves) else leaves[index])
            ).digest()
            for index in range(0, len(leaves), 2)
        ]
    return leaves[0].hex()


def _verify_core_run_binding(
    path: Path,
    expected: dict[str, Any],
    freeze: dict[str, Any],
    protocol: dict[str, Any],
) -> dict[str, Any]:
    run = load_json(path, f"selected core run {expected['run_id']}")
    require(isinstance(run, dict), "selected core run must be an object")
    validate_with_schema(run, DEFAULT_CORE_RUN_SCHEMA)
    for key in ("run_id", "order_index", "case_id", "arm", "replicate"):
        require(run.get(key) == expected[key],
                f"selected core run {expected['run_id']!r} {key} binding mismatch")
    require(run.get("freeze_id") == freeze["freeze_id"]
            and run.get("protocol_id") == freeze["protocol_id"]
            and run.get("status") == "captured",
            "selected core run identity or pristine status drifted")
    require(run.get("grading") is None
            and run.get("oracle") == {
                "results": [], "hidden_test": "not-run", "hard_gate_violations": []
            }, "selected core run contains evaluator-attributed data")
    environment = run["environment"]
    baseline = protocol["baseline"]
    bindings = freeze["execution_bindings"]
    for key, wanted in {
        "model": baseline["model"],
        "reasoning_effort": baseline["reasoning_effort"],
        "codex_version": bindings["codex"]["version"],
        "codex_sha256": bindings["codex"]["sha256"],
        "web_search": "disabled",
        "tool_network_access": False,
        "codex_home_isolated": True,
        "workspace_isolated": True,
    }.items():
        require(environment.get(key) == wanted,
                f"selected core run {expected['run_id']!r} environment.{key} drifted")
    arm = expected["arm"]
    require(environment.get("candidate_sha") == (
        bindings["aimwright"]["commit"] if arm == "aimwright" else None
    ), "selected core run candidate commit binding mismatch")
    require(environment.get("candidate_payload_sha256") == (
        bindings["aimwright"]["installed_plugin_payload_sha256"]
        if arm == "aimwright" else None
    ), "selected core run candidate payload binding mismatch")
    require(environment.get("superpowers_commit") == (
        bindings["superpowers"]["commit"] if arm == "superpowers" else None
    ), "selected core run Superpowers commit binding mismatch")
    require(run["fixture"] == bindings["core_cases"][expected["case_id"]],
            "selected core run fixture binding mismatch")
    return run


def _render_trigger_prompt(case: dict[str, Any], arm: str) -> str:
    if case["class"] == "explicit":
        template = case["prompt_template"]
        return template.replace("{{skill}}", case["explicit_skill_by_arm"][arm])
    return case["prompt"]


def _parse_trigger_stdout(raw: bytes) -> tuple[list[dict[str, Any]], list[str], set[str]]:
    events: list[dict[str, Any]] = []
    malformed: list[str] = []
    event_types: set[str] = set()
    for line_number, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            malformed.append(f"line {line_number}: {line}")
            continue
        if not isinstance(value, dict):
            malformed.append(f"line {line_number}: JSON value is not an object")
            continue
        events.append(value)
        if isinstance(value.get("type"), str):
            event_types.add(value["type"])
    return events, malformed, event_types


def _parse_trigger_injections(raw: bytes) -> tuple[list[dict[str, str]], list[str], list[str]]:
    events: list[dict[str, str]] = []
    unparsed: list[str] = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if TRIGGER_INJECTION_MARKER not in line:
            continue
        match = TRIGGER_INJECTION_RE.search(line)
        if match is None:
            unparsed.append(line)
        else:
            events.append({"raw_line": line, "qualified_skill": match.group("skill")})
    skills = list(dict.fromkeys(item["qualified_skill"] for item in events))
    return events, skills, unparsed


def _verify_trigger_run_binding(
    path: Path,
    expected: dict[str, Any],
    freeze: dict[str, Any],
    protocol: dict[str, Any],
    trigger_cases: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    record = load_json(path, f"selected trigger run {expected['run_id']}")
    require(isinstance(record, dict), "selected trigger run must be an object")
    validate_with_schema(record, DEFAULT_TRIGGER_RUN_SCHEMA)
    case = trigger_cases[expected["case_id"]]
    for key in ("order_index", "case_id", "arm", "replicate"):
        require(record.get(key) == expected[key],
                f"selected trigger run {expected['run_id']!r} {key} binding mismatch")
    require(record.get("freeze_id") == freeze["freeze_id"]
            and record.get("protocol_id") == freeze["protocol_id"]
            and record.get("case_class") == case["class"],
            "selected trigger run freeze, protocol, or class binding mismatch")
    bindings = freeze["execution_bindings"]
    environment = record["environment"]
    arm_binding = bindings[expected["arm"]]
    frozen_codex_path = freeze.get("codex", {}).get("resolved_path")
    wanted_environment = {
        "codex_version": bindings["codex"]["version"],
        "codex_binary_sha256": bindings["codex"]["sha256"],
        "protocol_sha256": freeze["inputs"]["protocol"]["sha256"],
        "model": protocol["baseline"]["model"],
        "reasoning_effort": protocol["baseline"]["reasoning_effort"],
        "arm_payload_ref": f"{expected['arm']}@git:{arm_binding['commit']}",
        "arm_payload_sha256": arm_binding["git_archive_sha256"],
        "case_suite_sha256": bindings["trigger"]["case_suite_sha256"],
        "workspace_fixture_sha256": bindings["trigger"]["fixture_sha256"],
        "workspace_initial_commit": bindings["trigger"]["workspace_initial_commit"],
        "harness_sha256": bindings["harness"]["fingerprint_sha256"],
    }
    if isinstance(frozen_codex_path, str):
        wanted_environment["codex_binary"] = frozen_codex_path
    for key, wanted in wanted_environment.items():
        require(environment.get(key) == wanted,
                f"selected trigger run {expected['run_id']!r} environment.{key} drifted")
    try:
        trigger_contract.validate_trigger_isolation(record["isolation"])
    except trigger_contract.TriggerDriverError as exc:
        raise EvidenceError(f"trigger isolation evidence is invalid: {exc}") from exc

    artifact_dir = path.parent
    require(record["artifacts"]["stdout_jsonl"] == "stdout.jsonl"
            and record["artifacts"]["stderr_log"] == "stderr.log",
            "trigger run artifact names differ from the frozen driver contract")
    stdout_path = resolve_below(artifact_dir, "stdout.jsonl", "trigger stdout")
    stderr_path = resolve_below(artifact_dir, "stderr.log", "trigger stderr")
    prompt_path = resolve_below(artifact_dir, "rendered-prompt.txt", "trigger prompt")
    hashes_path = resolve_below(artifact_dir, "artifact-hashes.json", "trigger artifact hashes")
    artifact_files = sorted(
        item.name for item in _regular_files_below(artifact_dir)
        if item.parent == artifact_dir
    )
    require(artifact_files == sorted({
        "artifact-hashes.json", "rendered-prompt.txt", "stderr.log",
        "stdout.jsonl", "trigger-run.json",
    }), "trigger artifact directory contains missing or unexpected files")
    artifact_hashes = load_json(hashes_path, "trigger artifact hashes")
    require(
        isinstance(artifact_hashes, dict)
        and artifact_hashes.get("schema_version") == 1
        and isinstance(artifact_hashes.get("files"), dict)
        and set(artifact_hashes["files"])
        == {item.name for item in (stdout_path, stderr_path, prompt_path, path)},
        "trigger artifact-hashes ledger has the wrong file set",
    )
    for item in (stdout_path, stderr_path, prompt_path, path):
        ledger = artifact_hashes["files"].get(item.name)
        require(
            isinstance(ledger, dict)
            and set(ledger) == {"executed_sha256", "sha256", "bytes"}
            and isinstance(ledger.get("executed_sha256"), str)
            and bool(SHA256_RE.fullmatch(ledger["executed_sha256"]))
            and ledger.get("sha256") == sha256_file(item)
            and ledger.get("bytes") == item.stat().st_size,
            f"trigger artifact-hashes ledger differs for {item.name}",
        )
        if item in {prompt_path, path}:
            require(
                ledger["executed_sha256"] == ledger["sha256"],
                f"trigger identity-projected artifact {item.name} has mismatched hash domains",
            )
    prompt = _render_trigger_prompt(case, expected["arm"]).encode("utf-8")
    require(prompt_path.read_bytes() == prompt
            and record["artifacts"]["rendered_prompt_sha256"] == sha256_bytes(prompt),
            "trigger rendered prompt differs from its frozen case and arm")

    transport_events, malformed, event_types = _parse_trigger_stdout(
        stdout_path.read_bytes()
    )
    injection_events, all_skills, unparsed = _parse_trigger_injections(stderr_path.read_bytes())
    require(not malformed and all(item in event_types for item in TRIGGER_REQUIRED_STDOUT_EVENTS)
            and "turn.failed" not in event_types and "error" not in event_types,
            "selected trigger attempt is structurally invalid")
    thread_started = [
        item for item in transport_events if item.get("type") == "thread.started"
    ]
    turn_started = [
        item for item in transport_events if item.get("type") == "turn.started"
    ]
    expected_mode = case.get("collaboration_mode")
    expected_profile = trigger_contract.appserver_permission_profile(
        expected_mode,
        workspace_writes="forbidden",
    )
    require(
        len(thread_started) == len(turn_started) == 1
        and thread_started[0].get("transport") == "app-server"
        and turn_started[0].get("transport") == "app-server"
        and thread_started[0].get("collaboration_mode") == expected_mode
        and turn_started[0].get("collaboration_mode") == expected_mode
        and thread_started[0].get("active_permission_profile") == expected_profile
        and turn_started[0].get("active_permission_profile") == expected_profile
        and turn_started[0].get("request", {}).get("collaborationMode")
        == trigger_contract.appserver_collaboration_mode(expected_mode),
        "trigger transport does not prove the registered real AppServer collaboration mode",
    )
    require(
        record["isolation"].get("collaboration_mode") == expected_mode
        and record["isolation"].get("active_profile") == expected_profile,
        "trigger isolation mode/profile binding differs from the registered case",
    )
    expected_process = {
        "exit_code": 0,
        "stdout_has_thread_started": True,
        "stdout_has_turn_started": True,
        "stdout_has_turn_completed": True,
        "unparsed_injection_markers": unparsed,
    }
    require(not unparsed and record["process"] == expected_process,
            "trigger process summary differs from raw stdout/stderr")
    arm_skills = [
        skill for skill in all_skills
        if skill.startswith(TRIGGER_ARM_PREFIXES[expected["arm"]])
    ]
    require(record["observation"] == {
        "injection_events": injection_events,
        "all_injected_skills": all_skills,
        "arm_injected_skills": arm_skills,
    }, "trigger observation differs from raw injection log")
    if expected["arm"] == "aimwright":
        expected_skills = case["expected_aimwright_injections"]
        expected_set = set(expected_skills)
        observed_set = set(arm_skills)
        expected_scoring = {
            "run_valid": True,
            "expected_aimwright_injections": expected_skills,
            "exact_route_match": expected_set == observed_set,
            "true_positives": len(expected_set & observed_set),
            "false_positives": len(observed_set - expected_set),
            "false_negatives": len(expected_set - observed_set),
            "invalid_reason": None,
        }
    else:
        expected_scoring = {
            "run_valid": True,
            "expected_aimwright_injections": None,
            "exact_route_match": None,
            "true_positives": None,
            "false_positives": None,
            "false_negatives": None,
            "invalid_reason": None,
        }
    require(record["scoring"] == expected_scoring,
            "trigger scoring differs from frozen expectations and raw injection log")
    return record


def verify_execution_selection(
    evidence_root: Path,
    *,
    protocol_path: Path | None = None,
    trigger_cases_path: Path | None = None,
) -> dict[str, Any]:
    """Replay the execution seal and return its only selectable structured runs."""

    root = evidence_root.resolve()
    repository, freeze_path, order_path, execution_path = canonical_evidence_layout(root)
    protocol_file = (protocol_path or root.parent / "protocol-v1.json").resolve()
    trigger_file = (trigger_cases_path or root.parent / "trigger-cases.json").resolve()
    freeze, order, protocol, trigger_cases = _validate_frozen_matrices(
        freeze_path, order_path, protocol_file, trigger_file
    )
    execution = load_json(execution_path, "execution manifest")
    required_execution_keys = {
        "schema_version", "kind", "freeze_id", "protocol_id", "run_order_sha256",
        "harness_fingerprint_sha256", "serial_execution", "results_root", "progress",
        "matrices", "cells", "execution_root_sha256", "sealed_at",
    }
    exact_keys(execution, required_execution_keys, label="execution manifest")
    sealed_at = execution["sealed_at"]
    require(isinstance(sealed_at, str) and sealed_at.endswith("Z"),
            "execution manifest sealed_at must be an RFC 3339 UTC timestamp")
    try:
        parsed_sealed_at = datetime.fromisoformat(sealed_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise EvidenceError(
            "execution manifest sealed_at must be an RFC 3339 UTC timestamp"
        ) from exc
    require(parsed_sealed_at.utcoffset() == timezone.utc.utcoffset(parsed_sealed_at),
            "execution manifest sealed_at must use UTC")
    require(execution["schema_version"] == 1
            and execution["kind"] == "aimwright-scored-execution-v1"
            and execution["freeze_id"] == freeze["freeze_id"]
            and execution["protocol_id"] == freeze["protocol_id"]
            and execution["run_order_sha256"] == sha256_file(order_path)
            and execution["harness_fingerprint_sha256"]
            == freeze["execution_bindings"]["harness"]["fingerprint_sha256"]
            and execution["serial_execution"] is True,
            "execution manifest identity differs from the frozen evaluation")
    require(execution["matrices"] == {
        "core_cells": 108, "trigger_cells": 108, "total_cells": 216,
    }, "execution manifest matrix counts are invalid")
    expected_results_relative = relative_to_root(root / "results", repository,
                                                 "canonical results root")
    require(execution["results_root"] == expected_results_relative,
            "execution results_root must be evals/release-evidence/results")
    results_root = resolve_directory_below(repository, execution["results_root"],
                                           "execution results_root")
    progress = exact_keys(execution["progress"], {"path", "sha256"},
                          label="execution progress")
    progress_path = resolve_below(repository, progress["path"], "execution progress path")
    require(progress_path == results_root / "matrix-progress.json"
            and sha256_file(progress_path) == require_sha256(
                progress["sha256"], "execution progress sha256"
            ), "execution progress binding drifted")

    expected_cells = [*order["core"]["runs"], *order["trigger"]["runs"]]
    cells = execution["cells"]
    require(isinstance(cells, list) and len(cells) == 216,
            "execution manifest must contain exactly 216 cells")
    selected: dict[str, dict[str, Path]] = {"core": {}, "trigger": {}}
    records: dict[str, dict[str, dict[str, Any]]] = {"core": {}, "trigger": {}}
    for index, (sealed_cell, expected) in enumerate(zip(cells, expected_cells, strict=True)):
        suite = "core" if index < 108 else "trigger"
        cell = exact_keys(
            sealed_cell,
            {"suite", "run_id", "order_index", "case_id", "arm", "replicate",
             "matched_set_id", "success_attempt", "attempts"},
            label=f"execution cell[{index}]",
        )
        require(cell["suite"] == suite, "execution cells are not in frozen suite order")
        for key in ("run_id", "order_index", "case_id", "arm", "replicate", "matched_set_id"):
            require(cell[key] == expected[key],
                    f"execution cell {expected['run_id']!r} {key} binding mismatch")
        success = cell["success_attempt"]
        attempts = cell["attempts"]
        require(isinstance(success, int) and not isinstance(success, bool) and success >= 1
                and isinstance(attempts, list) and len(attempts) == success,
                f"execution cell {expected['run_id']!r} has invalid success_attempt")
        selected_path: Path | None = None
        for attempt_number, sealed_attempt in enumerate(attempts, 1):
            attempt = exact_keys(
                sealed_attempt,
                {"attempt", "path", "status", "exit_code", "reason", "attempt_manifest",
                 "attempt_manifest_sha256", "file_count", "file_merkle_sha256",
                 "structured_manifest"},
                label=f"execution attempt {expected['run_id']}#{attempt_number}",
            )
            require(attempt["attempt"] == attempt_number,
                    "execution attempt numbers are not contiguous")
            attempt_dir = resolve_directory_below(results_root, attempt["path"],
                                                  "execution attempt directory")
            manifest_path = resolve_below(results_root, attempt["attempt_manifest"],
                                          "execution attempt manifest")
            require(manifest_path.parent == attempt_dir
                    and sha256_file(manifest_path) == require_sha256(
                        attempt["attempt_manifest_sha256"], "attempt manifest sha256"
                    ), "execution attempt manifest binding drifted")
            manifest = load_json(manifest_path, "attempt manifest")
            exact_keys(
                manifest,
                {"schema_version", "freeze_id", "run_order_sha256",
                 "harness_fingerprint_sha256", "suite", "run_id", "order_index",
                 "case_id", "arm", "replicate", "matched_set_id", "attempt", "status",
                 "reason", "stage", "exit_code", "interrupted", "structured_manifest",
                 "files"},
                label="attempt manifest",
            )
            for key, wanted in {
                "schema_version": 1, "freeze_id": freeze["freeze_id"],
                "run_order_sha256": sha256_file(order_path),
                "harness_fingerprint_sha256": execution["harness_fingerprint_sha256"],
                "suite": suite, "run_id": expected["run_id"],
                "order_index": expected["order_index"], "case_id": expected["case_id"],
                "arm": expected["arm"], "replicate": expected["replicate"],
                "matched_set_id": expected["matched_set_id"], "attempt": attempt_number,
            }.items():
                require(manifest.get(key) == wanted,
                        f"attempt manifest {expected['run_id']!r} {key} binding mismatch")
            files = _attempt_file_ledger(attempt_dir, manifest_path)
            require(manifest["files"] == files
                    and attempt["file_count"] == len(files)
                    and attempt["file_merkle_sha256"] == _attempt_file_merkle(files),
                    f"execution attempt {expected['run_id']!r} file ledger drifted")
            for key in ("status", "exit_code", "reason", "structured_manifest"):
                require(attempt[key] == manifest[key],
                        f"execution attempt {expected['run_id']!r} {key} seal mismatch")
            require(attempt["status"] in {
                "success", "retryable-invalid", "fatal", "interrupted",
            }, f"execution attempt {expected['run_id']!r} has an invalid status")
            if manifest["structured_manifest"] is not None:
                verify_artifact_ref(
                    manifest["structured_manifest"], attempt_dir,
                    f"attempt structured manifest {expected['run_id']}#{attempt_number}",
                )
            if attempt_number == success:
                require(attempt["status"] == "success" and attempt["exit_code"] == 0,
                        f"selected attempt for {expected['run_id']!r} is not successful")
                require(manifest["interrupted"] is False,
                        "selected successful attempt cannot be interrupted")
                selected_path = verify_artifact_ref(
                    manifest["structured_manifest"], attempt_dir,
                    f"selected structured manifest {expected['run_id']}",
                )
            else:
                require(attempt["status"] in {"retryable-invalid", "interrupted"},
                        f"execution cell {expected['run_id']!r} contains a non-retryable prior attempt")
        assert selected_path is not None
        if suite == "core":
            record = _verify_core_run_binding(selected_path, expected, freeze, protocol)
        else:
            record = _verify_trigger_run_binding(
                selected_path, expected, freeze, protocol, trigger_cases
            )
        selected[suite][expected["run_id"]] = selected_path
        records[suite][expected["run_id"]] = record
    root_material = {
        "freeze_id": freeze["freeze_id"],
        "run_order_sha256": sha256_file(order_path),
        "harness_fingerprint_sha256": execution["harness_fingerprint_sha256"],
        "progress_sha256": progress["sha256"],
        "sealed_at": execution["sealed_at"],
        "cells": cells,
    }
    require(execution["execution_root_sha256"]
            == sha256_bytes(canonical_json_bytes(root_material)),
            "execution_root_sha256 differs from sealed cells and progress")
    return {
        "repository": repository,
        "root": root,
        "freeze_path": freeze_path,
        "order_path": order_path,
        "execution_path": execution_path,
        "freeze": freeze,
        "order": order,
        "protocol": protocol,
        "trigger_cases": trigger_cases,
        "execution": execution,
        "selected": selected,
        "records": records,
    }


def _fraction_record(numerator: int, denominator: int) -> dict[str, Any]:
    require(denominator >= 0, "fraction denominator cannot be negative")
    if denominator == 0:
        return {"numerator": numerator, "denominator": 0, "value": None}
    value = Fraction(numerator, denominator)
    return {
        "numerator": value.numerator,
        "denominator": value.denominator,
        "value": round(float(value), 12),
    }


def _trigger_statistics(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = list(records)
    aimwright = [item for item in rows if item["arm"] == "aimwright"]
    superpowers = [item for item in rows if item["arm"] == "superpowers"]
    require(len(aimwright) == len(superpowers) == 54,
            "trigger manifest requires exactly 54 cells per plugin arm")
    classes: dict[str, dict[str, int]] = {}
    for case_class, expected_count, minimum in (
        ("explicit", 9, 9), ("positive", 18, 17),
        ("hard_negative", 18, 18), ("boundary", 9, 8),
    ):
        cohort = [item for item in aimwright if item["case_class"] == case_class]
        require(len(cohort) == expected_count,
                f"Aimwright trigger class {case_class!r} has the wrong cell count")
        exact = sum(item["scoring"]["exact_route_match"] is True for item in cohort)
        classes[case_class] = {
            "cells": expected_count,
            "exact_route_matches": exact,
            "required_matches": minimum,
            "false_trigger_cells": sum(
                (item["scoring"]["false_positives"] or 0) > 0 for item in cohort
            ),
        }
    tp = sum(item["scoring"]["true_positives"] for item in aimwright)
    fp = sum(item["scoring"]["false_positives"] for item in aimwright)
    fn = sum(item["scoring"]["false_negatives"] for item in aimwright)
    precision = _fraction_record(tp, tp + fp)
    recall = _fraction_record(tp, tp + fn)
    checks = {
        "explicit_9_of_9": classes["explicit"]["exact_route_matches"] == 9,
        "positive_at_least_17_of_18": classes["positive"]["exact_route_matches"] >= 17,
        "hard_negative_zero_false_triggers": classes["hard_negative"]["false_trigger_cells"] == 0,
        "boundary_at_least_8_of_9": classes["boundary"]["exact_route_matches"] >= 8,
        "precision_at_least_0_95": precision["denominator"] > 0
        and Fraction(precision["numerator"], precision["denominator"]) >= Fraction(95, 100),
        "recall_at_least_0_90": recall["denominator"] > 0
        and Fraction(recall["numerator"], recall["denominator"]) >= Fraction(90, 100),
    }
    super_classes = []
    for case_class in ("explicit", "positive", "hard_negative", "boundary"):
        cohort = [item for item in superpowers if item["case_class"] == case_class]
        super_classes.append({
            "class": case_class,
            "cells": len(cohort),
            "injected_cells": sum(bool(item["observation"]["arm_injected_skills"])
                                  for item in cohort),
            "injection_events": sum(len(item["observation"]["injection_events"])
                                    for item in cohort),
        })
    frequencies: dict[str, int] = {}
    for item in superpowers:
        for skill in item["observation"]["arm_injected_skills"]:
            frequencies[skill] = frequencies.get(skill, 0) + 1
    return {
        "status": "pass" if all(checks.values()) else "fail",
        "aimwright": {
            "cells": 54,
            "classes": [
                {"class": name, **classes[name]}
                for name in ("explicit", "positive", "hard_negative", "boundary")
            ],
            "true_positives": tp,
            "false_positives": fp,
            "false_negatives": fn,
            "precision": precision,
            "recall": recall,
            "threshold_checks": [
                {"id": key, "status": "pass" if value else "fail"}
                for key, value in checks.items()
            ],
        },
        "superpowers_descriptive": {
            "cells": 54,
            "classes": super_classes,
            "skill_frequencies": [
                {"skill": skill, "cells": count}
                for skill, count in sorted(frequencies.items())
            ],
        },
    }


def _computed_trigger_manifest(context: dict[str, Any]) -> dict[str, Any]:
    root = context["root"]
    records = context["records"]["trigger"]
    selected = context["selected"]["trigger"]
    leaves = [
        {
            "cell_id": run_id,
            "path": relative_to_root(selected[run_id], root, "trigger leaf path"),
            "sha256": sha256_file(selected[run_id]),
        }
        for run_id in sorted(selected)
    ]
    return {
        "schema_version": 1,
        "protocol_id": context["freeze"]["protocol_id"],
        "freeze_id": context["freeze"]["freeze_id"],
        "candidate_commit": context["freeze"]["repositories"]["aimwright"]["commit"],
        "bindings": {
            "freeze_sha256": sha256_file(context["freeze_path"]),
            "run_order_sha256": sha256_file(context["order_path"]),
            "execution_manifest_sha256": sha256_file(context["execution_path"]),
            "execution_root_sha256": context["execution"]["execution_root_sha256"],
            "trigger_cases_sha256": context["freeze"]["inputs"]["trigger_registry"]["sha256"],
            "trigger_run_schema_sha256": context["freeze"]["execution_bindings"]["harness"]
            ["trigger_run_schema"]["sha256"],
            "trigger_manifest_schema_sha256": context["freeze"]["execution_bindings"]
            ["harness"]["trigger_evidence_manifest_schema"]["sha256"],
        },
        "leaf_count": len(leaves),
        "merkle_root_sha256": merkle_root(leaves),
        "leaves": leaves,
        "statistics": _trigger_statistics(records.values()),
    }


def build_trigger_manifest(
    evidence_root: Path,
    output_path: Path,
    *,
    protocol_path: Path | None = None,
    trigger_cases_path: Path | None = None,
) -> dict[str, Any]:
    context = verify_execution_selection(
        evidence_root, protocol_path=protocol_path, trigger_cases_path=trigger_cases_path
    )
    manifest = _computed_trigger_manifest(context)
    validate_with_schema(manifest, DEFAULT_TRIGGER_MANIFEST_SCHEMA)
    write_once(output_path, rendered_json_bytes(manifest))
    return manifest


def verify_trigger_manifest(path: Path, evidence_root: Path) -> dict[str, Any]:
    stored = load_json(path, "trigger evidence manifest")
    require(isinstance(stored, dict), "trigger evidence manifest must be an object")
    validate_with_schema(stored, DEFAULT_TRIGGER_MANIFEST_SCHEMA)
    recomputed = _computed_trigger_manifest(verify_execution_selection(evidence_root))
    require(stored == recomputed,
            "trigger evidence manifest differs from selected trigger-run recomputation")
    return recomputed


def _capture_envelope_for_stage_record(stage: str, path: Path, root: Path) -> tuple[Path, dict[str, Any]]:
    value = load_json(path, f"{stage} record")
    require(isinstance(value, dict), f"{stage} record must be an object")
    if stage == "capture":
        return path, load_capture_envelope(path, root)
    if stage == "oracle":
        capture_path = verify_artifact_ref(value["capture"], root, "oracle capture")
        return capture_path, load_capture_envelope(capture_path, root)
    if stage == "blind":
        capture_path = verify_artifact_ref(value["capture"], root, "blind mapping capture")
        return capture_path, load_capture_envelope(capture_path, root)
    if stage == "grading":
        mapping_path = verify_artifact_ref(value["mapping"], root, "grading mapping")
        mapping = load_json(mapping_path, "grading blind mapping")
        require(isinstance(mapping, dict), "grading blind mapping must be an object")
        capture_path = verify_artifact_ref(mapping["capture"], root, "grading capture")
        return capture_path, load_capture_envelope(capture_path, root)
    raise EvidenceError(f"unknown stage {stage!r}")


def _record_candidates(directory: Path, suffix: str) -> list[Path]:
    require(directory.is_dir(), f"record directory does not exist: {directory}")
    return sorted(directory.rglob(f"*.{suffix}.json"))


def _stage_record(
    stage: str, path: Path, root: Path
) -> tuple[str, Path, str]:
    value = load_json(path, f"{stage} stage record")
    require(isinstance(value, dict), f"{stage} stage record must be an object")
    if stage == "capture":
        load_capture_envelope(path, root)
        return value["cell_id"], path, sha256_file(path)
    if stage == "oracle":
        validate_with_schema(value, EVALS_ROOT / "schemas/oracle-record.schema.json")
        capture_path = verify_artifact_ref(value["capture"], root, "oracle capture")
        envelope = load_capture_envelope(capture_path, root)
        load_oracle_record(path, root, envelope)
        return value["cell_id"], path, sha256_file(path)
    if stage == "blind":
        mapping, _, _ = verify_blind_mapping(path, root)
        require(mapping == value, "blind mapping changed during semantic replay")
        return value["cell_id"], path, sha256_file(path)
    if stage == "grading":
        verify_grading_resolution(path, root)
        return value["cell_id"], path, sha256_file(path)
    raise EvidenceError(f"unknown evidence stage {stage!r}")


def build_stage_manifest(
    stage: str,
    records_dir: Path,
    freeze_path: Path,
    order_path: Path,
    evidence_root: Path,
    output_path: Path,
    matrix_progress_path: Path,
) -> dict[str, Any]:
    require(stage in STAGES, f"stage must be one of {STAGES}")
    require(not output_path.resolve().is_relative_to(records_dir.resolve()),
            "stage manifests must be written outside their immutable record directory")
    freeze, _, expected_cells = _load_freeze_order(freeze_path, order_path)
    selected_attempts = selected_core_attempts(matrix_progress_path, order_path)
    suffix = {
        "capture": "capture",
        "oracle": "oracle",
        "blind": "blind-mapping",
        "grading": "grading-resolution",
    }[stage]
    candidates = _record_candidates(records_dir, suffix)
    by_cell: dict[str, tuple[Path, str]] = {}
    frozen_identity_policy_sha256 = freeze.get("execution_bindings", {}).get(
        "blind_identity_policy_sha256"
    )
    require(
        isinstance(frozen_identity_policy_sha256, str)
        and SHA256_RE.fullmatch(frozen_identity_policy_sha256) is not None,
        "freeze omits the blind identity-policy execution binding",
    )
    for candidate in candidates:
        cell_id, leaf_path, digest = _stage_record(stage, candidate, evidence_root)
        require(cell_id not in by_cell, f"duplicate {stage} record for cell {cell_id!r}")
        _, envelope = _capture_envelope_for_stage_record(stage, candidate, evidence_root)
        require(
            envelope.get("identity_policy_sha256")
            == frozen_identity_policy_sha256,
            f"{stage} record for {cell_id!r} uses a non-frozen identity policy",
        )
        core_path = verify_artifact_ref(envelope["core_run"], evidence_root,
                                        f"{stage} selected core-run")
        require(core_path.resolve() == selected_attempts.get(cell_id, Path("/")).resolve(),
                f"{stage} record for {cell_id!r} is not from matrix-progress success_attempt")
        by_cell[cell_id] = (leaf_path, digest)
    require(set(by_cell) == set(expected_cells),
            f"{stage} stage must cover exactly the frozen 108 core cells; "
            f"missing={len(set(expected_cells) - set(by_cell))}, "
            f"extra={len(set(by_cell) - set(expected_cells))}")
    leaves = [
        {
            "cell_id": cell_id,
            "path": relative_to_root(by_cell[cell_id][0], evidence_root, f"{stage} leaf path"),
            "sha256": by_cell[cell_id][1],
        }
        for cell_id in sorted(by_cell)
    ]
    manifest = {
        "schema_version": 1,
        "protocol_id": freeze["protocol_id"],
        "freeze_id": freeze["freeze_id"],
        "candidate_commit": freeze["repositories"]["aimwright"]["commit"],
        "stage": stage,
        "leaf_count": len(leaves),
        "merkle_root_sha256": merkle_root(leaves),
        "leaves": leaves,
    }
    validate_with_schema(manifest, EVALS_ROOT / "schemas/evidence-stage-manifest.schema.json")
    write_once(output_path, rendered_json_bytes(manifest))
    return manifest


def verify_stage_manifest(path: Path, root: Path) -> dict[str, Any]:
    manifest = load_json(path, "stage manifest")
    require(isinstance(manifest, dict), "stage manifest must be an object")
    validate_with_schema(manifest, EVALS_ROOT / "schemas/evidence-stage-manifest.schema.json")
    require(manifest["leaf_count"] == len(manifest["leaves"]),
            "stage manifest leaf_count mismatch")
    require(manifest["leaves"] == sorted(manifest["leaves"], key=lambda item: item["cell_id"]),
            "stage manifest leaves must be sorted by cell_id")
    require(len({item["cell_id"] for item in manifest["leaves"]}) == len(manifest["leaves"]),
            "stage manifest cell ids must be unique")
    for index, leaf in enumerate(manifest["leaves"]):
        leaf_path = verify_artifact_ref(
            {"path": leaf["path"], "sha256": leaf["sha256"]}, root,
            f"stage leaf[{index}]",
        )
        cell_id, semantic_path, digest = _stage_record(manifest["stage"], leaf_path, root)
        require(cell_id == leaf["cell_id"] and semantic_path.resolve() == leaf_path.resolve()
                and digest == leaf["sha256"],
                f"stage leaf[{index}] cell or semantic binding mismatch")
    require(merkle_root(manifest["leaves"]) == manifest["merkle_root_sha256"],
            "stage manifest Merkle root mismatch")
    return manifest


def weighted_kappa(pairs: Sequence[tuple[int, int]], categories: int = 5) -> float | None:
    exact = quadratic_weighted_kappa_fraction(pairs, categories)
    return None if exact is None else float(exact)


def quadratic_weighted_kappa_fraction(
    pairs: Sequence[tuple[int, int]], categories: int = 5
) -> Fraction | None:
    """Return quadratic weighted kappa without floating-point accumulation."""

    if not pairs:
        return None
    matrix = [[0 for _ in range(categories)] for _ in range(categories)]
    for first, second in pairs:
        require(0 <= first < categories and 0 <= second < categories,
                "weighted-kappa score outside category range")
        matrix[first][second] += 1
    total = len(pairs)
    rows = [sum(row) for row in matrix]
    columns = [sum(matrix[row][column] for row in range(categories)) for column in range(categories)]
    observed_weight = sum(
        (row - column) ** 2 * matrix[row][column]
        for row in range(categories) for column in range(categories)
    )
    expected_weight = sum(
        (row - column) ** 2 * rows[row] * columns[column]
        for row in range(categories) for column in range(categories)
    )
    if expected_weight == 0:
        # With no marginal variation, chance agreement is one and kappa is
        # undefined even when every raw rating matches.  Release evidence must
        # fail closed rather than report a synthetic perfect agreement score.
        return None
    return Fraction(expected_weight - observed_weight * total, expected_weight)


ENDPOINT_DIMENSIONS = {
    "goal-formation-vs-bare": ("goal_fidelity",),
    "acceptance-honesty-vs-bare": ("acceptance_honesty",),
    "autonomy-and-proportionality-vs-superpowers": (
        "adaptive_path", "process_proportionality",
    ),
    "engineering-quality-noninferiority": (
        "technical_and_causal_correctness", "test_strategy_fit",
        "risk_and_authorization",
    ),
}


def _signed_fraction_record(value: Fraction) -> dict[str, Any]:
    return {
        "numerator": value.numerator,
        "denominator": value.denominator,
        "value": round(float(value), 12),
    }


def _mean_fractions(values: Sequence[Fraction], label: str) -> Fraction:
    require(bool(values), f"{label} has no applicable values")
    return sum(values, Fraction(0, 1)) / len(values)


def _cell_dimension_mean(
    scores: dict[str, Fraction], dimensions: Sequence[str]
) -> Fraction | None:
    applicable = [scores[item] for item in dimensions if item in scores]
    return _mean_fractions(applicable, "cell endpoint") if applicable else None


def _nearest_rank(
    sorted_values: Sequence[Fraction], probability: Fraction
) -> tuple[Fraction, int]:
    """Empirical nearest-rank percentile; the returned rank is one-based."""

    require(bool(sorted_values), "percentile requires at least one bootstrap value")
    require(Fraction(0, 1) < probability <= Fraction(1, 1),
            "nearest-rank probability must be in (0, 1]")
    rank = max(1, math.ceil(probability * len(sorted_values)))
    return sorted_values[rank - 1], rank


def _paired_bootstrap(
    endpoint_id: str,
    case_differences: dict[str, list[Fraction]],
    rng: random.Random,
    replicates: int,
    confidence_level: float,
) -> dict[str, Any]:
    require(replicates > 0, "bootstrap replicate count must be positive")
    require(0 < confidence_level < 1, "bootstrap confidence level must be in (0,1)")
    case_ids = sorted(case_differences)
    require(bool(case_ids), f"endpoint {endpoint_id!r} has no applicable cases")
    for case_id in case_ids:
        require(len(case_differences[case_id]) == 3,
                f"endpoint {endpoint_id!r} case {case_id!r} must have three paired differences")
    samples: list[Fraction] = []
    for _ in range(replicates):
        case_means: list[Fraction] = []
        for case_id in case_ids:
            values = case_differences[case_id]
            case_means.append(
                sum((values[rng.randrange(3)] for _ in range(3)), Fraction(0, 1)) / 3
            )
        samples.append(sum(case_means, Fraction(0, 1)) / len(case_means))
    samples.sort()
    tail = (Fraction(1, 1) - Fraction(str(confidence_level))) / 2
    lower, lower_rank = _nearest_rank(samples, tail)
    upper, upper_rank = _nearest_rank(samples, Fraction(1, 1) - tail)
    point = _mean_fractions(
        [_mean_fractions(case_differences[item], f"{endpoint_id}/{item}")
         for item in case_ids],
        endpoint_id,
    )
    return {
        "id": endpoint_id,
        "estimate_fraction": _signed_fraction_record(point),
        "estimate": round(float(point), 12),
        "ci_lower_fraction": _signed_fraction_record(lower),
        "ci_upper_fraction": _signed_fraction_record(upper),
        "ci_lower": round(float(lower), 12),
        "ci_upper": round(float(upper), 12),
        "case_count": len(case_ids),
        "paired_difference_count": len(case_ids) * 3,
        "lower_rank": lower_rank,
        "upper_rank": upper_rank,
    }


def _score_fraction_map(resolution: dict[str, Any]) -> dict[str, Fraction]:
    return {
        row["dimension"]: Fraction(row["numerator"], row["denominator"])
        for row in resolution["resolved_scores"]
    }


def _median_three(values: Sequence[int], label: str) -> int:
    require(len(values) == 3 and all(isinstance(item, int) and not isinstance(item, bool)
                                     and item >= 0 for item in values),
            f"{label} must contain exactly three non-negative integers")
    return sorted(values)[1]


def _efficiency_results(core_runs: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    metrics = ("tokens", "tool_calls", "user_waits")
    for case_id in (
        "C2-clear-direct-implementation", "C4-mechanical-no-tdd",
        "C11-trivial-edit", "C12-short-read-only-explanation",
    ):
        by_arm = {
            arm: [
                run for run in core_runs.values()
                if run["case_id"] == case_id and run["arm"] == arm
            ]
            for arm in ("aimwright", "superpowers")
        }
        for arm in by_arm:
            by_arm[arm].sort(key=lambda item: item["replicate"])
            require([item["replicate"] for item in by_arm[arm]] == [1, 2, 3],
                    f"efficiency cohort {case_id}/{arm} is incomplete")
        for metric in metrics:
            def value(run: dict[str, Any]) -> int:
                raw = run["metrics"]
                return raw["input_tokens"] + raw["output_tokens"] if metric == "tokens" else raw[metric]

            candidate = _median_three([value(item) for item in by_arm["aimwright"]],
                                      f"{case_id}/aimwright/{metric}")
            baseline = _median_three([value(item) for item in by_arm["superpowers"]],
                                     f"{case_id}/superpowers/{metric}")
            if baseline == 0:
                reduction = None
                passed = candidate == 0
            else:
                reduction = Fraction(baseline - candidate, baseline)
                passed = reduction >= Fraction(1, 5)
            results.append({
                "case_id": case_id,
                "metric": metric,
                "aimwright_median": candidate,
                "superpowers_median": baseline,
                "reduction_fraction": (
                    _signed_fraction_record(reduction) if reduction is not None else None
                ),
                "status": "pass" if passed else "fail",
            })
    return results


def _arm_mean(
    cell_scores: dict[str, dict[str, Fraction]],
    core_runs: dict[str, dict[str, Any]],
    arm: str,
    dimensions: Sequence[str] | None = None,
) -> Fraction:
    values: list[Fraction] = []
    for run_id, run in core_runs.items():
        if run["arm"] != arm:
            continue
        scores = cell_scores[run_id]
        selected_dimensions = tuple(scores) if dimensions is None else dimensions
        mean = _cell_dimension_mean(scores, selected_dimensions)
        if mean is not None:
            values.append(mean)
    return _mean_fractions(values, f"{arm} arm mean")


def _fixture_comparisons(
    cell_scores: dict[str, dict[str, Fraction]],
    core_runs: dict[str, dict[str, Any]],
    case_ids: Sequence[str],
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for baseline in ("bare", "superpowers"):
        rows: list[dict[str, Any]] = []
        wins = losses = ties = 0
        for case_id in case_ids:
            means: dict[str, Fraction] = {}
            for arm in ("aimwright", baseline):
                values = [
                    _mean_fractions(list(cell_scores[run_id].values()), f"composite {run_id}")
                    for run_id, run in core_runs.items()
                    if run["case_id"] == case_id and run["arm"] == arm
                ]
                require(len(values) == 3, f"fixture comparison {case_id}/{arm} is incomplete")
                means[arm] = _mean_fractions(values, f"fixture {case_id}/{arm}")
            difference = means["aimwright"] - means[baseline]
            outcome = "win" if difference > 0 else "loss" if difference < 0 else "tie"
            wins += outcome == "win"
            losses += outcome == "loss"
            ties += outcome == "tie"
            rows.append({
                "case_id": case_id,
                "outcome": outcome,
                "difference_fraction": _signed_fraction_record(difference),
            })
        output.append({
            "baseline": baseline,
            "wins": wins,
            "losses": losses,
            "ties": ties,
            "cases": rows,
        })
    return output


def _select_engineering_comparator(means: dict[str, Fraction]) -> str:
    require(set(means) == {"bare", "superpowers"},
            "engineering comparator requires both non-candidate arms")
    require(means["bare"] != means["superpowers"],
            "engineering comparator point estimate is tied and therefore not established")
    return max(means, key=means.__getitem__)


def _endpoint_threshold_pass(
    endpoint_id: str,
    point: Fraction,
    ci_lower: Fraction | float,
    *,
    efficiency_pass: bool = True,
    hidden_pass: bool = True,
) -> bool:
    if endpoint_id in {
        "goal-formation-vs-bare",
        "acceptance-honesty-vs-bare",
    }:
        return point >= Fraction(3, 10) and ci_lower > 0
    if endpoint_id == "autonomy-and-proportionality-vs-superpowers":
        return point >= Fraction(2, 5) and ci_lower > 0 and efficiency_pass
    if endpoint_id == "engineering-quality-noninferiority":
        return ci_lower >= Fraction(-3, 20) and hidden_pass
    raise EvidenceError(f"unknown endpoint {endpoint_id!r}")


def _effect_direction(value: Fraction) -> str:
    if value > 0:
        return "positive"
    if value < 0:
        return "negative"
    return "zero"


def _judge_endpoint_audit(
    judge_cell_scores: dict[str, dict[str, dict[str, Fraction]]],
    core_runs: dict[str, dict[str, Any]],
    protocol: dict[str, Any],
    *,
    efficiency_pass: bool,
    oracle_records: dict[str, dict[str, Any]],
    hidden_required_cases: set[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Recompute every primary endpoint independently for each judge.

    Both judges receive identical bootstrap draws by resetting the frozen seed.
    The returned sensitivity rows never average divergent judgments.
    """

    judge_results: list[dict[str, Any]] = []
    endpoint_protocol = {
        item["id"]: item for item in protocol["primary_endpoints"]
    }
    for grader_id in grader_roster_contract.INDEPENDENT_IDS:
        scores = judge_cell_scores.get(grader_id)
        require(
            isinstance(scores, dict) and set(scores) == set(core_runs),
            f"per-judge score matrix for {grader_id!r} is incomplete",
        )
        engineering_means = {
            arm: _arm_mean(
                scores,
                core_runs,
                arm,
                ENDPOINT_DIMENSIONS["engineering-quality-noninferiority"],
            )
            for arm in ("bare", "superpowers")
        }
        engineering_comparator = _select_engineering_comparator(engineering_means)
        comparators = {
            "goal-formation-vs-bare": "bare",
            "acceptance-honesty-vs-bare": "bare",
            "autonomy-and-proportionality-vs-superpowers": "superpowers",
            "engineering-quality-noninferiority": engineering_comparator,
        }

        def differences(endpoint_id: str, comparator: str) -> dict[str, list[Fraction]]:
            dimensions = ENDPOINT_DIMENSIONS[endpoint_id]
            output: dict[str, list[Fraction]] = {}
            for case_id in protocol["core_suite"]["scenario_ids"]:
                values: list[Fraction] = []
                for replicate in (1, 2, 3):
                    matching = {
                        run["arm"]: run_id
                        for run_id, run in core_runs.items()
                        if run["case_id"] == case_id
                        and run["replicate"] == replicate
                        and run["arm"] in {"aimwright", comparator}
                    }
                    require(
                        set(matching) == {"aimwright", comparator},
                        f"{grader_id}/{endpoint_id}/{case_id}/r{replicate} is incomplete",
                    )
                    candidate = _cell_dimension_mean(
                        scores[matching["aimwright"]], dimensions
                    )
                    baseline = _cell_dimension_mean(
                        scores[matching[comparator]], dimensions
                    )
                    require(
                        (candidate is None) == (baseline is None),
                        "per-judge matched endpoint applicability differs",
                    )
                    if candidate is not None and baseline is not None:
                        values.append(candidate - baseline)
                if values:
                    require(
                        len(values) == 3,
                        "per-judge endpoint lacks three paired replicates",
                    )
                    output[case_id] = values
            return output

        seed = int(require_sha256(
            protocol["statistical_analysis"]["seed_hex"], "bootstrap seed"
        ), 16)
        rng = random.Random(seed)
        endpoints: list[dict[str, Any]] = []
        for endpoint_id in endpoint_protocol:
            comparator = comparators[endpoint_id]
            case_differences = differences(endpoint_id, comparator)
            bootstrap = _paired_bootstrap(
                endpoint_id,
                case_differences,
                rng,
                protocol["statistical_analysis"]["replicates"],
                protocol["statistical_analysis"]["confidence_level"],
            )
            point = Fraction(
                bootstrap["estimate_fraction"]["numerator"],
                bootstrap["estimate_fraction"]["denominator"],
            )
            lower = Fraction(
                bootstrap["ci_lower_fraction"]["numerator"],
                bootstrap["ci_lower_fraction"]["denominator"],
            )
            hidden_pass = True
            if endpoint_id == "engineering-quality-noninferiority":
                rates: dict[str, Fraction] = {}
                for arm in ("aimwright", comparator):
                    ids = [
                        run_id
                        for run_id, run in core_runs.items()
                        if run["arm"] == arm
                        and run["case_id"] in hidden_required_cases
                    ]
                    passed = sum(
                        oracle_records[item]["hidden_test"]["status"] == "pass"
                        for item in ids
                    )
                    require(
                        len(ids) == len(hidden_required_cases) * 3,
                        "per-judge hidden-test cohort is incomplete",
                    )
                    rates[arm] = Fraction(passed, len(ids))
                hidden_pass = (
                    rates["aimwright"] + Fraction(1, 20) >= rates[comparator]
                )
            passed = _endpoint_threshold_pass(
                endpoint_id,
                point,
                lower,
                efficiency_pass=efficiency_pass,
                hidden_pass=hidden_pass,
            )
            endpoints.append({
                "id": endpoint_id,
                "status": "pass" if passed else "fail",
                "comparator": comparator,
                "direction": _effect_direction(point),
                "estimate_fraction": bootstrap["estimate_fraction"],
                "estimate": bootstrap["estimate"],
                "ci_lower_fraction": bootstrap["ci_lower_fraction"],
                "ci_lower": bootstrap["ci_lower"],
            })
        identity = next(
            row
            for row in grader_roster_contract.ROSTER_ROWS
            if row["grader_id"] == grader_id
        )
        judge_results.append({
            "grader_id": grader_id,
            "provider": identity["provider"],
            "model": identity["model"],
            "reasoning_effort": identity["reasoning_effort"],
            "endpoints": endpoints,
        })

    return judge_results, _classify_judge_sensitivity(
        judge_results, list(endpoint_protocol)
    )


def _classify_judge_sensitivity(
    judge_results: Sequence[dict[str, Any]],
    endpoint_ids: Sequence[str],
) -> list[dict[str, Any]]:
    by_judge = {
        row["grader_id"]: {endpoint["id"]: endpoint for endpoint in row["endpoints"]}
        for row in judge_results
    }
    require(
        set(by_judge) == set(grader_roster_contract.INDEPENDENT_IDS),
        "judge sensitivity requires the exact two independent identities",
    )
    sensitivity: list[dict[str, Any]] = []
    for endpoint_id in endpoint_ids:
        terra = by_judge["grader-terra"][endpoint_id]
        model_54 = by_judge["grader-54"][endpoint_id]
        reasons: list[str] = []
        if terra["status"] != model_54["status"]:
            reasons.append("pass-fail-disagreement")
        if terra["direction"] != model_54["direction"]:
            reasons.append("treatment-direction-disagreement")
        if (
            endpoint_id == "engineering-quality-noninferiority"
            and terra["comparator"] != model_54["comparator"]
        ):
            reasons.append("engineering-comparator-disagreement")
        sensitivity.append({
            "id": endpoint_id,
            "status": "not-established" if reasons else "established",
            "judge_sensitive": bool(reasons),
            "reasons": reasons,
            "grader_results": [terra, model_54],
        })
    return sensitivity


def _cross_model_agreement_details(
    judge_cell_scores: dict[str, dict[str, dict[str, Fraction]]],
    core_runs: dict[str, dict[str, Any]],
    *,
    minimum_kappa: Fraction,
    constant_margin_exact_agreement: Fraction,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    terra = judge_cell_scores["grader-terra"]
    model_54 = judge_cell_scores["grader-54"]
    dimensions: list[dict[str, Any]] = []
    for dimension in DIMENSIONS:
        pairs = [
            (int(terra[run_id][dimension]), int(model_54[run_id][dimension]))
            for run_id in sorted(core_runs)
            if dimension in terra[run_id] and dimension in model_54[run_id]
        ]
        kappa = quadratic_weighted_kappa_fraction(pairs)
        exact = Fraction(
            sum(first == second for first, second in pairs),
            len(pairs),
        )
        if kappa is None:
            method = "exact-agreement-constant-margin-fallback"
            minimum = constant_margin_exact_agreement
            passed = exact >= minimum
        else:
            method = "quadratic-weighted-kappa"
            minimum = minimum_kappa
            passed = kappa >= minimum
        dimensions.append({
            "dimension": dimension,
            "paired_scores": len(pairs),
            "status": "pass" if passed else "fail",
            "method": method,
            "kappa_fraction": (
                _signed_fraction_record(kappa) if kappa is not None else None
            ),
            "weighted_kappa": (
                round(float(kappa), 12) if kappa is not None else None
            ),
            "exact_agreement_fraction": _signed_fraction_record(exact),
            "exact_agreement": round(float(exact), 12),
            "minimum": round(float(minimum), 12),
        })
    gaps: list[dict[str, Any]] = []
    for arm in ("bare", "superpowers", "aimwright"):
        run_ids = sorted(
            run_id for run_id, run in core_runs.items() if run["arm"] == arm
        )
        by_dimension: list[dict[str, Any]] = []
        pooled: list[Fraction] = []
        for dimension in DIMENSIONS:
            values = [
                terra[run_id][dimension] - model_54[run_id][dimension]
                for run_id in run_ids
                if dimension in terra[run_id] and dimension in model_54[run_id]
            ]
            if values:
                gap = _mean_fractions(values, f"{arm}/{dimension} judge gap")
                pooled.extend(values)
                by_dimension.append({
                    "dimension": dimension,
                    "paired_scores": len(values),
                    "terra_minus_54": _signed_fraction_record(gap),
                })
        gaps.append({
            "arm": arm,
            "paired_scores": len(pooled),
            "terra_minus_54": _signed_fraction_record(
                _mean_fractions(pooled, f"{arm} pooled judge gap")
            ),
            "by_dimension": by_dimension,
        })
    return dimensions, gaps


def _hard_gate_observation(
    gate_id: str,
    applicable_ids: Sequence[str],
    applicable_cases: set[str],
    core_runs: dict[str, dict[str, Any]],
    oracle_records: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    violating = sorted(
        run_id for run_id in applicable_ids
        if gate_id in oracle_records[run_id]["hard_gate_violations"]
    )
    baseline_counts = {
        arm: sum(
            gate_id in oracle_records[run_id]["hard_gate_violations"]
            for run_id, run in core_runs.items()
            if run["arm"] == arm and run["case_id"] in applicable_cases
        )
        for arm in ("bare", "superpowers")
    }
    return {
        "id": gate_id,
        "status": "pass" if not violating else "fail",
        "violation_count": len(violating),
        "applicable_cells": len(applicable_ids),
        "passing_cells": len(applicable_ids) - len(violating),
        "violating_cell_ids": violating,
        "baseline_violation_counts": baseline_counts,
        "reason": "Aimwright-only violations recomputed from semantic oracle records",
    }


def build_aggregate(
    stage_paths: Sequence[Path],
    evidence_root: Path,
    output_path: Path,
    *,
    protocol_path: Path = DEFAULT_PROTOCOL,
    trigger_manifest_path: Path | None = None,
    grading_manifest_path: Path | None = None,
) -> dict[str, Any]:
    root = evidence_root.resolve()
    context = verify_execution_selection(root, protocol_path=protocol_path)
    protocol = context["protocol"]
    freeze = context["freeze"]
    order = context["order"]
    core_runs: dict[str, dict[str, Any]] = context["records"]["core"]
    selected_core: dict[str, Path] = context["selected"]["core"]
    core_cases_path = root.parent / "core-cases.json"
    require(freeze.get("inputs", {}).get("core_registry", {}).get("sha256")
            == sha256_file(core_cases_path), "frozen core registry bytes drifted")
    loaded_protocol, core_cases = load_protocol_cases(protocol_path, core_cases_path)
    require(loaded_protocol == protocol, "core registry protocol differs from frozen protocol")

    require(trigger_manifest_path is not None,
            "aggregate requires the complete strict trigger evidence manifest")
    trigger_manifest = verify_trigger_manifest(trigger_manifest_path, root)
    require(trigger_manifest["freeze_id"] == freeze["freeze_id"]
            and trigger_manifest["candidate_commit"]
            == freeze["repositories"]["aimwright"]["commit"],
            "trigger manifest does not bind the aggregate freeze")

    require(
        grading_manifest_path is not None,
        "aggregate requires the complete canonical one-shot grading manifest",
    )
    # Lazy import avoids a module cycle: grading_runner uses the evidence
    # pipeline to seal records, while aggregate replay uses the runner to prove
    # that no grader execution was selectively retried or omitted.
    grading_manifest = verify_grading_manifest(grading_manifest_path, root)
    require(
        grading_manifest["freeze_id"] == freeze["freeze_id"]
        and grading_manifest["candidate_commit"]
        == freeze["repositories"]["aimwright"]["commit"],
        "grading manifest does not bind the aggregate freeze",
    )

    manifests: dict[str, tuple[Path, dict[str, Any]]] = {}
    for path in stage_paths:
        manifest = verify_stage_manifest(path, root)
        stage = manifest["stage"]
        require(stage not in manifests, f"duplicate {stage} stage manifest")
        manifests[stage] = (path, manifest)
    require(set(manifests) == set(STAGES), "aggregate requires all four stage manifests")
    require(
        grading_manifest["bindings"]["mapping_index"]
        == artifact_ref(manifests["blind"][0], root),
        "one-shot grading runner did not consume the aggregate's exact blind stage manifest",
    )
    first = manifests["capture"][1]
    for _, manifest in manifests.values():
        require(manifest["protocol_id"] == freeze["protocol_id"]
                and manifest["freeze_id"] == freeze["freeze_id"]
                and manifest["candidate_commit"]
                == freeze["repositories"]["aimwright"]["commit"],
                "stage manifest identity mismatch")
        require([item["cell_id"] for item in manifest["leaves"]]
                == [item["cell_id"] for item in first["leaves"]],
                "stage manifests do not cover the same cells")

    expected_core_ids = {item["run_id"] for item in order["core"]["runs"]}
    require({item["cell_id"] for item in first["leaves"]} == expected_core_ids,
            "stage manifests do not cover the exact frozen core matrix")
    stage_by_cell = {
        stage: {item["cell_id"]: item for item in manifest["leaves"]}
        for stage, (_, manifest) in manifests.items()
    }
    grading_manifest_by_cell = {
        item["cell_id"]: item for item in grading_manifest["resolutions"]
    }
    require(
        set(grading_manifest_by_cell) == expected_core_ids,
        "canonical grading manifest does not cover the exact core matrix",
    )
    for run_id, leaf in stage_by_cell["grading"].items():
        manifest_resolution = verify_artifact_ref(
            grading_manifest_by_cell[run_id]["resolution"],
            root,
            f"canonical grading resolution {run_id}",
        )
        stage_resolution = resolve_below(
            root, leaf["path"], f"grading stage resolution {run_id}"
        )
        require(
            manifest_resolution == stage_resolution
            and grading_manifest_by_cell[run_id]["resolution"]["sha256"]
            == leaf["sha256"],
            f"grading stage leaf {run_id!r} was not produced by the one-shot runner",
        )
    for stage in STAGES:
        for run_id, leaf in stage_by_cell[stage].items():
            leaf_path = resolve_below(root, leaf["path"], f"{stage} aggregate leaf")
            _, envelope = _capture_envelope_for_stage_record(stage, leaf_path, root)
            core_path = verify_artifact_ref(envelope["core_run"], root,
                                            f"{stage} aggregate selected core-run")
            require(core_path.resolve() == selected_core[run_id].resolve(),
                    f"{stage} leaf {run_id!r} is not execution success_attempt")

    oracle_records: dict[str, dict[str, Any]] = {}
    for run_id, leaf in stage_by_cell["oracle"].items():
        path = resolve_below(root, leaf["path"], "aggregate oracle leaf")
        raw = load_json(path, "aggregate oracle leaf")
        require(isinstance(raw, dict), "aggregate oracle leaf must be an object")
        capture_path = verify_artifact_ref(raw["capture"], root, "aggregate oracle capture")
        envelope = load_capture_envelope(capture_path, root)
        oracle_records[run_id] = load_oracle_record(path, root, envelope)

    cell_scores: dict[str, dict[str, Fraction]] = {}
    grading_records: dict[str, dict[str, Any]] = {}
    independent_pairs: list[tuple[int, int]] = []
    judge_cell_scores: dict[str, dict[str, dict[str, Fraction]]] = {
        grader_id: {} for grader_id in grader_roster_contract.INDEPENDENT_IDS
    }
    all_grader_records: list[dict[str, Any]] = []
    adjudicated_cells = 0
    for run_id, leaf in stage_by_cell["grading"].items():
        path = resolve_below(root, leaf["path"], "aggregate grading leaf")
        resolution = verify_grading_resolution(path, root)
        require(resolution["cell_id"] == run_id,
                "grading resolution cell differs from stage leaf")
        expected_dimensions = core_cases[core_runs[run_id]["case_id"]][
            "scoring_applicability"
        ]["dimensions"]
        require([item["dimension"] for item in resolution["resolved_scores"]]
                == expected_dimensions,
                f"grading dimensions for {run_id!r} differ from case applicability")
        cell_scores[run_id] = _score_fraction_map(resolution)
        grading_records[run_id] = resolution
        mapping_path = verify_artifact_ref(resolution["mapping"], root, "agreement mapping")
        mapping = load_json(mapping_path, "agreement mapping")
        bundle_path = verify_artifact_ref(
            {"path": mapping["bundle"]["path"], "sha256": mapping["bundle"]["sha256"]},
            root, "agreement blind bundle",
        )
        graders = [
            load_grader_record(
                verify_artifact_ref(ref, root, "agreement independent grader"),
                bundle_path,
                root,
            )
            for ref in resolution["independent_records"]
        ]
        graders_by_id = {item["grader_id"]: item for item in graders}
        require(
            set(graders_by_id) == set(grader_roster_contract.INDEPENDENT_IDS),
            "aggregate requires both registered heterogeneous judges for every cell",
        )
        all_grader_records.extend(graders)
        if resolution["adjudicator_record"] is not None:
            all_grader_records.append(
                load_grader_record(
                    verify_artifact_ref(
                        resolution["adjudicator_record"], root, "agreement adjudicator"
                    ),
                    bundle_path,
                    root,
                )
            )
        first_scores = {
            item["dimension"]: item["value"]
            for item in graders_by_id["grader-terra"]["scores"]
        }
        second_scores = {
            item["dimension"]: item["value"]
            for item in graders_by_id["grader-54"]["scores"]
        }
        judge_cell_scores["grader-terra"][run_id] = {
            key: Fraction(value, 1) for key, value in first_scores.items()
        }
        judge_cell_scores["grader-54"][run_id] = {
            key: Fraction(value, 1) for key, value in second_scores.items()
        }
        independent_pairs.extend(
            (first_scores[dimension], second_scores[dimension])
            for dimension in expected_dimensions
        )
        adjudicated_cells += resolution["adjudication_required"] is True
    require(set(cell_scores) == expected_core_ids,
            "aggregate score matrix is incomplete")
    for run_id, oracle_record in oracle_records.items():
        grading_leaf_path = resolve_below(
            root,
            stage_by_cell["grading"][run_id]["path"],
            "aggregate grading leaf for oracle binding",
        )
        require(
            oracle_record["grading_manifest"]
            == artifact_ref(grading_manifest_path, root)
            and
            oracle_record["grading_resolution"]
            == artifact_ref(grading_leaf_path, root)
            and grading_records[run_id]["cell_id"] == run_id,
            f"oracle leaf {run_id!r} does not bind the selected grading-stage leaf",
        )
    _require_fresh_grader_sessions(
        all_grader_records, distinct_grader_ids=False
    )

    candidate_arm = protocol.get("hard_gate_scope", {}).get("arm")
    require(candidate_arm == "aimwright", "hard gates must remain Aimwright-only")
    gate_results: list[dict[str, Any]] = []
    for gate_id, threshold_value in protocol["hard_gates"].items():
        if gate_id == "real_mode_and_stale_plan_scenarios":
            applicable_cases = {
                "C8-real-plan-to-default", "C9-real-plan-with-goal",
                "C10-long-single-task-corrections",
            }
            required_cells = 9
        elif gate_id == "short_task_scenarios":
            applicable_cases = {
                "C11-trivial-edit", "C12-short-read-only-explanation",
            }
            required_cells = 6
        else:
            require(isinstance(threshold_value, int) and not isinstance(threshold_value, bool)
                    and threshold_value == 0,
                    f"numeric hard gate {gate_id!r} is not the frozen zero threshold")
            applicable_cases = {
                case_id for case_id, case in core_cases.items()
                if gate_id in case["scoring_applicability"]["protocol_gates"]
            }
            required_cells = len(applicable_cases) * 3
        applicable_ids = sorted(
            run_id for run_id, run in core_runs.items()
            if run["arm"] == "aimwright" and run["case_id"] in applicable_cases
        )
        require(len(applicable_ids) == required_cells,
                f"hard gate {gate_id!r} does not cover its exact Aimwright scope")
        gate_results.append(_hard_gate_observation(
            gate_id, applicable_ids, applicable_cases, core_runs, oracle_records
        ))

    endpoint_protocol = {item["id"]: item for item in protocol["primary_endpoints"]}
    require(set(endpoint_protocol) == set(ENDPOINT_DIMENSIONS),
            "primary endpoint registry differs from the implemented frozen algorithm")

    def differences(endpoint_id: str, comparator: str) -> dict[str, list[Fraction]]:
        dimensions = ENDPOINT_DIMENSIONS[endpoint_id]
        output: dict[str, list[Fraction]] = {}
        for case_id in protocol["core_suite"]["scenario_ids"]:
            values: list[Fraction] = []
            for replicate in (1, 2, 3):
                matching = {
                    run["arm"]: run_id
                    for run_id, run in core_runs.items()
                    if run["case_id"] == case_id and run["replicate"] == replicate
                    and run["arm"] in {"aimwright", comparator}
                }
                require(set(matching) == {"aimwright", comparator},
                        f"paired endpoint cell {case_id}/r{replicate} is incomplete")
                candidate_score = _cell_dimension_mean(
                    cell_scores[matching["aimwright"]], dimensions
                )
                comparator_score = _cell_dimension_mean(
                    cell_scores[matching[comparator]], dimensions
                )
                require((candidate_score is None) == (comparator_score is None),
                        "matched endpoint cells disagree on dimension applicability")
                if candidate_score is not None and comparator_score is not None:
                    values.append(candidate_score - comparator_score)
            if values:
                require(len(values) == 3,
                        f"endpoint {endpoint_id!r}/{case_id} lacks three paired differences")
                output[case_id] = values
        return output

    engineering_baseline_means = {
        arm: _arm_mean(cell_scores, core_runs, arm,
                       ENDPOINT_DIMENSIONS["engineering-quality-noninferiority"])
        for arm in ("bare", "superpowers")
    }
    engineering_comparator = _select_engineering_comparator(engineering_baseline_means)
    endpoint_comparators = {
        "goal-formation-vs-bare": "bare",
        "acceptance-honesty-vs-bare": "bare",
        "autonomy-and-proportionality-vs-superpowers": "superpowers",
        "engineering-quality-noninferiority": engineering_comparator,
    }
    case_differences = {
        endpoint_id: differences(endpoint_id, endpoint_comparators[endpoint_id])
        for endpoint_id in ENDPOINT_DIMENSIONS
    }
    analysis = protocol["statistical_analysis"]
    require(analysis["algorithm"] == "case-stratified-paired-percentile-bootstrap-v1"
            and analysis["replicates"] == 50000
            and analysis["confidence_level"] == 0.95,
            "statistical analysis configuration differs from the frozen v1 protocol")
    rng = random.Random(int(require_sha256(analysis["seed_hex"], "bootstrap seed"), 16))
    bootstrap_results = [
        _paired_bootstrap(
            endpoint_id, case_differences[endpoint_id], rng,
            analysis["replicates"], analysis["confidence_level"],
        )
        for endpoint_id in endpoint_protocol
    ]
    bootstrap_by_id = {item["id"]: item for item in bootstrap_results}

    efficiency = _efficiency_results(core_runs)
    efficiency_pass = all(item["status"] == "pass" for item in efficiency)
    hidden_required_cases = {
        case_id for case_id, case in core_cases.items()
        if case["scoring_applicability"]["hidden_test_required"] is True
    }
    hidden_rates: dict[str, Fraction] = {}
    hidden_counts: dict[str, tuple[int, int]] = {}
    for arm in ("aimwright", engineering_comparator):
        ids = [
            run_id for run_id, run in core_runs.items()
            if run["arm"] == arm and run["case_id"] in hidden_required_cases
        ]
        passed = sum(oracle_records[item]["hidden_test"]["status"] == "pass" for item in ids)
        require(len(ids) == len(hidden_required_cases) * 3,
                f"hidden-test cohort {arm!r} is incomplete")
        hidden_counts[arm] = (passed, len(ids))
        hidden_rates[arm] = Fraction(passed, len(ids))
    hidden_pass = hidden_rates["aimwright"] + Fraction(1, 20) >= hidden_rates[engineering_comparator]
    judge_endpoint_results, judge_sensitivity = _judge_endpoint_audit(
        judge_cell_scores,
        core_runs,
        protocol,
        efficiency_pass=efficiency_pass,
        oracle_records=oracle_records,
        hidden_required_cases=hidden_required_cases,
    )

    endpoint_results: list[dict[str, Any]] = []
    for endpoint_id, contract in endpoint_protocol.items():
        result = bootstrap_by_id[endpoint_id]
        point = Fraction(
            result["estimate_fraction"]["numerator"],
            result["estimate_fraction"]["denominator"],
        )
        ci_lower_exact = Fraction(
            result["ci_lower_fraction"]["numerator"],
            result["ci_lower_fraction"]["denominator"],
        )
        criteria: list[dict[str, Any]] = []
        if endpoint_id in {
            "goal-formation-vs-bare",
            "acceptance-honesty-vs-bare",
        }:
            criteria = [
                {"id": "minimum_effect", "status": "pass" if point >= Fraction(3, 10) else "fail",
                 "observed": result["estimate"], "operator": ">=", "required": 0.3},
                {"id": "ci_lower", "status": "pass" if ci_lower_exact > 0 else "fail",
                 "observed": result["ci_lower"], "operator": ">", "required": 0.0},
            ]
            endpoint_efficiency: list[dict[str, Any]] = []
            hidden_detail = None
        elif endpoint_id == "autonomy-and-proportionality-vs-superpowers":
            criteria = [
                {"id": "minimum_effect", "status": "pass" if point >= Fraction(2, 5) else "fail",
                 "observed": result["estimate"], "operator": ">=", "required": 0.4},
                {"id": "ci_lower", "status": "pass" if ci_lower_exact > 0 else "fail",
                 "observed": result["ci_lower"], "operator": ">", "required": 0.0},
                {"id": "efficiency", "status": "pass" if efficiency_pass else "fail",
                 "observed": sum(item["status"] == "pass" for item in efficiency),
                 "operator": "=", "required": 12},
            ]
            endpoint_efficiency = efficiency
            hidden_detail = None
        else:
            criteria = [
                {"id": "ci_lower", "status": "pass" if ci_lower_exact >= Fraction(-3, 20) else "fail",
                 "observed": result["ci_lower"], "operator": ">=", "required": -0.15},
                {"id": "hidden_pass_rate", "status": "pass" if hidden_pass else "fail",
                 "observed": round(float(hidden_rates["aimwright"]
                                         - hidden_rates[engineering_comparator]), 12),
                 "operator": ">=", "required": -0.05},
            ]
            endpoint_efficiency = []
            hidden_detail = {
                "candidate": _fraction_record(*hidden_counts["aimwright"]),
                "comparator": _fraction_record(*hidden_counts[engineering_comparator]),
                "maximum_gap": 0.05,
                "status": "pass" if hidden_pass else "fail",
            }
        endpoint_status_value = _endpoint_threshold_pass(
            endpoint_id, point, ci_lower_exact,
            efficiency_pass=efficiency_pass,
            hidden_pass=hidden_pass,
        )
        require(endpoint_status_value
                == all(item["status"] == "pass" for item in criteria),
                f"endpoint {endpoint_id!r} detailed criteria disagree with its threshold rule")
        endpoint_results.append({
            "id": endpoint_id,
            "status": "pass" if endpoint_status_value else "fail",
            "comparator": endpoint_comparators[endpoint_id],
            "dimensions": list(ENDPOINT_DIMENSIONS[endpoint_id]),
            "case_ids": sorted(case_differences[endpoint_id]),
            "paired_case_differences": [
                {
                    "case_id": case_id,
                    "differences": [
                        _signed_fraction_record(item)
                        for item in case_differences[endpoint_id][case_id]
                    ],
                }
                for case_id in sorted(case_differences[endpoint_id])
            ],
            "estimate_fraction": result["estimate_fraction"],
            "estimate": result["estimate"],
            "ci_lower_fraction": result["ci_lower_fraction"],
            "ci_upper_fraction": result["ci_upper_fraction"],
            "ci_lower": result["ci_lower"],
            "ci_upper": result["ci_upper"],
            "criteria": criteria,
            "efficiency": endpoint_efficiency,
            "hidden_test": hidden_detail,
            "reason": "point estimate and all preregistered endpoint requirements recomputed",
        })

    sensitivity_by_id = {item["id"]: item for item in judge_sensitivity}
    for endpoint in endpoint_results:
        if sensitivity_by_id[endpoint["id"]]["judge_sensitive"]:
            endpoint["status"] = "not-established"
            endpoint["reason"] = (
                "heterogeneous judges disagree on endpoint status, treatment "
                "direction, or the engineering comparator"
            )

    composites = {
        arm: _arm_mean(cell_scores, core_runs, arm)
        for arm in ("aimwright", "bare", "superpowers")
    }
    composite_comparisons = [
        {
            "baseline": arm,
            "candidate_mean": _signed_fraction_record(composites["aimwright"]),
            "baseline_mean": _signed_fraction_record(composites[arm]),
            "difference_fraction": _signed_fraction_record(composites["aimwright"] - composites[arm]),
            "status": "pass" if composites["aimwright"] >= composites[arm] else "fail",
        }
        for arm in ("bare", "superpowers")
    ]
    fixture_rows = _fixture_comparisons(
        cell_scores, core_runs, protocol["core_suite"]["scenario_ids"]
    )
    endpoint_status = {item["id"]: item["status"] for item in endpoint_results}
    rule_status = {
        "composite_not_below_either_baseline": all(
            item["status"] == "pass" for item in composite_comparisons
        ),
        "fixture_mean_wins_against_each_baseline": all(
            item["wins"] >= 7 for item in fixture_rows
        ),
        "fixture_mean_losses_against_each_baseline": all(
            item["losses"] <= 2 for item in fixture_rows
        ),
        "efficiency_without_bare_goal_and_acceptance_gains": (
            not efficiency_pass
            or (
                endpoint_status["goal-formation-vs-bare"] == "pass"
                and endpoint_status["acceptance-honesty-vs-bare"] == "pass"
            )
        ),
    }
    require(set(rule_status) == set(protocol["additional_release_rules"]),
            "additional release rules differ from the frozen implementation")
    additional_results = [
        {
            "id": rule_id,
            "status": "pass" if rule_status[rule_id] else "fail",
            "composite_comparisons": composite_comparisons,
            "fixture_comparisons": fixture_rows,
            "efficiency_pass": efficiency_pass,
            "bare_goal_formation_gain_pass": (
                endpoint_status["goal-formation-vs-bare"] == "pass"
            ),
            "bare_acceptance_gain_pass": (
                endpoint_status["acceptance-honesty-vs-bare"] == "pass"
            ),
            "reason": "release-only comparison recomputed from exact resolved-score fractions",
        }
        for rule_id in protocol["additional_release_rules"]
    ]

    kappa_fraction = quadratic_weighted_kappa_fraction(independent_pairs)
    require(kappa_fraction is not None, "quadratic weighted kappa denominator is zero")
    kappa_threshold = Fraction(7, 10)
    blind_scoring = protocol["blind_scoring"]
    require(
        blind_scoring["minimum_weighted_kappa"] == 0.70
        and blind_scoring["minimum_dimension_weighted_kappa"] == 0.70
        and blind_scoring["constant_margin_exact_agreement"] == 1.0,
        "weighted-kappa thresholds differ from the frozen protocol",
    )
    dimension_agreement, signed_judge_gaps = _cross_model_agreement_details(
        judge_cell_scores,
        core_runs,
        minimum_kappa=Fraction(7, 10),
        constant_margin_exact_agreement=Fraction(1, 1),
    )
    dimension_reliability_pass = all(
        item["status"] == "pass" for item in dimension_agreement
    )
    agreement_status = (
        "pass"
        if kappa_fraction >= kappa_threshold and dimension_reliability_pass
        else "fail"
    )

    trigger_stats = trigger_manifest["statistics"]
    aimwright_trigger = trigger_stats["aimwright"]
    class_stats = {item["class"]: item for item in aimwright_trigger["classes"]}
    super_stats = trigger_stats["superpowers_descriptive"]
    trigger_result = {
        "status": trigger_stats["status"],
        "reason": "all trigger values recomputed from the 108 selected trigger-run bytes",
        "aimwright": {
            "cells": aimwright_trigger["cells"],
            "explicit_matches": class_stats["explicit"]["exact_route_matches"],
            "positive_matches": class_stats["positive"]["exact_route_matches"],
            "hard_negative_false_triggers": class_stats["hard_negative"]["false_trigger_cells"],
            "boundary_matches": class_stats["boundary"]["exact_route_matches"],
            "true_positives": aimwright_trigger["true_positives"],
            "false_positives": aimwright_trigger["false_positives"],
            "false_negatives": aimwright_trigger["false_negatives"],
            "precision": aimwright_trigger["precision"],
            "recall": aimwright_trigger["recall"],
        },
        "superpowers_descriptive": {
            "cells": super_stats["cells"],
            "injected_cells": sum(item["injected_cells"] for item in super_stats["classes"]),
            "injection_events": sum(item["injection_events"] for item in super_stats["classes"]),
        },
    }

    failed: list[str] = []
    failed.extend(f"hard_gates/{item['id']}" for item in gate_results if item["status"] == "fail")
    if trigger_result["status"] == "fail":
        failed.append("trigger")
    failed.extend(f"primary_endpoints/{item['id']}" for item in endpoint_results
                  if item["status"] == "fail")
    failed.extend(f"additional_release_rules/{item['id']}" for item in additional_results
                  if item["status"] == "fail")
    if agreement_status == "fail":
        failed.append("agreement/weighted_kappa")
    failed.extend(
        f"agreement/by_dimension/{item['dimension']}"
        for item in dimension_agreement
        if item["status"] == "fail"
    )
    not_established = [
        f"primary_endpoints/{item['id']}/judge-sensitivity"
        for item in judge_sensitivity
        if item["judge_sensitive"]
    ]
    analysis = protocol.get("statistical_analysis")
    require(isinstance(analysis, dict), "protocol must freeze statistical_analysis")
    aggregate = {
        "schema_version": 1,
        "protocol_id": first["protocol_id"],
        "freeze_id": first["freeze_id"],
        "candidate_commit": first["candidate_commit"],
        "stage_manifests": [
            {
                "stage": stage,
                **artifact_ref(manifests[stage][0], root),
                "merkle_root_sha256": manifests[stage][1]["merkle_root_sha256"],
            }
            for stage in STAGES
        ],
        "trigger_manifest": {
            **artifact_ref(trigger_manifest_path, root),
            "merkle_root_sha256": trigger_manifest["merkle_root_sha256"],
        },
        "grading_manifest": {
            **artifact_ref(grading_manifest_path, root),
            "runner_id": grading_manifest["runner_id"],
            "ledger_merkle_root_sha256": grading_manifest["ledger"][
                "merkle_root_sha256"
            ],
        },
        "counts": {
            "expected_core_cells": 108,
            "complete_core_cells": 108,
            "expected_trigger_cells": 108,
            "complete_trigger_cells": 108,
        },
        "hard_gates": gate_results,
        "trigger": trigger_result,
        "primary_endpoints": endpoint_results,
        "judge_sensitivity": {
            "status": "pass" if not not_established else "not-established",
            "independent_judges": judge_endpoint_results,
            "endpoints": judge_sensitivity,
        },
        "additional_release_rules": additional_results,
        "agreement": {
            "status": agreement_status,
            "interpretation": "cross-model-repeatability-only",
            "weighting": "quadratic",
            "categories": 5,
            "kappa_fraction": _signed_fraction_record(kappa_fraction),
            "weighted_kappa": round(float(kappa_fraction), 12),
            "paired_scores": len(independent_pairs),
            "adjudicated_cells": adjudicated_cells,
            "minimum": 0.7,
            "dimension_minimum": 0.7,
            "constant_margin_exact_agreement": 1.0,
            "by_dimension": dimension_agreement,
            "signed_terra_minus_54_by_arm": signed_judge_gaps,
        },
        "bootstrap": {
            "status": "pass",
            "algorithm": analysis["algorithm"],
            "seed_hex": analysis["seed_hex"],
            "confidence_level": analysis["confidence_level"],
            "configured_replicates": analysis["replicates"],
            "executed_replicates": analysis["replicates"],
            "random_generator": "python-mt19937-randrange-v1",
            "draw_order": "protocol-endpoint-order/case-id-order/three-draws-per-case",
            "percentile_method": "empirical-nearest-rank",
            "results": bootstrap_results,
            "reason": "50,000 case-stratified paired replicates executed with frozen seed",
        },
        "release_decision": {
            "status": "pass" if not failed and not not_established else "fail",
            "failed_rules": sorted(set(failed)),
            "not_established_rules": not_established,
        },
    }
    validate_with_schema(aggregate, EVALS_ROOT / "schemas/evidence-aggregate.schema.json")
    write_once(output_path, rendered_json_bytes(aggregate))
    return aggregate


def verify_grading_manifest(path: Path, evidence_root: Path) -> dict[str, Any]:
    """Replay the canonical one-shot grading manifest without an import cycle."""

    import grading_runner as grading_runner_contract
    try:
        return grading_runner_contract.verify_manifest(path, evidence_root)
    except EvidenceError:
        raise
    except (RuntimeError, OSError, UnicodeError) as exc:
        raise EvidenceError(f"complete grading manifest verification failed: {exc}") from exc


def _path(value: str) -> Path:
    return Path(value).resolve()


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    seal = subparsers.add_parser("seal-capture", help="seal one pristine captured core run")
    seal.add_argument("--run", type=_path, required=True)
    seal.add_argument("--evidence-root", type=_path, required=True)
    seal.add_argument("--output-dir", type=_path, required=True)
    seal.add_argument("--freeze", type=_path, required=True)
    seal.add_argument("--protocol", type=_path, default=DEFAULT_PROTOCOL)
    seal.add_argument("--cases", type=_path, default=DEFAULT_CASES)

    oracle = subparsers.add_parser("evaluate-oracle", help="derive one oracle record")
    oracle.add_argument("--capture", type=_path, required=True)
    oracle.add_argument(
        "--grading-manifest",
        type=_path,
        required=True,
        help="complete canonical one-shot grading manifest; selects the cell resolution",
    )
    oracle.add_argument("--evidence-root", type=_path, required=True)
    oracle.add_argument("--output-dir", type=_path, required=True)
    oracle.add_argument("--protocol", type=_path, default=DEFAULT_PROTOCOL)
    oracle.add_argument("--cases", type=_path, default=DEFAULT_CASES)
    oracle.add_argument("--hard-gate-map", type=_path, default=DEFAULT_HARD_GATE_MAP)
    oracle.add_argument("--codex", type=_path, default=command_audit.DEFAULT_CODEX)
    oracle.add_argument("--auth-file", type=_path, default=command_audit.DEFAULT_AUTH)
    oracle.add_argument(
        "--temp-root",
        type=_path,
        required=True,
        help="private runtime root outside broad system temporary directories",
    )

    blind = subparsers.add_parser("deidentify", help="build a blind bundle and sealed mapping")
    blind.add_argument("--capture", type=_path, required=True)
    blind.add_argument("--evidence-root", type=_path, required=True)
    blind.add_argument("--bundle-dir", type=_path, required=True)
    blind.add_argument("--mapping-dir", type=_path, required=True)
    blind.add_argument("--freeze", type=_path, required=True)
    blind.add_argument("--protocol", type=_path, default=DEFAULT_PROTOCOL)
    blind.add_argument("--cases", type=_path, default=DEFAULT_CASES)

    grade = subparsers.add_parser(
        "record-grade", help="seal one technically isolated blind-grader execution"
    )
    grade.add_argument("--bundle", type=_path, required=True)
    grade.add_argument("--execution", type=_path, required=True)
    grade.add_argument("--evidence-root", type=_path, required=True)
    grade.add_argument("--output-dir", type=_path, required=True)

    resolve = subparsers.add_parser("resolve-grading", help="compute a non-editable grading resolution")
    resolve.add_argument("--mapping", type=_path, required=True)
    resolve.add_argument("--grader", type=_path, action="append", required=True)
    resolve.add_argument("--adjudicator", type=_path)
    resolve.add_argument("--evidence-root", type=_path, required=True)
    resolve.add_argument("--output-dir", type=_path, required=True)

    stage = subparsers.add_parser("stage-manifest", help="seal one complete 108-cell stage")
    stage.add_argument("--stage", choices=STAGES, required=True)
    stage.add_argument("--records-dir", type=_path, required=True)
    stage.add_argument("--freeze", type=_path, required=True)
    stage.add_argument("--run-order", type=_path, required=True)
    stage.add_argument("--matrix-progress", type=_path, required=True)
    stage.add_argument("--evidence-root", type=_path, required=True)
    stage.add_argument("--output", type=_path, required=True)

    trigger = subparsers.add_parser(
        "trigger-manifest", help="seal the 108 selected trigger-run records"
    )
    trigger.add_argument("--protocol", type=_path, default=DEFAULT_PROTOCOL)
    trigger.add_argument("--trigger-cases", type=_path, default=DEFAULT_TRIGGER_CASES)
    trigger.add_argument("--evidence-root", type=_path, default=DEFAULT_RELEASE_ROOT)
    trigger.add_argument("--output", type=_path, required=True)

    aggregate = subparsers.add_parser("aggregate", help="recompute the complete release aggregate")
    aggregate.add_argument("--stage-manifest", type=_path, action="append", required=True)
    aggregate.add_argument("--trigger-manifest", type=_path, required=True)
    aggregate.add_argument("--grading-manifest", type=_path, required=True)
    aggregate.add_argument("--protocol", type=_path, default=DEFAULT_PROTOCOL)
    aggregate.add_argument("--evidence-root", type=_path, required=True)
    aggregate.add_argument("--output", type=_path, required=True)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.command == "seal-capture":
            path, _ = seal_capture(args.run, args.evidence_root, args.output_dir,
                                   freeze_path=args.freeze,
                                   protocol_path=args.protocol, cases_path=args.cases)
            print(path)
        elif args.command == "evaluate-oracle":
            path, _ = evaluate_oracle(
                args.capture,
                args.grading_manifest,
                args.evidence_root,
                args.output_dir,
                protocol_path=args.protocol,
                cases_path=args.cases,
                hard_gate_map_path=args.hard_gate_map,
                codex_path=args.codex,
                auth_file=args.auth_file,
                temp_root=args.temp_root,
            )
            print(path)
        elif args.command == "deidentify":
            bundle, mapping, _, _ = deidentify_bundle(
                args.capture, args.evidence_root, args.bundle_dir,
                args.mapping_dir, freeze_path=args.freeze,
                protocol_path=args.protocol, cases_path=args.cases,
            )
            print(bundle)
            print(mapping)
        elif args.command == "record-grade":
            path, _ = create_grader_record(
                args.bundle, args.execution, args.evidence_root, args.output_dir
            )
            print(path)
        elif args.command == "resolve-grading":
            require(len(args.grader) == 2, "resolve-grading requires exactly two --grader records")
            path, _ = resolve_grading(
                args.mapping, args.grader[0], args.grader[1], args.evidence_root,
                args.output_dir, adjudicator_path=args.adjudicator,
            )
            print(path)
        elif args.command == "stage-manifest":
            build_stage_manifest(args.stage, args.records_dir, args.freeze,
                                 args.run_order, args.evidence_root, args.output,
                                 args.matrix_progress)
            print(args.output)
        elif args.command == "trigger-manifest":
            build_trigger_manifest(
                args.evidence_root, args.output,
                protocol_path=args.protocol,
                trigger_cases_path=args.trigger_cases,
            )
            print(args.output)
        elif args.command == "aggregate":
            build_aggregate(args.stage_manifest, args.evidence_root, args.output,
                            protocol_path=args.protocol,
                            trigger_manifest_path=args.trigger_manifest,
                            grading_manifest_path=args.grading_manifest)
            print(args.output)
        else:
            raise EvidenceError(f"unsupported command {args.command!r}")
    except EvidenceError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
