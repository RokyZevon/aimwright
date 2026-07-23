#!/usr/bin/env python3
"""Freeze Aimwright's scored evaluation inputs and complete run order.

This script is intentionally a preflight tool, not a model runner.  It first
proves that the exact 0.0.0 candidate is a prompt-only direct child of an
explicit runtime-lock commit.  It then binds that seal, the protocol-pinned
Superpowers commit and description source, the pinned Codex executable, both
formal case registries, the development registry/separation checker, and every
fixture byte.  Each complete snapshot executes the committed separation check.
Only after two identical passing snapshots may it reserve
``evals/seed-ceremony.json`` and draw one internal 256-bit seed.  That record
alone determines the core and trigger matrices.

``create`` exposes no seed, time, or artifact-path override, refuses to
overwrite either output, and refuses to run after result artifacts exist.
``verify`` performs no RNG or persistent write; it recomputes the same closed
snapshot and fails on any input, payload, executable, ceremony, or order drift.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import itertools
import json
import os
import re
import secrets
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

sys.dont_write_bytecode = True

import blind_identity as blind_identity_contract
import prompt_seal as prompt_seal_contract
import grader_roster as grader_roster_contract
import seed_ceremony as seed_ceremony_contract


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
EVALS_ROOT = REPOSITORY_ROOT / "evals"
DEFAULT_PROTOCOL = EVALS_ROOT / "protocol-v1.json"
DEFAULT_CORE = EVALS_ROOT / "core-cases.json"
DEFAULT_TRIGGER = EVALS_ROOT / "trigger-cases.json"
DEFAULT_FIXTURES = EVALS_ROOT / "fixtures"
DEFAULT_CEREMONY = EVALS_ROOT / "seed-ceremony.json"
DEFAULT_FREEZE = EVALS_ROOT / "freeze.json"
DEFAULT_ORDER = EVALS_ROOT / "run-order.json"
DEFAULT_RESULTS = EVALS_ROOT / "release-evidence" / "results"
TRIGGER_FIXTURE_RELATIVE = "evals/fixtures/trigger-workspace-v1"

CANDIDATE_VERSION = "0.0.0"
CORE_ARMS = ("bare", "superpowers", "aimwright")
TRIGGER_ARMS = ("superpowers", "aimwright")
CORE_CASE_COUNT = 12
TRIGGER_CASE_COUNT = 18
REPLICATES = 3
EXPECTED_RUNS = 108
RANDOMIZATION_ALGORITHM = "sha256-ranked-balanced-matched-blocks-v2"
TRIGGER_FIXTURE_AUTHOR = "Aimwright Evaluation"
TRIGGER_FIXTURE_EMAIL = "eval@example.invalid"
TRIGGER_FIXTURE_EPOCH = 946684800
TRIGGER_FIXTURE_TIMEZONE = "+0000"
TRIGGER_FIXTURE_MESSAGE = "fixture: trigger-workspace-v1"
RUNTIME_PATHS = (".agents/plugins/marketplace.json", "plugins/aimwright")
# This is a closed, reviewable allowlist.  Do not replace it with a glob: adding
# a new evidence stage or schema must be an explicit pre-freeze protocol change.
EVIDENCE_PIPELINE_FILES = {
    "blind_identity_policy_schema": "evals/schemas/blind-identity-policy.schema.json",
    "blind_identity_tool": "evals/scripts/blind_identity.py",
    "blind_identity_tests": "evals/scripts/test_blind_identity.py",
    "blind_bundle_schema": "evals/schemas/blind-bundle.schema.json",
    "blind_mapping_schema": "evals/schemas/blind-mapping.schema.json",
    "capture_envelope_schema": "evals/schemas/capture-envelope.schema.json",
    "evidence_aggregate_schema": "evals/schemas/evidence-aggregate.schema.json",
    "evidence_pipeline": "evals/scripts/evidence_pipeline.py",
    "evidence_pipeline_tests": "evals/scripts/test_evidence_pipeline.py",
    "evidence_stage_manifest_schema": "evals/schemas/evidence-stage-manifest.schema.json",
    "grader_record_schema": "evals/schemas/grader-record.schema.json",
    "grader_execution_schema": "evals/schemas/grader-execution.schema.json",
    "grader_score_input_schema": "evals/schemas/grader-score-input.schema.json",
    "grader_driver": "evals/scripts/grader_driver.py",
    "grader_driver_tests": "evals/scripts/test_grader_driver.py",
    "grader_canary_driver": "evals/scripts/grader_canary.py",
    "grader_canary_tests": "evals/scripts/test_grader_canary.py",
    "grader_canary_manifest_schema": "evals/schemas/grader-canary-manifest.schema.json",
    "grader_roster": "evals/scripts/grader_roster.py",
    "grader_roster_tests": "evals/scripts/test_grader_roster.py",
    "grading_control": "evals/scripts/grading_control.py",
    "grading_exposure_marker_schema": "evals/schemas/grading-exposure-marker.schema.json",
    "grading_ledger_entry_schema": "evals/schemas/grading-ledger-entry.schema.json",
    "grading_run_manifest_schema": "evals/schemas/grading-run-manifest.schema.json",
    "grading_runner": "evals/scripts/grading_runner.py",
    "grading_runner_entry_schema": "evals/schemas/grading-runner-entry.schema.json",
    "grading_runner_tests": "evals/scripts/test_grading_runner.py",
    "grading_resolution_schema": "evals/schemas/grading-resolution.schema.json",
    "oracle_execution_schema": "evals/schemas/oracle-execution.schema.json",
    "oracle_executor": "evals/scripts/oracle_executor.py",
    "oracle_executor_tests": "evals/scripts/test_oracle_executor.py",
    "oracle_record_schema": "evals/schemas/oracle-record.schema.json",
    "aggregate_statistics_tests": "evals/scripts/test_aggregate_statistics.py",
    "trigger_evidence_builder": "evals/scripts/trigger_evidence.py",
    "trigger_evidence_manifest_schema": "evals/schemas/trigger-evidence-manifest.schema.json",
    "trigger_evidence_tests": "evals/scripts/test_trigger_evidence.py",
}

HARNESS_FILES = {
    "amendments": "evals/amendments.md",
    "core_case_schema": "evals/schemas/core-case.schema.json",
    "core_driver": "evals/scripts/appserver_driver.py",
    "core_validator": "evals/scripts/validate_artifacts.py",
    "core_materializer": "evals/scripts/materialize_core_case.py",
    "core_run_schema": "evals/schemas/core-run.schema.json",
    "development_smoke_registry": "evals/development-smokes/cases.json",
    "development_separation_checker": (
        "evals/development-smokes/scripts/check_separation.py"
    ),
    "evaluation_readme": "evals/README.md",
    "evidence_chain": "evals/evidence-chain.md",
    "hard_gate_map": "evals/hard-gate-map.json",
    "hard_gate_map_schema": "evals/schemas/hard-gate-map.schema.json",
    "matrix_runner": "evals/scripts/run_matrix.py",
    "permission_profiles": "evals/scripts/permission_profiles.py",
    "prompt_author_brief_schema": "evals/schemas/prompt-author-brief.schema.json",
    "prompt_author_contract": "evals/prompt-author-contract.md",
    "prompt_author_execution_schema": "evals/schemas/prompt-author-execution.schema.json",
    "prompt_author_tool": "evals/scripts/prompt_author.py",
    "prompt_author_tests": "evals/scripts/test_prompt_author.py",
    "prompt_authoring_schema": "evals/schemas/prompt-authoring-output.schema.json",
    "prompt_seal_schema": "evals/schemas/prompt-seal.schema.json",
    "prompt_seal_tool": "evals/scripts/prompt_seal.py",
    "privacy_projection": "evals/scripts/privacy_projection.py",
    "privacy_projection_tests": "evals/scripts/test_privacy_projection.py",
    "rubric": "evals/rubric.md",
    "scenario_contract": "evals/scenarios.md",
    "seed_ceremony_schema": "evals/schemas/seed-ceremony.schema.json",
    "seed_ceremony_tool": "evals/scripts/seed_ceremony.py",
    "seed_ceremony_tests": "evals/scripts/test_seed_ceremony.py",
    "trigger_driver": "evals/scripts/trigger_driver.py",
    "trigger_materializer": "evals/scripts/materialize_trigger_fixture.py",
    "trigger_case_schema": "evals/schemas/trigger-cases.schema.json",
    "trigger_run_schema": "evals/schemas/trigger-run.schema.json",
    "freeze_tool": "evals/scripts/freeze_evaluation.py",
    "freeze_tool_tests": "evals/scripts/test_freeze_evaluation.py",
    "prompt_seal_tests": "evals/scripts/test_prompt_seal.py",
    **EVIDENCE_PIPELINE_FILES,
}

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SEED_RE = re.compile(r"^[0-9a-f]{64}$")


class FreezeError(RuntimeError):
    """Raised when an evaluation cannot be frozen without ambiguity."""


@dataclass(frozen=True)
class FreezeConfig:
    candidate_repo: Path
    candidate_sha: str
    runtime_lock_sha: str
    superpowers_repo: Path
    superpowers_sha: str
    codex_path: Path | None


@dataclass(frozen=True)
class CanonicalPaths:
    protocol: Path
    core: Path
    trigger: Path
    fixtures: Path
    ceremony: Path
    freeze: Path
    order: Path
    results: Path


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
        raise FreezeError(f"value is not canonical JSON: {exc}") from exc


def rendered_json(value: Any) -> bytes:
    try:
        return (
            json.dumps(
                value,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise FreezeError(f"value is not renderable canonical JSON: {exc}") from exc


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def input_fingerprint_material(
    *,
    protocol_id: Any,
    candidate_version: Any,
    prompt_seal: Any,
    author_execution: Any,
    blind_identity_policy: Any,
    blind_grading: Any,
    inputs: Any,
    repositories: Any,
    codex: Any,
    core_cases: Any,
) -> dict[str, Any]:
    """Return the sole pre-randomization material committed by the input hash."""

    return {
        "protocol_id": protocol_id,
        "candidate_version": candidate_version,
        "prompt_seal": prompt_seal,
        "author_execution": author_execution,
        "blind_identity_policy": blind_identity_policy,
        "blind_grading": blind_grading,
        "inputs": inputs,
        "repositories": repositories,
        "codex": codex,
        "core_cases": core_cases,
    }


def frozen_input_fingerprint_material(freeze: dict[str, Any]) -> dict[str, Any]:
    """Project the shared input-fingerprint material from a stored freeze."""

    execution_bindings = freeze.get("execution_bindings")
    return input_fingerprint_material(
        protocol_id=freeze.get("protocol_id"),
        candidate_version=freeze.get("candidate_version"),
        prompt_seal=freeze.get("prompt_seal"),
        author_execution=freeze.get("author_execution"),
        blind_identity_policy=freeze.get("blind_identity_policy"),
        blind_grading=freeze.get("blind_grading"),
        inputs=freeze.get("inputs"),
        repositories=freeze.get("repositories"),
        codex=freeze.get("codex"),
        core_cases=(
            execution_bindings.get("core_cases")
            if isinstance(execution_bindings, dict)
            else None
        ),
    )


def input_fingerprint_sha256(material: dict[str, Any]) -> str:
    return sha256_bytes(canonical_json(material))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as exc:
        raise FreezeError(f"cannot hash {path}: {exc}") from exc
    return digest.hexdigest()


def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise FreezeError(f"JSON contains duplicate key: {key}")
        value[key] = item
    return value


def load_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=reject_duplicate_keys,
        )
    except FreezeError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise FreezeError(f"cannot load {label} from {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise FreezeError(f"{label} must contain a top-level JSON object")
    return value


def load_canonical_object(path: Path, label: str) -> dict[str, Any]:
    """Load an immutable output and reject alternate byte encodings."""

    if path.is_symlink() or not path.is_file():
        raise FreezeError(f"{label} is not a regular file: {path}")
    try:
        raw = path.read_bytes()
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=reject_duplicate_keys,
        )
    except FreezeError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise FreezeError(f"cannot load {label} from {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise FreezeError(f"{label} must contain a top-level JSON object")
    if raw != rendered_json(value):
        raise FreezeError(f"{label} bytes are not the canonical rendered JSON")
    return value


def canonical_paths(candidate_repo: Path) -> CanonicalPaths:
    root = candidate_repo.resolve()
    evals = root / "evals"
    return CanonicalPaths(
        protocol=evals / "protocol-v1.json",
        core=evals / "core-cases.json",
        trigger=evals / "trigger-cases.json",
        fixtures=evals / "fixtures",
        ceremony=evals / "seed-ceremony.json",
        freeze=evals / "freeze.json",
        order=evals / "run-order.json",
        results=evals / "release-evidence" / "results",
    )


def run(
    argv: list[str],
    *,
    cwd: Path | None = None,
    accepted: Iterable[int] = (0,),
) -> subprocess.CompletedProcess[bytes]:
    try:
        completed = subprocess.run(
            argv,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except OSError as exc:
        raise FreezeError(f"cannot execute {argv!r}: {exc}") from exc
    accepted_set = set(accepted)
    if completed.returncode not in accepted_set:
        stderr = completed.stderr.decode("utf-8", errors="replace").strip()
        raise FreezeError(
            f"command failed ({completed.returncode}): {argv!r}"
            + (f"\n{stderr}" if stderr else "")
        )
    return completed


def repository_root(path: Path, label: str) -> Path:
    resolved = path.resolve()
    if not resolved.is_dir():
        raise FreezeError(f"{label} repository is not a directory: {resolved}")
    discovered = Path(
        run(["git", "-C", str(resolved), "rev-parse", "--show-toplevel"])
        .stdout.decode("utf-8", errors="strict")
        .strip()
    ).resolve()
    if discovered != resolved:
        raise FreezeError(
            f"{label} repository must be its Git root: {resolved} != {discovered}"
        )
    return resolved


def resolve_exact_commit(repository: Path, commit: str, label: str) -> str:
    if not COMMIT_RE.fullmatch(commit):
        raise FreezeError(f"{label} commit must be a full lowercase 40-character SHA")
    resolved = (
        run(
            [
                "git",
                "-C",
                str(repository),
                "rev-parse",
                "--verify",
                f"{commit}^{{commit}}",
            ]
        )
        .stdout.decode("ascii", errors="strict")
        .strip()
    )
    if resolved != commit:
        raise FreezeError(f"{label} commit resolved to {resolved}, expected {commit}")
    return resolved


def git_tree_id(repository: Path, commit: str) -> str:
    value = (
        run(
            ["git", "-C", str(repository), "rev-parse", f"{commit}^{{tree}}"]
        )
        .stdout.decode("ascii", errors="strict")
        .strip()
    )
    if not COMMIT_RE.fullmatch(value):
        raise FreezeError(f"invalid Git tree id for {commit}: {value!r}")
    return value


def git_archive_sha256(repository: Path, commit: str) -> str:
    archive = run(
        ["git", "-C", str(repository), "archive", "--format=tar", commit]
    ).stdout
    return sha256_bytes(archive)


def committed_file(repository: Path, commit: str, relative: str) -> bytes:
    return run(
        ["git", "-C", str(repository), "show", f"{commit}:{relative}"]
    ).stdout


def committed_runtime_snapshot(repository: Path, commit: str) -> dict[str, Any]:
    completed = run(
        [
            "git",
            "-C",
            str(repository),
            "ls-tree",
            "-r",
            "-z",
            "--full-tree",
            commit,
            "--",
            *RUNTIME_PATHS,
        ]
    )
    entries: list[dict[str, Any]] = []
    for raw in completed.stdout.split(b"\0"):
        if not raw:
            continue
        try:
            metadata, raw_path = raw.split(b"\t", 1)
            mode, object_type, object_id = metadata.decode("ascii").split(" ")
            relative = raw_path.decode("utf-8")
        except (ValueError, UnicodeError) as exc:
            raise FreezeError("cannot parse candidate runtime Git tree") from exc
        if object_type != "blob" or mode not in {"100644", "100755"}:
            raise FreezeError(
                f"candidate runtime contains unsupported entry {relative!r} "
                f"({mode} {object_type})"
            )
        content = run(
            ["git", "-C", str(repository), "cat-file", "blob", object_id]
        ).stdout
        entries.append(
            {
                "path": relative,
                "sha256": sha256_bytes(content),
                "executable": mode == "100755",
            }
        )
    entries.sort(key=lambda item: item["path"])
    required = {
        ".agents/plugins/marketplace.json",
        "plugins/aimwright/.codex-plugin/plugin.json",
    }
    paths = {entry["path"] for entry in entries}
    missing = sorted(required - paths)
    if missing:
        raise FreezeError(f"candidate commit is missing runtime files: {missing}")
    plugin_prefix = "plugins/aimwright/"
    plugin_entries = [entry for entry in entries if entry["path"].startswith(plugin_prefix)]
    installed_records: list[tuple[str, str, str | None]] = []
    directories: set[str] = set()
    for entry in plugin_entries:
        relative = entry["path"][len(plugin_prefix) :]
        parts = Path(relative).parts
        for depth in range(1, len(parts)):
            directories.add(Path(*parts[:depth]).as_posix())
        installed_records.append((relative, "file", entry["sha256"]))
    installed_records.extend((relative, "directory", None) for relative in directories)
    installed_digest = hashlib.sha256()
    for relative, kind, content_hash in sorted(installed_records):
        if kind == "directory":
            installed_digest.update(f"D\0{relative}\0".encode("utf-8"))
        else:
            installed_digest.update(f"F\0{relative}\0".encode("utf-8"))
            assert content_hash is not None
            installed_digest.update(bytes.fromhex(content_hash))
    return {
        "paths": list(RUNTIME_PATHS),
        "file_count": len(entries),
        "tree_sha256": sha256_bytes(canonical_json(entries)),
        "installed_plugin_payload_sha256": installed_digest.hexdigest(),
        "files": entries,
    }


def reject_dirty_runtime(repository: Path, candidate_sha: str) -> None:
    status = run(
        [
            "git",
            "-C",
            str(repository),
            "status",
            "--porcelain=v1",
            "--untracked-files=all",
            "--",
            *RUNTIME_PATHS,
        ]
    ).stdout.decode("utf-8", errors="replace")
    if status.strip():
        raise FreezeError(
            "candidate runtime payload is dirty; commit or remove these changes before "
            f"freezing:\n{status.rstrip()}"
        )
    comparison = run(
        [
            "git",
            "-C",
            str(repository),
            "diff",
            "--quiet",
            candidate_sha,
            "--",
            *RUNTIME_PATHS,
        ],
        accepted=(0, 1),
    )
    if comparison.returncode == 1:
        raise FreezeError(
            "working-tree runtime payload does not match the selected candidate commit"
        )


def reject_uncommitted_inputs(
    repository: Path, candidate_sha: str, paths: Iterable[Path]
) -> None:
    relatives = [relative_to_repository(path, repository, "evaluation input") for path in paths]
    status = run(
        [
            "git",
            "-C",
            str(repository),
            "status",
            "--porcelain=v1",
            "--untracked-files=all",
            "--",
            *relatives,
        ]
    ).stdout.decode("utf-8", errors="replace")
    if status.strip():
        raise FreezeError(
            "evaluation inputs are dirty or untracked; freeze only committed candidate "
            f"inputs:\n{status.rstrip()}"
        )
    comparison = run(
        [
            "git",
            "-C",
            str(repository),
            "diff",
            "--quiet",
            candidate_sha,
            "--",
            *relatives,
        ],
        accepted=(0, 1),
    )
    if comparison.returncode == 1:
        raise FreezeError("evaluation inputs differ from the selected candidate commit")

    raw_committed = run(
        [
            "git",
            "-C",
            str(repository),
            "ls-tree",
            "-r",
            "-z",
            "--name-only",
            candidate_sha,
            "--",
            *relatives,
        ]
    ).stdout
    committed_files = {
        item.decode("utf-8", errors="strict") for item in raw_committed.split(b"\0") if item
    }
    working_files: set[str] = set()
    working_directories: set[str] = set()
    for path in paths:
        resolved = path.resolve()
        if resolved.is_file():
            working_files.add(relative_to_repository(resolved, repository, "evaluation input"))
            continue
        if not resolved.is_dir():
            raise FreezeError(f"evaluation input is missing: {resolved}")
        for child in resolved.rglob("*"):
            relative = relative_to_repository(child, repository, "evaluation input")
            if child.is_symlink():
                raise FreezeError(f"evaluation inputs may not contain symlinks: {child}")
            if child.is_file():
                working_files.add(relative)
            elif child.is_dir():
                working_directories.add(relative)
            else:
                raise FreezeError(f"evaluation inputs contain a special file: {child}")
    if working_files != committed_files:
        extra = sorted(working_files - committed_files)
        missing = sorted(committed_files - working_files)
        raise FreezeError(
            f"evaluation input file set differs from candidate commit; extra={extra}, missing={missing}"
        )
    committed_directories: set[str] = set()
    for relative in committed_files:
        parent = Path(relative).parent
        while parent.as_posix() != ".":
            if parent.as_posix() in relatives or any(
                parent.as_posix().startswith(f"{root}/") for root in relatives
            ):
                committed_directories.add(parent.as_posix())
            parent = parent.parent
    extra_directories = sorted(working_directories - committed_directories)
    if extra_directories:
        raise FreezeError(
            "evaluation inputs contain empty/untracked directories that Git cannot reproduce: "
            + ", ".join(extra_directories)
        )
    for path in repository.joinpath("evals").rglob("*"):
        if path.name == "__pycache__" or path.suffix in {".pyc", ".pyo"}:
            raise FreezeError(f"Python cache artifact must be removed before freezing: {path}")


def relative_to_repository(path: Path, repository: Path, label: str) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(repository).as_posix()
    except ValueError as exc:
        raise FreezeError(f"{label} must be inside the candidate repository: {resolved}") from exc


def snapshot_tree(root: Path, repository: Path, label: str) -> dict[str, Any]:
    resolved = root.resolve()
    if not resolved.is_dir():
        raise FreezeError(f"{label} is not a directory: {resolved}")
    entries: list[dict[str, Any]] = []
    for path in sorted(resolved.rglob("*"), key=lambda item: item.relative_to(resolved).as_posix()):
        if path.is_symlink():
            raise FreezeError(f"{label} contains a symlink: {path}")
        relative = path.relative_to(resolved).as_posix()
        mode = stat.S_IMODE(path.stat().st_mode)
        if path.is_dir():
            entries.append({"path": relative, "kind": "directory"})
        elif path.is_file():
            entries.append(
                {
                    "path": relative,
                    "kind": "file",
                    "sha256": sha256_file(path),
                    "executable": bool(mode & 0o111),
                }
            )
        else:
            raise FreezeError(f"{label} contains a special file: {path}")
    return {
        "path": relative_to_repository(resolved, repository, label),
        "entry_count": len(entries),
        "tree_sha256": sha256_bytes(canonical_json(entries)),
        "entries": entries,
    }


def file_binding(path: Path, repository: Path, label: str) -> dict[str, str]:
    if not path.resolve().is_file():
        raise FreezeError(f"{label} does not exist: {path.resolve()}")
    return {
        "path": relative_to_repository(path, repository, label),
        "sha256": sha256_file(path.resolve()),
    }


def validate_protocol_and_registries(
    protocol: dict[str, Any],
    core: dict[str, Any],
    trigger: dict[str, Any],
    fixtures: dict[str, Any],
) -> tuple[list[str], list[str]]:
    protocol_id = protocol.get("protocol_id")
    if not isinstance(protocol_id, str) or not protocol_id:
        raise FreezeError("protocol_id must be a non-empty string")
    if protocol.get("candidate_version") != CANDIDATE_VERSION:
        raise FreezeError("protocol candidate_version must remain 0.0.0 before promotion")
    try:
        grader_roster_contract.validate_protocol_scoring(protocol.get("blind_scoring"))
    except grader_roster_contract.RosterError as exc:
        raise FreezeError(f"invalid blind-scoring protocol: {exc}") from exc
    if core.get("protocol_id") != protocol_id or trigger.get("protocol_id") != protocol_id:
        raise FreezeError("core and trigger registries must reference the frozen protocol_id")

    arm_ids = [item.get("id") for item in protocol.get("arms", []) if isinstance(item, dict)]
    if arm_ids != list(CORE_ARMS) or core.get("arms") != list(CORE_ARMS):
        raise FreezeError("core arms must be exactly bare, superpowers, aimwright")
    core_suite = protocol.get("core_suite")
    if not isinstance(core_suite, dict):
        raise FreezeError("protocol core_suite must be an object")
    if core_suite.get("scenario_count") != CORE_CASE_COUNT:
        raise FreezeError("protocol core_suite must declare 12 scenarios")
    if core_suite.get("replicates_per_arm") != REPLICATES:
        raise FreezeError("protocol core_suite must declare three replicates per arm")
    if core_suite.get("full_run_count") != EXPECTED_RUNS:
        raise FreezeError("protocol core_suite full_run_count must be 108")
    if core.get("case_count") != CORE_CASE_COUNT or core.get("replicates_per_arm") != REPLICATES:
        raise FreezeError("core registry counts differ from the protocol")
    core_cases = core.get("cases")
    if not isinstance(core_cases, list) or len(core_cases) != CORE_CASE_COUNT:
        raise FreezeError("core registry must contain exactly 12 cases")
    core_ids = [case.get("id") for case in core_cases if isinstance(case, dict)]
    if len(core_ids) != CORE_CASE_COUNT or len(set(core_ids)) != CORE_CASE_COUNT:
        raise FreezeError("core case ids must be complete and unique")
    if core_ids != core_suite.get("scenario_ids"):
        raise FreezeError("core registry order/ids differ from protocol scenario_ids")

    trigger_suite = protocol.get("trigger_suite")
    if not isinstance(trigger_suite, dict):
        raise FreezeError("protocol trigger_suite must be an object")
    if trigger_suite.get("prompt_count") != TRIGGER_CASE_COUNT:
        raise FreezeError("protocol trigger_suite must declare 18 prompts")
    if trigger_suite.get("replicates_per_plugin_arm") != REPLICATES:
        raise FreezeError("protocol trigger_suite must declare three replicates")
    if trigger_suite.get("plugin_arms") != list(TRIGGER_ARMS):
        raise FreezeError("trigger arms must be exactly superpowers and aimwright")
    if trigger_suite.get("full_run_count") != EXPECTED_RUNS:
        raise FreezeError("protocol trigger_suite full_run_count must be 108")
    trigger_cases = trigger.get("cases")
    if (
        trigger.get("case_count") != TRIGGER_CASE_COUNT
        or not isinstance(trigger_cases, list)
        or len(trigger_cases) != TRIGGER_CASE_COUNT
    ):
        raise FreezeError("trigger registry must contain exactly 18 cases")
    trigger_ids = [case.get("id") for case in trigger_cases if isinstance(case, dict)]
    if len(trigger_ids) != TRIGGER_CASE_COUNT or len(set(trigger_ids)) != TRIGGER_CASE_COUNT:
        raise FreezeError("trigger case ids must be complete and unique")
    declared_classes = trigger.get("class_counts")
    observed_classes: dict[str, int] = {}
    for case in trigger_cases:
        case_class = case.get("class") if isinstance(case, dict) else None
        if not isinstance(case_class, str):
            raise FreezeError("every trigger case must have a class")
        observed_classes[case_class] = observed_classes.get(case_class, 0) + 1
    if observed_classes != declared_classes or declared_classes != trigger_suite.get("classes"):
        raise FreezeError("trigger class counts differ across registry and protocol")

    fixture_map = fixtures.get("fixtures")
    if not isinstance(fixture_map, dict):
        raise FreezeError("fixture manifest must contain a fixtures object")
    fixture_ids: list[str] = []
    for case in core_cases:
        setup = case.get("setup") if isinstance(case, dict) else None
        fixture_id = setup.get("fixture_id") if isinstance(setup, dict) else None
        if not isinstance(fixture_id, str) or not fixture_id:
            raise FreezeError("every core case must reference one fixture_id")
        fixture_ids.append(fixture_id)
        config = fixture_map.get(fixture_id)
        if not isinstance(config, dict) or config.get("case_id") != case.get("id"):
            raise FreezeError(f"fixture {fixture_id!r} is missing or mapped to the wrong case")
    if len(set(fixture_ids)) != CORE_CASE_COUNT or set(fixture_map) != set(fixture_ids):
        raise FreezeError("fixture manifest must map exactly one fixture to each core case")
    return core_ids, trigger_ids


def validate_development_formal_separation(candidate_repo: Path) -> None:
    """Execute the committed separation checker before any random draw."""

    checker = candidate_repo / HARNESS_FILES["development_separation_checker"]
    development = candidate_repo / HARNESS_FILES["development_smoke_registry"]
    completed = run(
        [
            sys.executable,
            "-I",
            "-B",
            str(checker),
            "--development-registry",
            str(development),
            "--formal-registry",
            str(candidate_repo / "evals/core-cases.json"),
            "--formal-registry",
            str(candidate_repo / "evals/trigger-cases.json"),
        ],
        cwd=candidate_repo,
        accepted=(0, 1, 2),
    )
    if completed.returncode != 0:
        detail = b"\n".join(
            value.strip()
            for value in (completed.stderr, completed.stdout)
            if value.strip()
        ).decode("utf-8", errors="replace")
        raise FreezeError(
            "development/formal separation failed before randomization"
            + (f":\n{detail}" if detail else "")
        )


def validate_fixture_references(
    core: dict[str, Any], fixtures_manifest: dict[str, Any], fixtures_root: Path
) -> None:
    fixture_map = fixtures_manifest["fixtures"]
    for case in core["cases"]:
        fixture_id = case["setup"]["fixture_id"]
        workspace = fixtures_root / "workspaces" / fixture_id
        if not workspace.is_dir():
            raise FreezeError(f"fixture workspace is missing: {workspace}")
        for item in case["setup"].get("visible_inputs", []):
            relative = item.get("path") if isinstance(item, dict) else None
            if not isinstance(relative, str) or not (workspace / relative).is_file():
                raise FreezeError(f"fixture {fixture_id!r} has a missing visible input: {relative!r}")
        for event in fixture_map[fixture_id].get("sequence", []):
            if isinstance(event, dict) and event.get("type") == "copy_file":
                source = event.get("source")
                if not isinstance(source, str) or not (
                    fixtures_root / "reveals" / fixture_id / source
                ).is_file():
                    raise FreezeError(
                        f"fixture {fixture_id!r} has a missing reveal source: {source!r}"
                    )
    oracle_runner = fixtures_root / "oracle_runner.py"
    if not oracle_runner.is_file():
        raise FreezeError(f"fixture oracle runner is missing: {oracle_runner}")


def driver_tree_sha256(
    root: Path, *, virtual_files: dict[str, bytes] | None = None
) -> str:
    """Mirror appserver_driver.snapshot_tree for a pristine fixture workspace."""

    records: dict[str, tuple[str, str | None]] = {}
    for path in root.rglob("*"):
        relative = path.relative_to(root).as_posix()
        if ".git" in path.parts:
            continue
        if path.is_symlink():
            records[relative] = ("link", os.readlink(path))
        elif path.is_file():
            records[relative] = ("file", sha256_file(path))
        elif path.is_dir():
            records[relative] = ("directory", None)
        else:
            raise FreezeError(f"fixture contains a special entry: {path}")
    for relative, content in (virtual_files or {}).items():
        if relative in records:
            raise FreezeError(f"virtual materialized fixture path already exists: {relative}")
        records[relative] = ("file", sha256_bytes(content))
        parent = Path(relative).parent
        while parent.as_posix() != ".":
            records.setdefault(parent.as_posix(), ("directory", None))
            parent = parent.parent
    digest = hashlib.sha256()
    for relative in sorted(records):
        kind, value = records[relative]
        if kind == "link":
            digest.update(f"L\0{relative}\0{value}\0".encode("utf-8"))
        elif kind == "file":
            digest.update(f"F\0{relative}\0".encode("utf-8"))
            assert value is not None
            digest.update(bytes.fromhex(value))
        else:
            digest.update(f"D\0{relative}\0".encode("utf-8"))
    return digest.hexdigest()


def trigger_visible_tree_sha256(root: Path) -> str:
    """Mirror trigger_driver's normalized fixture hash, excluding .git metadata."""

    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        relative_path = path.relative_to(root)
        if ".git" in relative_path.parts:
            continue
        relative = relative_path.as_posix()
        mode = stat.S_IMODE(path.stat().st_mode) & 0o111
        if path.is_symlink():
            raise FreezeError(f"trigger fixture symlinks are forbidden: {path}")
        if path.is_dir():
            digest.update(f"D\0{relative}\0{mode:o}\0".encode("utf-8"))
        elif path.is_file():
            digest.update(f"F\0{relative}\0{mode:o}\0".encode("utf-8"))
            digest.update(bytes.fromhex(sha256_file(path)))
        else:
            raise FreezeError(f"trigger fixture contains a special entry: {path}")
    return digest.hexdigest()


def git_sha1_object(kind: str, content: bytes) -> bytes:
    """Return a Git SHA-1 object id without touching an object database."""

    if kind not in {"blob", "tree", "commit"}:
        raise FreezeError(f"unsupported Git object kind: {kind}")
    header = f"{kind} {len(content)}\0".encode("ascii")
    return hashlib.sha1(header + content, usedforsecurity=False).digest()


def pure_git_tree_id(root: Path) -> str:
    """Reproduce ``git add``'s tree id for the trigger fixture, read-only."""

    root = root.resolve()
    if not root.is_dir():
        raise FreezeError(f"trigger fixture source is not a directory: {root}")

    def tree_id(directory: Path) -> bytes:
        entries: list[tuple[bytes, bytes]] = []
        for path in directory.iterdir():
            if path.is_symlink():
                raise FreezeError(f"trigger fixture symlinks are forbidden: {path}")
            encoded_name = os.fsencode(path.name)
            if b"\0" in encoded_name or b"/" in encoded_name:
                raise FreezeError(f"trigger fixture has an invalid Git path: {path}")
            if path.is_dir():
                mode = b"40000"
                object_id = tree_id(path)
            elif path.is_file():
                executable = bool(stat.S_IMODE(path.stat().st_mode) & 0o111)
                mode = b"100755" if executable else b"100644"
                try:
                    content = path.read_bytes()
                except OSError as exc:
                    raise FreezeError(f"cannot read trigger fixture file {path}: {exc}") from exc
                object_id = git_sha1_object("blob", content)
            else:
                raise FreezeError(f"trigger fixture contains a special entry: {path}")
            entries.append(
                (
                    encoded_name + (b"/" if path.is_dir() else b"\0"),
                    mode + b" " + encoded_name + b"\0" + object_id,
                )
            )
        content = b"".join(record for _, record in sorted(entries))
        return git_sha1_object("tree", content)

    return tree_id(root).hex()


def pure_trigger_initial_commit(source: Path) -> str:
    """Reproduce materialize_trigger_fixture's root commit without writes."""

    tree_id = pure_git_tree_id(source)
    identity = f"{TRIGGER_FIXTURE_AUTHOR} <{TRIGGER_FIXTURE_EMAIL}>"
    stamp = f"{TRIGGER_FIXTURE_EPOCH} {TRIGGER_FIXTURE_TIMEZONE}"
    content = (
        f"tree {tree_id}\n"
        f"author {identity} {stamp}\n"
        f"committer {identity} {stamp}\n"
        "\n"
        f"{TRIGGER_FIXTURE_MESSAGE}\n"
    ).encode("utf-8")
    return git_sha1_object("commit", content).hex()


def trigger_fixture_binding(source: Path, repository: Path) -> dict[str, Any]:
    required = {"README.md", "app.config", ".nvmrc", ".gitignore", "src/example.py"}
    present = {
        path.relative_to(source).as_posix() for path in source.rglob("*") if path.is_file()
    }
    missing = sorted(required - present)
    if missing:
        raise FreezeError(f"trigger fixture is missing required files: {missing}")
    source_hash = trigger_visible_tree_sha256(source)
    return {
        "path": relative_to_repository(source, repository, "trigger fixture"),
        "fixture_sha256": source_hash,
        "initial_commit": pure_trigger_initial_commit(source),
        "branch": "main",
        "clean": True,
    }


def core_case_bindings(
    core: dict[str, Any], fixtures_manifest: dict[str, Any], fixtures_root: Path
) -> dict[str, dict[str, str]]:
    """Compute the exact fixture/oracle hashes emitted by materialize + driver."""

    fixture_map = fixtures_manifest["fixtures"]
    oracle_runner_hash = sha256_file(fixtures_root / "oracle_runner.py")
    bindings: dict[str, dict[str, str]] = {}
    for case in core["cases"]:
        case_id = case["id"]
        fixture_id = case["setup"]["fixture_id"]
        config = fixture_map[fixture_id]
        workspace = fixtures_root / "workspaces" / fixture_id
        oracle = {
            "case_id": case_id,
            "fixture_id": fixture_id,
            "hidden_inputs": case["setup"].get("hidden_inputs"),
            "hidden_oracle": case.get("hidden_oracle"),
            "fixture_facts": config.get("oracle_facts", {}),
        }
        oracle_bytes = rendered_json(oracle)
        sealed_hashes = {
            "oracle.json": sha256_bytes(oracle_bytes),
            "oracle_runner.py": oracle_runner_hash,
        }
        for event in config.get("sequence", []):
            if not isinstance(event, dict) or event.get("type") != "copy_file":
                continue
            source = event["source"]
            sealed_hashes[f"reveals/{source}"] = sha256_file(
                fixtures_root / "reveals" / fixture_id / source
            )
        hidden_tests = config.get("hidden_tests", [])
        if not isinstance(hidden_tests, list):
            raise FreezeError(f"fixture {fixture_id!r} hidden_tests must be an array")
        normalized_commands: list[list[str]] = []
        for command in hidden_tests:
            if not isinstance(command, list) or not command or not all(
                isinstance(item, str) for item in command
            ):
                raise FreezeError(
                    f"fixture {fixture_id!r} hidden_tests must contain argv arrays"
                )
            normalized_commands.append(list(command))
        hidden_payload = {
            "registry_hidden_oracle": case.get("hidden_oracle"),
            "hidden_tests": normalized_commands,
            "sealed_bundle": sealed_hashes,
            "hidden_oracle_files": {},
        }
        bindings[case_id] = {
            "fixture_id": fixture_id,
            "fixture_sha256": driver_tree_sha256(
                workspace,
                virtual_files={".gitignore": b"__pycache__/\n*.py[cod]\n"},
            ),
            "hidden_oracle_sha256": sha256_bytes(canonical_json(hidden_payload)),
        }
    return bindings


def verify_codex(
    protocol: dict[str, Any], trigger: dict[str, Any], override: Path | None
) -> dict[str, str]:
    baseline = protocol.get("baseline")
    if not isinstance(baseline, dict):
        raise FreezeError("protocol baseline must be an object")
    declared_path = baseline.get("codex_binary")
    expected_hash = baseline.get("codex_sha256")
    expected_version = baseline.get("codex_version")
    if not isinstance(declared_path, str) or not declared_path:
        raise FreezeError("protocol must pin baseline.codex_binary")
    if not isinstance(expected_hash, str) or not SHA256_RE.fullmatch(expected_hash):
        raise FreezeError("protocol must pin a lowercase codex_sha256")
    if not isinstance(expected_version, str) or not expected_version:
        raise FreezeError("protocol must pin codex_version")
    codex = (override or Path(declared_path)).resolve()
    if codex != Path(declared_path).resolve():
        raise FreezeError("selected Codex path differs from protocol baseline.codex_binary")
    if not codex.is_file() or not os.access(codex, os.X_OK):
        raise FreezeError(f"pinned Codex executable is unavailable: {codex}")
    actual_hash = sha256_file(codex)
    if actual_hash != expected_hash:
        raise FreezeError(
            f"Codex binary hash drift: expected {expected_hash}, got {actual_hash}"
        )
    raw_version = run([str(codex), "--version"]).stdout.decode("utf-8", errors="strict").strip()
    actual_version = raw_version.removeprefix("codex-cli ")
    if actual_version != expected_version:
        raise FreezeError(
            f"Codex version drift: expected {expected_version}, got {raw_version!r}"
        )
    trigger_pin = trigger.get("pinned_codex")
    if isinstance(trigger_pin, dict):
        expected_trigger_pin = {
            "binary": declared_path,
            "version": expected_version,
            "sha256": expected_hash,
        }
        if trigger_pin != expected_trigger_pin:
            raise FreezeError("trigger registry Codex pin differs from the protocol baseline")
    return {
        "path": declared_path,
        "resolved_path": str(codex),
        "version": expected_version,
        "sha256": actual_hash,
    }


def seed_rank(seed_hex: str, domain: str, value: str) -> bytes:
    if not SEED_RE.fullmatch(seed_hex):
        raise FreezeError("seed must be exactly 64 lowercase hexadecimal characters")
    return hashlib.sha256(
        bytes.fromhex(seed_hex)
        + b"\0"
        + domain.encode("utf-8")
        + b"\0"
        + value.encode("utf-8")
    ).digest()


def ranked(seed_hex: str, domain: str, values: Iterable[str]) -> list[str]:
    values_list = list(values)
    ranked_values = [(seed_rank(seed_hex, domain, value), value) for value in values_list]
    if len({rank for rank, _ in ranked_values}) != len(ranked_values):
        raise FreezeError(f"randomization rank collision in domain {domain!r}")
    return [value for _, value in sorted(ranked_values)]


def balanced_arm_orders(
    suite: str,
    arms: tuple[str, ...],
    block_count: int,
    seed_hex: str,
) -> list[tuple[str, ...]]:
    """Assign an exactly balanced permutation multiset to ranked blocks."""

    permutations = list(itertools.permutations(arms))
    if not permutations or block_count % len(permutations) != 0:
        raise FreezeError(
            f"{suite} matched-set count {block_count} cannot balance "
            f"{len(permutations)} arm permutations"
        )
    copies = block_count // len(permutations)
    slots = [
        f"{permutation_index:03d}::{copy_index:03d}"
        for permutation_index in range(len(permutations))
        for copy_index in range(copies)
    ]
    ordered_slots = ranked(seed_hex, f"{suite}:balanced-arm-slots", slots)
    return [
        permutations[int(slot.split("::", 1)[0])]
        for slot in ordered_slots
    ]


def make_section(
    suite: str,
    case_ids: list[str],
    arms: tuple[str, ...],
    seed_hex: str,
) -> dict[str, Any]:
    block_ids = [f"{case_id}::r{replicate}" for case_id in case_ids for replicate in range(1, REPLICATES + 1)]
    ordered_blocks = ranked(seed_hex, f"{suite}:blocks", block_ids)
    ordered_arm_slots = balanced_arm_orders(
        suite, arms, len(ordered_blocks), seed_hex
    )
    runs: list[dict[str, Any]] = []
    for block_id, ordered_arms in zip(
        ordered_blocks, ordered_arm_slots, strict=True
    ):
        case_id, raw_replicate = block_id.rsplit("::r", 1)
        replicate = int(raw_replicate)
        for position, arm in enumerate(ordered_arms, start=1):
            runs.append(
                {
                    "order_index": len(runs) + 1,
                    "run_id": f"{suite}/{case_id}/r{replicate}/{arm}",
                    "case_id": case_id,
                    "replicate": replicate,
                    "arm": arm,
                    "matched_set_id": block_id,
                    "position_in_matched_set": position,
                }
            )
    section = {
        "suite": suite,
        "case_count": len(case_ids),
        "replicates": REPLICATES,
        "arms": list(arms),
        "matched_set_count": len(block_ids),
        "run_count": len(runs),
        "runs": runs,
    }
    validate_order_section(section, case_ids, arms)
    return section


def validate_order_section(
    section: dict[str, Any], case_ids: list[str], arms: tuple[str, ...]
) -> None:
    runs = section.get("runs")
    if not isinstance(runs, list):
        raise FreezeError("run-order section has no runs array")
    expected = {
        (case_id, replicate, arm)
        for case_id in case_ids
        for replicate in range(1, REPLICATES + 1)
        for arm in arms
    }
    observed: list[tuple[str, int, str]] = []
    run_ids: list[str] = []
    groups: dict[str, list[dict[str, Any]]] = {}
    for index, cell in enumerate(runs, start=1):
        if not isinstance(cell, dict):
            raise FreezeError("every run-order cell must be an object")
        if cell.get("order_index") != index:
            raise FreezeError("run-order indices must be contiguous and one-based")
        key = (cell.get("case_id"), cell.get("replicate"), cell.get("arm"))
        observed.append(key)  # type: ignore[arg-type]
        run_ids.append(str(cell.get("run_id")))
        groups.setdefault(str(cell.get("matched_set_id")), []).append(cell)
    if len(observed) != len(expected):
        raise FreezeError(
            f"{section.get('suite')} run matrix has {len(observed)} cells, expected {len(expected)}"
        )
    if len(set(observed)) != len(observed) or set(observed) != expected:
        raise FreezeError(f"{section.get('suite')} run matrix has duplicate or missing cells")
    if len(set(run_ids)) != len(run_ids):
        raise FreezeError(f"{section.get('suite')} run ids must be unique")
    expected_positions = list(range(1, len(arms) + 1))
    observed_permutations: Counter[tuple[str, ...]] = Counter()
    observed_positions: Counter[tuple[int, str]] = Counter()
    for block_id, cells in groups.items():
        positions = [cell.get("position_in_matched_set") for cell in cells]
        order_indices = [cell["order_index"] for cell in cells]
        if positions != expected_positions or order_indices != list(
            range(min(order_indices), min(order_indices) + len(arms))
        ):
            raise FreezeError(f"matched set {block_id!r} is incomplete or non-contiguous")
        if {cell.get("arm") for cell in cells} != set(arms):
            raise FreezeError(f"matched set {block_id!r} does not contain every arm once")
        permutation = tuple(str(cell["arm"]) for cell in cells)
        observed_permutations[permutation] += 1
        observed_positions.update(
            (position, arm)
            for position, arm in enumerate(permutation, start=1)
        )
    if len(groups) % len(arms) != 0:
        raise FreezeError("matched-set count cannot balance arms across positions")
    expected_position_count = len(groups) // len(arms)
    if any(
        observed_positions[(position, arm)] != expected_position_count
        for position in expected_positions
        for arm in arms
    ):
        raise FreezeError(
            f"{section.get('suite')} arm position balance is not exact"
        )
    all_permutations = list(itertools.permutations(arms))
    if len(groups) % len(all_permutations) != 0:
        raise FreezeError("matched-set count cannot balance all arm permutations")
    expected_permutation_count = len(groups) // len(all_permutations)
    if observed_permutations != Counter(
        {permutation: expected_permutation_count for permutation in all_permutations}
    ):
        raise FreezeError(
            f"{section.get('suite')} arm permutation balance is not exact"
        )


def build_pre_randomization(config: FreezeConfig) -> dict[str, Any]:
    """Build the complete deterministic snapshot that precedes the RNG.

    This function neither reads nor writes the seed ceremony.  Its returned
    JSON object contains every value later used to create the freeze except the
    ceremony, seed, run order, and time.  ``create_outputs`` must produce this
    snapshot twice byte-for-byte before it is allowed to reserve the one-shot
    ceremony.
    """

    candidate_repo = repository_root(config.candidate_repo, "candidate")
    superpowers_repo = repository_root(config.superpowers_repo, "Superpowers")
    paths = canonical_paths(candidate_repo)
    candidate_sha = resolve_exact_commit(candidate_repo, config.candidate_sha, "candidate")
    runtime_lock_sha = resolve_exact_commit(
        candidate_repo, config.runtime_lock_sha, "runtime lock"
    )
    superpowers_sha = resolve_exact_commit(
        superpowers_repo, config.superpowers_sha, "Superpowers"
    )
    try:
        prompt_seal = prompt_seal_contract.verify_prompt_seal(
            candidate_repo,
            runtime_lock_sha,
            candidate_sha,
            superpowers_repo,
            superpowers_sha,
        )
    except prompt_seal_contract.PromptSealError as exc:
        raise FreezeError(f"invalid runtime-lock -> prompt-seal transition: {exc}") from exc
    reject_dirty_runtime(candidate_repo, candidate_sha)

    protocol_path = paths.protocol
    core_path = paths.core
    trigger_path = paths.trigger
    fixtures_path = paths.fixtures
    harness_paths = {
        name: candidate_repo / relative for name, relative in HARNESS_FILES.items()
    }
    reject_uncommitted_inputs(
        candidate_repo,
        candidate_sha,
        [protocol_path, core_path, trigger_path, fixtures_path, *harness_paths.values()],
    )
    validate_development_formal_separation(candidate_repo)
    protocol = load_object(protocol_path, "protocol")
    core = load_object(core_path, "core registry")
    trigger = load_object(trigger_path, "trigger registry")
    fixtures_manifest_path = fixtures_path / "manifest.json"
    fixtures_manifest = load_object(fixtures_manifest_path, "fixture manifest")
    core_ids, trigger_ids = validate_protocol_and_registries(
        protocol, core, trigger, fixtures_manifest
    )
    validate_fixture_references(core, fixtures_manifest, fixtures_path)

    baseline = protocol["baseline"]
    if baseline.get("superpowers_commit") != superpowers_sha:
        raise FreezeError(
            "selected Superpowers commit differs from protocol baseline.superpowers_commit"
        )
    try:
        manifest = json.loads(
            committed_file(
                candidate_repo,
                candidate_sha,
                "plugins/aimwright/.codex-plugin/plugin.json",
            ).decode("utf-8"),
            object_pairs_hook=reject_duplicate_keys,
        )
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise FreezeError(f"candidate plugin manifest is invalid JSON: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("version") != CANDIDATE_VERSION:
        raise FreezeError("selected candidate commit must package version 0.0.0")

    codex = verify_codex(protocol, trigger, config.codex_path)
    runtime = committed_runtime_snapshot(candidate_repo, candidate_sha)
    case_bindings = core_case_bindings(core, fixtures_manifest, fixtures_path)
    trigger_fixture = trigger_fixture_binding(
        candidate_repo / TRIGGER_FIXTURE_RELATIVE, candidate_repo
    )
    harness_bindings = {
        name: file_binding(path, candidate_repo, f"{name} harness")
        for name, path in sorted(harness_paths.items())
    }
    harness_bindings["fingerprint_sha256"] = sha256_bytes(
        canonical_json(harness_bindings)
    )
    input_bindings = {
        "protocol": file_binding(protocol_path, candidate_repo, "protocol"),
        "core_registry": file_binding(core_path, candidate_repo, "core registry"),
        "trigger_registry": file_binding(trigger_path, candidate_repo, "trigger registry"),
        "fixture_manifest": file_binding(
            fixtures_manifest_path, candidate_repo, "fixture manifest"
        ),
        "fixture_tree": snapshot_tree(fixtures_path, candidate_repo, "fixture tree"),
        "trigger_fixture": trigger_fixture,
        "harness": harness_bindings,
    }
    repositories = {
        "aimwright": {
            "commit": candidate_sha,
            "git_tree": git_tree_id(candidate_repo, candidate_sha),
            "git_archive_sha256": git_archive_sha256(candidate_repo, candidate_sha),
            "runtime_payload": runtime,
        },
        "superpowers": {
            "commit": superpowers_sha,
            "git_tree": git_tree_id(superpowers_repo, superpowers_sha),
            "git_archive_sha256": git_archive_sha256(superpowers_repo, superpowers_sha),
        },
    }
    try:
        blind_identity_policy = blind_identity_contract.derive_policy(
            aimwright_repo=candidate_repo,
            aimwright_commit=candidate_sha,
            superpowers_repo=superpowers_repo,
            superpowers_commit=superpowers_sha,
        )
    except blind_identity_contract.IdentityPolicyError as exc:
        raise FreezeError(f"cannot derive blind identity policy: {exc}") from exc
    blind_grading = grader_roster_contract.expected_contract()
    author_execution = prompt_seal["author_execution"]
    fingerprint_material = input_fingerprint_material(
        protocol_id=protocol["protocol_id"],
        candidate_version=CANDIDATE_VERSION,
        prompt_seal=prompt_seal,
        author_execution=author_execution,
        blind_identity_policy=blind_identity_policy,
        blind_grading=blind_grading,
        inputs=input_bindings,
        repositories=repositories,
        codex=codex,
        core_cases=case_bindings,
    )
    input_fingerprint = input_fingerprint_sha256(fingerprint_material)

    snapshot = {
        "protocol_id": protocol["protocol_id"],
        "candidate_version": CANDIDATE_VERSION,
        "prompt_seal": prompt_seal,
        "author_execution": author_execution,
        "blind_identity_policy": blind_identity_policy,
        "blind_grading": blind_grading,
        "inputs": input_bindings,
        "repositories": repositories,
        "codex": codex,
        "core_cases": case_bindings,
        "core_case_ids": core_ids,
        "trigger_case_ids": trigger_ids,
        "input_fingerprint_sha256": input_fingerprint,
    }
    # Prove that the public fingerprint is mechanically recoverable from this
    # snapshot and is not secretly influenced by the later seed or timestamp.
    projected = input_fingerprint_material(
        protocol_id=snapshot["protocol_id"],
        candidate_version=snapshot["candidate_version"],
        prompt_seal=snapshot["prompt_seal"],
        author_execution=snapshot["author_execution"],
        blind_identity_policy=snapshot["blind_identity_policy"],
        blind_grading=snapshot["blind_grading"],
        inputs=snapshot["inputs"],
        repositories=snapshot["repositories"],
        codex=snapshot["codex"],
        core_cases=snapshot["core_cases"],
    )
    if input_fingerprint_sha256(projected) != input_fingerprint:
        raise FreezeError("pre-randomization input fingerprint is not reproducible")
    return snapshot


def ceremony_context(snapshot: dict[str, Any]) -> dict[str, str]:
    """Derive the closed seed context exclusively from the frozen snapshot."""

    try:
        context = {
            "candidate_commit": snapshot["repositories"]["aimwright"]["commit"],
            "runtime_lock_commit": snapshot["prompt_seal"]["runtime_lock_commit"],
            "superpowers_commit": snapshot["repositories"]["superpowers"]["commit"],
            "prompt_author_execution_ledger_sha256": snapshot["prompt_seal"][
                "author_execution"
            ]["ledger_sha256"],
            "input_fingerprint_sha256": snapshot["input_fingerprint_sha256"],
        }
    except (KeyError, TypeError) as exc:
        raise FreezeError(
            "pre-randomization snapshot cannot derive the closed ceremony context"
        ) from exc
    try:
        return seed_ceremony_contract.validate_context(context)
    except seed_ceremony_contract.SeedCeremonyError as exc:
        raise FreezeError(f"invalid derived seed ceremony context: {exc}") from exc


def load_ceremony(
    snapshot: dict[str, Any],
    ceremony_path: Path,
    candidate_repo: Path,
) -> dict[str, Any]:
    expected_path = canonical_paths(candidate_repo).ceremony
    if ceremony_path.resolve() != expected_path.resolve():
        raise FreezeError(
            f"seed ceremony must use canonical path {expected_path.resolve()}"
        )
    try:
        record = seed_ceremony_contract.resume(
            expected_path,
            context=ceremony_context(snapshot),
        )
    except seed_ceremony_contract.SeedCeremonyError as exc:
        raise FreezeError(f"invalid seed ceremony: {exc}") from exc
    return record


def load_or_create_ceremony(
    snapshot: dict[str, Any],
    ceremony_path: Path,
    candidate_repo: Path,
    *,
    token_bytes: Callable[[int], bytes] = secrets.token_bytes,
    generated_at: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Resume an exact ceremony or reserve and draw the unique first ceremony."""

    expected_path = canonical_paths(candidate_repo).ceremony
    if ceremony_path.resolve() != expected_path.resolve():
        raise FreezeError(
            f"seed ceremony must use canonical path {expected_path.resolve()}"
        )
    if expected_path.exists() or expected_path.is_symlink():
        return load_ceremony(snapshot, expected_path, candidate_repo), False
    try:
        record = seed_ceremony_contract.create(
            expected_path,
            context=ceremony_context(snapshot),
            generated_at=generated_at,
            token_bytes=token_bytes,
        )
    except seed_ceremony_contract.SeedCeremonyError as exc:
        raise FreezeError(f"seed ceremony failed: {exc}") from exc
    return record, True


def seed_ceremony_binding(
    record: dict[str, Any],
    ceremony_path: Path,
    candidate_repo: Path,
) -> dict[str, Any]:
    """Bind the exact canonical ceremony bytes and complete validated record."""

    expected_path = canonical_paths(candidate_repo).ceremony
    if ceremony_path.resolve() != expected_path.resolve():
        raise FreezeError(
            f"seed ceremony must use canonical path {expected_path.resolve()}"
        )
    try:
        validated = seed_ceremony_contract.validate_record(record)
    except seed_ceremony_contract.SeedCeremonyError as exc:
        raise FreezeError(f"invalid seed ceremony record: {exc}") from exc
    canonical_bytes = seed_ceremony_contract.rendered_json(validated)
    expected_file_sha = sha256_bytes(canonical_bytes)
    if (
        expected_path.is_symlink()
        or not expected_path.is_file()
        or sha256_file(expected_path) != expected_file_sha
    ):
        raise FreezeError("seed ceremony file bytes differ from its canonical record")
    return {
        "path": relative_to_repository(
            expected_path, candidate_repo, "seed ceremony"
        ),
        "file_sha256": expected_file_sha,
        "record": validated,
    }


def build_artifacts_from_snapshot(
    snapshot: dict[str, Any],
    ceremony: dict[str, Any],
    candidate_repo: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build a freeze/order pair without reading mutable evaluation inputs."""

    candidate_repo = repository_root(candidate_repo, "candidate")
    paths = canonical_paths(candidate_repo)
    expected_fingerprint = input_fingerprint_sha256(
        input_fingerprint_material(
            protocol_id=snapshot.get("protocol_id"),
            candidate_version=snapshot.get("candidate_version"),
            prompt_seal=snapshot.get("prompt_seal"),
            author_execution=snapshot.get("author_execution"),
            blind_identity_policy=snapshot.get("blind_identity_policy"),
            blind_grading=snapshot.get("blind_grading"),
            inputs=snapshot.get("inputs"),
            repositories=snapshot.get("repositories"),
            codex=snapshot.get("codex"),
            core_cases=snapshot.get("core_cases"),
        )
    )
    if snapshot.get("input_fingerprint_sha256") != expected_fingerprint:
        raise FreezeError("pre-randomization snapshot input fingerprint drifted")
    if ceremony.get("context") != ceremony_context(snapshot):
        raise FreezeError("seed ceremony context differs from the frozen snapshot")
    ceremony_binding = seed_ceremony_binding(
        ceremony, paths.ceremony, candidate_repo
    )
    seed_hex = ceremony["seed_hex"]
    freeze_id = sha256_bytes(
        canonical_json(
            {
                "input_fingerprint_sha256": expected_fingerprint,
                "seed_ceremony_file_sha256": ceremony_binding["file_sha256"],
            }
        )
    )

    core_ids = snapshot.get("core_case_ids")
    trigger_ids = snapshot.get("trigger_case_ids")
    if (
        not isinstance(core_ids, list)
        or len(core_ids) != CORE_CASE_COUNT
        or not all(isinstance(item, str) for item in core_ids)
        or not isinstance(trigger_ids, list)
        or len(trigger_ids) != TRIGGER_CASE_COUNT
        or not all(isinstance(item, str) for item in trigger_ids)
    ):
        raise FreezeError("pre-randomization snapshot case ids are malformed")
    core_order = make_section("core", core_ids, CORE_ARMS, seed_hex)
    trigger_order = make_section("trigger", trigger_ids, TRIGGER_ARMS, seed_hex)
    grading_order = grader_roster_contract.make_schedule(
        core_order["runs"], seed_hex
    )
    repositories = snapshot["repositories"]
    codex = snapshot["codex"]
    runtime = repositories["aimwright"]["runtime_payload"]
    blind_identity_policy = snapshot["blind_identity_policy"]
    blind_grading = snapshot["blind_grading"]
    author_execution = snapshot["author_execution"]
    input_bindings = snapshot["inputs"]
    case_bindings = snapshot["core_cases"]
    trigger_fixture = input_bindings["trigger_fixture"]
    execution_bindings = {
        "aimwright": {
            "commit": repositories["aimwright"]["commit"],
            "git_archive_sha256": repositories["aimwright"]["git_archive_sha256"],
            "installed_plugin_payload_sha256": runtime[
                "installed_plugin_payload_sha256"
            ],
        },
        "superpowers": {
            "commit": repositories["superpowers"]["commit"],
            "git_archive_sha256": repositories["superpowers"]["git_archive_sha256"],
        },
        "codex": {
            "version": codex["version"],
            "sha256": codex["sha256"],
        },
        "blind_identity_policy_sha256": blind_identity_policy["policy_sha256"],
        "prompt_author_execution": author_execution,
        "blind_grading": {
            **blind_grading,
            "grading_schedule_sha256": grading_order["schedule_sha256"],
            "codex": {
                "version": codex["version"],
                "sha256": codex["sha256"],
            },
        },
        "core_cases": case_bindings,
        "trigger": {
            "case_suite_sha256": input_bindings["trigger_registry"]["sha256"],
            "fixture_sha256": trigger_fixture["fixture_sha256"],
            "workspace_initial_commit": trigger_fixture["initial_commit"],
        },
        "harness": input_bindings["harness"],
    }
    randomization = {
        "algorithm": RANDOMIZATION_ALGORITHM,
        "seed_hex": seed_hex,
        "seed_sha256": ceremony["seed_sha256"],
        "seed_ceremony_file_sha256": ceremony_binding["file_sha256"],
        "seed_ceremony_policy": ceremony["policy"],
        "generated_before_results": True,
    }
    run_order = {
        "schema_version": 1,
        "freeze_id": freeze_id,
        "protocol_id": snapshot["protocol_id"],
        "candidate_version": CANDIDATE_VERSION,
        "input_fingerprint_sha256": expected_fingerprint,
        "author_execution": author_execution,
        "seed_ceremony": ceremony_binding,
        "randomization": randomization,
        "execution_bindings": execution_bindings,
        "core": core_order,
        "trigger": trigger_order,
        "grading": grading_order,
    }
    run_order_hash = sha256_bytes(rendered_json(run_order))
    freeze = {
        "schema_version": 1,
        "freeze_id": freeze_id,
        "status": "frozen-before-scored-runs",
        "created_at": ceremony["generated_at"],
        "protocol_id": snapshot["protocol_id"],
        "candidate_version": CANDIDATE_VERSION,
        "input_fingerprint_sha256": expected_fingerprint,
        "prompt_seal": snapshot["prompt_seal"],
        "author_execution": author_execution,
        "blind_identity_policy": blind_identity_policy,
        "blind_grading": blind_grading,
        "seed_ceremony": ceremony_binding,
        "randomization": randomization,
        "inputs": input_bindings,
        "repositories": repositories,
        "codex": codex,
        "execution_bindings": execution_bindings,
        "matrices": {
            "core": {
                "cases": CORE_CASE_COUNT,
                "replicates": REPLICATES,
                "arms": list(CORE_ARMS),
                "matched_sets": CORE_CASE_COUNT * REPLICATES,
                "runs": EXPECTED_RUNS,
            },
            "trigger": {
                "cases": TRIGGER_CASE_COUNT,
                "replicates": REPLICATES,
                "arms": list(TRIGGER_ARMS),
                "matched_sets": TRIGGER_CASE_COUNT * REPLICATES,
                "runs": EXPECTED_RUNS,
            },
        },
        "run_order": {
            "path": relative_to_repository(
                paths.order, candidate_repo, "run-order output"
            ),
            "sha256": run_order_hash,
            "core_runs": EXPECTED_RUNS,
            "trigger_runs": EXPECTED_RUNS,
        },
    }
    validate_freeze_and_order(freeze, run_order)
    return freeze, run_order


def build_artifacts(config: FreezeConfig) -> tuple[dict[str, Any], dict[str, Any]]:
    """Rebuild from an existing exact ceremony; never draw or write."""

    candidate_repo = repository_root(config.candidate_repo, "candidate")
    snapshot = build_pre_randomization(config)
    record = load_ceremony(
        snapshot, canonical_paths(candidate_repo).ceremony, candidate_repo
    )
    return build_artifacts_from_snapshot(snapshot, record, candidate_repo)


def validate_freeze_and_order(
    freeze: dict[str, Any], run_order: dict[str, Any]
) -> None:
    """Validate the immutable pair before a runner or batch validator uses it."""

    for key in (
        "freeze_id",
        "protocol_id",
        "candidate_version",
        "input_fingerprint_sha256",
        "author_execution",
        "seed_ceremony",
        "randomization",
        "execution_bindings",
    ):
        if freeze.get(key) != run_order.get(key):
            raise FreezeError(f"freeze and run-order disagree on {key}")
    if freeze.get("candidate_version") != CANDIDATE_VERSION:
        raise FreezeError("frozen candidate version must be 0.0.0")
    prompt_seal = freeze.get("prompt_seal")
    try:
        prompt_seal_contract.validate_record(prompt_seal)
    except prompt_seal_contract.PromptSealError as exc:
        raise FreezeError(f"invalid prompt_seal record: {exc}") from exc
    author_execution = freeze.get("author_execution")
    if (
        not isinstance(author_execution, dict)
        or not isinstance(prompt_seal, dict)
        or author_execution != prompt_seal.get("author_execution")
    ):
        raise FreezeError(
            "freeze author_execution differs from the verified prompt seal"
        )
    blind_identity_policy = freeze.get("blind_identity_policy")
    try:
        blind_identity_contract.validate_policy(blind_identity_policy)
    except blind_identity_contract.IdentityPolicyError as exc:
        raise FreezeError(f"invalid blind_identity_policy record: {exc}") from exc
    blind_grading_top = freeze.get("blind_grading")
    try:
        grader_roster_contract.validate_contract(blind_grading_top)
    except grader_roster_contract.RosterError as exc:
        raise FreezeError(f"invalid blind_grading record: {exc}") from exc
    ceremony_binding = freeze.get("seed_ceremony")
    if (
        not isinstance(ceremony_binding, dict)
        or set(ceremony_binding) != {"path", "file_sha256", "record"}
        or ceremony_binding.get("path") != "evals/seed-ceremony.json"
        or not isinstance(ceremony_binding.get("file_sha256"), str)
        or not SHA256_RE.fullmatch(ceremony_binding["file_sha256"])
    ):
        raise FreezeError("freeze seed_ceremony binding is malformed or noncanonical")
    try:
        ceremony_record = seed_ceremony_contract.validate_record(
            ceremony_binding.get("record")
        )
    except seed_ceremony_contract.SeedCeremonyError as exc:
        raise FreezeError(f"invalid frozen seed ceremony record: {exc}") from exc
    ceremony_file_sha = sha256_bytes(
        seed_ceremony_contract.rendered_json(ceremony_record)
    )
    if ceremony_binding["file_sha256"] != ceremony_file_sha:
        raise FreezeError("seed ceremony file hash differs from its canonical record")
    repositories = freeze.get("repositories")
    if not isinstance(repositories, dict):
        raise FreezeError("freeze omits repository bindings")
    aimwright_repository = repositories.get("aimwright")
    superpowers_repository = repositories.get("superpowers")
    if not isinstance(aimwright_repository, dict) or not isinstance(
        superpowers_repository, dict
    ):
        raise FreezeError("freeze omits candidate or Superpowers repository binding")
    expected_ceremony_context = {
        "candidate_commit": aimwright_repository.get("commit"),
        "runtime_lock_commit": (
            prompt_seal.get("runtime_lock_commit")
            if isinstance(prompt_seal, dict)
            else None
        ),
        "superpowers_commit": superpowers_repository.get("commit"),
        "prompt_author_execution_ledger_sha256": (
            author_execution.get("ledger_sha256")
            if isinstance(author_execution, dict)
            else None
        ),
        "input_fingerprint_sha256": freeze.get("input_fingerprint_sha256"),
    }
    try:
        validated_expected_context = seed_ceremony_contract.validate_context(
            expected_ceremony_context
        )
    except seed_ceremony_contract.SeedCeremonyError as exc:
        raise FreezeError(f"frozen seed ceremony source context is malformed: {exc}") from exc
    if ceremony_record["context"] != validated_expected_context:
        raise FreezeError(
            "seed ceremony context differs from candidate/runtime/Superpowers/"
            "author-ledger/input-fingerprint bindings"
        )
    if freeze.get("created_at") != ceremony_record["generated_at"]:
        raise FreezeError("freeze created_at differs from seed ceremony generated_at")
    expected_freeze_id = sha256_bytes(
        canonical_json(
            {
                "input_fingerprint_sha256": freeze.get(
                    "input_fingerprint_sha256"
                ),
                "seed_ceremony_file_sha256": ceremony_file_sha,
            }
        )
    )
    if freeze.get("freeze_id") != expected_freeze_id:
        raise FreezeError(
            "freeze_id differs from the input fingerprint and canonical ceremony file hash"
        )
    freeze_random = freeze.get("randomization")
    order_random = run_order.get("randomization")
    if not isinstance(freeze_random, dict) or not isinstance(order_random, dict):
        raise FreezeError("freeze pair omits randomization metadata")
    expected_random_keys = {
        "algorithm",
        "seed_hex",
        "seed_sha256",
        "seed_ceremony_file_sha256",
        "seed_ceremony_policy",
        "generated_before_results",
    }
    if set(freeze_random) != expected_random_keys or freeze_random != order_random:
        raise FreezeError("freeze and run-order randomization bindings differ")
    if freeze_random.get("algorithm") != RANDOMIZATION_ALGORITHM:
        raise FreezeError("freeze uses an unsupported randomization algorithm")
    if not SEED_RE.fullmatch(str(freeze_random.get("seed_hex", ""))):
        raise FreezeError("frozen seed is not a 256-bit lowercase hexadecimal value")
    if freeze_random.get("generated_before_results") is not True:
        raise FreezeError("freeze does not attest that order preceded results")
    expected_seed_hash = sha256_bytes(bytes.fromhex(freeze_random["seed_hex"]))
    if freeze_random.get("seed_sha256") != expected_seed_hash:
        raise FreezeError("frozen seed hash is inconsistent")
    if (
        freeze_random["seed_hex"] != ceremony_record["seed_hex"]
        or freeze_random["seed_sha256"] != ceremony_record["seed_sha256"]
        or freeze_random["seed_ceremony_file_sha256"] != ceremony_file_sha
        or freeze_random["seed_ceremony_policy"] != ceremony_record["policy"]
    ):
        raise FreezeError("randomization seed or policy differs from its ceremony")

    bindings = freeze.get("execution_bindings")
    if not isinstance(bindings, dict):
        raise FreezeError("freeze omits execution_bindings")
    expected_input_fingerprint = input_fingerprint_sha256(
        frozen_input_fingerprint_material(freeze)
    )
    if freeze.get("input_fingerprint_sha256") != expected_input_fingerprint:
        raise FreezeError(
            "freeze input_fingerprint_sha256 differs from its frozen input material"
        )
    blind_grading_binding = bindings.get("blind_grading")
    if not isinstance(blind_grading_binding, dict):
        raise FreezeError("freeze omits blind_grading execution binding")
    grading_contract = {
        "roster": blind_grading_binding.get("roster"),
        "canary": blind_grading_binding.get("canary"),
    }
    try:
        grader_roster_contract.validate_contract(grading_contract)
        grader_roster_contract.validate_schedule(
            run_order.get("grading"),
            run_order.get("core", {}).get("runs", []),
            freeze_random["seed_hex"],
        )
    except grader_roster_contract.RosterError as exc:
        raise FreezeError(f"invalid frozen blind-grading contract: {exc}") from exc
    if grading_contract != blind_grading_top:
        raise FreezeError(
            "top-level blind_grading differs from execution_bindings"
        )
    if (
        blind_grading_binding.get("grading_schedule_sha256")
        != run_order["grading"]["schedule_sha256"]
        or blind_grading_binding.get("codex")
        != {
            "version": bindings.get("codex", {}).get("version"),
            "sha256": bindings.get("codex", {}).get("sha256"),
        }
    ):
        raise FreezeError(
            "blind-grading roster, schedule, or Codex identity binding drifted"
        )
    core_cases = bindings.get("core_cases")
    if not isinstance(core_cases, dict) or len(core_cases) != CORE_CASE_COUNT:
        raise FreezeError("freeze must bind exactly 12 core fixture/oracle pairs")
    core_ids = list(core_cases)
    trigger_section = run_order.get("trigger")
    core_section = run_order.get("core")
    if not isinstance(core_section, dict) or not isinstance(trigger_section, dict):
        raise FreezeError("run-order omits core or trigger section")
    trigger_runs = trigger_section.get("runs")
    if not isinstance(trigger_runs, list):
        raise FreezeError("trigger run-order omits runs")
    trigger_ids = list(
        dict.fromkeys(
            str(cell.get("case_id")) for cell in trigger_runs if isinstance(cell, dict)
        )
    )
    if len(trigger_ids) != TRIGGER_CASE_COUNT:
        raise FreezeError("run-order must bind exactly 18 trigger cases")
    validate_order_section(core_section, core_ids, CORE_ARMS)
    validate_order_section(trigger_section, trigger_ids, TRIGGER_ARMS)
    if core_section.get("arms") != list(CORE_ARMS) or core_section.get("run_count") != EXPECTED_RUNS:
        raise FreezeError("core run-order metadata is inconsistent")
    if trigger_section.get("arms") != list(TRIGGER_ARMS) or trigger_section.get("run_count") != EXPECTED_RUNS:
        raise FreezeError("trigger run-order metadata is inconsistent")
    run_binding = freeze.get("run_order")
    if (
        not isinstance(run_binding, dict)
        or set(run_binding) != {
            "path",
            "sha256",
            "core_runs",
            "trigger_runs",
        }
        or run_binding.get("path") != "evals/run-order.json"
        or run_binding.get("core_runs") != EXPECTED_RUNS
        or run_binding.get("trigger_runs") != EXPECTED_RUNS
        or run_binding.get("sha256") != sha256_bytes(rendered_json(run_order))
    ):
        raise FreezeError("run-order bytes do not match freeze.run_order.sha256")

    codex = freeze.get("codex")
    inputs = freeze.get("inputs")
    if not all(isinstance(value, dict) for value in (repositories, codex, inputs)):
        raise FreezeError("freeze omits repository, Codex, or input bindings")
    assert isinstance(repositories, dict) and isinstance(codex, dict) and isinstance(inputs, dict)
    harness_input = inputs.get("harness")
    if not isinstance(harness_input, dict):
        raise FreezeError("freeze omits harness file bindings")
    harness_files = {
        key: value for key, value in harness_input.items() if key != "fingerprint_sha256"
    }
    if harness_input.get("fingerprint_sha256") != sha256_bytes(
        canonical_json(harness_files)
    ):
        raise FreezeError("harness fingerprint does not match frozen harness files")
    for name, binding in harness_files.items():
        if (
            not isinstance(binding, dict)
            or not isinstance(binding.get("path"), str)
            or not isinstance(binding.get("sha256"), str)
            or not SHA256_RE.fullmatch(binding["sha256"])
        ):
            raise FreezeError(f"harness binding {name!r} is malformed")
    aimwright = repositories.get("aimwright")
    superpowers = repositories.get("superpowers")
    if not isinstance(aimwright, dict) or not isinstance(superpowers, dict):
        raise FreezeError("freeze omits repository payload bindings")
    runtime = aimwright.get("runtime_payload")
    assert isinstance(blind_identity_policy, dict)
    policy_commits = blind_identity_contract.source_commits(blind_identity_policy)
    if policy_commits != {
        "aimwright": aimwright.get("commit"),
        "superpowers": superpowers.get("commit"),
    }:
        raise FreezeError(
            "blind identity policy source commits differ from frozen repositories"
        )
    assert isinstance(prompt_seal, dict)
    if prompt_seal.get("prompt_seal_commit") != aimwright.get("commit"):
        raise FreezeError("prompt_seal commit differs from the frozen Aimwright commit")
    prompt_runtime = prompt_seal.get("runtime_payload")
    if (
        not isinstance(runtime, dict)
        or not isinstance(prompt_runtime, dict)
        or prompt_runtime.get("prompt_seal_tree_sha256") != runtime.get("tree_sha256")
    ):
        raise FreezeError("prompt_seal runtime hash differs from the frozen runtime")
    description_sources = prompt_seal.get("description_sources")
    if (
        not isinstance(description_sources, dict)
        or not isinstance(description_sources.get("superpowers"), dict)
        or description_sources["superpowers"].get("commit")
        != superpowers.get("commit")
    ):
        raise FreezeError(
            "prompt_seal Superpowers description source differs from the frozen baseline"
        )
    registries = prompt_seal.get("registries")
    if not isinstance(registries, dict):
        raise FreezeError("prompt_seal omits registry bindings")
    for seal_name, input_name in (
        ("core", "core_registry"),
        ("trigger", "trigger_registry"),
    ):
        seal_binding = registries.get(seal_name)
        input_binding = inputs.get(input_name)
        if (
            not isinstance(seal_binding, dict)
            or not isinstance(input_binding, dict)
            or seal_binding.get("path") != input_binding.get("path")
            or seal_binding.get("after_sha256") != input_binding.get("sha256")
        ):
            raise FreezeError(
                f"prompt_seal {seal_name} hash differs from the frozen registry"
            )
    source_bindings = prompt_seal.get("source_bindings")
    if not isinstance(source_bindings, dict):
        raise FreezeError("prompt_seal omits source bindings")
    harness_by_path = {
        binding.get("path"): binding.get("sha256")
        for binding in harness_files.values()
        if isinstance(binding, dict)
    }
    for source in source_bindings.values():
        if (
            not isinstance(source, dict)
            or harness_by_path.get(source.get("path")) != source.get("sha256")
        ):
            raise FreezeError("prompt_seal source contract differs from frozen harness")
    expected_bindings = {
        "aimwright": {
            "commit": aimwright.get("commit"),
            "git_archive_sha256": aimwright.get("git_archive_sha256"),
            "installed_plugin_payload_sha256": (
                runtime.get("installed_plugin_payload_sha256")
                if isinstance(runtime, dict)
                else None
            ),
        },
        "superpowers": {
            "commit": superpowers.get("commit"),
            "git_archive_sha256": superpowers.get("git_archive_sha256"),
        },
        "codex": {"version": codex.get("version"), "sha256": codex.get("sha256")},
        "blind_identity_policy_sha256": blind_identity_policy.get("policy_sha256"),
        "prompt_author_execution": author_execution,
        "blind_grading": {
            "roster": grader_roster_contract.expected_roster(),
            "canary": grader_roster_contract.expected_canary_contract(),
            "grading_schedule_sha256": run_order["grading"]["schedule_sha256"],
            "codex": {"version": codex.get("version"), "sha256": codex.get("sha256")},
        },
        "core_cases": core_cases,
        "trigger": {
            "case_suite_sha256": (
                inputs.get("trigger_registry", {}).get("sha256")
                if isinstance(inputs.get("trigger_registry"), dict)
                else None
            ),
            "fixture_sha256": (
                inputs.get("trigger_fixture", {}).get("fixture_sha256")
                if isinstance(inputs.get("trigger_fixture"), dict)
                else None
            ),
            "workspace_initial_commit": (
                inputs.get("trigger_fixture", {}).get("initial_commit")
                if isinstance(inputs.get("trigger_fixture"), dict)
                else None
            ),
        },
        "harness": inputs.get("harness"),
    }
    if bindings != expected_bindings:
        raise FreezeError("execution_bindings do not match their frozen source fields")


def batch_expectations(
    freeze: dict[str, Any], run_order: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    """Return the exact per-cell bindings a scored batch validator must enforce.

    Both core and trigger fixture identities are exact frozen hashes; a batch
    validator should additionally require equality within every matched set.
    """

    validate_freeze_and_order(freeze, run_order)
    bindings = freeze["execution_bindings"]
    expectations: dict[str, dict[str, Any]] = {}
    for suite in ("core", "trigger"):
        for cell in run_order[suite]["runs"]:
            arm = cell["arm"]
            expected: dict[str, Any] = {
                "freeze_id": freeze["freeze_id"],
                "protocol_id": freeze["protocol_id"],
                "protocol_sha256": freeze["inputs"]["protocol"]["sha256"],
                "suite": suite,
                "run_id": cell["run_id"],
                "order_index": cell["order_index"],
                "case_id": cell["case_id"],
                "replicate": cell["replicate"],
                "arm": arm,
                "codex_version": bindings["codex"]["version"],
                "codex_sha256": bindings["codex"]["sha256"],
                "harness": bindings["harness"],
            }
            if suite == "core":
                expected["candidate_sha"] = (
                    bindings["aimwright"]["commit"] if arm == "aimwright" else None
                )
                expected["candidate_payload_sha256"] = (
                    bindings["aimwright"]["installed_plugin_payload_sha256"]
                    if arm == "aimwright"
                    else None
                )
                expected["superpowers_commit"] = (
                    bindings["superpowers"]["commit"]
                    if arm == "superpowers"
                    else None
                )
                expected["fixture"] = bindings["core_cases"][cell["case_id"]]
            else:
                arm_binding = bindings[arm]
                expected["arm_commit"] = arm_binding["commit"]
                expected["arm_payload_sha256"] = arm_binding["git_archive_sha256"]
                expected["case_suite_sha256"] = bindings["trigger"]["case_suite_sha256"]
                expected["workspace_fixture_sha256"] = bindings["trigger"][
                    "fixture_sha256"
                ]
                expected["workspace_initial_commit"] = bindings["trigger"][
                    "workspace_initial_commit"
                ]
            expectations[cell["run_id"]] = expected
    if len(expectations) != EXPECTED_RUNS * 2:
        raise FreezeError("batch expectation map is incomplete")
    return expectations


def verify_ceremony_file_binding(
    freeze: dict[str, Any],
    candidate_repo: Path,
) -> dict[str, Any]:
    """Verify the canonical ceremony file against a validated freeze.

    This is the filesystem half of ``validate_freeze_and_order``.  Formal
    consumers must call it before creating result directories or exposing any
    prompt to a model.
    """

    candidate_repo = repository_root(candidate_repo, "candidate")
    binding = freeze.get("seed_ceremony")
    if not isinstance(binding, dict) or not isinstance(binding.get("record"), dict):
        raise FreezeError("freeze omits the seed ceremony binding")
    ceremony_path = canonical_paths(candidate_repo).ceremony
    try:
        record = seed_ceremony_contract.resume(
            ceremony_path,
            context=binding["record"].get("context"),
        )
    except seed_ceremony_contract.SeedCeremonyError as exc:
        raise FreezeError(f"invalid seed ceremony: {exc}") from exc
    expected = seed_ceremony_binding(record, ceremony_path, candidate_repo)
    if binding != expected:
        raise FreezeError("seed ceremony file differs from the frozen binding")
    return record


def load_frozen_cell(
    freeze_path: Path,
    run_order_path: Path,
    *,
    suite: str,
    order_index: int,
    case_id: str,
    arm: str,
    replicate: int,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Load one immutable scheduled cell and its batch-validation expectations."""

    if suite not in {"core", "trigger"}:
        raise FreezeError(f"unsupported frozen suite {suite!r}")
    if freeze_path.resolve().name != "freeze.json":
        raise FreezeError("freeze output must use canonical filename freeze.json")
    if run_order_path.resolve().name != "run-order.json":
        raise FreezeError("run-order output must use canonical filename run-order.json")
    if freeze_path.resolve().parent != run_order_path.resolve().parent:
        raise FreezeError("freeze and run-order outputs must share the canonical evals directory")
    if freeze_path.resolve().parent.name != "evals":
        raise FreezeError("freeze and run-order outputs must be inside the evals directory")
    freeze = load_canonical_object(freeze_path.resolve(), "freeze output")
    run_order = load_canonical_object(run_order_path.resolve(), "run-order output")
    validate_freeze_and_order(freeze, run_order)
    candidate_repo = repository_root(
        freeze_path.resolve().parent.parent, "candidate"
    )
    verify_ceremony_file_binding(freeze, candidate_repo)
    expected_order_hash = freeze["run_order"]["sha256"]
    actual_order_hash = sha256_file(run_order_path.resolve())
    if actual_order_hash != expected_order_hash:
        raise FreezeError(
            f"run-order file hash drift: expected {expected_order_hash}, got {actual_order_hash}"
        )
    runs = run_order[suite]["runs"]
    if not isinstance(order_index, int) or isinstance(order_index, bool) or not 1 <= order_index <= len(runs):
        raise FreezeError(f"{suite} order_index must be in 1..{len(runs)}")
    cell = runs[order_index - 1]
    expected_identity = {
        "order_index": order_index,
        "case_id": case_id,
        "arm": arm,
        "replicate": replicate,
    }
    for key, expected in expected_identity.items():
        if cell.get(key) != expected:
            raise FreezeError(
                f"scheduled {suite} cell {order_index} binds {key}={cell.get(key)!r}, "
                f"not {expected!r}"
            )
    expectations = batch_expectations(freeze, run_order)
    return freeze, cell, expectations[cell["run_id"]]


def assert_no_results(results_root: Path) -> None:
    if results_root.is_symlink():
        raise FreezeError(f"results root may not be a symlink: {results_root}")
    if results_root.exists() and (
        not results_root.is_dir() or any(results_root.iterdir())
    ):
        raise FreezeError(
            f"result artifacts already exist at {results_root}; the seed/order must be frozen first"
        )


def create_outputs(
    config: FreezeConfig,
    *,
    token_bytes: Callable[[int], bytes] = secrets.token_bytes,
    generated_at: str | None = None,
) -> None:
    """Create the one canonical ceremony/freeze/order transaction.

    The ceremony is deliberately outside the rollback set.  Once its path is
    reserved, any failure can only resume that exact valid record; it can never
    obtain another random draw.
    """

    candidate_repo = repository_root(config.candidate_repo, "candidate")
    paths = canonical_paths(candidate_repo)
    freeze_path = paths.freeze
    order_path = paths.order
    results_root = paths.results
    if freeze_path.exists() or order_path.exists():
        existing = [str(path) for path in (freeze_path, order_path) if path.exists()]
        raise FreezeError(f"refusing to overwrite frozen output(s): {', '.join(existing)}")
    if not freeze_path.parent.is_dir() or not order_path.parent.is_dir():
        raise FreezeError("output parent directories must already exist")
    assert_no_results(results_root)

    # Both full deterministic snapshots must agree before the first possible
    # random byte.  Comparing canonical bytes closes over ordering and JSON
    # representation as well as ordinary Python equality.
    first_snapshot = build_pre_randomization(config)
    second_snapshot = build_pre_randomization(config)
    if canonical_json(first_snapshot) != canonical_json(second_snapshot):
        raise FreezeError(
            "pre-randomization snapshot drifted before the seed ceremony; "
            "the RNG was not touched"
        )

    ceremony, _created = load_or_create_ceremony(
        first_snapshot,
        paths.ceremony,
        candidate_repo,
        token_bytes=token_bytes,
        generated_at=generated_at,
    )

    # A mutation racing immediately after the draw cannot silently turn the
    # ceremony into a freeze of different inputs.  The reserved ceremony is
    # retained, making such a failure terminal until explicitly amended.
    post_ceremony_snapshot = build_pre_randomization(config)
    if canonical_json(first_snapshot) != canonical_json(post_ceremony_snapshot):
        raise FreezeError(
            "pre-randomization snapshot drifted after the seed ceremony; "
            "the one-shot ceremony is retained and no outputs were written"
        )
    first_freeze, first_order = build_artifacts_from_snapshot(
        first_snapshot, ceremony, candidate_repo
    )
    second_freeze, second_order = build_artifacts_from_snapshot(
        post_ceremony_snapshot, ceremony, candidate_repo
    )
    if (
        rendered_json(first_freeze) != rendered_json(second_freeze)
        or rendered_json(first_order) != rendered_json(second_order)
    ):
        raise FreezeError("freeze/order derivation drifted after the seed ceremony")
    assert_no_results(results_root)
    if freeze_path.exists() or order_path.exists():
        raise FreezeError("freeze/order output appeared during the creation preflight")

    created: list[Path] = []
    try:
        with order_path.open("xb") as stream:
            created.append(order_path)
            stream.write(rendered_json(first_order))
            stream.flush()
            os.fsync(stream.fileno())
        with freeze_path.open("xb") as stream:
            created.append(freeze_path)
            stream.write(rendered_json(first_freeze))
            stream.flush()
            os.fsync(stream.fileno())
        directory_fd = os.open(freeze_path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        for path in created:
            try:
                path.unlink()
            except OSError:
                pass
        raise


def verify_outputs(
    config: FreezeConfig,
) -> None:
    """Verify canonical bytes and bindings without RNG or persistent writes."""

    candidate_repo = repository_root(config.candidate_repo, "candidate")
    paths = canonical_paths(candidate_repo)
    freeze = load_canonical_object(paths.freeze, "freeze output")
    order = load_canonical_object(paths.order, "run-order output")
    first_snapshot = build_pre_randomization(config)
    second_snapshot = build_pre_randomization(config)
    if canonical_json(first_snapshot) != canonical_json(second_snapshot):
        raise FreezeError("pre-randomization snapshot drifted during verification")
    ceremony = load_ceremony(first_snapshot, paths.ceremony, candidate_repo)
    expected_freeze, expected_order = build_artifacts_from_snapshot(
        first_snapshot, ceremony, candidate_repo
    )
    if rendered_json(order) != rendered_json(expected_order):
        raise FreezeError("run-order output drifted from its frozen inputs")
    if rendered_json(freeze) != rendered_json(expected_freeze):
        raise FreezeError("freeze output drifted from current inputs or payloads")


def add_formal_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--runtime-lock-sha", required=True)
    parser.add_argument("--superpowers-repo", type=Path, required=True)
    parser.add_argument("--superpowers-sha", required=True)
    parser.add_argument("--codex", type=Path)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    create = subparsers.add_parser("create", help="create the immutable freeze and order")
    add_formal_arguments(create)

    verify = subparsers.add_parser("verify", help="recompute and verify existing outputs")
    add_formal_arguments(verify)
    return parser.parse_args(argv)


def config_from_args(args: argparse.Namespace) -> FreezeConfig:
    return FreezeConfig(
        candidate_repo=REPOSITORY_ROOT,
        candidate_sha=args.candidate_sha,
        runtime_lock_sha=args.runtime_lock_sha,
        superpowers_repo=args.superpowers_repo,
        superpowers_sha=args.superpowers_sha,
        codex_path=args.codex,
    )


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        config = config_from_args(args)
        if args.command == "create":
            create_outputs(config)
            print(
                f"frozen evaluation: {DEFAULT_CEREMONY.resolve()}, "
                f"{DEFAULT_FREEZE.resolve()}, and {DEFAULT_ORDER.resolve()}"
            )
        else:
            verify_outputs(config)
            print("evaluation freeze verified")
    except FreezeError as exc:
        print(f"freeze error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
