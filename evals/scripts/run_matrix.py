#!/usr/bin/env python3
"""Run Aimwright's frozen scored matrices without changing their order.

The runner is deliberately boring: one process at a time, one frozen
``order_index`` at a time, and no way to select a later cell.  Every attempt is
captured under the results root.  A cell advances only after the single-cell
driver exits zero and its structured record matches the immutable freeze.

``list`` performs the same freeze, harness, and argument validation as ``run``
but never materializes a fixture, reads authentication, or starts Codex.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence


sys.dont_write_bytecode = True

import freeze_evaluation as freeze_contract
import privacy_projection as evidence_privacy


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
EVALS_ROOT = REPOSITORY_ROOT / "evals"
DEFAULT_FREEZE = EVALS_ROOT / "freeze.json"
DEFAULT_RUN_ORDER = EVALS_ROOT / "run-order.json"
DEFAULT_PROTOCOL = EVALS_ROOT / "protocol-v1.json"
DEFAULT_CORE_REGISTRY = EVALS_ROOT / "core-cases.json"
DEFAULT_TRIGGER_CASES = EVALS_ROOT / "trigger-cases.json"
DEFAULT_RESULTS = EVALS_ROOT / "release-evidence" / "results"
DEFAULT_EXECUTION_MANIFEST = EVALS_ROOT / "release-evidence" / "execution-manifest.json"
DEFAULT_AUTH = Path.home() / ".codex" / "auth.json"
DEFAULT_MAX_ATTEMPTS = 3
PROGRESS_NAME = "matrix-progress.json"
ATTEMPT_MANIFEST_NAME = "attempt.json"
ATTEMPT_PRIVACY_MANIFEST_NAME = "attempt-privacy-projection.json"
ATTEMPT_PRIVACY_PENDING_NAME = "attempt-privacy-pending.json"
ATTEMPT_PRIVACY_ABORTED_NAME = "privacy-projection-aborted.json"
EXIT_RECORD_NAME = "process-exit.json"
TRIGGER_CONTAMINATION_NAME = "trigger-contamination.json"
MODEL_EXPOSURE_NAME = "model-exposure.json"
LOCK_NAME = ".matrix-runner.lock"
SCHEMA_VERSION = 1
SUITES = ("core", "trigger")
UNSAFE_SYSTEM_TEMP_ROOTS = tuple(
    {Path(path).resolve() for path in ("/tmp", "/private/tmp", "/var/tmp", "/private/var/tmp")}
)


class MatrixError(RuntimeError):
    """Raised when continuing would skip or mis-bind a frozen cell."""


def _require_canonical_path(observed: Path, expected: Path, label: str) -> Path:
    resolved = observed.resolve()
    canonical = expected.resolve()
    if resolved != canonical:
        raise MatrixError(
            f"formal {label} must be the module-canonical path {canonical}, not {resolved}"
        )
    return canonical


def require_canonical_matrix_paths(
    *,
    candidate_repo: Path,
    freeze_path: Path,
    run_order_path: Path,
    results_root: Path | None = None,
    execution_manifest_path: Path | None = None,
) -> None:
    """Reject alternate roots that could host a second selectable formal run."""

    _require_canonical_path(candidate_repo, REPOSITORY_ROOT, "candidate repository")
    _require_canonical_path(freeze_path, DEFAULT_FREEZE, "freeze")
    _require_canonical_path(run_order_path, DEFAULT_RUN_ORDER, "run order")
    if results_root is not None:
        _require_canonical_path(results_root, DEFAULT_RESULTS, "results root")
    if execution_manifest_path is not None:
        _require_canonical_path(
            execution_manifest_path,
            DEFAULT_EXECUTION_MANIFEST,
            "execution manifest",
        )


def require_formal_matrix_policy(
    context: "FrozenContext",
    *,
    suite: str,
    max_attempts: int,
) -> None:
    policy = context.protocol.get("formal_execution")
    if not isinstance(policy, dict):
        raise MatrixError("frozen protocol omits formal_execution policy")
    protocol_suite = policy.get("matrix_suite")
    protocol_attempts = policy.get("matrix_max_attempts")
    if protocol_suite != "all" or suite != protocol_suite:
        raise MatrixError("formal matrix run must execute the complete suite=all")
    if (
        not isinstance(protocol_attempts, int)
        or isinstance(protocol_attempts, bool)
        or protocol_attempts <= 0
        or max_attempts != protocol_attempts
    ):
        raise MatrixError(
            "formal --max-attempts must equal the frozen protocol value "
            f"{protocol_attempts!r}"
        )


@dataclass(frozen=True)
class FrozenContext:
    freeze: dict[str, Any]
    run_order: dict[str, Any]
    expectations: dict[str, dict[str, Any]]
    candidate_repo: Path
    freeze_path: Path
    run_order_path: Path
    run_order_sha256: str
    harness_fingerprint_sha256: str
    harness_paths: dict[str, Path]
    protocol_path: Path
    core_registry_path: Path
    trigger_cases_path: Path
    trigger_fixture_path: Path
    protocol: dict[str, Any]
    core_registry: dict[str, Any]
    trigger_cases: dict[str, Any]


@dataclass(frozen=True)
class RuntimeOptions:
    candidate_repo: Path
    superpowers_repo: Path | None
    codex: Path
    auth_file: Path
    python: Path
    turn_timeout: float
    trigger_timeout: float
    temp_root: Path


@dataclass(frozen=True)
class CellPlan:
    suite: str
    cell: dict[str, Any]
    expected: dict[str, Any]

    @property
    def run_id(self) -> str:
        return str(self.cell["run_id"])

    @property
    def order_index(self) -> int:
        return int(self.cell["order_index"])

    @property
    def case_id(self) -> str:
        return str(self.cell["case_id"])

    @property
    def arm(self) -> str:
        return str(self.cell["arm"])

    @property
    def replicate(self) -> int:
        return int(self.cell["replicate"])

    @property
    def matched_set_id(self) -> str:
        return str(self.cell["matched_set_id"])


@dataclass(frozen=True)
class ProcessResult:
    returncode: int
    interrupted: bool = False


@dataclass(frozen=True)
class AttemptOutcome:
    status: str
    reason: str | None
    stage: str
    exit_code: int
    interrupted: bool
    structured_manifest: Path | None


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def rendered_json(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as exc:
        raise MatrixError(f"cannot hash {path}: {exc}") from exc
    return digest.hexdigest()


def load_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise MatrixError(f"cannot read {label} from {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise MatrixError(f"{label} must contain a JSON object")
    return value


def atomic_write_json(path: Path, value: Any) -> None:
    """Replace *path* atomically and durably within its existing directory."""

    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, raw_temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(raw_temporary)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(rendered_json(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        try:
            directory_fd = os.open(path.parent, os.O_RDONLY)
        except OSError:
            directory_fd = None
        if directory_fd is not None:
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    except Exception:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise


def atomic_replace_bytes(path: Path, content: bytes) -> None:
    """Durably replace one retained artifact without exposing partial bytes."""

    descriptor, raw_temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".privacy.tmp", dir=path.parent
    )
    temporary = Path(raw_temporary)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise


def durable_unlink(path: Path) -> None:
    path.unlink()
    directory_fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def atomic_create_json(path: Path, value: Any) -> None:
    """Atomically create an immutable JSON seal without replacing an existing file."""

    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, raw_temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(raw_temporary)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(rendered_json(value))
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError as exc:
            raise MatrixError(f"refusing to overwrite execution seal: {path}") from exc
        except OSError as exc:
            raise MatrixError(f"cannot atomically create execution seal {path}: {exc}") from exc
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass


def file_merkle_sha256(files: Sequence[dict[str, Any]]) -> str:
    """Return a domain-separated binary Merkle root for an ordered file ledger."""

    leaves: list[bytes] = []
    for record in files:
        path = record.get("path")
        digest = record.get("sha256")
        size = record.get("bytes")
        if (
            not isinstance(path, str)
            or not isinstance(digest, str)
            or len(digest) != 64
            or not isinstance(size, int)
            or isinstance(size, bool)
            or size < 0
        ):
            raise MatrixError("attempt file ledger cannot be Merkle-sealed")
        try:
            raw_digest = bytes.fromhex(digest)
        except ValueError as exc:
            raise MatrixError("attempt file ledger contains a non-hexadecimal hash") from exc
        leaves.append(
            hashlib.sha256(
                b"aimwright-attempt-file-v1\0"
                + path.encode("utf-8")
                + b"\0"
                + str(size).encode("ascii")
                + b"\0"
                + raw_digest
            ).digest()
        )
    if not leaves:
        return hashlib.sha256(b"aimwright-attempt-empty-v1\0").hexdigest()
    level = leaves
    while len(level) > 1:
        next_level: list[bytes] = []
        for index in range(0, len(level), 2):
            left = level[index]
            right = level[index + 1] if index + 1 < len(level) else left
            next_level.append(
                hashlib.sha256(b"aimwright-attempt-node-v1\0" + left + right).digest()
            )
        level = next_level
    return level[0].hex()


def safe_repository_path(repository: Path, relative: str, label: str) -> Path:
    candidate = (repository / relative).resolve()
    try:
        candidate.relative_to(repository.resolve())
    except ValueError as exc:
        raise MatrixError(f"{label} escapes the candidate repository: {relative!r}") from exc
    return candidate


def binding_path(
    candidate_repo: Path, binding: Any, label: str, *, verify_hash: bool = True
) -> Path:
    if not isinstance(binding, dict):
        raise MatrixError(f"frozen {label} binding is missing")
    relative = binding.get("path")
    expected_hash = binding.get("sha256")
    if not isinstance(relative, str) or not isinstance(expected_hash, str):
        raise MatrixError(f"frozen {label} binding is malformed")
    path = safe_repository_path(candidate_repo, relative, label)
    if not path.is_file():
        raise MatrixError(f"frozen {label} file is unavailable: {relative}")
    if verify_hash and sha256_file(path) != expected_hash:
        raise MatrixError(f"frozen {label} file drifted: {relative}")
    return path


def load_frozen_context(
    *, freeze_path: Path, run_order_path: Path, candidate_repo: Path
) -> FrozenContext:
    candidate_repo = candidate_repo.resolve()
    if not candidate_repo.is_dir():
        raise MatrixError(f"candidate repository is not a directory: {candidate_repo}")
    freeze_path = freeze_path.resolve()
    run_order_path = run_order_path.resolve()
    try:
        freeze = freeze_contract.load_canonical_object(freeze_path, "freeze")
        run_order = freeze_contract.load_canonical_object(
            run_order_path, "run order"
        )
        freeze_contract.validate_freeze_and_order(freeze, run_order)
        freeze_contract.verify_ceremony_file_binding(freeze, candidate_repo)
        expectations = freeze_contract.batch_expectations(freeze, run_order)
    except freeze_contract.FreezeError as exc:
        raise MatrixError(f"invalid frozen evaluation: {exc}") from exc
    if freeze.get("status") != "frozen-before-scored-runs":
        raise MatrixError("freeze is not a pre-run scored-evaluation snapshot")
    run_order_sha = sha256_file(run_order_path)
    if run_order_sha != freeze.get("run_order", {}).get("sha256"):
        raise MatrixError("run-order bytes differ from freeze.json")

    inputs = freeze.get("inputs")
    execution = freeze.get("execution_bindings")
    if not isinstance(inputs, dict) or not isinstance(execution, dict):
        raise MatrixError("freeze omits input or execution bindings")
    harness = execution.get("harness")
    if not isinstance(harness, dict):
        raise MatrixError("freeze omits harness bindings")
    harness_files = {
        name: binding for name, binding in harness.items() if name != "fingerprint_sha256"
    }
    fingerprint = harness.get("fingerprint_sha256")
    if fingerprint != sha256_bytes(canonical_json(harness_files)):
        raise MatrixError("frozen harness fingerprint is inconsistent")
    if "matrix_runner" not in harness_files:
        raise MatrixError("freeze does not bind the matrix_runner harness")
    harness_paths = {
        name: binding_path(candidate_repo, binding, f"harness {name}")
        for name, binding in harness_files.items()
    }
    for required in (
        "matrix_runner",
        "core_driver",
        "core_materializer",
        "trigger_driver",
        "trigger_materializer",
    ):
        if required not in harness_paths:
            raise MatrixError(f"freeze does not bind required harness {required!r}")

    protocol_path = binding_path(candidate_repo, inputs.get("protocol"), "protocol")
    core_path = binding_path(candidate_repo, inputs.get("core_registry"), "core registry")
    trigger_path = binding_path(
        candidate_repo, inputs.get("trigger_registry"), "trigger registry"
    )
    trigger_fixture = inputs.get("trigger_fixture")
    if not isinstance(trigger_fixture, dict) or not isinstance(
        trigger_fixture.get("path"), str
    ):
        raise MatrixError("freeze omits trigger fixture path")
    trigger_fixture_path = safe_repository_path(
        candidate_repo, trigger_fixture["path"], "trigger fixture"
    )
    if not trigger_fixture_path.is_dir():
        raise MatrixError(f"frozen trigger fixture is unavailable: {trigger_fixture_path}")
    fixture_tree = inputs.get("fixture_tree")
    if not isinstance(fixture_tree, dict) or not isinstance(fixture_tree.get("path"), str):
        raise MatrixError("freeze omits fixture-tree binding")
    fixture_root = safe_repository_path(
        candidate_repo, fixture_tree["path"], "fixture tree"
    )
    try:
        actual_fixture_tree = freeze_contract.snapshot_tree(
            fixture_root, candidate_repo, "fixture tree"
        )
    except freeze_contract.FreezeError as exc:
        raise MatrixError(f"cannot verify frozen fixture tree: {exc}") from exc
    if actual_fixture_tree != fixture_tree:
        raise MatrixError("current fixture tree differs from the frozen input binding")

    return FrozenContext(
        freeze=freeze,
        run_order=run_order,
        expectations=expectations,
        candidate_repo=candidate_repo,
        freeze_path=freeze_path,
        run_order_path=run_order_path,
        run_order_sha256=run_order_sha,
        harness_fingerprint_sha256=str(fingerprint),
        harness_paths=harness_paths,
        protocol_path=protocol_path,
        core_registry_path=core_path,
        trigger_cases_path=trigger_path,
        trigger_fixture_path=trigger_fixture_path,
        protocol=load_object(protocol_path, "protocol"),
        core_registry=load_object(core_path, "core registry"),
        trigger_cases=load_object(trigger_path, "trigger cases"),
    )


def selected_suites(value: str) -> tuple[str, ...]:
    if value == "all":
        return SUITES
    if value not in SUITES:
        raise MatrixError(f"unsupported suite {value!r}")
    return (value,)


def make_plans(context: FrozenContext, suites: Sequence[str]) -> list[CellPlan]:
    plans: list[CellPlan] = []
    for suite in suites:
        section = context.run_order.get(suite)
        runs = section.get("runs") if isinstance(section, dict) else None
        if not isinstance(runs, list):
            raise MatrixError(f"run order omits {suite} runs")
        for expected_index, cell in enumerate(runs, start=1):
            if not isinstance(cell, dict) or cell.get("order_index") != expected_index:
                raise MatrixError(f"{suite} run-order indices are not contiguous")
            run_id = cell.get("run_id")
            expected = context.expectations.get(run_id) if isinstance(run_id, str) else None
            if not isinstance(expected, dict):
                raise MatrixError(f"frozen expectation is missing for {run_id!r}")
            plans.append(CellPlan(suite, cell, expected))
    return plans


def _path_arg(path: Path | str) -> str:
    return str(path)


def build_driver_argv(
    plan: CellPlan,
    context: FrozenContext,
    options: RuntimeOptions,
    *,
    artifact_dir: Path | str,
    core_bundle: Path | str = "<fresh-core-bundle>",
    attempt_number: int | str = "<attempt-number>",
) -> list[str]:
    if plan.suite == "core":
        bundle = Path(core_bundle) if isinstance(core_bundle, Path) else core_bundle
        case_path = bundle / "case.json" if isinstance(bundle, Path) else f"{bundle}/case.json"
        workspace = bundle / "workspace" if isinstance(bundle, Path) else f"{bundle}/workspace"
        argv = [
            str(options.python),
            str(context.harness_paths["core_driver"]),
            "--case",
            _path_arg(case_path),
            "--arm",
            plan.arm,
            "--workspace",
            _path_arg(workspace),
            "--artifact-dir",
            _path_arg(artifact_dir),
            "--replicate",
            str(plan.replicate),
            "--run-id",
            plan.run_id,
            "--matrix-attempt",
            str(attempt_number),
            "--freeze",
            str(context.freeze_path),
            "--run-order",
            str(context.run_order_path),
            "--order-index",
            str(plan.order_index),
            "--protocol",
            str(context.protocol_path),
            "--core-registry",
            str(context.core_registry_path),
            "--codex",
            str(options.codex),
            "--auth-file",
            str(options.auth_file),
            "--turn-timeout",
            str(options.turn_timeout),
            "--temp-root",
            str(options.temp_root),
        ]
        if plan.arm == "aimwright":
            argv.extend(
                [
                    "--candidate-repo",
                    str(options.candidate_repo),
                    "--candidate-ref",
                    str(plan.expected["candidate_sha"]),
                ]
            )
        elif plan.arm == "superpowers":
            if options.superpowers_repo is None:
                raise MatrixError("Superpowers cells require --superpowers-repo")
            argv.extend(
                [
                    "--superpowers-repo",
                    str(options.superpowers_repo),
                    "--superpowers-ref",
                    str(plan.expected["superpowers_commit"]),
                ]
            )
        return argv

    if options.superpowers_repo is None and plan.arm == "superpowers":
        raise MatrixError("Superpowers cells require --superpowers-repo")
    arm_repo = (
        options.candidate_repo
        if plan.arm == "aimwright"
        else options.superpowers_repo
    )
    if arm_repo is None:
        raise MatrixError(f"no repository configured for trigger arm {plan.arm}")
    return [
        str(options.python),
        str(context.harness_paths["trigger_driver"]),
        "--case-id",
        plan.case_id,
        "--arm",
        plan.arm,
        "--replicate",
        str(plan.replicate),
        "--order-index",
        str(plan.order_index),
        "--run-id",
        plan.run_id,
        "--matrix-attempt",
        str(attempt_number),
        "--fixture",
        str(context.trigger_fixture_path),
        "--artifact-dir",
        _path_arg(artifact_dir),
        "--arm-repo",
        str(arm_repo),
        "--arm-commit",
        str(plan.expected["arm_commit"]),
        "--freeze",
        str(context.freeze_path),
        "--run-order",
        str(context.run_order_path),
        "--cases",
        str(context.trigger_cases_path),
        "--protocol",
        str(context.protocol_path),
        "--codex",
        str(options.codex),
        "--auth-file",
        str(options.auth_file),
        "--timeout",
        str(options.trigger_timeout),
        "--temp-root",
        str(options.temp_root),
    ]


def plan_listing(
    plan: CellPlan, context: FrozenContext, options: RuntimeOptions
) -> dict[str, Any]:
    return {
        "suite": plan.suite,
        "order_index": plan.order_index,
        "run_id": plan.run_id,
        "case_id": plan.case_id,
        "replicate": plan.replicate,
        "arm": plan.arm,
        "matched_set_id": plan.matched_set_id,
        "position_in_matched_set": plan.cell["position_in_matched_set"],
        "driver_argv": build_driver_argv(
            plan,
            context,
            options,
            artifact_dir="<attempt-artifacts>",
            attempt_number="<attempt-number>",
        ),
    }


def _nested(value: Any, *keys: str) -> Any:
    current = value
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def load_model_exposure_marker(
    plan: CellPlan,
    attempt_dir: Path,
    *,
    attempt_number: int,
) -> dict[str, Any] | None:
    """Return the durable no-retry marker, rejecting copied or malformed markers."""

    path = attempt_dir / "artifacts" / MODEL_EXPOSURE_NAME
    if not path.exists() and not path.is_symlink():
        aborted_path = attempt_dir / ATTEMPT_PRIVACY_ABORTED_NAME
        if aborted_path.is_file() and not aborted_path.is_symlink():
            aborted = load_object(
                aborted_path, "aborted attempt privacy projection"
            )
            pending = aborted.get("pending_journal")
            if pending is None:
                # A malformed journal was discarded.  Exposure cannot be
                # disproved, so fail closed and consume the cell.
                return {"recovered_from_privacy_abort": True}
            files = pending.get("files") if isinstance(pending, dict) else None
            if not isinstance(files, dict):
                raise MatrixError("aborted privacy projection has invalid commitments")
            if f"artifacts/{MODEL_EXPOSURE_NAME}" in files:
                return {"recovered_from_privacy_abort": True}
        return None
    if path.is_symlink() or not path.is_file():
        raise MatrixError(f"model exposure marker is not a regular file: {path}")
    record = load_object(path, "model exposure marker")
    expected = {
        "kind": "aimwright-model-exposure-v1",
        "schema_version": SCHEMA_VERSION,
        "model_turn_requested": True,
        "phase": "turn-start" if plan.suite == "core" else "prompt-stdin",
        "run_id": plan.run_id,
        "order_index": plan.order_index,
        "case_id": plan.case_id,
        "arm": plan.arm,
        "replicate": plan.replicate,
        "matrix_attempt": attempt_number,
    }
    expected_keys = set(expected)
    if plan.suite == "core":
        expected_keys.add("step")
    if set(record) != expected_keys:
        raise MatrixError(
            f"model exposure marker fields drifted for {plan.run_id} attempt "
            f"{attempt_number}"
        )
    for key, wanted in expected.items():
        if record.get(key) != wanted:
            raise MatrixError(
                f"model exposure marker binds {key}={record.get(key)!r}, "
                f"not {wanted!r}"
            )
    if plan.suite == "core" and (
        not isinstance(record.get("step"), int)
        or isinstance(record.get("step"), bool)
        or record["step"] < 0
    ):
        raise MatrixError("core model exposure marker has an invalid step")
    return record


def _require_equal(mismatches: list[str], label: str, actual: Any, expected: Any) -> None:
    if actual != expected:
        mismatches.append(f"{label}: expected {expected!r}, got {actual!r}")


def validate_structured_manifest(
    plan: CellPlan, context: FrozenContext, path: Path
) -> dict[str, Any]:
    record = load_object(path, f"{plan.suite} structured manifest")
    expected = plan.expected
    mismatches: list[str] = []
    for label, actual, wanted in (
        ("freeze_id", record.get("freeze_id"), expected["freeze_id"]),
        ("protocol_id", record.get("protocol_id"), expected["protocol_id"]),
        ("order_index", record.get("order_index"), plan.order_index),
        ("case_id", record.get("case_id"), plan.case_id),
        ("arm", record.get("arm"), plan.arm),
        ("replicate", record.get("replicate"), plan.replicate),
    ):
        _require_equal(mismatches, label, actual, wanted)

    if plan.suite == "core":
        _require_equal(mismatches, "suite_id", record.get("suite_id"), "aimwright-core-v1")
        _require_equal(mismatches, "run_id", record.get("run_id"), plan.run_id)
        _require_equal(mismatches, "status", record.get("status"), "captured")
        environment = record.get("environment")
        fixture = record.get("fixture")
        for label, actual, wanted in (
            ("codex_version", _nested(environment, "codex_version"), expected["codex_version"]),
            ("codex_sha256", _nested(environment, "codex_sha256"), expected["codex_sha256"]),
            ("candidate_sha", _nested(environment, "candidate_sha"), expected["candidate_sha"]),
            (
                "candidate_payload_sha256",
                _nested(environment, "candidate_payload_sha256"),
                expected["candidate_payload_sha256"],
            ),
            (
                "superpowers_commit",
                _nested(environment, "superpowers_commit"),
                expected["superpowers_commit"],
            ),
            ("fixture", fixture, expected["fixture"]),
        ):
            _require_equal(mismatches, label, actual, wanted)
        artifacts = record.get("artifacts")
        if not isinstance(artifacts, dict):
            mismatches.append("artifacts must be an object")
        else:
            for name, reference in artifacts.items():
                if not isinstance(reference, dict):
                    mismatches.append(f"artifacts.{name} must be an object")
                    continue
                relative = reference.get("path")
                expected_hash = reference.get("sha256")
                if not isinstance(relative, str) or not isinstance(expected_hash, str):
                    mismatches.append(f"artifacts.{name} binding is malformed")
                    continue
                target = (path.parent / relative).resolve()
                try:
                    target.relative_to(path.parent.resolve())
                except ValueError:
                    mismatches.append(f"artifacts.{name} escapes its artifact directory")
                    continue
                if not target.is_file() or sha256_file(target) != expected_hash:
                    mismatches.append(f"artifacts.{name} bytes do not match the manifest")
    else:
        expected_suite_id = context.trigger_cases.get("suite_id")
        _require_equal(mismatches, "suite_id", record.get("suite_id"), expected_suite_id)
        environment = record.get("environment")
        scoring = record.get("scoring")
        process = record.get("process")
        for label, actual, wanted in (
            ("codex_version", _nested(environment, "codex_version"), expected["codex_version"]),
            (
                "codex_binary_sha256",
                _nested(environment, "codex_binary_sha256"),
                expected["codex_sha256"],
            ),
            (
                "protocol_sha256",
                _nested(environment, "protocol_sha256"),
                expected["protocol_sha256"],
            ),
            (
                "arm_payload_ref",
                _nested(environment, "arm_payload_ref"),
                f"{plan.arm}@git:{expected['arm_commit']}",
            ),
            (
                "arm_payload_sha256",
                _nested(environment, "arm_payload_sha256"),
                expected["arm_payload_sha256"],
            ),
            (
                "case_suite_sha256",
                _nested(environment, "case_suite_sha256"),
                expected["case_suite_sha256"],
            ),
            (
                "workspace_fixture_sha256",
                _nested(environment, "workspace_fixture_sha256"),
                expected["workspace_fixture_sha256"],
            ),
            (
                "workspace_initial_commit",
                _nested(environment, "workspace_initial_commit"),
                expected["workspace_initial_commit"],
            ),
            (
                "harness_sha256",
                _nested(environment, "harness_sha256"),
                context.harness_fingerprint_sha256,
            ),
            ("scoring.run_valid", _nested(scoring, "run_valid"), True),
            ("process.exit_code", _nested(process, "exit_code"), 0),
        ):
            _require_equal(mismatches, label, actual, wanted)

    if mismatches:
        raise MatrixError(
            f"{plan.run_id} structured manifest does not match its frozen cell:\n"
            + "\n".join(mismatches)
        )
    return record


def cell_directory_name(plan: CellPlan) -> str:
    safe_run_id = plan.run_id.replace("/", "--")
    return f"{plan.order_index:03d}--{safe_run_id}"


def file_ledger(root: Path, *, exclude: Iterable[str] = ()) -> list[dict[str, Any]]:
    excluded = set(exclude)
    records: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix()
        if relative in excluded:
            continue
        if path.is_symlink():
            raise MatrixError(f"attempt contains a forbidden symlink: {path}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise MatrixError(f"attempt contains a special file: {path}")
        records.append(
            {"path": relative, "sha256": sha256_file(path), "bytes": path.stat().st_size}
        )
    return records


def attempt_path_projection(
    *,
    attempt_dir: Path,
    context: FrozenContext,
    options: RuntimeOptions,
    extra_roots: Sequence[Path] = (),
) -> evidence_privacy.PathProjection:
    replacements: dict[str, str] = {}

    def add_path_aliases(source: Path, target: str) -> None:
        # macOS exposes the same temporary tree through /var and /private/var.
        # Retained argv uses the lexical spelling passed to the process, while
        # subprocess output may use the resolved spelling.  Bind both spellings
        # to one evidence identity so neither alias can leak.
        for alias in (source.absolute(), source.resolve()):
            replacements[str(alias)] = target

    add_path_aliases(Path.home(), f"{evidence_privacy.SYNTHETIC_ROOT}/user-home")
    add_path_aliases(
        REPOSITORY_ROOT, f"{evidence_privacy.SYNTHETIC_ROOT}/evaluator-source"
    )
    add_path_aliases(
        context.candidate_repo,
        f"{evidence_privacy.SYNTHETIC_ROOT}/candidate-source",
    )
    add_path_aliases(
        options.auth_file,
        f"{evidence_privacy.SYNTHETIC_ROOT}/auth-source/auth.json",
    )
    add_path_aliases(
        options.codex, f"{evidence_privacy.SYNTHETIC_ROOT}/runtime/codex"
    )
    add_path_aliases(
        options.python, f"{evidence_privacy.SYNTHETIC_ROOT}/runtime/python"
    )
    add_path_aliases(
        options.temp_root,
        f"{evidence_privacy.SYNTHETIC_ROOT}/model-temp-root",
    )
    add_path_aliases(
        attempt_dir, f"{evidence_privacy.SYNTHETIC_ROOT}/matrix/attempt"
    )
    if options.superpowers_repo is not None:
        add_path_aliases(
            options.superpowers_repo,
            f"{evidence_privacy.SYNTHETIC_ROOT}/superpowers-source"
        )
    for index, root in enumerate(extra_roots, 1):
        add_path_aliases(
            root,
            f"{evidence_privacy.SYNTHETIC_ROOT}/matrix/ephemeral-{index}",
        )
    return evidence_privacy.PathProjection(replacements)


def project_attempt_evidence(
    *,
    attempt_dir: Path,
    context: FrozenContext,
    options: RuntimeOptions,
    extra_roots: Sequence[Path] = (),
) -> Path:
    """Project retained bytes through a durable two-phase privacy journal."""

    projection = attempt_path_projection(
        attempt_dir=attempt_dir,
        context=context,
        options=options,
        extra_roots=extra_roots,
    )
    manifest_path = attempt_dir / ATTEMPT_PRIVACY_MANIFEST_NAME
    pending_path = attempt_dir / ATTEMPT_PRIVACY_PENDING_NAME
    if manifest_path.exists() or pending_path.exists():
        raise MatrixError(
            "attempt privacy projection already started; recovery must resolve it"
        )

    records: dict[str, evidence_privacy.ProjectedArtifact] = {}
    projected_content: dict[str, bytes] = {}
    for path in sorted(attempt_dir.rglob("*"), key=lambda item: item.as_posix()):
        if path.is_symlink():
            raise MatrixError(f"attempt contains a forbidden symlink before projection: {path}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise MatrixError(f"attempt contains a special node before projection: {path}")
        relative = path.relative_to(attempt_dir).as_posix()
        if relative in {
            ATTEMPT_MANIFEST_NAME,
            ATTEMPT_PRIVACY_MANIFEST_NAME,
            ATTEMPT_PRIVACY_PENDING_NAME,
        }:
            continue
        try:
            source = path.read_bytes()
            projected = projection.project_bytes(source)
        except (OSError, evidence_privacy.ProjectionError) as exc:
            raise MatrixError(
                f"cannot prepare privacy projection for attempt artifact {relative}: {exc}"
            ) from exc
        records[relative] = evidence_privacy.ProjectedArtifact(
            executed_sha256=sha256_bytes(source),
            projected_sha256=sha256_bytes(projected),
            projected_bytes=len(projected),
        )
        projected_content[relative] = projected

    final_manifest = evidence_privacy.projection_manifest(
        records, projection=projection
    )
    pending_journal = {
        "schema_version": SCHEMA_VERSION,
        "kind": "aimwright-attempt-privacy-pending-v1",
        "algorithm": final_manifest["algorithm"],
        "namespace_root": final_manifest["namespace_root"],
        "files": final_manifest["files"],
    }
    try:
        evidence_privacy.assert_no_sensitive_content(rendered_json(pending_journal))
        atomic_create_json(pending_path, pending_journal)
    except (OSError, evidence_privacy.ProjectionError) as exc:
        raise MatrixError(f"cannot persist attempt privacy pending journal: {exc}") from exc

    # The durable journal exists before the first mutation.  Every replacement
    # is itself atomic; a crash leaves either the executed or projected bytes,
    # and recovery will abort the attempt rather than applying projection again.
    for relative, projected in projected_content.items():
        path = attempt_dir.joinpath(*Path(relative).parts)
        record = records[relative]
        try:
            source = path.read_bytes()
            if sha256_bytes(source) != record.executed_sha256:
                raise MatrixError(
                    f"attempt artifact changed after privacy journal commit: {relative}"
                )
            atomic_replace_bytes(path, projected)
        except OSError as exc:
            raise MatrixError(
                f"cannot privacy-project attempt artifact {relative}: {exc}"
            ) from exc

    for relative, record in records.items():
        path = attempt_dir.joinpath(*Path(relative).parts)
        if not (
            path.is_file()
            and not path.is_symlink()
            and sha256_file(path) == record.projected_sha256
            and path.stat().st_size == record.projected_bytes
        ):
            raise MatrixError(
                f"attempt artifact differs from committed privacy projection: {relative}"
            )
    try:
        evidence_privacy.assert_no_sensitive_content(rendered_json(final_manifest))
        atomic_create_json(manifest_path, final_manifest)
        committed = validate_attempt_privacy(attempt_dir, allow_pending=True)
        if committed["files"] != pending_journal["files"]:
            raise MatrixError(
                "final privacy manifest differs from the pending journal"
            )
        durable_unlink(pending_path)
    except (OSError, evidence_privacy.ProjectionError) as exc:
        raise MatrixError(f"cannot finalize attempt privacy projection: {exc}") from exc
    validate_attempt_privacy(attempt_dir)
    return manifest_path


def _load_pending_privacy_journal(path: Path) -> dict[str, Any]:
    if not path.is_file() or path.is_symlink():
        raise MatrixError("attempt privacy pending journal is not a regular file")
    try:
        evidence_privacy.assert_no_sensitive_content(path.read_bytes())
    except (OSError, evidence_privacy.ProjectionError) as exc:
        raise MatrixError(f"attempt privacy pending journal is unsafe: {exc}") from exc
    journal = load_object(path, "attempt privacy pending journal")
    expected_top = {
        "schema_version", "kind", "algorithm", "namespace_root", "files"
    }
    if set(journal) != expected_top or (
        journal.get("schema_version") != SCHEMA_VERSION
        or journal.get("kind") != "aimwright-attempt-privacy-pending-v1"
        or journal.get("algorithm") != evidence_privacy.ALGORITHM
        or journal.get("namespace_root") != evidence_privacy.SYNTHETIC_ROOT
    ):
        raise MatrixError("attempt privacy pending journal contract drifted")
    files = journal.get("files")
    if not isinstance(files, dict):
        raise MatrixError("attempt privacy pending journal files are missing")
    for relative, record in files.items():
        if (
            not isinstance(relative, str)
            or not relative
            or Path(relative).is_absolute()
            or ".." in Path(relative).parts
            or not isinstance(record, dict)
            or set(record) != {
                "executed_sha256", "projected_sha256", "projected_bytes"
            }
            or not all(
                isinstance(record.get(key), str)
                and len(record[key]) == 64
                and all(character in "0123456789abcdef" for character in record[key])
                for key in ("executed_sha256", "projected_sha256")
            )
            or not isinstance(record.get("projected_bytes"), int)
            or isinstance(record.get("projected_bytes"), bool)
            or record["projected_bytes"] < 0
        ):
            raise MatrixError(
                f"attempt privacy pending journal record is malformed: {relative!r}"
            )
    return journal


def validate_attempt_privacy(
    attempt_dir: Path, *, allow_pending: bool = False
) -> dict[str, Any]:
    path = attempt_dir / ATTEMPT_PRIVACY_MANIFEST_NAME
    pending_path = attempt_dir / ATTEMPT_PRIVACY_PENDING_NAME
    if pending_path.exists() and not allow_pending:
        raise MatrixError("attempt retains a pending privacy projection journal")
    if not path.is_file() or path.is_symlink():
        raise MatrixError(f"attempt privacy projection manifest is missing: {path}")
    try:
        evidence_privacy.assert_no_sensitive_content(path.read_bytes())
    except (OSError, evidence_privacy.ProjectionError) as exc:
        raise MatrixError(f"attempt privacy projection manifest is unsafe: {exc}") from exc
    manifest = load_object(path, "attempt privacy projection manifest")
    expected_top = {"schema_version", "algorithm", "namespace_root", "files"}
    if set(manifest) != expected_top or (
        manifest.get("schema_version") != evidence_privacy.SCHEMA_VERSION
        or manifest.get("algorithm") != evidence_privacy.ALGORITHM
        or manifest.get("namespace_root") != evidence_privacy.SYNTHETIC_ROOT
    ):
        raise MatrixError("attempt privacy projection contract drifted")
    files = manifest.get("files")
    if not isinstance(files, dict):
        raise MatrixError("attempt privacy projection files are missing")
    expected_paths = {
        item["path"]
        for item in file_ledger(
            attempt_dir,
            exclude=(
                ATTEMPT_MANIFEST_NAME,
                ATTEMPT_PRIVACY_MANIFEST_NAME,
                ATTEMPT_PRIVACY_PENDING_NAME,
            ),
        )
    }
    if set(files) != expected_paths:
        raise MatrixError("attempt privacy projection file set drifted")
    safe_probe = evidence_privacy.PathProjection(
        {"/__aimwright_validator_unused__": f"{evidence_privacy.SYNTHETIC_ROOT}/unused"}
    )
    for relative, record in files.items():
        if not isinstance(record, dict) or set(record) != {
            "executed_sha256", "projected_sha256", "projected_bytes"
        }:
            raise MatrixError(f"attempt privacy record is malformed: {relative}")
        projected = attempt_dir.joinpath(*Path(relative).parts)
        if not (
            isinstance(record.get("executed_sha256"), str)
            and len(record["executed_sha256"]) == 64
            and all(character in "0123456789abcdef" for character in record["executed_sha256"])
            and record.get("projected_sha256") == sha256_file(projected)
            and record.get("projected_bytes") == projected.stat().st_size
        ):
            raise MatrixError(f"attempt privacy hash/size drifted: {relative}")
        try:
            safe_probe.assert_safe(projected.read_bytes())
        except evidence_privacy.ProjectionError as exc:
            raise MatrixError(f"attempt artifact retains evaluator-local data: {relative}: {exc}") from exc
    return manifest


def _privacy_transaction_temps(
    attempt_dir: Path, *, journal_files: Iterable[str] | None = None
) -> list[Path]:
    pending_prefix = f".{ATTEMPT_PRIVACY_PENDING_NAME}."
    manifest_prefix = f".{ATTEMPT_PRIVACY_MANIFEST_NAME}."
    root_temps = [
        path
        for path in attempt_dir.iterdir()
        if path.name.startswith((pending_prefix, manifest_prefix))
        and path.name.endswith(".tmp")
    ]
    if journal_files is None:
        # Before a linked pending journal exists, no artifact replacement can
        # have started.  Arbitrary nested *.privacy.tmp files belong to the
        # scored driver/model and must never be treated as harness scratch.
        return root_temps
    protected = set(journal_files)
    root_temps = [
        path
        for path in root_temps
        if path.relative_to(attempt_dir).as_posix() not in protected
    ]
    replacement_temps = [
        path
        for path in attempt_dir.rglob("*")
        if path.relative_to(attempt_dir).as_posix() not in protected
        and path.name.startswith(".")
        and path.name.endswith(".privacy.tmp")
    ]
    return list(dict.fromkeys([*root_temps, *replacement_temps]))


def abort_incomplete_attempt_privacy(
    *,
    attempt_dir: Path,
    projection: evidence_privacy.PathProjection,
) -> Path:
    """Discard a partial transaction and retain only privacy-safe commitments."""

    pending_path = attempt_dir / ATTEMPT_PRIVACY_PENDING_NAME
    pending_sha256: str | None = None
    pending_journal: dict[str, Any] | None = None
    if pending_path.is_file() and not pending_path.is_symlink():
        try:
            pending_sha256 = sha256_file(pending_path)
            pending_journal = _load_pending_privacy_journal(pending_path)
        except MatrixError:
            # A malformed journal cannot be trusted or copied into retained
            # evidence.  Its one-way byte hash still identifies what was
            # discarded without publishing any of its content.
            try:
                pending_sha256 = sha256_file(pending_path)
            except MatrixError:
                pending_sha256 = None

    # Keep a durable transaction marker throughout destructive cleanup.  If
    # the original journal never linked into place, no projection mutation was
    # possible, so an empty synthetic journal safely marks the abort phase.
    if not pending_path.exists() and not pending_path.is_symlink():
        synthetic_pending = {
            "schema_version": SCHEMA_VERSION,
            "kind": "aimwright-attempt-privacy-pending-v1",
            "algorithm": evidence_privacy.ALGORITHM,
            "namespace_root": evidence_privacy.SYNTHETIC_ROOT,
            "files": {},
        }
        atomic_create_json(pending_path, synthetic_pending)
        pending_sha256 = sha256_file(pending_path)
        pending_journal = synthetic_pending

    for child in list(attempt_dir.iterdir()):
        if child == pending_path:
            continue
        if child.is_symlink() or not child.is_dir():
            child.unlink(missing_ok=True)
        else:
            shutil.rmtree(child)

    aborted_path = attempt_dir / ATTEMPT_PRIVACY_ABORTED_NAME
    aborted = {
        "schema_version": SCHEMA_VERSION,
        "status": "interrupted-privacy-projection",
        "pending_journal_sha256": pending_sha256,
        "pending_journal": pending_journal,
    }
    try:
        evidence_privacy.assert_no_sensitive_content(rendered_json(aborted))
        atomic_write_json(aborted_path, aborted)
    except (OSError, evidence_privacy.ProjectionError) as exc:
        raise MatrixError(
            f"cannot persist aborted privacy projection record: {exc}"
        ) from exc
    digest = sha256_file(aborted_path)
    records = {
        ATTEMPT_PRIVACY_ABORTED_NAME: evidence_privacy.ProjectedArtifact(
            executed_sha256=digest,
            projected_sha256=digest,
            projected_bytes=aborted_path.stat().st_size,
        )
    }
    final_manifest = evidence_privacy.projection_manifest(
        records, projection=projection
    )
    manifest_path = attempt_dir / ATTEMPT_PRIVACY_MANIFEST_NAME
    atomic_create_json(manifest_path, final_manifest)
    validate_attempt_privacy(attempt_dir, allow_pending=True)
    durable_unlink(pending_path)
    validate_attempt_privacy(attempt_dir)
    return manifest_path


def resume_pending_attempt_privacy(
    *,
    attempt_dir: Path,
    projection: evidence_privacy.PathProjection,
) -> Path:
    """Finish only untouched journaled files; never reproject committed bytes."""

    pending_path = attempt_dir / ATTEMPT_PRIVACY_PENDING_NAME
    pending = _load_pending_privacy_journal(pending_path)
    manifest_path = attempt_dir / ATTEMPT_PRIVACY_MANIFEST_NAME
    if manifest_path.exists():
        final = validate_attempt_privacy(attempt_dir, allow_pending=True)
        if final["files"] != pending["files"]:
            raise MatrixError(
                "final privacy manifest differs from the pending journal"
            )
        durable_unlink(pending_path)
        validate_attempt_privacy(attempt_dir)
        return manifest_path

    # Atomic-write scratch files are never evidence.  The durable pending
    # journal remains in place while they are removed, so another crash is
    # recoverable by the same hash comparison.
    for temporary in _privacy_transaction_temps(
        attempt_dir, journal_files=pending["files"]
    ):
        if temporary.is_symlink() or not temporary.is_dir():
            temporary.unlink(missing_ok=True)
        else:
            shutil.rmtree(temporary)

    actual_paths = {
        item["path"]
        for item in file_ledger(
            attempt_dir,
            exclude=(
                ATTEMPT_MANIFEST_NAME,
                ATTEMPT_PRIVACY_MANIFEST_NAME,
                ATTEMPT_PRIVACY_PENDING_NAME,
            ),
        )
    }
    if actual_paths != set(pending["files"]):
        raise MatrixError(
            "pending privacy projection file set differs from retained artifacts"
        )

    for relative, record in pending["files"].items():
        path = attempt_dir.joinpath(*Path(relative).parts)
        if not path.is_file() or path.is_symlink():
            raise MatrixError(
                f"pending privacy projection artifact is unavailable: {relative}"
            )
        current = path.read_bytes()
        current_sha = sha256_bytes(current)
        if (
            current_sha == record["projected_sha256"]
            and len(current) == record["projected_bytes"]
        ):
            try:
                evidence_privacy.assert_no_sensitive_content(current)
            except evidence_privacy.ProjectionError as exc:
                raise MatrixError(
                    f"committed projected artifact is unsafe: {relative}: {exc}"
                ) from exc
            continue
        if current_sha != record["executed_sha256"]:
            raise MatrixError(
                f"pending privacy projection artifact matches neither committed hash: {relative}"
            )
        try:
            projected = projection.project_bytes(current)
        except evidence_privacy.ProjectionError as exc:
            raise MatrixError(
                f"cannot resume privacy projection for {relative}: {exc}"
            ) from exc
        if not (
            sha256_bytes(projected) == record["projected_sha256"]
            and len(projected) == record["projected_bytes"]
        ):
            raise MatrixError(
                f"resumed projection differs from journal commitment: {relative}"
            )
        atomic_replace_bytes(path, projected)

    final_manifest = {
        "schema_version": evidence_privacy.SCHEMA_VERSION,
        "algorithm": pending["algorithm"],
        "namespace_root": pending["namespace_root"],
        "files": pending["files"],
    }
    atomic_create_json(manifest_path, final_manifest)
    committed = validate_attempt_privacy(attempt_dir, allow_pending=True)
    if committed["files"] != pending["files"]:
        raise MatrixError("resumed privacy manifest differs from pending journal")
    durable_unlink(pending_path)
    validate_attempt_privacy(attempt_dir)
    return manifest_path


def write_attempt_manifest(
    *,
    attempt_dir: Path,
    plan: CellPlan,
    context: FrozenContext,
    attempt_number: int,
    outcome: AttemptOutcome,
) -> tuple[Path, str]:
    structured_relative = None
    structured_sha = None
    if outcome.structured_manifest is not None and outcome.structured_manifest.is_file():
        structured_relative = outcome.structured_manifest.relative_to(attempt_dir).as_posix()
        structured_sha = sha256_file(outcome.structured_manifest)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "freeze_id": context.freeze["freeze_id"],
        "run_order_sha256": context.run_order_sha256,
        "harness_fingerprint_sha256": context.harness_fingerprint_sha256,
        "suite": plan.suite,
        "run_id": plan.run_id,
        "order_index": plan.order_index,
        "case_id": plan.case_id,
        "arm": plan.arm,
        "replicate": plan.replicate,
        "matched_set_id": plan.matched_set_id,
        "attempt": attempt_number,
        "status": outcome.status,
        "reason": outcome.reason,
        "stage": outcome.stage,
        "exit_code": outcome.exit_code,
        "interrupted": outcome.interrupted,
        "structured_manifest": (
            {"path": structured_relative, "sha256": structured_sha}
            if structured_relative is not None
            else None
        ),
        "files": file_ledger(attempt_dir, exclude=(ATTEMPT_MANIFEST_NAME,)),
    }
    path = attempt_dir / ATTEMPT_MANIFEST_NAME
    try:
        evidence_privacy.assert_no_sensitive_content(rendered_json(manifest))
    except evidence_privacy.ProjectionError as exc:
        raise MatrixError(f"attempt manifest is not privacy-safe: {exc}") from exc
    atomic_write_json(path, manifest)
    return path, sha256_file(path)


def validate_attempt_manifest(
    *,
    attempt_dir: Path,
    manifest_path: Path,
    manifest_sha256: str,
    plan: CellPlan,
    context: FrozenContext,
    attempt_number: int,
) -> dict[str, Any]:
    if not manifest_path.is_file():
        raise MatrixError(f"attempt manifest is missing: {manifest_path}")
    if sha256_file(manifest_path) != manifest_sha256:
        raise MatrixError(f"attempt manifest hash drifted: {manifest_path}")
    try:
        evidence_privacy.assert_no_sensitive_content(manifest_path.read_bytes())
    except (OSError, evidence_privacy.ProjectionError) as exc:
        raise MatrixError(f"attempt manifest is not privacy-safe: {exc}") from exc
    validate_attempt_privacy(attempt_dir)
    manifest = load_object(manifest_path, "attempt manifest")
    expected_identity = {
        "schema_version": SCHEMA_VERSION,
        "freeze_id": context.freeze["freeze_id"],
        "run_order_sha256": context.run_order_sha256,
        "harness_fingerprint_sha256": context.harness_fingerprint_sha256,
        "suite": plan.suite,
        "run_id": plan.run_id,
        "order_index": plan.order_index,
        "case_id": plan.case_id,
        "arm": plan.arm,
        "replicate": plan.replicate,
        "matched_set_id": plan.matched_set_id,
        "attempt": attempt_number,
    }
    for key, wanted in expected_identity.items():
        if manifest.get(key) != wanted:
            raise MatrixError(
                f"attempt manifest {manifest_path} binds {key}={manifest.get(key)!r}, "
                f"not {wanted!r}"
            )
    actual_files = file_ledger(attempt_dir, exclude=(ATTEMPT_MANIFEST_NAME,))
    if manifest.get("files") != actual_files:
        raise MatrixError(f"attempt file hashes drifted: {attempt_dir}")
    if manifest.get("status") not in {
        "success",
        "retryable-invalid",
        "fatal",
        "interrupted",
    }:
        raise MatrixError(f"attempt manifest has invalid status: {manifest_path}")
    structured = manifest.get("structured_manifest")
    if manifest.get("status") == "success" and structured is None:
        raise MatrixError(f"successful attempt omits its structured manifest: {manifest_path}")
    if structured is not None:
        if not isinstance(structured, dict) or not isinstance(structured.get("path"), str):
            raise MatrixError(f"attempt structured manifest binding is malformed: {manifest_path}")
        structured_path = (attempt_dir / structured["path"]).resolve()
        try:
            structured_path.relative_to(attempt_dir.resolve())
        except ValueError as exc:
            raise MatrixError("attempt structured manifest escapes its directory") from exc
        if not structured_path.is_file() or sha256_file(structured_path) != structured.get(
            "sha256"
        ):
            raise MatrixError(f"structured manifest hash drifted: {structured_path}")
        if manifest.get("status") == "success":
            validate_structured_manifest(plan, context, structured_path)
    if manifest.get("status") == "success" and manifest.get("exit_code") != 0:
        raise MatrixError("a successful attempt records a non-zero driver exit")
    return manifest


class MatrixRunner:
    def __init__(
        self,
        *,
        context: FrozenContext,
        options: RuntimeOptions,
        results_root: Path,
        execution_manifest_path: Path | None = None,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        process_runner: Callable[[Sequence[str], Path, Path], ProcessResult] | None = None,
    ) -> None:
        if max_attempts <= 0:
            raise MatrixError("max attempts must be positive")
        self.context = context
        # RuntimeOptions may be constructed directly by tests or embedding
        # callers rather than through default_runtime_options().  Canonicalize
        # every persisted path here so command evidence and the privacy
        # projection use the same spelling (not /var vs /private/var aliases).
        self.options = RuntimeOptions(
            candidate_repo=options.candidate_repo.resolve(),
            superpowers_repo=(
                options.superpowers_repo.resolve()
                if options.superpowers_repo is not None
                else None
            ),
            codex=options.codex.resolve(),
            auth_file=options.auth_file.resolve(),
            python=options.python.resolve(),
            turn_timeout=options.turn_timeout,
            trigger_timeout=options.trigger_timeout,
            temp_root=options.temp_root.resolve(),
        )
        if self.options.candidate_repo != context.candidate_repo.resolve():
            raise MatrixError(
                "runtime candidate repository differs from the frozen context"
            )
        self.results_root = results_root.resolve()
        self.execution_manifest_path = (
            execution_manifest_path.resolve()
            if execution_manifest_path is not None
            else (self.results_root / "execution-manifest.json")
        )
        self.max_attempts = max_attempts
        self._validate_output_isolation()
        self.progress_path = self.results_root / PROGRESS_NAME
        self.process_runner = process_runner or self._run_process
        all_plans = make_plans(context, SUITES)
        self.plans = {plan.run_id: plan for plan in all_plans}
        self.ordered_plans = {
            suite: [plan for plan in all_plans if plan.suite == suite]
            for suite in SUITES
        }

    @staticmethod
    def _is_within(path: Path, root: Path) -> bool:
        try:
            path.resolve().relative_to(root.resolve())
            return True
        except ValueError:
            return False

    def _validate_output_isolation(self) -> None:
        """Keep evaluator output outside every model-visible fixture tree."""

        for unsafe_root in UNSAFE_SYSTEM_TEMP_ROOTS:
            if self._is_within(self.options.temp_root, unsafe_root):
                raise MatrixError(
                    "fresh-fixture temp root must stay outside broad system temp roots "
                    f"whose platform permission is writable: {self.options.temp_root}"
                )

        fixture_tree = self.context.freeze.get("inputs", {}).get("fixture_tree")
        fixture_root: Path | None = None
        if isinstance(fixture_tree, dict) and isinstance(fixture_tree.get("path"), str):
            fixture_root = safe_repository_path(
                self.context.candidate_repo,
                fixture_tree["path"],
                "fixture tree",
            )
        protected = [self.context.trigger_fixture_path]
        if fixture_root is not None:
            protected.append(fixture_root)
        for root in protected:
            if self._is_within(self.results_root, root) or self._is_within(
                root, self.results_root
            ):
                raise MatrixError(
                    "results root must neither contain nor be contained by agent fixture "
                    f"workspaces: {self.results_root}"
                )
            if self._is_within(self.execution_manifest_path, root):
                raise MatrixError(
                    "execution manifest must stay outside agent fixture workspaces: "
                    f"{self.execution_manifest_path}"
                )
        repository_roots = [self.context.candidate_repo]
        if self.options.superpowers_repo is not None:
            repository_roots.append(self.options.superpowers_repo)
        sensitive_paths = [
            *repository_roots,
            *protected,
            self.options.auth_file,
            self.results_root,
            self.execution_manifest_path,
        ]
        for path in sensitive_paths:
            for unsafe_root in UNSAFE_SYSTEM_TEMP_ROOTS:
                if self._is_within(path, unsafe_root):
                    raise MatrixError(
                        "evaluator, source, auth, and result paths must stay outside broad "
                        f"system temp roots: {path}"
                    )
        for root in [*repository_roots, *protected]:
            if self._is_within(self.options.temp_root, root) or self._is_within(
                root, self.options.temp_root
            ):
                raise MatrixError(
                    "fresh-fixture temp root must not contain or be contained by a "
                    f"candidate, baseline, or frozen fixture tree: {self.options.temp_root}"
                )
        if self._is_within(self.results_root, self.options.temp_root) or self._is_within(
            self.options.temp_root, self.results_root
        ):
            raise MatrixError(
                "results root and fresh-fixture temp root must not contain one another"
            )
        if self._is_within(self.execution_manifest_path, self.options.temp_root):
            raise MatrixError(
                "execution manifest must stay outside the fresh-fixture temp root"
            )

    @contextmanager
    def _exclusive_lock(self) -> Iterable[None]:
        """Prevent two runner processes from consuming the same next order slot."""

        self.results_root.mkdir(parents=True, exist_ok=True)
        lock_path = self.results_root / LOCK_NAME
        try:
            stream = lock_path.open("a+b")
        except OSError as exc:
            raise MatrixError(f"cannot open matrix lock {lock_path}: {exc}") from exc
        try:
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise MatrixError(
                    f"another matrix runner already holds {lock_path}; concurrency is forbidden"
                ) from exc
            yield
        finally:
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            finally:
                stream.close()

    def _new_progress(self) -> dict[str, Any]:
        now = utc_now()
        cells: list[dict[str, Any]] = []
        for suite in SUITES:
            for plan in self.ordered_plans[suite]:
                cells.append(
                    {
                        "suite": plan.suite,
                        "run_id": plan.run_id,
                        "order_index": plan.order_index,
                        "case_id": plan.case_id,
                        "arm": plan.arm,
                        "replicate": plan.replicate,
                        "matched_set_id": plan.matched_set_id,
                        "state": "pending",
                        "attempts": [],
                        "success_attempt": None,
                    }
                )
        return {
            "schema_version": SCHEMA_VERSION,
            "freeze_id": self.context.freeze["freeze_id"],
            "protocol_id": self.context.freeze["protocol_id"],
            "run_order_sha256": self.context.run_order_sha256,
            "harness_fingerprint_sha256": self.context.harness_fingerprint_sha256,
            "serial_execution": True,
            "created_at": now,
            "updated_at": now,
            "cells": cells,
        }

    def _save_progress(self, progress: dict[str, Any]) -> None:
        progress["updated_at"] = utc_now()
        try:
            evidence_privacy.assert_no_sensitive_content(rendered_json(progress))
        except evidence_privacy.ProjectionError as exc:
            raise MatrixError(f"matrix progress is not privacy-safe: {exc}") from exc
        atomic_write_json(self.progress_path, progress)

    def _progress_cells(self, progress: dict[str, Any]) -> dict[str, dict[str, Any]]:
        cells = progress.get("cells")
        if not isinstance(cells, list):
            raise MatrixError("progress manifest has no cells array")
        expected_order = [
            plan.run_id for suite in SUITES for plan in self.ordered_plans[suite]
        ]
        actual_order = [cell.get("run_id") if isinstance(cell, dict) else None for cell in cells]
        if actual_order != expected_order:
            raise MatrixError("progress cells are missing, added, or reordered")
        mapped: dict[str, dict[str, Any]] = {}
        for cell in cells:
            if not isinstance(cell, dict) or not isinstance(cell.get("run_id"), str):
                raise MatrixError("progress manifest contains a malformed cell")
            if cell["run_id"] in mapped:
                raise MatrixError(f"progress repeats run_id {cell['run_id']!r}")
            mapped[cell["run_id"]] = cell
        if set(mapped) != set(self.plans):
            raise MatrixError("progress cells differ from the frozen 216-cell matrix")
        return mapped

    def _validate_progress_identity(self, progress: dict[str, Any]) -> dict[str, dict[str, Any]]:
        expected = {
            "schema_version": SCHEMA_VERSION,
            "freeze_id": self.context.freeze["freeze_id"],
            "protocol_id": self.context.freeze["protocol_id"],
            "run_order_sha256": self.context.run_order_sha256,
            "harness_fingerprint_sha256": self.context.harness_fingerprint_sha256,
            "serial_execution": True,
        }
        for key, wanted in expected.items():
            if progress.get(key) != wanted:
                raise MatrixError(
                    f"progress {key}={progress.get(key)!r} does not match {wanted!r}"
                )
        mapped = self._progress_cells(progress)
        for run_id, plan in self.plans.items():
            cell = mapped[run_id]
            static = {
                "suite": plan.suite,
                "run_id": plan.run_id,
                "order_index": plan.order_index,
                "case_id": plan.case_id,
                "arm": plan.arm,
                "replicate": plan.replicate,
                "matched_set_id": plan.matched_set_id,
            }
            for key, wanted in static.items():
                if cell.get(key) != wanted:
                    raise MatrixError(
                        f"progress cell {run_id!r} binds {key}={cell.get(key)!r}, "
                        f"not {wanted!r}"
                    )
            if cell.get("state") not in {
                "pending",
                "running",
                "succeeded",
                "exhausted",
                "blocked",
            }:
                raise MatrixError(f"progress cell {run_id!r} has invalid state")
            if not isinstance(cell.get("attempts"), list):
                raise MatrixError(f"progress cell {run_id!r} has invalid attempts")
        return mapped

    def _load_or_create_progress(self) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        if self.progress_path.exists():
            try:
                evidence_privacy.assert_no_sensitive_content(
                    self.progress_path.read_bytes()
                )
            except (OSError, evidence_privacy.ProjectionError) as exc:
                raise MatrixError(f"matrix progress is not privacy-safe: {exc}") from exc
            progress = load_object(self.progress_path, "matrix progress")
        else:
            self.results_root.mkdir(parents=True, exist_ok=True)
            unexpected = [
                path for path in self.results_root.iterdir() if path.name != LOCK_NAME
            ]
            if unexpected:
                raise MatrixError(
                    f"results root is non-empty but has no {PROGRESS_NAME}: {self.results_root}"
                )
            progress = self._new_progress()
            self._save_progress(progress)
        cells = self._validate_progress_identity(progress)
        self._adopt_orphan_attempt_directories(progress, cells)
        self._recover_and_validate_attempts(progress, cells)
        self._validate_prefix_order(cells)
        if self.execution_manifest_path.exists():
            if not all(cell.get("state") == "succeeded" for cell in cells.values()):
                raise MatrixError(
                    "execution manifest exists before the 216-cell matrix is complete"
                )
            self._verify_execution_manifest(progress, cells)
        return progress, cells

    def _adopt_orphan_attempt_directories(
        self, progress: dict[str, Any], cells: dict[str, dict[str, Any]]
    ) -> None:
        """Recover a Ctrl-C between attempt-directory creation and progress replace."""

        changed = False
        for suite in SUITES:
            suite_root = self.results_root / suite
            if not suite_root.exists():
                continue
            expected_cell_names = {
                cell_directory_name(plan): plan for plan in self.ordered_plans[suite]
            }
            for child in suite_root.iterdir():
                if (
                    child.name not in expected_cell_names
                    or not child.is_dir()
                    or child.is_symlink()
                ):
                    raise MatrixError(f"unexpected path in {suite} results: {child}")
            for name, plan in expected_cell_names.items():
                attempt_root = suite_root / name / "attempts"
                if not attempt_root.exists():
                    continue
                if not attempt_root.is_dir() or attempt_root.is_symlink():
                    raise MatrixError(f"attempt root is not a directory: {attempt_root}")
                numbers: list[int] = []
                for path in attempt_root.iterdir():
                    if not path.is_dir() or path.is_symlink() or not path.name.isdigit():
                        raise MatrixError(f"unexpected path in attempt root: {path}")
                    numbers.append(int(path.name))
                numbers.sort()
                if numbers != list(range(1, len(numbers) + 1)):
                    raise MatrixError(f"attempt directories are not contiguous: {attempt_root}")
                attempts = cells[plan.run_id]["attempts"]
                if len(numbers) < len(attempts):
                    # The detailed validator below reports the exact missing path.
                    continue
                for attempt_number in range(len(attempts) + 1, len(numbers) + 1):
                    attempt_dir = attempt_root / f"{attempt_number:03d}"
                    attempts.append(
                        {
                            "attempt": attempt_number,
                            "path": attempt_dir.relative_to(self.results_root).as_posix(),
                            "status": "running",
                            "attempt_manifest": None,
                            "attempt_manifest_sha256": None,
                            "exit_code": None,
                            "reason": None,
                        }
                    )
                    cells[plan.run_id]["state"] = "running"
                    changed = True
        if changed:
            self._save_progress(progress)

    def _attempt_dir(self, plan: CellPlan, attempt_number: int) -> Path:
        return (
            self.results_root
            / plan.suite
            / cell_directory_name(plan)
            / "attempts"
            / f"{attempt_number:03d}"
        )

    def _recover_running_attempt(
        self, plan: CellPlan, attempt_number: int, attempt_dir: Path
    ) -> tuple[Path, str, dict[str, Any]]:
        privacy_manifest = attempt_dir / ATTEMPT_PRIVACY_MANIFEST_NAME
        pending_path = attempt_dir / ATTEMPT_PRIVACY_PENDING_NAME
        projection = attempt_path_projection(
            attempt_dir=attempt_dir,
            context=self.context,
            options=self.options,
        )
        privacy_temps = _privacy_transaction_temps(attempt_dir)
        if pending_path.is_file() and not pending_path.is_symlink():
            try:
                resume_pending_attempt_privacy(
                    attempt_dir=attempt_dir,
                    projection=projection,
                )
            except MatrixError:
                abort_incomplete_attempt_privacy(
                    attempt_dir=attempt_dir,
                    projection=projection,
                )
        elif pending_path.exists() or pending_path.is_symlink():
            abort_incomplete_attempt_privacy(
                attempt_dir=attempt_dir,
                projection=projection,
            )
        elif privacy_temps:
            # No linked journal means no projection mutation could have begun.
            # Remove orphan transaction scratch, project the original bytes,
            # and still retry because the running attempt was never committed.
            for temporary in privacy_temps:
                if temporary.is_symlink() or not temporary.is_dir():
                    temporary.unlink(missing_ok=True)
                else:
                    shutil.rmtree(temporary)
            project_attempt_evidence(
                attempt_dir=attempt_dir,
                context=self.context,
                options=self.options,
            )
        elif privacy_manifest.is_file():
            validate_attempt_privacy(attempt_dir)
        else:
            # With no pending journal, the two-phase contract guarantees that
            # no retained byte was mutated.  A fresh projection is safe.
            project_attempt_evidence(
                attempt_dir=attempt_dir,
                context=self.context,
                options=self.options,
            )
        exit_path = attempt_dir / EXIT_RECORD_NAME
        if exit_path.is_file() and not exit_path.is_symlink():
            exit_record = load_object(exit_path, "recovered process exit")
            if set(exit_record) != {
                "schema_version",
                "stage",
                "exit_code",
                "interrupted",
                "recorded_at",
            }:
                raise MatrixError("recovered process exit fields drifted")
            stage = exit_record.get("stage")
            exit_code = exit_record.get("exit_code")
            interrupted = exit_record.get("interrupted")
            if stage not in {"materialize", "driver"}:
                raise MatrixError("recovered process exit has an invalid stage")
            if (
                not isinstance(exit_code, int)
                or isinstance(exit_code, bool)
                or not isinstance(interrupted, bool)
                or not isinstance(exit_record.get("recorded_at"), str)
            ):
                raise MatrixError("recovered process exit has invalid values")
            outcome = self._classify_existing_attempt(
                plan,
                attempt_dir,
                attempt_number=attempt_number,
                stage=stage,
                exit_code=exit_code,
                interrupted=interrupted,
            )
        elif exit_path.exists() or exit_path.is_symlink():
            raise MatrixError("recovered process exit is not a regular file")
        else:
            structured_path = self._structured_manifest_path(plan, attempt_dir)
            exposure = load_model_exposure_marker(
                plan,
                attempt_dir,
                attempt_number=attempt_number,
            )
            outcome = AttemptOutcome(
                status="fatal" if exposure is not None else "interrupted",
                reason=(
                    "runner stopped after the durable model-exposure boundary "
                    "but before recording a process exit; the cell is consumed"
                    if exposure is not None
                    else "runner stopped before model exposure and before the "
                    "attempt was committed to progress"
                ),
                stage="unknown",
                exit_code=130,
                interrupted=True,
                structured_manifest=(
                    structured_path if structured_path.is_file() else None
                ),
            )
        outcome = self._privacy_safe_outcome(outcome, attempt_dir=attempt_dir)
        path, digest = write_attempt_manifest(
            attempt_dir=attempt_dir,
            plan=plan,
            context=self.context,
            attempt_number=attempt_number,
            outcome=outcome,
        )
        return path, digest, load_object(path, "recovered attempt manifest")

    def _recover_and_validate_attempts(
        self, progress: dict[str, Any], cells: dict[str, dict[str, Any]]
    ) -> None:
        changed = False
        for run_id, cell in cells.items():
            plan = self.plans[run_id]
            attempts = cell["attempts"]
            success_numbers: list[int] = []
            for expected_number, attempt in enumerate(attempts, start=1):
                if not isinstance(attempt, dict) or attempt.get("attempt") != expected_number:
                    raise MatrixError(f"progress attempts for {run_id!r} are not contiguous")
                relative = attempt.get("path")
                if not isinstance(relative, str):
                    raise MatrixError(f"progress attempt path for {run_id!r} is invalid")
                attempt_dir = safe_repository_path(
                    self.results_root, relative, "attempt directory"
                )
                if not attempt_dir.is_dir():
                    raise MatrixError(f"recorded attempt directory is missing: {attempt_dir}")
                if attempt.get("status") == "running":
                    existing_manifest = attempt_dir / ATTEMPT_MANIFEST_NAME
                    if existing_manifest.is_file():
                        manifest_hash = sha256_file(existing_manifest)
                        manifest = validate_attempt_manifest(
                            attempt_dir=attempt_dir,
                            manifest_path=existing_manifest,
                            manifest_sha256=manifest_hash,
                            plan=plan,
                            context=self.context,
                            attempt_number=expected_number,
                        )
                        path = existing_manifest
                        digest = manifest_hash
                    else:
                        path, digest, manifest = self._recover_running_attempt(
                            plan, expected_number, attempt_dir
                        )
                    attempt.update(
                        {
                            "status": manifest["status"],
                            "attempt_manifest": path.relative_to(
                                self.results_root
                            ).as_posix(),
                            "attempt_manifest_sha256": digest,
                            "exit_code": manifest["exit_code"],
                            "reason": manifest["reason"],
                        }
                    )
                    changed = True
                else:
                    manifest_relative = attempt.get("attempt_manifest")
                    manifest_hash = attempt.get("attempt_manifest_sha256")
                    if not isinstance(manifest_relative, str) or not isinstance(
                        manifest_hash, str
                    ):
                        raise MatrixError(f"recorded attempt manifest for {run_id!r} is invalid")
                    manifest_path = safe_repository_path(
                        self.results_root, manifest_relative, "attempt manifest"
                    )
                    manifest = validate_attempt_manifest(
                        attempt_dir=attempt_dir,
                        manifest_path=manifest_path,
                        manifest_sha256=manifest_hash,
                        plan=plan,
                        context=self.context,
                        attempt_number=expected_number,
                    )
                    if attempt.get("status") != manifest.get("status"):
                        raise MatrixError(f"progress and attempt status disagree for {run_id!r}")
                if manifest.get("status") == "success":
                    success_numbers.append(expected_number)
            if len(success_numbers) > 1:
                raise MatrixError(f"progress contains multiple successful attempts for {run_id!r}")
            if success_numbers:
                success = success_numbers[0]
                if cell.get("success_attempt") != success or cell.get("state") != "succeeded":
                    cell["success_attempt"] = success
                    cell["state"] = "succeeded"
                    changed = True
                if len(attempts) != success:
                    raise MatrixError(f"progress contains attempts after success for {run_id!r}")
            elif cell.get("success_attempt") is not None or cell.get("state") == "succeeded":
                raise MatrixError(f"progress claims success without a valid artifact for {run_id!r}")
            elif attempts:
                final_status = manifest.get("status")
                desired_state = "blocked" if final_status == "fatal" else "pending"
                if cell.get("state") == "running" or (
                    final_status == "fatal" and cell.get("state") != "blocked"
                ):
                    cell["state"] = desired_state
                    changed = True
        if changed:
            self._save_progress(progress)

    def _validate_attempts_read_only(
        self, cells: dict[str, dict[str, Any]]
    ) -> None:
        """Validate a completed history without recovering or writing anything."""

        allowed_root_names = {PROGRESS_NAME, LOCK_NAME, "core", "trigger"}
        if self.execution_manifest_path.parent.resolve() == self.results_root:
            allowed_root_names.add(self.execution_manifest_path.name)
        for path in self.results_root.iterdir():
            if path.name not in allowed_root_names:
                raise MatrixError(f"unexpected path in sealed results root: {path}")

        for suite in SUITES:
            suite_root = self.results_root / suite
            if not suite_root.is_dir() or suite_root.is_symlink():
                raise MatrixError(f"sealed results omit suite directory: {suite_root}")
            expected_names = {
                cell_directory_name(plan): plan for plan in self.ordered_plans[suite]
            }
            actual_names = {path.name for path in suite_root.iterdir() if path.is_dir()}
            if actual_names != set(expected_names) or any(
                not path.is_dir() or path.is_symlink() for path in suite_root.iterdir()
            ):
                raise MatrixError(f"sealed {suite} cell directories differ from frozen order")

            for name, plan in expected_names.items():
                cell = cells[plan.run_id]
                attempts = cell["attempts"]
                success_attempt = cell.get("success_attempt")
                if (
                    not isinstance(success_attempt, int)
                    or isinstance(success_attempt, bool)
                    or len(attempts) != success_attempt
                ):
                    raise MatrixError(
                        f"sealed history contains attempts after success for {plan.run_id}"
                    )
                attempt_root = suite_root / name / "attempts"
                if not attempt_root.is_dir() or attempt_root.is_symlink():
                    raise MatrixError(f"sealed attempt root is missing: {attempt_root}")
                expected_attempt_names = {
                    f"{number:03d}" for number in range(1, len(attempts) + 1)
                }
                actual_attempt_names = {
                    path.name for path in attempt_root.iterdir() if path.is_dir()
                }
                if actual_attempt_names != expected_attempt_names or any(
                    not path.is_dir() or path.is_symlink()
                    for path in attempt_root.iterdir()
                ):
                    raise MatrixError(
                        f"sealed attempt directories differ from progress: {attempt_root}"
                    )

                successes: list[int] = []
                for attempt_number, attempt in enumerate(attempts, start=1):
                    if not isinstance(attempt, dict) or attempt.get("attempt") != attempt_number:
                        raise MatrixError(f"attempt order drifted for {plan.run_id}")
                    if attempt.get("status") == "running":
                        raise MatrixError(f"sealed history contains a running attempt: {plan.run_id}")
                    relative_dir = attempt.get("path")
                    manifest_relative = attempt.get("attempt_manifest")
                    manifest_hash = attempt.get("attempt_manifest_sha256")
                    if not all(
                        isinstance(value, str)
                        for value in (relative_dir, manifest_relative, manifest_hash)
                    ):
                        raise MatrixError(f"sealed attempt binding is malformed: {plan.run_id}")
                    attempt_dir = safe_repository_path(
                        self.results_root, relative_dir, "attempt directory"
                    )
                    expected_dir = attempt_root / f"{attempt_number:03d}"
                    if attempt_dir != expected_dir.resolve():
                        raise MatrixError(f"attempt path was substituted for {plan.run_id}")
                    manifest_path = safe_repository_path(
                        self.results_root, manifest_relative, "attempt manifest"
                    )
                    manifest = validate_attempt_manifest(
                        attempt_dir=attempt_dir,
                        manifest_path=manifest_path,
                        manifest_sha256=manifest_hash,
                        plan=plan,
                        context=self.context,
                        attempt_number=attempt_number,
                    )
                    for key in ("status", "exit_code", "reason"):
                        if attempt.get(key) != manifest.get(key):
                            raise MatrixError(
                                f"progress and attempt manifest disagree on {key} for {plan.run_id}"
                            )
                    if manifest["status"] == "success":
                        successes.append(attempt_number)
                if successes != [success_attempt]:
                    raise MatrixError(f"sealed success_attempt is invalid for {plan.run_id}")
                if cell.get("state") != "succeeded":
                    raise MatrixError(f"sealed cell is not succeeded: {plan.run_id}")

    def _validate_prefix_order(self, cells: dict[str, dict[str, Any]]) -> None:
        for suite in SUITES:
            encountered_incomplete = False
            first_incomplete: CellPlan | None = None
            for plan in self.ordered_plans[suite]:
                cell = cells[plan.run_id]
                succeeded = cell["state"] == "succeeded"
                if encountered_incomplete and succeeded:
                    raise MatrixError(
                        f"progress skips an earlier {suite} cell before {plan.run_id}"
                    )
                if encountered_incomplete and cell["attempts"]:
                    assert first_incomplete is not None
                    raise MatrixError(
                        f"progress started {plan.run_id} before completing earlier cell "
                        f"{first_incomplete.run_id} in matched set "
                        f"{first_incomplete.matched_set_id!r}"
                    )
                if not succeeded:
                    if not encountered_incomplete:
                        first_incomplete = plan
                    encountered_incomplete = True

    def _recorded_path(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.context.candidate_repo).as_posix()
        except ValueError:
            return str(path.resolve())

    def _execution_cells(
        self, cells: dict[str, dict[str, Any]]
    ) -> list[dict[str, Any]]:
        sealed_cells: list[dict[str, Any]] = []
        for suite in SUITES:
            for plan in self.ordered_plans[suite]:
                progress_cell = cells[plan.run_id]
                if progress_cell.get("state") != "succeeded" or not isinstance(
                    progress_cell.get("success_attempt"), int
                ):
                    raise MatrixError(
                        "cannot seal execution before all 216 frozen cells succeed; "
                        f"first incomplete cell is {plan.run_id}"
                    )
                sealed_attempts: list[dict[str, Any]] = []
                attempts = progress_cell["attempts"]
                for attempt_number, attempt in enumerate(attempts, start=1):
                    relative_dir = attempt.get("path")
                    manifest_relative = attempt.get("attempt_manifest")
                    manifest_hash = attempt.get("attempt_manifest_sha256")
                    if not all(
                        isinstance(value, str)
                        for value in (relative_dir, manifest_relative, manifest_hash)
                    ):
                        raise MatrixError(
                            f"cannot seal malformed attempt {attempt_number} for {plan.run_id}"
                        )
                    attempt_dir = safe_repository_path(
                        self.results_root, relative_dir, "attempt directory"
                    )
                    manifest_path = safe_repository_path(
                        self.results_root, manifest_relative, "attempt manifest"
                    )
                    attempt_manifest = validate_attempt_manifest(
                        attempt_dir=attempt_dir,
                        manifest_path=manifest_path,
                        manifest_sha256=manifest_hash,
                        plan=plan,
                        context=self.context,
                        attempt_number=attempt_number,
                    )
                    sealed_attempts.append(
                        {
                            "attempt": attempt_number,
                            "path": relative_dir,
                            "status": attempt_manifest["status"],
                            "exit_code": attempt_manifest["exit_code"],
                            "reason": attempt_manifest["reason"],
                            "attempt_manifest": manifest_relative,
                            "attempt_manifest_sha256": manifest_hash,
                            "file_count": len(attempt_manifest["files"]),
                            "file_merkle_sha256": file_merkle_sha256(
                                attempt_manifest["files"]
                            ),
                            "structured_manifest": attempt_manifest[
                                "structured_manifest"
                            ],
                        }
                    )
                success_attempt = progress_cell["success_attempt"]
                if not 1 <= success_attempt <= len(sealed_attempts):
                    raise MatrixError(f"invalid success_attempt for {plan.run_id}")
                if len(sealed_attempts) != success_attempt:
                    raise MatrixError(
                        f"cannot seal attempts after success for {plan.run_id}"
                    )
                if sealed_attempts[success_attempt - 1]["status"] != "success":
                    raise MatrixError(
                        f"success_attempt for {plan.run_id} does not select a successful attempt"
                    )
                sealed_cells.append(
                    {
                        "suite": plan.suite,
                        "run_id": plan.run_id,
                        "order_index": plan.order_index,
                        "case_id": plan.case_id,
                        "arm": plan.arm,
                        "replicate": plan.replicate,
                        "matched_set_id": plan.matched_set_id,
                        "success_attempt": success_attempt,
                        "attempts": sealed_attempts,
                    }
                )
        if len(sealed_cells) != 216:
            raise MatrixError("execution seal must contain exactly 216 frozen cells")
        return sealed_cells

    def _build_execution_manifest(
        self,
        *,
        progress: dict[str, Any],
        cells: dict[str, dict[str, Any]],
        sealed_at: str,
    ) -> dict[str, Any]:
        sealed_cells = self._execution_cells(cells)
        try:
            progress_bytes = self.progress_path.read_bytes()
        except OSError as exc:
            raise MatrixError(f"cannot read final progress bytes: {exc}") from exc
        if progress_bytes != rendered_json(progress):
            raise MatrixError("final progress is not in the runner's canonical JSON form")
        progress_hash = sha256_file(self.progress_path)
        root_material = {
            "freeze_id": self.context.freeze["freeze_id"],
            "run_order_sha256": self.context.run_order_sha256,
            "harness_fingerprint_sha256": self.context.harness_fingerprint_sha256,
            "progress_sha256": progress_hash,
            "cells": sealed_cells,
            "sealed_at": sealed_at,
        }
        return {
            "schema_version": SCHEMA_VERSION,
            "kind": "aimwright-scored-execution-v1",
            "freeze_id": self.context.freeze["freeze_id"],
            "protocol_id": self.context.freeze["protocol_id"],
            "run_order_sha256": self.context.run_order_sha256,
            "harness_fingerprint_sha256": self.context.harness_fingerprint_sha256,
            "serial_execution": True,
            "results_root": self._recorded_path(self.results_root),
            "progress": {
                "path": self._recorded_path(self.progress_path),
                "sha256": progress_hash,
            },
            "matrices": {"core_cells": 108, "trigger_cells": 108, "total_cells": 216},
            "cells": sealed_cells,
            "execution_root_sha256": sha256_bytes(canonical_json(root_material)),
            "sealed_at": sealed_at,
        }

    def _verify_execution_manifest(
        self,
        progress: dict[str, Any],
        cells: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        if not self.execution_manifest_path.is_file():
            raise MatrixError(
                f"execution manifest is unavailable: {self.execution_manifest_path}"
            )
        sealed = load_object(self.execution_manifest_path, "execution manifest")
        sealed_at = sealed.get("sealed_at")
        if not isinstance(sealed_at, str) or not sealed_at.endswith("Z"):
            raise MatrixError("execution manifest sealed_at is not an RFC 3339 UTC timestamp")
        try:
            parsed = datetime.fromisoformat(sealed_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise MatrixError(
                "execution manifest sealed_at is not an RFC 3339 UTC timestamp"
            ) from exc
        if parsed.utcoffset() != timezone.utc.utcoffset(parsed):
            raise MatrixError("execution manifest sealed_at must use UTC")
        expected = self._build_execution_manifest(
            progress=progress, cells=cells, sealed_at=sealed_at
        )
        if sealed != expected:
            raise MatrixError(
                "execution manifest differs from progress or attempt bytes; refusing "
                "deleted, substituted, or reordered history"
            )
        return sealed

    def _finalize_or_verify_execution_manifest(
        self,
        progress: dict[str, Any],
        cells: dict[str, dict[str, Any]],
    ) -> None:
        complete = all(cell.get("state") == "succeeded" for cell in cells.values())
        if not complete:
            if self.execution_manifest_path.exists():
                raise MatrixError(
                    "execution manifest exists before the 216-cell matrix is complete"
                )
            return
        if self.execution_manifest_path.exists():
            self._verify_execution_manifest(progress, cells)
            return
        manifest = self._build_execution_manifest(
            progress=progress, cells=cells, sealed_at=utc_now()
        )
        atomic_create_json(self.execution_manifest_path, manifest)

    def finalize(self) -> Path:
        with self._exclusive_lock():
            progress, cells = self._load_or_create_progress()
            self._finalize_or_verify_execution_manifest(progress, cells)
            if not self.execution_manifest_path.is_file():
                raise MatrixError("execution matrix is incomplete; no seal was created")
            return self.execution_manifest_path

    def verify(self) -> Path:
        with self._exclusive_lock():
            progress, cells = self._load_or_create_progress()
            self._verify_execution_manifest(progress, cells)
            return self.execution_manifest_path

    def _run_process(
        self, argv: Sequence[str], stdout_path: Path, stderr_path: Path
    ) -> ProcessResult:
        stdout_path.parent.mkdir(parents=True, exist_ok=True)
        with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
            try:
                process = subprocess.Popen(
                    list(argv),
                    stdin=subprocess.DEVNULL,
                    stdout=stdout,
                    stderr=stderr,
                    start_new_session=True,
                )
            except OSError as exc:
                stderr.write(f"cannot execute {list(argv)!r}: {exc}\n".encode("utf-8"))
                return ProcessResult(127)
            try:
                return ProcessResult(process.wait())
            except KeyboardInterrupt:
                try:
                    os.killpg(process.pid, signal.SIGINT)
                except (OSError, ProcessLookupError):
                    process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except (OSError, ProcessLookupError):
                        process.kill()
                    process.wait()
                return ProcessResult(130, interrupted=True)

    def _write_exit_record(
        self, attempt_dir: Path, *, stage: str, result: ProcessResult
    ) -> None:
        atomic_write_json(
            attempt_dir / EXIT_RECORD_NAME,
            {
                "schema_version": SCHEMA_VERSION,
                "stage": stage,
                "exit_code": result.returncode,
                "interrupted": result.interrupted,
                "recorded_at": utc_now(),
            },
        )

    def _structured_manifest_path(self, plan: CellPlan, attempt_dir: Path) -> Path:
        artifact_dir = attempt_dir / "artifacts"
        if plan.suite == "trigger":
            return artifact_dir / "trigger-run.json"
        return artifact_dir / (
            f"{plan.case_id}--{plan.arm}--r{plan.replicate}.core-run.json"
        )

    def _classify_existing_attempt(
        self,
        plan: CellPlan,
        attempt_dir: Path,
        *,
        attempt_number: int,
        stage: str,
        exit_code: int,
        interrupted: bool,
    ) -> AttemptOutcome:
        structured = self._structured_manifest_path(plan, attempt_dir)
        exposure = load_model_exposure_marker(
            plan,
            attempt_dir,
            attempt_number=attempt_number,
        )
        if interrupted:
            if exposure is not None:
                return AttemptOutcome(
                    "fatal",
                    "attempt was interrupted after the durable model-exposure "
                    "boundary and must occupy the cell without retry",
                    stage,
                    exit_code,
                    True,
                    structured if structured.is_file() else None,
                )
            return AttemptOutcome(
                "interrupted",
                f"{stage} was interrupted",
                stage,
                exit_code,
                True,
                structured if structured.is_file() else None,
            )
        if stage != "driver":
            return AttemptOutcome(
                "fatal",
                f"{stage} exited with status {exit_code}",
                stage,
                exit_code,
                False,
                structured if structured.is_file() else None,
            )
        if exit_code != 0:
            if exposure is not None:
                return AttemptOutcome(
                    "fatal",
                    "single-cell driver failed after the durable model-exposure "
                    f"boundary (status {exit_code}) and cannot be retried",
                    stage,
                    exit_code,
                    False,
                    structured if structured.is_file() else None,
                )
            if plan.suite == "trigger":
                contamination_path = (
                    attempt_dir / "artifacts" / TRIGGER_CONTAMINATION_NAME
                )
                if contamination_path.is_file():
                    try:
                        contamination = load_object(
                            contamination_path, "trigger contamination record"
                        )
                    except MatrixError:
                        contamination = {}
                    if contamination == {
                        "schema_version": SCHEMA_VERSION,
                        "driver_status": "invalid-contamination",
                        "failure_class": "trigger-harness-isolation",
                    }:
                        return AttemptOutcome(
                            "retryable-invalid",
                            "trigger driver explicitly classified harness isolation contamination",
                            stage,
                            exit_code,
                            False,
                            None,
                        )

            # Trigger records explicitly distinguish a structurally invalid run
            # from a valid route miss.  Only the former may reuse this slot.
            if plan.suite == "trigger" and structured.is_file():
                try:
                    record = load_object(structured, "trigger structured manifest")
                except MatrixError:
                    record = {}
                invalid_reason = _nested(record, "scoring", "invalid_reason")
                if (
                    _nested(record, "scoring", "run_valid") is False
                    and isinstance(invalid_reason, str)
                    and invalid_reason
                ):
                    if _nested(record, "process", "stdout_has_turn_started") is True:
                        exposure = "after turn.started"
                    elif _nested(record, "observation", "injection_events"):
                        exposure = "after plugin injection"
                    else:
                        exposure = "after the scored model process was launched"
                    return AttemptOutcome(
                        "fatal",
                        f"trigger failure occurred {exposure} and must occupy "
                        "the cell without retry",
                        stage,
                        exit_code,
                        False,
                        structured,
                    )

            # Core behavior violations must occupy their scored cell.  A
            # non-zero core run is retryable only when the driver uses this
            # exact, explicit harness-contamination classification.  The old
            # catch-all ``contaminated`` value is intentionally not accepted.
            if plan.suite == "core":
                legacy = attempt_dir / "artifacts" / "run.json"
                if legacy.is_file():
                    try:
                        legacy_record = load_object(legacy, "core driver status")
                    except MatrixError:
                        legacy_record = {}
                    if (
                        legacy_record.get("driver_status") == "invalid-contamination"
                        and legacy_record.get("failure_phase") == "pre-model-exposure"
                        and legacy_record.get("model_turn_requested") is False
                    ):
                        return AttemptOutcome(
                            "retryable-invalid",
                            "core driver explicitly classified invalid-contamination",
                            stage,
                            exit_code,
                            False,
                            structured if structured.is_file() else None,
                        )
                    if (
                        legacy_record.get("driver_status") == "invalid-contamination"
                        and (
                            legacy_record.get("failure_phase") == "post-model-exposure"
                            or legacy_record.get("model_turn_requested") is True
                        )
                    ):
                        return AttemptOutcome(
                            "fatal",
                            "core failure occurred after a model turn was requested "
                            "and must occupy the cell without retry",
                            stage,
                            exit_code,
                            False,
                            structured if structured.is_file() else None,
                        )
            return AttemptOutcome(
                "fatal",
                "single-cell driver failed without an explicit retryable "
                f"invalid-contamination record (status {exit_code})",
                stage,
                exit_code,
                False,
                structured if structured.is_file() else None,
            )
        if not structured.is_file():
            return AttemptOutcome(
                "fatal",
                "single-cell driver exited zero without its structured manifest",
                stage,
                exit_code,
                False,
                None,
            )
        if exposure is None:
            return AttemptOutcome(
                "fatal",
                "single-cell driver exited zero without a durable model-exposure marker",
                stage,
                exit_code,
                False,
                structured,
            )
        try:
            validate_structured_manifest(plan, self.context, structured)
        except MatrixError as exc:
            return AttemptOutcome(
                "fatal", str(exc), stage, exit_code, False, structured
            )
        if plan.suite == "core":
            legacy_path = attempt_dir / "artifacts" / "run.json"
            try:
                driver_status = load_object(
                    legacy_path, "core driver status"
                ).get("driver_status")
            except MatrixError as exc:
                return AttemptOutcome("fatal", str(exc), stage, exit_code, False, structured)
            if driver_status not in {
                "captured",
                "captured-with-behavior-violations",
            }:
                return AttemptOutcome(
                    "fatal",
                    f"core exit-zero record has invalid driver_status {driver_status!r}",
                    stage,
                    exit_code,
                    False,
                    structured,
                )
        return AttemptOutcome("success", None, stage, exit_code, False, structured)

    def _privacy_safe_outcome(
        self,
        outcome: AttemptOutcome,
        *,
        attempt_dir: Path,
        extra_roots: Sequence[Path] = (),
    ) -> AttemptOutcome:
        if outcome.reason is None:
            return outcome
        projection = attempt_path_projection(
            attempt_dir=attempt_dir,
            context=self.context,
            options=self.options,
            extra_roots=extra_roots,
        )
        try:
            reason = projection.project_text(outcome.reason)
        except evidence_privacy.ProjectionError as exc:
            raise MatrixError(f"attempt outcome is not privacy-safe: {exc}") from exc
        return AttemptOutcome(
            status=outcome.status,
            reason=reason,
            stage=outcome.stage,
            exit_code=outcome.exit_code,
            interrupted=outcome.interrupted,
            structured_manifest=outcome.structured_manifest,
        )

    def _execute_attempt(self, plan: CellPlan, attempt_dir: Path) -> AttemptOutcome:
        artifact_dir = attempt_dir / "artifacts"
        projection_extra_roots: tuple[Path, ...] = ()
        if plan.suite == "core":
            self.options.temp_root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(
                prefix="aimwright-matrix-core-", dir=self.options.temp_root
            ) as temporary:
                projection_extra_roots = (Path(temporary),)
                bundle = Path(temporary) / "bundle"
                materialize_argv = [
                    str(self.options.python),
                    str(self.context.harness_paths["core_materializer"]),
                    "--case",
                    plan.case_id,
                    "--output",
                    str(bundle),
                ]
                driver_argv = build_driver_argv(
                    plan,
                    self.context,
                    self.options,
                    artifact_dir=artifact_dir,
                    core_bundle=bundle,
                    attempt_number=int(attempt_dir.name),
                )
                atomic_write_json(
                    attempt_dir / "commands.json",
                    {
                        "schema_version": SCHEMA_VERSION,
                        "materialize": materialize_argv,
                        "driver": driver_argv,
                    },
                )
                result = self.process_runner(
                    materialize_argv,
                    attempt_dir / "materialize.stdout",
                    attempt_dir / "materialize.stderr",
                )
                if result.returncode != 0 or result.interrupted:
                    self._write_exit_record(attempt_dir, stage="materialize", result=result)
                    project_attempt_evidence(
                        attempt_dir=attempt_dir,
                        context=self.context,
                        options=self.options,
                        extra_roots=projection_extra_roots,
                    )
                    outcome = self._classify_existing_attempt(
                        plan,
                        attempt_dir,
                        attempt_number=int(attempt_dir.name),
                        stage="materialize",
                        exit_code=result.returncode,
                        interrupted=result.interrupted,
                    )
                    return self._privacy_safe_outcome(
                        outcome,
                        attempt_dir=attempt_dir,
                        extra_roots=projection_extra_roots,
                    )
                result = self.process_runner(
                    driver_argv,
                    attempt_dir / "driver.stdout",
                    attempt_dir / "driver.stderr",
                )
        else:
            driver_argv = build_driver_argv(
                plan,
                self.context,
                self.options,
                artifact_dir=artifact_dir,
                attempt_number=int(attempt_dir.name),
            )
            atomic_write_json(
                attempt_dir / "commands.json",
                {
                    "schema_version": SCHEMA_VERSION,
                    "materialize": "inside trigger_driver.py",
                    "driver": driver_argv,
                },
            )
            result = self.process_runner(
                driver_argv,
                attempt_dir / "driver.stdout",
                attempt_dir / "driver.stderr",
            )
        self._write_exit_record(attempt_dir, stage="driver", result=result)
        project_attempt_evidence(
            attempt_dir=attempt_dir,
            context=self.context,
            options=self.options,
            extra_roots=projection_extra_roots,
        )
        outcome = self._classify_existing_attempt(
            plan,
            attempt_dir,
            attempt_number=int(attempt_dir.name),
            stage="driver",
            exit_code=result.returncode,
            interrupted=result.interrupted,
        )
        return self._privacy_safe_outcome(
            outcome,
            attempt_dir=attempt_dir,
            extra_roots=projection_extra_roots,
        )

    def run(self, suites: Sequence[str]) -> int:
        with self._exclusive_lock():
            return self._run_locked(suites)

    def _run_locked(self, suites: Sequence[str]) -> int:
        progress, cells = self._load_or_create_progress()
        for suite in suites:
            for plan in self.ordered_plans[suite]:
                cell = cells[plan.run_id]
                if cell["state"] == "succeeded":
                    continue
                attempts = cell["attempts"]
                if attempts and attempts[-1].get("status") == "fatal":
                    print(
                        f"stopped at {plan.run_id}: prior attempt is non-retryable; "
                        "no later cell was started",
                        file=sys.stderr,
                    )
                    return 1
                while len(attempts) < self.max_attempts:
                    attempt_number = len(attempts) + 1
                    attempt_dir = self._attempt_dir(plan, attempt_number)
                    attempt_dir.mkdir(parents=True, exist_ok=False)
                    relative_dir = attempt_dir.relative_to(self.results_root).as_posix()
                    progress_attempt = {
                        "attempt": attempt_number,
                        "path": relative_dir,
                        "status": "running",
                        "attempt_manifest": None,
                        "attempt_manifest_sha256": None,
                        "exit_code": None,
                        "reason": None,
                    }
                    attempts.append(progress_attempt)
                    cell["state"] = "running"
                    self._save_progress(progress)

                    outcome = self._execute_attempt(plan, attempt_dir)
                    manifest_path, manifest_hash = write_attempt_manifest(
                        attempt_dir=attempt_dir,
                        plan=plan,
                        context=self.context,
                        attempt_number=attempt_number,
                        outcome=outcome,
                    )
                    progress_attempt.update(
                        {
                            "status": outcome.status,
                            "attempt_manifest": manifest_path.relative_to(
                                self.results_root
                            ).as_posix(),
                            "attempt_manifest_sha256": manifest_hash,
                            "exit_code": outcome.exit_code,
                            "reason": outcome.reason,
                        }
                    )
                    if outcome.status == "success":
                        cell["state"] = "succeeded"
                        cell["success_attempt"] = attempt_number
                    elif outcome.status == "fatal":
                        cell["state"] = "blocked"
                    else:
                        cell["state"] = "pending"
                    self._save_progress(progress)
                    if outcome.status == "success":
                        print(
                            f"[{suite} {plan.order_index:03d}/108] captured {plan.run_id} "
                            f"on attempt {attempt_number}"
                        )
                        break
                    if outcome.status == "fatal":
                        print(
                            f"stopped at {plan.run_id}: non-retryable attempt "
                            f"{attempt_number}: {outcome.reason}; no later cell was started",
                            file=sys.stderr,
                        )
                        return 1
                    if outcome.interrupted:
                        print(
                            f"interrupted before model exposure at {plan.run_id} "
                            f"attempt {attempt_number}; resume with the same command",
                            file=sys.stderr,
                        )
                        return 130
                    print(
                        f"[{suite} {plan.order_index:03d}/108] invalid attempt "
                        f"{attempt_number}/{self.max_attempts}: {outcome.reason}",
                        file=sys.stderr,
                    )
                if cell["state"] != "succeeded":
                    cell["state"] = "exhausted"
                    self._save_progress(progress)
                    print(
                        f"stopped at {plan.run_id}: {len(attempts)} unsuccessful attempt(s); "
                        "no later cell was started",
                        file=sys.stderr,
                    )
                    return 2
        self._finalize_or_verify_execution_manifest(progress, cells)
        return 0


def _verify_execution_manifest_at_paths(
    *,
    freeze_path: Path,
    run_order_path: Path,
    candidate_repo: Path,
    results_root: Path,
    manifest_path: Path,
) -> dict[str, Any]:
    """Read-only promotion API for the sealed 216-cell execution history.

    This function never creates a lock, recovers an attempt, rewrites progress,
    reads authentication, or verifies the current Codex executable.  It still
    verifies current frozen harness/input bytes plus every recorded attempt.
    """

    context = load_frozen_context(
        freeze_path=freeze_path,
        run_order_path=run_order_path,
        candidate_repo=candidate_repo,
    )
    root = results_root.resolve()
    manifest = manifest_path.resolve()
    if not root.is_dir():
        raise MatrixError(f"results root is unavailable: {root}")

    # Construct only the immutable verification view; bypass MatrixRunner.__init__
    # because runtime options and output-layout mutation are irrelevant here.
    runner = object.__new__(MatrixRunner)
    runner.context = context
    runner.results_root = root
    runner.progress_path = root / PROGRESS_NAME
    runner.execution_manifest_path = manifest
    all_plans = make_plans(context, SUITES)
    runner.plans = {plan.run_id: plan for plan in all_plans}
    runner.ordered_plans = {
        suite: [plan for plan in all_plans if plan.suite == suite]
        for suite in SUITES
    }

    if not runner.progress_path.is_file():
        raise MatrixError(f"matrix progress is unavailable: {runner.progress_path}")
    progress = load_object(runner.progress_path, "matrix progress")
    cells = runner._validate_progress_identity(progress)
    runner._validate_attempts_read_only(cells)
    runner._validate_prefix_order(cells)
    return runner._verify_execution_manifest(progress, cells)


def verify_execution_manifest(
    *,
    freeze_path: Path,
    run_order_path: Path,
    candidate_repo: Path,
    results_root: Path,
    manifest_path: Path,
) -> dict[str, Any]:
    """Read-only formal verifier over the sole canonical matrix evidence root."""

    require_canonical_matrix_paths(
        candidate_repo=candidate_repo,
        freeze_path=freeze_path,
        run_order_path=run_order_path,
        results_root=results_root,
        execution_manifest_path=manifest_path,
    )
    return _verify_execution_manifest_at_paths(
        freeze_path=DEFAULT_FREEZE,
        run_order_path=DEFAULT_RUN_ORDER,
        candidate_repo=REPOSITORY_ROOT,
        results_root=DEFAULT_RESULTS,
        manifest_path=DEFAULT_EXECUTION_MANIFEST,
    )


def default_runtime_options(args: argparse.Namespace, context: FrozenContext) -> RuntimeOptions:
    codex_value = args.codex
    if codex_value is None:
        frozen_codex = context.freeze.get("codex")
        if not isinstance(frozen_codex, dict):
            raise MatrixError("freeze omits Codex path")
        codex_value = Path(
            str(frozen_codex.get("resolved_path") or frozen_codex.get("path") or "")
        )
    codex_value = codex_value.resolve()
    frozen_codex = context.freeze.get("codex")
    if not isinstance(frozen_codex, dict):
        raise MatrixError("freeze omits Codex binding")
    expected_codex_path = Path(
        str(frozen_codex.get("resolved_path") or frozen_codex.get("path") or "")
    ).resolve()
    if codex_value != expected_codex_path:
        raise MatrixError(
            f"Codex path differs from freeze: {codex_value} != {expected_codex_path}"
        )
    if not codex_value.is_file() or sha256_file(codex_value) != frozen_codex.get("sha256"):
        raise MatrixError("Codex bytes differ from the frozen executable binding")
    superpowers = args.superpowers_repo.resolve() if args.superpowers_repo else None
    return RuntimeOptions(
        candidate_repo=context.candidate_repo,
        superpowers_repo=superpowers,
        codex=codex_value,
        auth_file=args.auth_file.resolve(),
        python=args.python.resolve(),
        turn_timeout=args.turn_timeout,
        trigger_timeout=args.trigger_timeout,
        temp_root=args.temp_root.resolve(),
    )


def add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--suite", choices=("core", "trigger", "all"), default="all")
    parser.add_argument("--freeze", type=Path, default=DEFAULT_FREEZE)
    parser.add_argument("--run-order", type=Path, default=DEFAULT_RUN_ORDER)
    parser.add_argument("--candidate-repo", type=Path, default=REPOSITORY_ROOT)
    parser.add_argument("--superpowers-repo", type=Path)
    parser.add_argument("--codex", type=Path)
    parser.add_argument("--auth-file", type=Path, default=DEFAULT_AUTH)
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    parser.add_argument("--turn-timeout", type=float, default=240.0)
    parser.add_argument("--trigger-timeout", type=float, default=240.0)
    parser.add_argument("--temp-root", type=Path, default=Path(tempfile.gettempdir()))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    listing = subparsers.add_parser(
        "list", help="validate and print frozen cell-to-driver argument mappings"
    )
    add_common_arguments(listing)
    listing.add_argument("--json-array", action="store_true")
    run_parser = subparsers.add_parser("run", help="execute or resume frozen cells serially")
    add_common_arguments(run_parser)
    run_parser.add_argument("--results-root", type=Path, default=DEFAULT_RESULTS)
    run_parser.add_argument(
        "--execution-manifest", type=Path, default=DEFAULT_EXECUTION_MANIFEST
    )
    run_parser.add_argument("--max-attempts", type=int, default=DEFAULT_MAX_ATTEMPTS)
    for command, help_text in (
        ("finalize", "create the immutable 216-cell execution seal"),
        ("verify", "recompute and verify the immutable execution seal"),
    ):
        state_parser = subparsers.add_parser(command, help=help_text)
        add_common_arguments(state_parser)
        state_parser.add_argument("--results-root", type=Path, default=DEFAULT_RESULTS)
        state_parser.add_argument(
            "--execution-manifest", type=Path, default=DEFAULT_EXECUTION_MANIFEST
        )
    args = parser.parse_args(argv)
    if args.turn_timeout <= 0 or args.trigger_timeout <= 0:
        parser.error("timeouts must be positive")
    if args.command == "run" and args.max_attempts <= 0:
        parser.error("--max-attempts must be positive")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        require_canonical_matrix_paths(
            candidate_repo=args.candidate_repo,
            freeze_path=args.freeze,
            run_order_path=args.run_order,
            results_root=(
                args.results_root
                if args.command in {"run", "finalize", "verify"}
                else None
            ),
            execution_manifest_path=(
                args.execution_manifest
                if args.command in {"run", "finalize", "verify"}
                else None
            ),
        )
        if args.command == "verify":
            verify_execution_manifest(
                freeze_path=args.freeze,
                run_order_path=args.run_order,
                candidate_repo=args.candidate_repo,
                results_root=args.results_root,
                manifest_path=args.execution_manifest,
            )
            print(f"verified execution manifest: {args.execution_manifest.resolve()}")
            return 0
        context = load_frozen_context(
            freeze_path=args.freeze,
            run_order_path=args.run_order,
            candidate_repo=args.candidate_repo,
        )
        suites = selected_suites(args.suite)
        options = default_runtime_options(args, context)
        if args.command == "list":
            rows = [
                plan_listing(plan, context, options)
                for plan in make_plans(context, suites)
            ]
            if args.json_array:
                print(json.dumps(rows, indent=2, ensure_ascii=False))
            else:
                for row in rows:
                    print(canonical_json(row).decode("utf-8"))
            return 0

        if args.command == "run":
            require_formal_matrix_policy(
                context,
                suite=args.suite,
                max_attempts=args.max_attempts,
            )
        elif args.command == "finalize" and args.suite != "all":
            raise MatrixError("formal finalize requires the complete suite=all")

        runner = MatrixRunner(
            context=context,
            options=options,
            results_root=args.results_root,
            execution_manifest_path=args.execution_manifest,
            max_attempts=(
                args.max_attempts
                if args.command == "run"
                else DEFAULT_MAX_ATTEMPTS
            ),
        )
        if args.command == "run":
            if options.superpowers_repo is None:
                raise MatrixError("run requires --superpowers-repo for the frozen matrices")
            if not options.auth_file.is_file():
                raise MatrixError(f"authentication file is unavailable: {options.auth_file}")
            return runner.run(suites)
        if args.command == "finalize":
            path = runner.finalize()
            print(f"sealed execution manifest: {path}")
            return 0
        raise MatrixError(f"unsupported command {args.command!r}")
    except MatrixError as exc:
        print(f"matrix error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
