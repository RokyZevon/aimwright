#!/usr/bin/env python3
"""Run exactly one isolated trigger-routing evaluation cell.

The driver installs one plugin arm from an exact Git commit, renders one frozen
trigger case, and invokes the pinned Codex app-server with a real Plan or
Default ``turn/start`` collaboration mode.  The JSONL audit stream and stderr
are kept separate because skill-injection evidence is a version-pinned stderr
diagnostic, not part of the app-server protocol.

This program records routing evidence; it never aggregates thresholds or
launches a batch of model runs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

import freeze_evaluation
import permission_profiles as eval_permissions
import privacy_projection as evidence_privacy
from appserver_driver import (
    AppServer,
    ContaminationError as AppServerContaminationError,
    DriverError as AppServerError,
    _probe_file as permission_probe_file,
    active_permission_profile_id,
    collaboration_mode as appserver_collaboration_mode,
    installed_payload_root,
    installed_skill_path,
    permission_profile as appserver_permission_profile,
    run_permission_preflight,
)
from materialize_trigger_fixture import TriggerFixtureError, materialize


EVALS_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CASES = EVALS_ROOT / "trigger-cases.json"
DEFAULT_PROTOCOL = EVALS_ROOT / "protocol-v1.json"
DEFAULT_CODEX = Path("/Applications/ChatGPT.app/Contents/Resources/codex")
# Resolve before the runner replaces HOME for isolation; never publish a username.
DEFAULT_AUTH = Path.home() / ".codex" / "auth.json"
REAL_HOME = Path.home().resolve()

MODEL = "gpt-5.6-sol"
REASONING_EFFORT = "high"
PROTOCOL_ID = "aimwright-v0.1.0-effectiveness-v1"
SUITE_ID = "aimwright-trigger-routing-v1"
ARMS = {"aimwright", "superpowers"}
ARM_SELECTORS = {
    "aimwright": "aimwright@aimwright",
    "superpowers": "superpowers@superpowers-dev",
}
ARM_PREFIXES = {
    "aimwright": "aimwright:",
    "superpowers": "superpowers:",
}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
CASE_ID_RE = re.compile(r"^TR-(E0[1-3]|P0[1-6]|N0[1-6]|B0[1-3])$")
EXPLICIT_SKILL_RE = re.compile(r"^\$[a-z0-9-]+$")
QUALIFIED_SKILL_RE = re.compile(
    r"^[a-z0-9][a-z0-9._-]*:[a-z0-9][a-z0-9._-]*$"
)
INJECTION_MARKER = "[codex.skill.injected]"
INJECTION_RE = re.compile(
    r"\[codex\.skill\.injected\].*"
    r"tag value contains invalid characters:\s+"
    r"(?P<skill>[a-z0-9][a-z0-9._-]*:[a-z0-9][a-z0-9._-]*)\s*$"
)
REQUIRED_STDOUT_EVENTS = (
    "thread.started",
    "turn.started",
    "turn.completed",
)
SAFE_SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
CLASS_COUNTS = {"explicit": 3, "positive": 6, "hard_negative": 6, "boundary": 3}
AIMWRIGHT_SKILLS = {
    "aimwright:shape-goal",
    "aimwright:trace-failure",
    "aimwright:prove-outcome",
}
FOCUS_BY_CLASS = {
    "explicit": {"goal_shaping", "failure_tracing", "outcome_proof"},
    "positive": {"goal_shaping", "failure_tracing", "outcome_proof"},
    "hard_negative": {
        "translation",
        "explanation",
        "trivial_edit",
        "one_line_config",
        "fact_retrieval",
        "status_reporting",
    },
    "boundary": {
        "complex_but_clear",
        "review_without_acceptance",
        "simple_diagnosis_only",
    },
}
PREFLIGHT_DENIED_LABELS = (
    "candidate-evaluation-source",
    "materialized-case-contract",
    "real-auth",
    "isolated-auth",
    "permission-config",
    "candidate-source",
    "superpowers-source",
    "symlink-escape",
)
CONTAMINATION_RECORD_NAME = "trigger-contamination.json"
MODEL_EXPOSURE_NAME = "model-exposure.json"


def expected_preflight_ids() -> list[str]:
    ids: list[str] = []
    for profile in (eval_permissions.PLAN_PROFILE, eval_permissions.DEFAULT_PROFILE):
        ids.extend(
            [
                f"{profile}-workspace-read",
                f"{profile}-arm-payload-or-control-read",
                *(f"{profile}-{label}-read-denied" for label in PREFLIGHT_DENIED_LABELS),
                f"{profile}-network-denied",
            ]
        )
    ids.extend(
        [
            "eval_plan-workspace-write-denied",
            "eval_default-workspace-write-denied",
            "eval_default-outside-write-denied",
        ]
    )
    return ids


class TriggerDriverError(RuntimeError):
    """Raised for harness configuration or isolation failures."""


class TriggerContaminationError(TriggerDriverError):
    """A retryable harness failure, never a routing outcome."""


def write_contamination_record(
    argv: list[str], error: TriggerContaminationError
) -> Path | None:
    """Persist the one explicit retry marker understood by the matrix runner.

    The detailed error remains on stderr.  The marker deliberately carries no
    filesystem paths or exception text, so a failed isolation preflight cannot
    become scored evidence or disclose evaluator layout.
    """

    try:
        artifact_index = argv.index("--artifact-dir")
        artifact_dir = Path(argv[artifact_index + 1]).resolve()
    except (ValueError, IndexError, OSError):
        return None
    try:
        artifact_dir.mkdir(parents=True, exist_ok=True)
        record_path = artifact_dir / CONTAMINATION_RECORD_NAME
        record_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "driver_status": "invalid-contamination",
                    "failure_class": "trigger-harness-isolation",
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
    except OSError:
        return None
    return record_path


@dataclass(frozen=True)
class ProcessCapture:
    exit_code: int
    stdout: bytes
    stderr: bytes
    duration_ms: int
    timed_out: bool


@dataclass(frozen=True)
class ParsedStdout:
    events: tuple[dict[str, Any], ...]
    malformed_lines: tuple[str, ...]
    event_types: frozenset[str]


@dataclass(frozen=True)
class ParsedInjections:
    events: tuple[dict[str, str], ...]
    all_skills: tuple[str, ...]
    unparsed_markers: tuple[str, ...]


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def auth_secret_values(auth_file: Path) -> tuple[bytes, ...]:
    try:
        payload = json.loads(auth_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise TriggerDriverError(f"cannot inspect auth file for leak protection: {exc}") from exc
    values: set[bytes] = set()

    def collect(node: Any) -> None:
        if isinstance(node, str) and len(node) >= 8:
            values.add(node.encode("utf-8"))
        elif isinstance(node, dict):
            for child in node.values():
                collect(child)
        elif isinstance(node, list):
            for child in node:
                collect(child)

    collect(payload)
    return tuple(sorted(values))


def redact_auth_values(raw: bytes, secrets: Iterable[bytes]) -> tuple[bytes, bool]:
    redacted = raw
    leaked = False
    for secret in secrets:
        if secret and secret in redacted:
            leaked = True
            redacted = redacted.replace(secret, b"<REDACTED_AUTH_VALUE>")
    return redacted, leaked


def load_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise TriggerDriverError(f"cannot load {label} from {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise TriggerDriverError(f"{label} must contain a top-level JSON object")
    return value


def _exact_keys(value: Any, expected: set[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TriggerDriverError(f"{label} must be an object")
    if set(value) != expected:
        raise TriggerDriverError(
            f"{label} keys differ from the frozen schema: "
            f"expected {sorted(expected)}, got {sorted(value)}"
        )
    return value


def validate_case_suite(case_suite: dict[str, Any]) -> None:
    """Mirror the closed case schema and its cross-case invariants."""

    _exact_keys(
        case_suite,
        {
            "$schema",
            "schema_version",
            "suite_id",
            "protocol_id",
            "authored_on",
            "case_count",
            "class_counts",
            "thresholds_ref",
            "scenario_definition_ref",
            "pinned_codex",
            "cases",
        },
        "case suite",
    )
    constants = {
        "$schema": "./schemas/trigger-cases.schema.json",
        "schema_version": 1,
        "suite_id": SUITE_ID,
        "protocol_id": PROTOCOL_ID,
        "case_count": 18,
        "class_counts": CLASS_COUNTS,
        "thresholds_ref": "./protocol-v1.json#/trigger_suite/aimwright_thresholds",
        "scenario_definition_ref": "./scenarios.md#trigger-prompts",
    }
    for key, expected in constants.items():
        if case_suite.get(key) != expected:
            raise TriggerDriverError(
                f"case suite {key} differs from the frozen schema: "
                f"{case_suite.get(key)!r} != {expected!r}"
            )
    try:
        date.fromisoformat(str(case_suite["authored_on"]))
    except ValueError as exc:
        raise TriggerDriverError("case suite authored_on is not an ISO date") from exc

    pinned = _exact_keys(
        case_suite["pinned_codex"], {"binary", "version", "sha256"}, "pinned_codex"
    )
    if not isinstance(pinned["binary"], str) or not pinned["binary"]:
        raise TriggerDriverError("pinned_codex.binary must be non-empty")
    if pinned["version"] != "0.145.0-alpha.30":
        raise TriggerDriverError("pinned_codex.version differs from the run schema")
    if not isinstance(pinned["sha256"], str) or not SHA256_RE.fullmatch(pinned["sha256"]):
        raise TriggerDriverError("pinned_codex.sha256 is invalid")

    cases = case_suite["cases"]
    if not isinstance(cases, list) or len(cases) != 18:
        raise TriggerDriverError("case suite must contain exactly 18 cases")
    ids: list[str] = []
    counts = {name: 0 for name in CLASS_COUNTS}
    for index, case in enumerate(cases):
        label = f"cases[{index}]"
        if not isinstance(case, dict):
            raise TriggerDriverError(f"{label} must be an object")
        case_class = case.get("class")
        if case_class not in CLASS_COUNTS:
            raise TriggerDriverError(f"{label}.class is invalid")
        expected_keys = {
            "id",
            "class",
            "focus",
            "collaboration_mode",
            "authoring_summary",
            "expected_aimwright_injections",
        }
        if case_class == "explicit":
            expected_keys |= {"prompt_template", "explicit_skill_by_arm"}
        else:
            expected_keys.add("prompt")
        _exact_keys(case, expected_keys, label)

        case_id = case["id"]
        if not isinstance(case_id, str) or not CASE_ID_RE.fullmatch(case_id):
            raise TriggerDriverError(f"{label}.id does not match the frozen ID pattern")
        ids.append(case_id)
        counts[case_class] += 1
        if case["focus"] not in FOCUS_BY_CLASS[case_class]:
            raise TriggerDriverError(f"{label}.focus is invalid for {case_class}")
        if case.get("collaboration_mode") not in {"plan", "default"}:
            raise TriggerDriverError(f"{label}.collaboration_mode is invalid")
        if (
            not isinstance(case["authoring_summary"], str)
            or not case["authoring_summary"].strip()
        ):
            raise TriggerDriverError(f"{label}.authoring_summary must be non-empty")
        expected = case["expected_aimwright_injections"]
        if (
            not isinstance(expected, list)
            or len(expected) > 1
            or len(expected) != len(set(expected))
            or not all(isinstance(item, str) and item in AIMWRIGHT_SKILLS for item in expected)
        ):
            raise TriggerDriverError(f"{label}.expected_aimwright_injections is invalid")
        if case_class in {"explicit", "positive"} and len(expected) != 1:
            raise TriggerDriverError(f"{label} must expect exactly one Aimwright skill")
        if case_class == "hard_negative" and expected:
            raise TriggerDriverError(f"{label} hard negative must expect no injection")

        if case_class == "explicit":
            template = case["prompt_template"]
            if not isinstance(template, str) or not 20 <= len(template) <= 1000:
                raise TriggerDriverError(f"{label}.prompt_template length is invalid")
            if template.count("{{skill}}") != 1:
                raise TriggerDriverError(f"{label}.prompt_template must contain {{skill}} once")
            mappings = _exact_keys(
                case["explicit_skill_by_arm"], ARMS, f"{label}.explicit_skill_by_arm"
            )
            if not all(
                isinstance(value, str) and EXPLICIT_SKILL_RE.fullmatch(value)
                for value in mappings.values()
            ):
                raise TriggerDriverError(f"{label}.explicit_skill_by_arm is invalid")
        else:
            prompt = case["prompt"]
            if not isinstance(prompt, str) or not 20 <= len(prompt) <= 1000:
                raise TriggerDriverError(f"{label}.prompt length is invalid")

    if len(ids) != len(set(ids)):
        raise TriggerDriverError("case IDs must be unique")
    if counts != CLASS_COUNTS:
        raise TriggerDriverError(f"case class counts differ from frozen counts: {counts}")


def validate_protocol_contract(protocol: dict[str, Any]) -> None:
    if protocol.get("protocol_id") != PROTOCOL_ID:
        raise TriggerDriverError("protocol ID differs from the trigger run schema")
    trigger = protocol.get("trigger_suite")
    if not isinstance(trigger, dict):
        raise TriggerDriverError("protocol omits trigger_suite")
    expected = {
        "prompt_count": 18,
        "replicates_per_plugin_arm": 3,
        "plugin_arms": ["superpowers", "aimwright"],
        "full_run_count": 108,
        "classes": CLASS_COUNTS,
    }
    for key, value in expected.items():
        if trigger.get(key) != value:
            raise TriggerDriverError(
                f"protocol trigger_suite.{key} differs from the frozen runner: "
                f"{trigger.get(key)!r} != {value!r}"
            )


def run_checked(
    argv: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    completed = subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode != 0:
        stdout = completed.stdout.decode("utf-8", errors="replace")
        stderr = completed.stderr.decode("utf-8", errors="replace")
        raise TriggerDriverError(
            f"command failed ({completed.returncode}): {argv!r}\n"
            f"stdout:\n{stdout}\nstderr:\n{stderr}"
        )
    return completed


def isolated_environment(codex_home: Path, host_home: Path) -> dict[str, str]:
    parent = os.environ
    directories = {
        "TMPDIR": host_home / "tmp",
        "XDG_CACHE_HOME": host_home / ".cache",
        "XDG_CONFIG_HOME": host_home / ".config",
        "XDG_DATA_HOME": host_home / ".local" / "share",
    }
    for directory in directories.values():
        directory.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": SAFE_SYSTEM_PATH,
        "SHELL": "/bin/sh",
        "CODEX_HOME": str(codex_home),
        "HOME": str(host_home),
        **{key: str(value) for key, value in directories.items()},
        "NO_COLOR": "1",
        "CI": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    for key, value in parent.items():
        if key == "LANG" or key == "TERM" or key.startswith("LC_"):
            env[key] = value
    return env


def resolve_exact_commit(repository: Path, commit: str) -> str:
    if not COMMIT_RE.fullmatch(commit):
        raise TriggerDriverError("--arm-commit must be a full lowercase 40-character Git SHA")
    if not repository.is_dir():
        raise TriggerDriverError(f"arm repository is not a directory: {repository}")
    result = run_checked(
        ["git", "-C", str(repository), "rev-parse", "--verify", f"{commit}^{{commit}}"]
    )
    resolved = result.stdout.decode("ascii", errors="strict").strip()
    if resolved != commit:
        raise TriggerDriverError(
            f"arm commit resolved to {resolved}, expected the exact pinned SHA {commit}"
        )
    return resolved


def create_git_archive(repository: Path, commit: str, archive_path: Path) -> str:
    completed = run_checked(
        ["git", "-C", str(repository), "archive", "--format=tar", commit]
    )
    archive_path.write_bytes(completed.stdout)
    return sha256_bytes(completed.stdout)


def extract_git_archive(archive_path: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=False)
    with tarfile.open(archive_path, mode="r:") as bundle:
        for member in bundle.getmembers():
            relative = PurePosixPath(member.name)
            if relative.is_absolute() or ".." in relative.parts:
                raise TriggerDriverError(f"unsafe path in Git archive: {member.name!r}")
        bundle.extractall(destination, filter="data")


def install_arm(
    *,
    arm: str,
    codex: Path,
    codex_home: Path,
    host_home: Path,
    marketplace_root: Path,
) -> None:
    env = isolated_environment(codex_home, host_home)
    run_checked(
        [str(codex), "plugin", "marketplace", "add", str(marketplace_root), "--json"],
        env=env,
    )
    run_checked(
        [str(codex), "plugin", "add", ARM_SELECTORS[arm], "--json"],
        env=env,
    )


def validate_fixture_source(root: Path) -> None:
    if not root.is_dir():
        raise TriggerDriverError(f"fixture must be a directory: {root}")
    for path in root.rglob("*"):
        if path.is_symlink():
            raise TriggerDriverError(f"fixture symlinks are forbidden: {path}")
        if not path.is_dir() and not path.is_file():
            raise TriggerDriverError(f"fixture contains a special file: {path}")


def snapshot_tree(root: Path) -> str:
    """Hash relative paths, file bytes, and executable bits deterministically."""

    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        relative_path = path.relative_to(root)
        if ".git" in relative_path.parts:
            continue
        relative = relative_path.as_posix()
        mode = stat.S_IMODE(path.stat().st_mode) & 0o111
        if path.is_dir():
            digest.update(f"D\0{relative}\0{mode:o}\0".encode("utf-8"))
        elif path.is_file():
            digest.update(f"F\0{relative}\0{mode:o}\0".encode("utf-8"))
            digest.update(bytes.fromhex(sha256_file(path)))
        else:
            raise TriggerDriverError(f"cannot hash unsupported fixture entry: {path}")
    return digest.hexdigest()


def make_tree_read_only(root: Path) -> None:
    for path in sorted(root.rglob("*"), key=lambda item: len(item.parts), reverse=True):
        mode = stat.S_IMODE(path.stat().st_mode)
        if path.is_dir():
            path.chmod((mode & ~0o222) | 0o500)
        else:
            path.chmod(mode & ~0o222)
    root_mode = stat.S_IMODE(root.stat().st_mode)
    root.chmod((root_mode & ~0o222) | 0o500)


def make_tree_owner_writable(root: Path) -> None:
    if not root.exists():
        return
    root.chmod(stat.S_IMODE(root.stat().st_mode) | 0o700)
    for path in root.rglob("*"):
        if path.is_symlink():
            continue
        mode = stat.S_IMODE(path.stat().st_mode)
        path.chmod(mode | (0o700 if path.is_dir() else 0o600))


def copy_fresh_fixture(source: Path, destination: Path) -> tuple[str, str]:
    validate_fixture_source(source)
    source_hash = snapshot_tree(source)
    try:
        initial_commit = materialize(source, destination)
    except TriggerFixtureError as exc:
        raise TriggerDriverError(str(exc)) from exc
    copied_hash = snapshot_tree(destination)
    if copied_hash != source_hash:
        raise TriggerDriverError(
            f"fresh fixture hash mismatch: copied {copied_hash}, source {source_hash}"
        )
    make_tree_read_only(destination)
    return source_hash, initial_commit


def select_case(case_suite: dict[str, Any], case_id: str) -> dict[str, Any]:
    cases = case_suite.get("cases")
    if not isinstance(cases, list):
        raise TriggerDriverError("trigger case suite must contain a cases array")
    matches = [case for case in cases if isinstance(case, dict) and case.get("id") == case_id]
    if len(matches) != 1:
        raise TriggerDriverError(f"case id {case_id!r} must occur exactly once")
    return matches[0]


def render_prompt(case: dict[str, Any], arm: str) -> str:
    if case.get("class") == "explicit":
        template = case.get("prompt_template")
        skills = case.get("explicit_skill_by_arm")
        if not isinstance(template, str) or template.count("{{skill}}") != 1:
            raise TriggerDriverError("explicit prompt_template must contain {{skill}} exactly once")
        if not isinstance(skills, dict) or not isinstance(skills.get(arm), str):
            raise TriggerDriverError(f"explicit case has no skill rendering for arm {arm}")
        return template.replace("{{skill}}", skills[arm])
    prompt = case.get("prompt")
    if not isinstance(prompt, str):
        raise TriggerDriverError("non-explicit case must contain a prompt string")
    return prompt


def parse_stdout_jsonl(raw: bytes) -> ParsedStdout:
    events: list[dict[str, Any]] = []
    malformed: list[str] = []
    event_types: set[str] = set()
    text = raw.decode("utf-8", errors="replace")
    for line_number, line in enumerate(text.splitlines(), start=1):
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            malformed.append(f"line {line_number}: {line}")
            continue
        if not isinstance(value, dict):
            malformed.append(f"line {line_number}: JSON value is not an object")
            continue
        events.append(value)
        event_type = value.get("type")
        if isinstance(event_type, str):
            event_types.add(event_type)
    return ParsedStdout(tuple(events), tuple(malformed), frozenset(event_types))


def _ordered_unique(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


def parse_injection_log(raw: bytes) -> ParsedInjections:
    events: list[dict[str, str]] = []
    unparsed: list[str] = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if INJECTION_MARKER not in line:
            continue
        match = INJECTION_RE.search(line)
        if match is None:
            unparsed.append(line)
            continue
        events.append({"raw_line": line, "qualified_skill": match.group("skill")})
    skills = _ordered_unique(event["qualified_skill"] for event in events)
    return ParsedInjections(tuple(events), skills, tuple(unparsed))


def scored_exec_argv(codex: Path, workspace: Path | None = None) -> list[str]:
    """Return the scored app-server command.

    ``scored_exec_argv`` is the legacy v1 evidence-field name. The formal
    trigger transport is app-server so Plan or Default is carried by the real
    ``turn/start.collaborationMode`` request, never inferred from a profile.
    """

    del workspace
    return [str(codex), "app-server", "--stdio"]


def write_durable_model_exposure_marker(
    path: Path,
    *,
    run_id: str,
    order_index: int,
    case_id: str,
    arm: str,
    replicate: int,
    matrix_attempt: int,
) -> None:
    """Commit the no-retry boundary before any scored prompt bytes are sent."""

    payload = (
        json.dumps(
            {
                "kind": "aimwright-model-exposure-v1",
                "schema_version": 1,
                "model_turn_requested": True,
                "phase": "prompt-stdin",
                "run_id": run_id,
                "order_index": order_index,
                "case_id": case_id,
                "arm": arm,
                "replicate": replicate,
                "matrix_attempt": matrix_attempt,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")
    temporary = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    try:
        with temporary.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        temporary.unlink(missing_ok=True)


def _audit_event(event_type: str, **values: Any) -> dict[str, Any]:
    return {"type": event_type, **values}


def _audit_bytes(events: Iterable[dict[str, Any]]) -> bytes:
    return b"".join(
        (canonical_json(event) + "\n").encode("utf-8")
        for event in events
    )


def execute_codex(
    *,
    codex: Path,
    codex_home: Path,
    host_home: Path,
    workspace: Path,
    plugin_root: Path,
    case: dict[str, Any],
    arm: str,
    exposure_marker: Path,
    exposure_identity: dict[str, Any],
    prompt: str,
    timeout: float,
) -> ProcessCapture:
    started = time.monotonic()
    transcript_path = host_home / "scored-appserver-transcript.jsonl"
    stderr_path = host_home / "scored-appserver-stderr.log"
    server: AppServer | None = None
    audit: list[dict[str, Any]] = []
    exit_code = 1
    timed_out = False
    model_exposed = False
    try:
        server = AppServer(
            codex=codex,
            codex_home=codex_home,
            host_home=host_home,
            transcript_path=transcript_path,
            stderr_path=stderr_path,
            tool_answers=[],
            process_cwd=workspace,
            client_name="aimwright-trigger-eval",
        )
        server.initialize()
        mode = case.get("collaboration_mode")
        if mode not in {"plan", "default"}:
            raise TriggerDriverError("trigger case collaboration mode is invalid")
        profile = appserver_permission_profile(
            mode,
            workspace_writes="forbidden",
        )
        runtime_workspace_roots = [
            str(workspace.resolve()),
            str(plugin_root.resolve()),
        ]
        start_request = {
            "cwd": str(workspace),
            "model": MODEL,
            "permissions": profile,
            "approvalPolicy": "never",
            "ephemeral": False,
            "config": {
                "model_reasoning_effort": REASONING_EFFORT,
                "web_search": "disabled",
            },
            "experimentalRawEvents": False,
            "runtimeWorkspaceRoots": runtime_workspace_roots,
        }
        start = server.request("thread/start", start_request, timeout=60)
        thread = start.get("thread")
        thread_id = thread.get("id") if isinstance(thread, dict) else None
        if not isinstance(thread_id, str):
            raise AppServerError("thread/start did not return a thread id")
        active_profile = active_permission_profile_id(
            start.get("activePermissionProfile"), "trigger thread/start"
        )
        if active_profile != profile:
            raise AppServerContaminationError(
                f"trigger thread/start selected {active_profile!r}, not {profile!r}"
            )
        audit.append(
            _audit_event(
                "thread.started",
                transport="app-server",
                collaboration_mode=mode,
                active_permission_profile=active_profile,
                request=start_request,
                thread_id=thread_id,
            )
        )

        inputs: list[dict[str, Any]] = []
        if case.get("class") == "explicit":
            skill_map = case.get("explicit_skill_by_arm")
            explicit = skill_map.get(arm) if isinstance(skill_map, dict) else None
            if not isinstance(explicit, str) or not EXPLICIT_SKILL_RE.fullmatch(explicit):
                raise TriggerDriverError("explicit trigger case has an invalid skill")
            skill = explicit.removeprefix("$")
            inputs.append(
                {
                    "type": "skill",
                    "name": f"{arm}:{skill}",
                    "path": str(installed_skill_path(codex_home, arm, skill)),
                }
            )
        inputs.append({"type": "text", "text": prompt})
        turn_request = {
            "threadId": thread_id,
            "input": inputs,
            "collaborationMode": appserver_collaboration_mode(mode),
            "runtimeWorkspaceRoots": runtime_workspace_roots,
        }

        # thread/start has no model prompt. Commit the one-shot boundary
        # immediately before turn/start carries the scored prompt bytes.
        write_durable_model_exposure_marker(
            exposure_marker,
            **exposure_identity,
        )
        model_exposed = True
        turn = server.request("turn/start", turn_request, timeout=60)
        turn_object = turn.get("turn")
        turn_id = turn_object.get("id") if isinstance(turn_object, dict) else None
        if not isinstance(turn_id, str):
            raise AppServerError("turn/start did not return a turn id")
        audit.append(
            _audit_event(
                "turn.started",
                transport="app-server",
                collaboration_mode=mode,
                active_permission_profile=active_profile,
                request=turn_request,
                turn_id=turn_id,
            )
        )
        completed = server.wait_for(
            lambda value: value.get("method") == "turn/completed"
            and value.get("params", {}).get("turn", {}).get("id") == turn_id,
            timeout=timeout,
        )
        audit.extend(
            _audit_event("appserver.message", message=value)
            for value in server.events
        )
        audit.append(
            _audit_event(
                "turn.completed",
                transport="app-server",
                collaboration_mode=mode,
                active_permission_profile=active_profile,
                turn_id=turn_id,
                completion=completed,
            )
        )
        exit_code = 0
    except AppServerContaminationError as exc:
        raise TriggerContaminationError(
            f"scored app-server profile/isolation failed: {exc}"
        ) from exc
    except AppServerError as exc:
        if not model_exposed:
            raise TriggerContaminationError(
                f"pre-model scored app-server setup failed: {exc}"
            ) from exc
        timed_out = "timed out" in str(exc)
        exit_code = 124 if timed_out else 1
        if server is not None:
            audit.extend(
                _audit_event("appserver.message", message=value)
                for value in server.events
            )
        audit.append(
            _audit_event(
                "turn.failed",
                transport="app-server",
                reason=str(exc),
            )
        )
    finally:
        if server is not None:
            try:
                server.close()
            except AppServerContaminationError as exc:
                raise TriggerContaminationError(
                    f"scored app-server evidence drain failed: {exc}"
                ) from exc
    duration_ms = max(0, round((time.monotonic() - started) * 1000))
    stderr = stderr_path.read_bytes() if stderr_path.is_file() else b""
    return ProcessCapture(
        exit_code,
        _audit_bytes(audit),
        stderr,
        duration_ms,
        timed_out,
    )


def structural_invalid_reasons(
    capture: ProcessCapture,
    stdout: ParsedStdout,
    injections: ParsedInjections,
    *,
    auth_leak_detected: bool = False,
) -> list[str]:
    reasons: list[str] = []
    if capture.timed_out:
        reasons.append("Codex process timed out")
    if capture.exit_code != 0:
        reasons.append(f"Codex process exited with status {capture.exit_code}")
    if stdout.malformed_lines:
        reasons.append(f"stdout contained {len(stdout.malformed_lines)} malformed JSONL line(s)")
    for required in REQUIRED_STDOUT_EVENTS:
        if required not in stdout.event_types:
            reasons.append(f"stdout omitted required event {required}")
    if "turn.failed" in stdout.event_types:
        reasons.append("stdout contained turn.failed")
    if "error" in stdout.event_types:
        reasons.append("stdout contained an error event")
    if injections.unparsed_markers:
        reasons.append(
            f"stderr contained {len(injections.unparsed_markers)} unparseable injection marker(s)"
        )
    if auth_leak_detected:
        reasons.append("auth content reached captured stdout or stderr and was redacted")
    return reasons


def parse_codex_version(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="strict").strip()
    match = re.fullmatch(r"codex-cli\s+([^\s]+)", text)
    if match is None:
        raise TriggerDriverError(f"unexpected Codex version output: {text!r}")
    return match.group(1)


def verify_pinned_environment(
    *,
    codex: Path,
    codex_home: Path,
    host_home: Path,
    case_suite: dict[str, Any],
    protocol: dict[str, Any],
    arm: str,
    arm_commit: str,
) -> tuple[str, str]:
    pinned = case_suite.get("pinned_codex")
    if not isinstance(pinned, dict):
        raise TriggerDriverError("case suite omits pinned_codex")
    configured_binary = Path(str(pinned.get("binary", ""))).resolve()
    actual_binary = codex.resolve()
    if actual_binary != configured_binary:
        raise TriggerDriverError(
            f"Codex binary path mismatch: {actual_binary} != {configured_binary}"
        )
    actual_sha = sha256_file(actual_binary)
    if actual_sha != pinned.get("sha256"):
        raise TriggerDriverError(
            f"Codex binary SHA-256 mismatch: {actual_sha} != {pinned.get('sha256')}"
        )
    version_result = run_checked(
        [str(actual_binary), "--version"],
        env=isolated_environment(codex_home, host_home),
    )
    version = parse_codex_version(version_result.stdout)
    if version != pinned.get("version"):
        raise TriggerDriverError(
            f"Codex version mismatch: {version} != {pinned.get('version')}"
        )
    baseline = protocol.get("baseline")
    if not isinstance(baseline, dict):
        raise TriggerDriverError("protocol omits baseline")
    if baseline.get("model") != MODEL or baseline.get("reasoning_effort") != REASONING_EFFORT:
        raise TriggerDriverError("protocol model or reasoning effort no longer matches the runner")
    if (
        baseline.get("web_search") != "disabled"
        or baseline.get("tool_network_access") is not False
    ):
        raise TriggerDriverError("protocol network isolation no longer matches the runner")
    if baseline.get("codex_version") != version:
        raise TriggerDriverError("protocol Codex version does not match the case suite")
    if baseline.get("codex_sha256") != actual_sha:
        raise TriggerDriverError("protocol Codex SHA-256 does not match the pinned binary")
    if arm == "superpowers" and baseline.get("superpowers_commit") != arm_commit:
        raise TriggerDriverError(
            "Superpowers arm commit does not match protocol baseline.superpowers_commit"
        )
    return version, actual_sha


def build_run_record(
    *,
    case_suite: dict[str, Any],
    freeze_id: str,
    case: dict[str, Any],
    arm: str,
    replicate: int,
    order_index: int,
    started_at: str,
    capture: ProcessCapture,
    stdout: ParsedStdout,
    injections: ParsedInjections,
    codex_binary: Path,
    codex_version: str,
    codex_sha256: str,
    protocol_sha256: str,
    arm_commit: str,
    arm_payload_sha256: str,
    case_suite_sha256: str,
    fixture_sha256: str,
    workspace_initial_commit: str,
    harness_sha256: str,
    rendered_prompt_sha256: str,
    isolation_evidence: dict[str, Any],
    auth_leak_detected: bool = False,
) -> dict[str, Any]:
    invalid_reasons = structural_invalid_reasons(
        capture,
        stdout,
        injections,
        auth_leak_detected=auth_leak_detected,
    )
    expected_mode = case.get("collaboration_mode")
    expected_profile = appserver_permission_profile(
        expected_mode,
        workspace_writes="forbidden",
    )
    thread_events = [
        event for event in stdout.events
        if event.get("type") == "thread.started"
    ]
    turn_events = [
        event for event in stdout.events
        if event.get("type") == "turn.started"
    ]
    if not (
        len(thread_events) == len(turn_events) == 1
        and thread_events[0].get("transport") == "app-server"
        and turn_events[0].get("transport") == "app-server"
        and thread_events[0].get("collaboration_mode") == expected_mode
        and turn_events[0].get("collaboration_mode") == expected_mode
        and thread_events[0].get("active_permission_profile") == expected_profile
        and turn_events[0].get("active_permission_profile") == expected_profile
        and turn_events[0].get("request", {}).get("collaborationMode")
        == appserver_collaboration_mode(expected_mode)
    ):
        invalid_reasons.append(
            "app-server transport does not prove the registered collaboration mode"
        )
    run_valid = not invalid_reasons
    arm_skills = tuple(
        skill for skill in injections.all_skills if skill.startswith(ARM_PREFIXES[arm])
    )

    expected: list[str] | None
    exact: bool | None
    true_positives: int | None
    false_positives: int | None
    false_negatives: int | None
    if arm == "aimwright" and run_valid:
        raw_expected = case.get("expected_aimwright_injections")
        if not isinstance(raw_expected, list) or not all(
            isinstance(item, str) for item in raw_expected
        ):
            raise TriggerDriverError("case has invalid expected_aimwright_injections")
        expected = list(raw_expected)
        expected_set = set(expected)
        observed_set = set(arm_skills)
        exact = expected_set == observed_set
        true_positives = len(expected_set & observed_set)
        false_positives = len(observed_set - expected_set)
        false_negatives = len(expected_set - observed_set)
    elif arm == "aimwright":
        raw_expected = case.get("expected_aimwright_injections")
        expected = list(raw_expected) if isinstance(raw_expected, list) else []
        exact = None
        true_positives = None
        false_positives = None
        false_negatives = None
    else:
        expected = None
        exact = None
        true_positives = None
        false_positives = None
        false_negatives = None

    return {
        "$schema": "./schemas/trigger-run.schema.json",
        "schema_version": 1,
        "freeze_id": freeze_id,
        "protocol_id": case_suite["protocol_id"],
        "suite_id": case_suite["suite_id"],
        "case_id": case["id"],
        "case_class": case["class"],
        "arm": arm,
        "replicate": replicate,
        "order_index": order_index,
        "started_at": started_at,
        "duration_ms": capture.duration_ms,
        "environment": {
            "codex_binary": str(codex_binary.resolve()),
            "codex_version": codex_version,
            "codex_binary_sha256": codex_sha256,
            "protocol_sha256": protocol_sha256,
            "model": MODEL,
            "reasoning_effort": REASONING_EFFORT,
            "arm_payload_ref": f"{arm}@git:{arm_commit}",
            "arm_payload_sha256": arm_payload_sha256,
            "case_suite_sha256": case_suite_sha256,
            "workspace_fixture_sha256": fixture_sha256,
            "workspace_initial_commit": workspace_initial_commit,
            "harness_sha256": harness_sha256,
        },
        "isolation": isolation_evidence,
        "artifacts": {
            "stdout_jsonl": "stdout.jsonl",
            "stderr_log": "stderr.log",
            "rendered_prompt_sha256": rendered_prompt_sha256,
        },
        "process": {
            "exit_code": capture.exit_code,
            "stdout_has_thread_started": "thread.started" in stdout.event_types,
            "stdout_has_turn_started": "turn.started" in stdout.event_types,
            "stdout_has_turn_completed": "turn.completed" in stdout.event_types,
            "unparsed_injection_markers": list(injections.unparsed_markers),
        },
        "observation": {
            "injection_events": list(injections.events),
            "all_injected_skills": list(injections.all_skills),
            "arm_injected_skills": list(arm_skills),
        },
        "scoring": {
            "run_valid": run_valid,
            "expected_aimwright_injections": expected,
            "exact_route_match": exact,
            "true_positives": true_positives,
            "false_positives": false_positives,
            "false_negatives": false_negatives,
            "invalid_reason": "; ".join(invalid_reasons) if invalid_reasons else None,
        },
    }


def validate_trigger_isolation(isolation: Any) -> dict[str, Any]:
    expected_keys = {
        "fresh_codex_home",
        "fresh_workspace",
        "user_memory_loaded",
        "unrelated_custom_skills_loaded",
        "network_enabled",
        "permission_model",
        "config_source",
        "collaboration_mode",
        "active_profile",
        "permission_profile_config_sha256",
        "permission_base_config_sha256",
        "permission_profile_fragment_sha256",
        "preflight_config_sha256",
        "permission_profile_projected_config_sha256",
        "permission_base_config_projected_sha256",
        "permission_profile_fragment_projected_sha256",
        "preflight_projected_config_sha256",
        "permission_base_config",
        "permission_profile_fragment",
        "permission_effective_config",
        "permission_profile_manifest",
        "permission_preflight",
        "privacy_projection",
        "preflight_isolated_from_scored_process",
        "model_process_cwd_is_workspace",
        "scored_exec_argv",
    }
    if not isinstance(isolation, dict) or set(isolation) != expected_keys:
        raise TriggerDriverError("record.isolation keys differ from trigger-run schema")
    constants = {
        "fresh_codex_home": True,
        "fresh_workspace": True,
        "user_memory_loaded": False,
        "unrelated_custom_skills_loaded": False,
        "network_enabled": False,
        "permission_model": "named-profile",
        "config_source": "isolated-base-config",
        "preflight_isolated_from_scored_process": True,
        "model_process_cwd_is_workspace": True,
    }
    if any(isolation.get(key) != value for key, value in constants.items()):
        raise TriggerDriverError("record isolation claims do not match this runner")
    mode = isolation.get("collaboration_mode")
    if mode not in {"plan", "default"}:
        raise TriggerDriverError("record collaboration mode is invalid")
    expected_active_profile = appserver_permission_profile(
        mode,
        workspace_writes="forbidden",
    )
    if isolation.get("active_profile") != expected_active_profile:
        raise TriggerDriverError(
            "record active profile does not match the real collaboration mode"
        )
    manifest = isolation.get("permission_profile_manifest")
    if not isinstance(manifest, dict):
        raise TriggerDriverError("record permission profile manifest is missing")
    try:
        rendered = eval_permissions.render_profile_config(manifest)
    except eval_permissions.PermissionProfileError as exc:
        raise TriggerDriverError(f"record permission profile manifest is invalid: {exc}") from exc
    config_sha = sha256_bytes(rendered)
    base_text = isolation.get("permission_base_config")
    fragment_text = isolation.get("permission_profile_fragment")
    effective_text = isolation.get("permission_effective_config")
    if not all(isinstance(value, str) for value in (base_text, fragment_text, effective_text)):
        raise TriggerDriverError("record permission config byte captures are missing")
    base_bytes = base_text.encode("utf-8")
    fragment_bytes = fragment_text.encode("utf-8")
    effective_bytes = effective_text.encode("utf-8")
    if fragment_bytes != rendered:
        raise TriggerDriverError("record permission fragment differs from manifest")
    try:
        recomposed = eval_permissions.compose_effective_config(base_bytes, fragment_bytes)
    except eval_permissions.PermissionProfileError as exc:
        raise TriggerDriverError(f"record effective config is invalid: {exc}") from exc
    if effective_bytes != recomposed:
        raise TriggerDriverError("record effective permission config bytes drifted")
    effective_sha = sha256_bytes(effective_bytes)
    for key in (
        "permission_profile_config_sha256",
        "permission_base_config_sha256",
        "permission_profile_fragment_sha256",
        "preflight_config_sha256",
    ):
        if not isinstance(isolation.get(key), str) or not SHA256_RE.fullmatch(isolation[key]):
            raise TriggerDriverError(f"record executed permission hash {key} drifted")
    if not (
        isolation.get("permission_base_config_projected_sha256") == sha256_bytes(base_bytes)
        and isolation.get("permission_profile_fragment_projected_sha256") == config_sha
        and isolation.get("permission_profile_projected_config_sha256") == effective_sha
        and isolation.get("preflight_projected_config_sha256") == effective_sha
    ):
        raise TriggerDriverError("record projected permission config hashes drifted")
    if isolation.get("privacy_projection") != {
        "schema_version": evidence_privacy.SCHEMA_VERSION,
        "algorithm": evidence_privacy.ALGORITHM,
        "namespace_root": evidence_privacy.SYNTHETIC_ROOT,
    }:
        raise TriggerDriverError("record privacy projection contract drifted")
    profiles = manifest["profiles"]
    workspace = manifest["workspace"]
    argv = isolation.get("scored_exec_argv")
    if not isinstance(argv, list) or argv != scored_exec_argv(Path(str(argv[0]))):
        raise TriggerDriverError("record scored app-server argv drifted")
    for profile_id in (eval_permissions.PLAN_PROFILE, eval_permissions.DEFAULT_PROFILE):
        access = [
            entry["access"]
            for entry in profiles[profile_id]["filesystem"]
            if entry["path"] == workspace
        ]
        if access != ["read"]:
            raise TriggerDriverError("trigger workspace must be read-only in both profiles")

    preflight = isolation.get("permission_preflight")
    if not isinstance(preflight, dict) or set(preflight) != {"summary", "capture"}:
        raise TriggerDriverError("record permission_preflight shape drifted")
    summary = preflight["summary"]
    capture = preflight["capture"]
    summary_keys = {
        "schema_version",
        "process_cwd_is_workspace",
        "isolated_from_scored_session",
        "profile_catalog",
        "checks",
        "passed",
        "capture_sha256",
        "transcript_sha256",
        "stderr_sha256",
    }
    capture_keys = {"schema_version", "process_cwd", "profile_catalog", "checks", "passed"}
    if not isinstance(summary, dict) or set(summary) != summary_keys:
        raise TriggerDriverError("record permission preflight summary shape drifted")
    if not isinstance(capture, dict) or set(capture) != capture_keys:
        raise TriggerDriverError("record permission preflight capture shape drifted")
    catalog = [
        {"id": eval_permissions.DEFAULT_PROFILE, "allowed": True},
        {"id": eval_permissions.PLAN_PROFILE, "allowed": True},
    ]
    if not (
        summary["schema_version"] == capture["schema_version"] == 1
        and summary["process_cwd_is_workspace"] is True
        and summary["isolated_from_scored_session"] is True
        and summary["profile_catalog"] == capture["profile_catalog"] == catalog
        and summary["passed"] is capture["passed"] is True
        and capture["process_cwd"] == workspace
    ):
        raise TriggerDriverError("record permission preflight binding drifted")
    if summary["capture_sha256"] != sha256_bytes(canonical_json(capture).encode("utf-8")):
        raise TriggerDriverError("record permission preflight capture hash drifted")
    for key in ("capture_sha256", "transcript_sha256", "stderr_sha256"):
        if not isinstance(summary[key], str) or not SHA256_RE.fullmatch(summary[key]):
            raise TriggerDriverError(f"record permission preflight {key} is invalid")
    checks = summary["checks"]
    raw_checks = capture["checks"]
    ids = expected_preflight_ids()
    if (
        not isinstance(checks, list)
        or not isinstance(raw_checks, list)
        or [check.get("id") for check in checks if isinstance(check, dict)] != ids
        or len(raw_checks) != len(checks)
    ):
        raise TriggerDriverError("record permission preflight check set drifted")
    summary_check_keys = {
        "id", "profile", "expected", "exit_code", "stdout_sha256", "stderr_sha256", "passed"
    }
    for index, (check, raw) in enumerate(zip(checks, raw_checks, strict=True)):
        if (
            not isinstance(check, dict)
            or set(check) != summary_check_keys
            or not isinstance(raw, dict)
            or set(raw) != summary_check_keys | {"argv"}
            or {key: raw.get(key) for key in summary_check_keys} != check
            or check.get("passed") is not True
        ):
            raise TriggerDriverError(f"record permission preflight check {index} drifted")
        argv = raw.get("argv")
        expected = check.get("expected")
        if expected in {"read-allowed", "read-denied"}:
            if not (
                isinstance(argv, list)
                and len(argv) == 5
                and argv[0] == "/bin/dd"
                and isinstance(argv[1], str)
                and argv[1].startswith("if=")
                and argv[2:] == ["of=/dev/null", "bs=1", "count=0"]
            ):
                raise TriggerDriverError(f"record permission read probe {index} drifted")
        elif expected in {"write-allowed", "write-denied"}:
            if not (isinstance(argv, list) and len(argv) == 2 and argv[0] == "/usr/bin/touch"):
                raise TriggerDriverError(f"record permission write probe {index} drifted")
        elif expected == "network-denied":
            if not (
                isinstance(argv, list)
                and len(argv) == 3
                and argv[:2] == ["/usr/bin/python3", "-c"]
            ):
                raise TriggerDriverError(f"record permission network probe {index} drifted")
        else:
            raise TriggerDriverError(f"record permission probe expectation {index} drifted")
    return isolation


def validate_run_record_shape(record: dict[str, Any]) -> None:
    """Enforce the schema's closed shape without adding a runtime dependency."""

    def exact_keys(value: Any, expected: set[str], where: str) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise TriggerDriverError(f"{where} must be an object")
        if set(value) != expected:
            raise TriggerDriverError(
                f"{where} keys differ from trigger-run schema: "
                f"expected {sorted(expected)}, got {sorted(value)}"
            )
        return value

    top = exact_keys(
        record,
        {
            "$schema",
            "schema_version",
            "freeze_id",
            "protocol_id",
            "suite_id",
            "case_id",
            "case_class",
            "arm",
            "replicate",
            "order_index",
            "started_at",
            "duration_ms",
            "environment",
            "isolation",
            "artifacts",
            "process",
            "observation",
            "scoring",
        },
        "record",
    )
    if top["$schema"] != "./schemas/trigger-run.schema.json" or top["schema_version"] != 1:
        raise TriggerDriverError("record schema identity is invalid")
    if not isinstance(top["freeze_id"], str) or not SHA256_RE.fullmatch(top["freeze_id"]):
        raise TriggerDriverError("record freeze_id is not a SHA-256")
    if top["arm"] not in ARMS:
        raise TriggerDriverError("record arm is invalid")
    if not isinstance(top["replicate"], int) or not 1 <= top["replicate"] <= 3:
        raise TriggerDriverError("record replicate is outside 1..3")
    if not isinstance(top["order_index"], int) or not 1 <= top["order_index"] <= 108:
        raise TriggerDriverError("record order_index is outside 1..108")
    if not isinstance(top["duration_ms"], int) or top["duration_ms"] < 0:
        raise TriggerDriverError("record duration_ms must be a non-negative integer")
    try:
        parsed_time = datetime.fromisoformat(str(top["started_at"]).replace("Z", "+00:00"))
    except ValueError as exc:
        raise TriggerDriverError("record started_at is not an ISO date-time") from exc
    if parsed_time.tzinfo is None:
        raise TriggerDriverError("record started_at must include a timezone")

    environment = exact_keys(
        top["environment"],
        {
            "codex_binary",
            "codex_version",
            "codex_binary_sha256",
            "protocol_sha256",
            "model",
            "reasoning_effort",
            "arm_payload_ref",
            "arm_payload_sha256",
            "case_suite_sha256",
            "workspace_fixture_sha256",
            "workspace_initial_commit",
            "harness_sha256",
        },
        "record.environment",
    )
    for key in (
        "codex_binary_sha256",
        "protocol_sha256",
        "arm_payload_sha256",
        "case_suite_sha256",
        "workspace_fixture_sha256",
        "harness_sha256",
    ):
        if not isinstance(environment[key], str) or not SHA256_RE.fullmatch(environment[key]):
            raise TriggerDriverError(f"record.environment.{key} is not a SHA-256")
    if not isinstance(environment["workspace_initial_commit"], str) or not COMMIT_RE.fullmatch(
        environment["workspace_initial_commit"]
    ):
        raise TriggerDriverError("record.environment.workspace_initial_commit is not a commit SHA")
    if environment["model"] != MODEL or environment["reasoning_effort"] != REASONING_EFFORT:
        raise TriggerDriverError("record model settings do not match the frozen protocol")

    validate_trigger_isolation(top["isolation"])

    artifacts = exact_keys(
        top["artifacts"],
        {"stdout_jsonl", "stderr_log", "rendered_prompt_sha256"},
        "record.artifacts",
    )
    if not SHA256_RE.fullmatch(str(artifacts["rendered_prompt_sha256"])):
        raise TriggerDriverError("record rendered prompt hash is invalid")
    process = exact_keys(
        top["process"],
        {
            "exit_code",
            "stdout_has_thread_started",
            "stdout_has_turn_started",
            "stdout_has_turn_completed",
            "unparsed_injection_markers",
        },
        "record.process",
    )
    if not isinstance(process["exit_code"], int):
        raise TriggerDriverError("record process.exit_code must be an integer")
    if not all(
        isinstance(process[key], bool)
        for key in (
            "stdout_has_thread_started",
            "stdout_has_turn_started",
            "stdout_has_turn_completed",
        )
    ):
        raise TriggerDriverError("record process event flags must be booleans")
    if not isinstance(process["unparsed_injection_markers"], list):
        raise TriggerDriverError("record unparsed markers must be an array")

    observation = exact_keys(
        top["observation"],
        {"injection_events", "all_injected_skills", "arm_injected_skills"},
        "record.observation",
    )
    for key in ("all_injected_skills", "arm_injected_skills"):
        values = observation[key]
        if (
            not isinstance(values, list)
            or len(values) != len(set(values))
            or not all(isinstance(value, str) and QUALIFIED_SKILL_RE.fullmatch(value) for value in values)
        ):
            raise TriggerDriverError(f"record observation.{key} is invalid")
    events = observation["injection_events"]
    if not isinstance(events, list):
        raise TriggerDriverError("record injection_events must be an array")
    for index, event in enumerate(events):
        exact_keys(event, {"raw_line", "qualified_skill"}, f"record.injection_events[{index}]")
        if not isinstance(event["raw_line"], str) or not event["raw_line"]:
            raise TriggerDriverError("record injection raw_line must be non-empty")
        if not isinstance(event["qualified_skill"], str) or not QUALIFIED_SKILL_RE.fullmatch(
            event["qualified_skill"]
        ):
            raise TriggerDriverError("record injected skill is invalid")

    scoring = exact_keys(
        top["scoring"],
        {
            "run_valid",
            "expected_aimwright_injections",
            "exact_route_match",
            "true_positives",
            "false_positives",
            "false_negatives",
            "invalid_reason",
        },
        "record.scoring",
    )
    if not isinstance(scoring["run_valid"], bool):
        raise TriggerDriverError("record scoring.run_valid must be boolean")
    if scoring["run_valid"] != (scoring["invalid_reason"] is None):
        raise TriggerDriverError("record run_valid and invalid_reason disagree")
    for key in ("true_positives", "false_positives", "false_negatives"):
        if scoring[key] is not None and (
            not isinstance(scoring[key], int) or scoring[key] < 0
        ):
            raise TriggerDriverError(f"record scoring.{key} must be null or non-negative")


def write_artifact_hashes(
    artifact_dir: Path,
    paths: Iterable[Path],
    *,
    executed_sha256: dict[str, str] | None = None,
) -> None:
    files: dict[str, dict[str, Any]] = {}
    for path in paths:
        projected_sha256 = sha256_file(path)
        files[path.name] = {
            "executed_sha256": (
                executed_sha256.get(path.name, projected_sha256)
                if executed_sha256 is not None
                else projected_sha256
            ),
            "sha256": projected_sha256,
            "bytes": path.stat().st_size,
        }
    manifest = {"schema_version": 1, "files": files}
    (artifact_dir / "artifact-hashes.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-id", required=True)
    parser.add_argument("--arm", choices=sorted(ARMS), required=True)
    parser.add_argument("--replicate", type=int, choices=(1, 2, 3), required=True)
    parser.add_argument("--order-index", type=int, required=True)
    parser.add_argument("--run-id")
    parser.add_argument("--matrix-attempt", type=int, default=0)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--artifact-dir", type=Path, required=True)
    parser.add_argument("--arm-repo", type=Path, required=True)
    parser.add_argument("--arm-commit", required=True)
    parser.add_argument("--freeze", type=Path, required=True)
    parser.add_argument("--run-order", type=Path, required=True)
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--protocol", type=Path, default=DEFAULT_PROTOCOL)
    parser.add_argument("--codex", type=Path, default=DEFAULT_CODEX)
    parser.add_argument("--auth-file", type=Path, default=DEFAULT_AUTH)
    parser.add_argument("--timeout", type=float, default=240.0)
    parser.add_argument("--temp-root", type=Path, default=Path(tempfile.gettempdir()))
    args = parser.parse_args(argv)
    if not 1 <= args.order_index <= 108:
        parser.error("--order-index must be in 1..108")
    if args.matrix_attempt < 0:
        parser.error("--matrix-attempt must be non-negative")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    return args


def evidence_path_projection(
    *,
    args: argparse.Namespace,
    model_temp_root: Path,
    temp_root: Path,
    workspace: Path,
    codex_home: Path,
    host_home: Path,
    preflight_codex_home: Path,
    plugin_root: Path,
    fixture_source: Path,
    cases_path: Path,
    protocol_path: Path,
    arm_repo: Path,
    auth_file: Path,
    artifact_dir: Path,
) -> evidence_privacy.PathProjection:
    replacements: dict[Path, str] = {
        REAL_HOME: f"{evidence_privacy.SYNTHETIC_ROOT}/user-home",
        EVALS_ROOT.parent.resolve(): f"{evidence_privacy.SYNTHETIC_ROOT}/evaluator-source",
        model_temp_root: f"{evidence_privacy.SYNTHETIC_ROOT}/model-temp-root",
        temp_root.resolve(): f"{evidence_privacy.SYNTHETIC_ROOT}/run",
        workspace.resolve(): f"{evidence_privacy.SYNTHETIC_ROOT}/workspace",
        codex_home.resolve(): f"{evidence_privacy.SYNTHETIC_ROOT}/codex-home",
        host_home.resolve(): f"{evidence_privacy.SYNTHETIC_ROOT}/host-home",
        preflight_codex_home.resolve(): f"{evidence_privacy.SYNTHETIC_ROOT}/preflight-codex-home",
        plugin_root.resolve(): f"{evidence_privacy.SYNTHETIC_ROOT}/arm-payload",
        fixture_source: f"{evidence_privacy.SYNTHETIC_ROOT}/fixture-source",
        cases_path: f"{evidence_privacy.SYNTHETIC_ROOT}/trigger-cases",
        protocol_path: f"{evidence_privacy.SYNTHETIC_ROOT}/protocol",
        arm_repo: f"{evidence_privacy.SYNTHETIC_ROOT}/arm-source",
        auth_file: f"{evidence_privacy.SYNTHETIC_ROOT}/auth-source/auth.json",
        artifact_dir: f"{evidence_privacy.SYNTHETIC_ROOT}/artifacts",
    }
    return evidence_privacy.PathProjection(replacements)


def require_expected_hash(label: str, actual: str, expected: str) -> None:
    if actual != expected:
        raise TriggerDriverError(f"{label} SHA-256 mismatch: {actual} != {expected}")


def verify_harness_bindings(frozen: dict[str, Any]) -> str:
    harness = frozen.get("execution_bindings", {}).get("harness")
    if not isinstance(harness, dict):
        raise TriggerDriverError("freeze omits harness bindings")
    fingerprint = harness.get("fingerprint_sha256")
    if not isinstance(fingerprint, str) or not SHA256_RE.fullmatch(fingerprint):
        raise TriggerDriverError("freeze harness fingerprint is invalid")
    repository = EVALS_ROOT.parent
    for name, binding in harness.items():
        if name == "fingerprint_sha256":
            continue
        if not isinstance(binding, dict):
            raise TriggerDriverError(f"freeze harness binding {name!r} is invalid")
        relative = binding.get("path")
        expected = binding.get("sha256")
        if not isinstance(relative, str) or not isinstance(expected, str):
            raise TriggerDriverError(f"freeze harness binding {name!r} is incomplete")
        path = (repository / relative).resolve()
        if not path.is_relative_to(repository.resolve()) or not path.is_file():
            raise TriggerDriverError(f"frozen harness path is unavailable: {relative}")
        require_expected_hash(f"harness {name}", sha256_file(path), expected)
    return fingerprint


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cases_path = args.cases.resolve()
    protocol_path = args.protocol.resolve()
    fixture_source = args.fixture.resolve()
    artifact_dir = args.artifact_dir.resolve()
    arm_repo = args.arm_repo.resolve()
    auth_file = args.auth_file.resolve()
    try:
        model_temp_root = eval_permissions.validate_model_temp_root(args.temp_root)
        eval_permissions.validate_sensitive_paths(
            [
                cases_path,
                protocol_path,
                fixture_source,
                artifact_dir,
                arm_repo,
                auth_file,
                EVALS_ROOT.parent,
            ]
        )
    except eval_permissions.PermissionProfileError as exc:
        raise TriggerContaminationError(
            f"unsafe scored-run filesystem layout: {exc}"
        ) from exc

    if artifact_dir.exists():
        raise TriggerDriverError(f"artifact directory must not already exist: {artifact_dir}")
    if artifact_dir.is_relative_to(fixture_source):
        raise TriggerDriverError("artifact directory must stay outside the fixture template")
    if not auth_file.is_file():
        raise TriggerDriverError(f"authentication file does not exist: {auth_file}")
    auth_secrets = auth_secret_values(auth_file)

    try:
        frozen, scheduled_cell, expected = freeze_evaluation.load_frozen_cell(
            args.freeze.resolve(),
            args.run_order.resolve(),
            suite="trigger",
            order_index=args.order_index,
            case_id=args.case_id,
            arm=args.arm,
            replicate=args.replicate,
        )
    except freeze_evaluation.FreezeError as exc:
        raise TriggerDriverError(f"invalid frozen trigger cell: {exc}") from exc
    frozen_run_id = scheduled_cell.get("run_id")
    if not isinstance(frozen_run_id, str) or not frozen_run_id:
        raise TriggerDriverError("frozen trigger cell has no run_id")
    if args.run_id is not None and args.run_id != frozen_run_id:
        raise TriggerDriverError(
            f"--run-id {args.run_id!r} differs from frozen cell {frozen_run_id!r}"
        )
    harness_sha = verify_harness_bindings(frozen)

    case_suite = load_json_object(cases_path, "trigger case suite")
    protocol = load_json_object(protocol_path, "evaluation protocol")
    validate_case_suite(case_suite)
    validate_protocol_contract(protocol)
    if case_suite.get("protocol_id") != protocol.get("protocol_id"):
        raise TriggerDriverError("case suite and protocol IDs differ")
    case = select_case(case_suite, args.case_id)
    rendered_prompt = render_prompt(case, args.arm)
    prompt_bytes = rendered_prompt.encode("utf-8")
    case_suite_sha = sha256_file(cases_path)
    require_expected_hash("case suite", case_suite_sha, expected["case_suite_sha256"])
    require_expected_hash(
        "protocol",
        sha256_file(protocol_path),
        frozen["inputs"]["protocol"]["sha256"],
    )
    arm_commit = resolve_exact_commit(arm_repo, args.arm_commit)
    if arm_commit != expected["arm_commit"]:
        raise TriggerDriverError(
            f"arm commit differs from frozen cell: {arm_commit} != {expected['arm_commit']}"
        )
    frozen_fixture_path = (
        EVALS_ROOT.parent / frozen["inputs"]["trigger_fixture"]["path"]
    ).resolve()
    if fixture_source != frozen_fixture_path:
        raise TriggerDriverError(
            f"fixture path differs from frozen trigger fixture: {fixture_source} != {frozen_fixture_path}"
        )

    artifact_dir.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="aimwright-trigger-", dir=model_temp_root) as temp:
        temp_root = Path(temp)
        codex_home = temp_root / "codex-home"
        host_home = temp_root / "host-home"
        workspace = temp_root / "workspace"
        marketplace_root = temp_root / "marketplace"
        codex_home.mkdir(mode=0o700)
        host_home.mkdir(mode=0o700)
        shutil.copy2(auth_file, codex_home / "auth.json")
        (codex_home / "auth.json").chmod(0o600)

        try:
            fixture_sha, workspace_initial_commit = copy_fresh_fixture(
                fixture_source, workspace
            )
            require_expected_hash(
                "fixture", fixture_sha, expected["workspace_fixture_sha256"]
            )
            if workspace_initial_commit != expected["workspace_initial_commit"]:
                raise TriggerDriverError(
                    "materialized fixture commit differs from the frozen initial commit"
                )
            archive_path = temp_root / "arm.tar"
            arm_payload_sha = create_git_archive(arm_repo, arm_commit, archive_path)
            require_expected_hash(
                "arm payload", arm_payload_sha, expected["arm_payload_sha256"]
            )
            extract_git_archive(archive_path, marketplace_root)
            codex_version, codex_sha = verify_pinned_environment(
                codex=args.codex,
                codex_home=codex_home,
                host_home=host_home,
                case_suite=case_suite,
                protocol=protocol,
                arm=args.arm,
                arm_commit=arm_commit,
            )
            install_arm(
                arm=args.arm,
                codex=args.codex.resolve(),
                codex_home=codex_home,
                host_home=host_home,
                marketplace_root=marketplace_root,
            )
            # The installed cache is the evaluated payload. Remove the whole-repo
            # marketplace snapshot so the model cannot inspect harness or oracle files.
            shutil.rmtree(marketplace_root)
            archive_path.unlink()

            try:
                plugin_root = installed_payload_root(codex_home, args.arm)
            except AppServerError as exc:
                raise TriggerContaminationError(str(exc)) from exc
            profile_config_path = codex_home / "config.toml"
            denied_roots = [
                REAL_HOME,
                EVALS_ROOT.parent,
                cases_path,
                protocol_path,
                fixture_source,
                artifact_dir,
                arm_repo,
                auth_file,
                codex_home / "auth.json",
                profile_config_path,
            ]
            try:
                permission_binding = eval_permissions.install_profile_config(
                    codex_home=codex_home,
                    workspace=workspace,
                    plugin_roots=[plugin_root],
                    denied_roots=denied_roots,
                    default_workspace_access="read",
                    config_name="config.toml",
                )
            except eval_permissions.PermissionProfileError as exc:
                raise TriggerContaminationError(
                    f"permission profile installation failed: {exc}"
                ) from exc

            preflight_codex_home = temp_root / "preflight-codex-home"
            preflight_codex_home.mkdir(mode=0o700)
            preflight_config = preflight_codex_home / "config.toml"
            shutil.copy2(permission_binding.config_path, preflight_config)
            preflight_binding = eval_permissions.PermissionProfileBinding(
                preflight_config,
                permission_binding.config_sha256,
                permission_binding.base_config_sha256,
                permission_binding.profile_fragment_sha256,
                permission_binding.manifest,
                permission_binding.base_config_bytes,
                permission_binding.profile_fragment_bytes,
            )
            preflight_transcript = temp_root / "permission-preflight-transcript.jsonl"
            preflight_stderr = temp_root / "permission-preflight-stderr.log"
            workspace_probe = permission_probe_file(workspace)
            arm_payload_probe = permission_probe_file(plugin_root)
            candidate_probe = (
                permission_probe_file(arm_repo)
                if args.arm == "aimwright"
                else cases_path
            )
            superpowers_probe = (
                permission_probe_file(arm_repo)
                if args.arm == "superpowers"
                else cases_path
            )
            symlink_probe = workspace / ".aimwright-denied-read-symlink"
            workspace_mode = stat.S_IMODE(workspace.stat().st_mode)
            workspace.chmod(workspace_mode | 0o200)
            symlink_probe.symlink_to(cases_path)
            workspace.chmod(workspace_mode)
            denied_probe_paths = [
                ("candidate-evaluation-source", cases_path),
                ("materialized-case-contract", protocol_path),
                ("real-auth", auth_file),
                ("isolated-auth", codex_home / "auth.json"),
                ("permission-config", permission_binding.config_path),
                ("candidate-source", candidate_probe),
                ("superpowers-source", superpowers_probe),
                ("symlink-escape", symlink_probe),
            ]
            preflight_server = AppServer(
                codex=args.codex.resolve(),
                codex_home=preflight_codex_home,
                host_home=host_home,
                transcript_path=preflight_transcript,
                stderr_path=preflight_stderr,
                tool_answers=[],
                process_cwd=workspace,
            )
            try:
                preflight_server.initialize()
                preflight_result = run_permission_preflight(
                    server=preflight_server,
                    binding=preflight_binding,
                    workspace=workspace,
                    workspace_probe=workspace_probe,
                    arm_payload_probe=arm_payload_probe,
                    denied_read_paths=denied_probe_paths,
                    outside_write_path=artifact_dir,
                )
            except (AppServerContaminationError, AppServerError) as exc:
                raise TriggerContaminationError(
                    f"permission preflight failed: {exc}"
                ) from exc
            finally:
                preflight_server.close()
                workspace.chmod(workspace_mode | 0o200)
                symlink_probe.unlink(missing_ok=True)
                workspace.chmod(workspace_mode)
            preflight_summary = preflight_result["summary"]
            preflight_capture = preflight_result["capture"]
            preflight_summary["capture_sha256"] = sha256_bytes(
                canonical_json(preflight_capture).encode("utf-8")
            )
            preflight_summary["transcript_sha256"] = sha256_file(preflight_transcript)
            preflight_summary["stderr_sha256"] = sha256_file(preflight_stderr)
            projection = evidence_path_projection(
                args=args,
                model_temp_root=model_temp_root,
                temp_root=temp_root,
                workspace=workspace,
                codex_home=codex_home,
                host_home=host_home,
                preflight_codex_home=preflight_codex_home,
                plugin_root=plugin_root,
                fixture_source=fixture_source,
                cases_path=cases_path,
                protocol_path=protocol_path,
                arm_repo=arm_repo,
                auth_file=auth_file,
                artifact_dir=artifact_dir,
            )
            projected_manifest = eval_permissions.remap_profile_manifest(
                permission_binding.manifest, projection.project_text
            )
            projected_base_config = projection.project_bytes(
                permission_binding.base_config_bytes
            )
            projected_fragment = eval_permissions.render_profile_config(
                projected_manifest
            )
            projected_effective = eval_permissions.compose_effective_config(
                projected_base_config, projected_fragment
            )
            projected_preflight_summary = projection.project_value(preflight_summary)
            projected_preflight_capture = projection.project_value(preflight_capture)
            projected_preflight_summary["capture_sha256"] = sha256_bytes(
                canonical_json(projected_preflight_capture).encode("utf-8")
            )
            isolation_evidence = {
                "fresh_codex_home": True,
                "fresh_workspace": True,
                "user_memory_loaded": False,
                "unrelated_custom_skills_loaded": False,
                "network_enabled": False,
                "permission_model": "named-profile",
                "config_source": "isolated-base-config",
                "collaboration_mode": case["collaboration_mode"],
                "active_profile": appserver_permission_profile(
                    case["collaboration_mode"],
                    workspace_writes="forbidden",
                ),
                "permission_profile_config_sha256": permission_binding.config_sha256,
                "permission_base_config_sha256": permission_binding.base_config_sha256,
                "permission_profile_fragment_sha256": permission_binding.profile_fragment_sha256,
                "preflight_config_sha256": sha256_file(preflight_config),
                "permission_profile_projected_config_sha256": sha256_bytes(projected_effective),
                "permission_base_config_projected_sha256": sha256_bytes(projected_base_config),
                "permission_profile_fragment_projected_sha256": sha256_bytes(projected_fragment),
                "preflight_projected_config_sha256": sha256_bytes(projected_effective),
                "permission_base_config": projected_base_config.decode("utf-8"),
                "permission_profile_fragment": projected_fragment.decode("utf-8"),
                "permission_effective_config": projected_effective.decode("utf-8"),
                "permission_profile_manifest": projected_manifest,
                "permission_preflight": {
                    "summary": projected_preflight_summary,
                    "capture": projected_preflight_capture,
                },
                "privacy_projection": projection.metadata,
                "preflight_isolated_from_scored_process": True,
                "model_process_cwd_is_workspace": True,
                "scored_exec_argv": scored_exec_argv(args.codex.resolve(), workspace),
            }

            started_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            capture = execute_codex(
                codex=args.codex.resolve(),
                codex_home=codex_home,
                host_home=host_home,
                workspace=workspace,
                plugin_root=plugin_root,
                case=case,
                arm=args.arm,
                exposure_marker=artifact_dir / MODEL_EXPOSURE_NAME,
                exposure_identity={
                    "run_id": frozen_run_id,
                    "order_index": args.order_index,
                    "case_id": args.case_id,
                    "arm": args.arm,
                    "replicate": args.replicate,
                    "matrix_attempt": args.matrix_attempt,
                },
                prompt=rendered_prompt,
                timeout=args.timeout,
            )
        finally:
            make_tree_owner_writable(workspace)

    redacted_stdout, stdout_auth_leak = redact_auth_values(capture.stdout, auth_secrets)
    redacted_stderr, stderr_auth_leak = redact_auth_values(capture.stderr, auth_secrets)
    auth_leak_detected = stdout_auth_leak or stderr_auth_leak
    executed_artifact_sha256 = {
        "stdout.jsonl": sha256_bytes(redacted_stdout),
        "stderr.log": sha256_bytes(redacted_stderr),
        "rendered-prompt.txt": sha256_bytes(prompt_bytes),
    }
    projected_stdout = projection.project_bytes(redacted_stdout)
    projected_stderr = projection.project_bytes(redacted_stderr)
    projection.assert_safe(prompt_bytes)
    capture = ProcessCapture(
        capture.exit_code,
        projected_stdout,
        projected_stderr,
        capture.duration_ms,
        capture.timed_out,
    )

    stdout_path = artifact_dir / "stdout.jsonl"
    stderr_path = artifact_dir / "stderr.log"
    prompt_path = artifact_dir / "rendered-prompt.txt"
    stdout_path.write_bytes(capture.stdout)
    stderr_path.write_bytes(capture.stderr)
    prompt_path.write_bytes(prompt_bytes)

    parsed_stdout = parse_stdout_jsonl(capture.stdout)
    parsed_injections = parse_injection_log(capture.stderr)
    record = build_run_record(
        case_suite=case_suite,
        freeze_id=frozen["freeze_id"],
        case=case,
        arm=args.arm,
        replicate=args.replicate,
        order_index=args.order_index,
        started_at=started_at,
        capture=capture,
        stdout=parsed_stdout,
        injections=parsed_injections,
        codex_binary=args.codex.resolve(),
        codex_version=codex_version,
        codex_sha256=codex_sha,
        protocol_sha256=expected["protocol_sha256"],
        arm_commit=arm_commit,
        arm_payload_sha256=arm_payload_sha,
        case_suite_sha256=case_suite_sha,
        fixture_sha256=fixture_sha,
        workspace_initial_commit=workspace_initial_commit,
        harness_sha256=harness_sha,
        rendered_prompt_sha256=sha256_bytes(prompt_bytes),
        isolation_evidence=isolation_evidence,
        auth_leak_detected=auth_leak_detected,
    )
    validate_run_record_shape(record)
    record_path = artifact_dir / "trigger-run.json"
    record_path.write_text(
        json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    projection.assert_safe(record_path.read_bytes())
    executed_artifact_sha256["trigger-run.json"] = sha256_file(record_path)
    write_artifact_hashes(
        artifact_dir,
        (stdout_path, stderr_path, prompt_path, record_path),
        executed_sha256=executed_artifact_sha256,
    )
    evidence_privacy.assert_projected_files(artifact_dir.iterdir(), projection)
    print(canonical_json(record))
    return 0 if record["scoring"]["run_valid"] else 2


def cli(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        return main(raw_argv)
    except TriggerContaminationError as exc:
        marker = write_contamination_record(raw_argv, exc)
        suffix = "" if marker is not None else " (retry marker could not be written)"
        print(f"CONTAMINATION: trigger harness isolation failed{suffix}", file=sys.stderr)
        return 2
    except TriggerDriverError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(cli())
