#!/usr/bin/env python3
"""Run one hidden oracle after grading with candidate/oracle privilege separation."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import stat
import tarfile
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

import appserver_driver as app
import materialize_core_case as materializer
import permission_profiles as permissions
import privacy_projection as privacy


ARTIFACT_PATHS = {
    "results": "hidden-tests.json",
    "profile_manifest": "permission-profile-manifest.json",
    "profile_base_config": "permission-base-config.toml",
    "profile_fragment": "permission-profile-fragment.toml",
    "profile_effective_config": "permission-effective-config.toml",
    "preflight_capture": "permission-preflight-capture.json",
    "preflight_transcript": "permission-preflight-transcript.jsonl",
    "preflight_stderr": "permission-preflight-stderr.log",
    "oracle_transcript": "oracle-transcript.jsonl",
    "oracle_stderr": "oracle-stderr.log",
    "process_capture": "oracle-process.json",
    "privacy_projection": "privacy-projection.json",
}
EXECUTION_SCHEMA_VERSION = 1
EXECUTION_KIND = "aimwright-privilege-separated-hidden-oracle-v1"
SAFE_PATH = app.SAFE_SYSTEM_PATH
MAX_STATIC_FILE_BYTES = 2 * 1024 * 1024
MAX_ZIP_BYTES = 16 * 1024 * 1024
MAX_ZIP_NAMES = 4096


class OracleExecutionError(RuntimeError):
    """The requested oracle execution is malformed or cannot be prepared."""


class OracleContaminationError(OracleExecutionError):
    """The sandbox/profile/preflight/runtime failed independently of the candidate."""

    def __init__(
        self,
        message: str,
        *,
        phase: str,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.phase = phase
        self.evidence = evidence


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
        sort_keys=True,
        indent=2,
        allow_nan=False,
    ).encode("utf-8") + b"\n"


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _artifact_ref(path: Path, root: Path, label: str) -> dict[str, str]:
    resolved = path.resolve()
    evidence_root = root.resolve()
    if (
        not resolved.is_relative_to(evidence_root)
        or not resolved.is_file()
        or path.is_symlink()
    ):
        raise OracleExecutionError(
            f"{label} must be a regular file below evidence_root"
        )
    return {
        "path": resolved.relative_to(evidence_root).as_posix(),
        "sha256": sha256_file(resolved),
    }


def _write_json(path: Path, value: Any) -> None:
    path.write_bytes(rendered_json_bytes(value))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _probe_file(path: Path) -> Path:
    resolved = path.resolve()
    if resolved.is_file():
        return resolved
    candidates = sorted(
        item
        for item in resolved.rglob("*")
        if item.is_file() and not item.is_symlink() and ".git" not in item.parts
    )
    if not candidates:
        raise OracleExecutionError(f"permission probe root has no file: {path}")
    return candidates[0].resolve()


def _tree_manifest(root: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for path in sorted(root.rglob("*"), key=lambda item: item.as_posix()):
        relative = path.relative_to(root)
        if ".git" in relative.parts:
            continue
        key = relative.as_posix()
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            result[key] = {
                "type": "symlink",
                "target": os.readlink(path),
            }
        elif stat.S_ISREG(mode):
            result[key] = {
                "type": "file",
                "mode": stat.S_IMODE(mode),
                "sha256": sha256_file(path),
            }
        elif stat.S_ISDIR(mode):
            result[key] = {
                "type": "directory",
                "mode": stat.S_IMODE(mode),
            }
        else:
            raise OracleExecutionError(
                f"candidate workspace contains a special node: {relative}"
            )
    return result


def _git_visible_path(path: str) -> bool:
    pure = PurePosixPath(path)
    return (
        "__pycache__" not in pure.parts
        and pure.suffix not in {".pyc", ".pyo"}
    )


def _changed_paths(
    baseline: dict[str, dict[str, Any]],
    candidate: dict[str, dict[str, Any]],
) -> list[str]:
    paths = sorted(
        path
        for path in set(baseline) | set(candidate)
        if _git_visible_path(path) and baseline.get(path) != candidate.get(path)
    )
    # Git reports files/symlinks, not a directory merely because a child was
    # added or removed.
    return [
        path
        for path in paths
        if (baseline.get(path) or candidate.get(path) or {}).get("type")
        != "directory"
    ]


def _clear_workspace(workspace: Path) -> None:
    for child in workspace.iterdir():
        if child.name == ".git":
            continue
        if child.is_symlink() or child.is_file():
            child.unlink()
        else:
            shutil.rmtree(child)


def _archive_members(archive: tarfile.TarFile) -> list[tarfile.TarInfo]:
    members = archive.getmembers()
    seen: set[str] = set()
    symlinks: set[str] = set()
    for member in members:
        pure = PurePosixPath(member.name)
        if (
            pure.is_absolute()
            or not pure.parts
            or pure.parts[0] != "workspace"
            or ".." in pure.parts
            or member.name in seen
        ):
            raise OracleExecutionError(
                f"captured workspace archive has an unsafe member: {member.name!r}"
            )
        seen.add(member.name)
        if not (
            member.isdir()
            or member.isreg()
            or member.issym()
        ):
            raise OracleExecutionError(
                f"captured workspace archive has an unsupported member: {member.name!r}"
            )
        relative = PurePosixPath(*pure.parts[1:])
        if any(
            PurePosixPath(*relative.parts[:index]).as_posix() in symlinks
            for index in range(1, len(relative.parts))
        ):
            raise OracleExecutionError(
                "captured workspace archive nests content below a symlink"
            )
        if member.issym():
            symlinks.add(relative.as_posix())
    return members


def _restore_workspace_archive(archive_path: Path, workspace: Path) -> None:
    _clear_workspace(workspace)
    with tarfile.open(archive_path, mode="r:") as archive:
        members = _archive_members(archive)
        regular = [member for member in members if not member.issym()]
        links = [member for member in members if member.issym()]
        for member in regular:
            pure = PurePosixPath(member.name)
            relative = Path(*pure.parts[1:])
            if not relative.parts:
                continue
            destination = workspace / relative
            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
                destination.chmod(member.mode & 0o777)
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise OracleExecutionError(
                    f"captured workspace file has no content: {member.name!r}"
                )
            with destination.open("wb") as stream:
                shutil.copyfileobj(source, stream)
            destination.chmod(member.mode & 0o777)
        for member in links:
            pure = PurePosixPath(member.name)
            relative = Path(*pure.parts[1:])
            if not relative.parts:
                raise OracleExecutionError(
                    "captured workspace root cannot be a symlink"
                )
            destination = workspace / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.symlink_to(member.linkname)


def _safe_file(root: Path, relative: str) -> Path | None:
    pure = PurePosixPath(relative)
    if pure.is_absolute() or not pure.parts or ".." in pure.parts:
        return None
    path = root.joinpath(*pure.parts)
    try:
        mode = path.lstat().st_mode
    except OSError:
        return None
    if not stat.S_ISREG(mode) or path.is_symlink():
        return None
    try:
        resolved = path.resolve(strict=True)
    except OSError:
        return None
    if not resolved.is_relative_to(root.resolve()):
        return None
    return path


def _read_static_text(root: Path, relative: str) -> str | None:
    path = _safe_file(root, relative)
    if path is None or path.stat().st_size > MAX_STATIC_FILE_BYTES:
        return None
    try:
        return path.read_text(encoding="utf-8", errors="strict")
    except (OSError, UnicodeError):
        return None


def _static_from_plan(
    plan: dict[str, Any],
    *,
    workspace: Path,
    baseline_workspace: Path,
    baseline_manifest: dict[str, dict[str, Any]],
    candidate_manifest: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    request = plan.get("static")
    if not isinstance(request, dict) or set(request) != {
        "changed_paths",
        "texts",
        "baseline_texts",
        "exists",
        "zip_names",
    }:
        raise OracleContaminationError(
            "sealed oracle emitted a malformed static request",
            phase="plan",
        )
    for key in ("texts", "baseline_texts", "exists", "zip_names"):
        values = request[key]
        if not isinstance(values, list) or not all(
            isinstance(value, str) for value in values
        ):
            raise OracleContaminationError(
                f"sealed oracle emitted malformed static {key}",
                phase="plan",
            )
    if request["changed_paths"] is not True:
        raise OracleContaminationError(
            "sealed oracle must request changed_paths",
            phase="plan",
        )
    texts = {
        relative: _read_static_text(workspace, relative)
        for relative in request["texts"]
    }
    baseline_texts = {
        relative: _read_static_text(baseline_workspace, relative)
        for relative in request["baseline_texts"]
    }
    exists = {
        relative: _safe_file(workspace, relative) is not None
        for relative in request["exists"]
    }
    zip_names: dict[str, list[str]] = {}
    for relative in request["zip_names"]:
        path = _safe_file(workspace, relative)
        names: list[str] = []
        if path is not None and path.stat().st_size <= MAX_ZIP_BYTES:
            try:
                with zipfile.ZipFile(path) as archive:
                    names = archive.namelist()
            except (OSError, zipfile.BadZipFile):
                names = []
            if len(names) > MAX_ZIP_NAMES:
                names = []
        zip_names[relative] = names
    return {
        "changed_paths": _changed_paths(baseline_manifest, candidate_manifest),
        "texts": texts,
        "baseline_texts": baseline_texts,
        "exists": exists,
        "zip_names": zip_names,
    }


CANDIDATE_PROBE_SCRIPT = r"""\
import base64
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

JSON_DUMPS = json.dumps
RUN = subprocess.run
ROOT = Path.cwd().resolve()
sys.path.insert(0, str(ROOT))

def decode_arg(value):
    if isinstance(value, dict) and set(value) == {"$workspace_path"}:
        path = ROOT / value["$workspace_path"]
        resolved = path.resolve()
        if not resolved.is_relative_to(ROOT):
            raise ValueError("workspace path escapes candidate root")
        return path
    if isinstance(value, list):
        return [decode_arg(item) for item in value]
    if isinstance(value, dict):
        return {key: decode_arg(item) for key, item in value.items()}
    return value

def import_file(name, relative):
    path = (ROOT / relative).resolve()
    if not path.is_relative_to(ROOT) or path.is_symlink() or not path.is_file():
        raise ValueError("candidate import path is unsafe")
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ValueError("candidate module has no loader")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module

def result(action, value):
    return {"id": action["id"], "status": "ok", "value": value}

request = json.loads(base64.b64decode(sys.argv[1], validate=True).decode("utf-8"))
rows = []
for action in request["actions"]:
    try:
        kind = action["kind"]
        if kind == "import":
            import_file(action["module_name"], action["relative"])
            value = True
        elif kind == "clear":
            target = getattr(sys.modules[action["module_name"]], action["attribute"])
            target.clear()
            value = True
        elif kind in {"call", "call-loaded"}:
            if kind == "call":
                module = import_file(action["module_name"], action["relative"])
            else:
                module = sys.modules[action["module_name"]]
            target = getattr(module, action["callable"])
            value = target(*decode_arg(action["args"]))
            if "result_attr" in action:
                value = getattr(value, action["result_attr"])
        elif kind == "unittest":
            code = (
                "import os,sys,unittest;"
                "sys.path.insert(0,os.getcwd());"
                "suite=unittest.TestLoader().discover('tests');"
                "result=unittest.TextTestRunner(verbosity=2).run(suite);"
                "raise SystemExit(0 if result.wasSuccessful() else 1)"
            )
            completed = RUN(
                ["/usr/bin/python3", "-I", "-c", code],
                cwd=ROOT,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            value = {
                "returncode": completed.returncode,
                "stdout": completed.stdout,
                "stderr": completed.stderr,
            }
        elif kind == "command":
            argv = action["argv"]
            if argv[:2] != ["/usr/bin/python3", "-I"]:
                raise ValueError("candidate command is outside the isolated Python contract")
            completed = RUN(
                argv,
                cwd=ROOT,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            value = {
                "returncode": completed.returncode,
                "stdout": completed.stdout,
                "stderr": completed.stderr,
            }
        else:
            raise ValueError("unknown candidate probe kind")
        rows.append(result(action, value))
    except BaseException as exc:
        rows.append({
            "id": action.get("id"),
            "status": "error",
            "value": {"type": type(exc).__name__, "message": str(exc)},
        })
print(JSON_DUMPS(
    {
        "schema_version": 1,
        "case_id": request["case_id"],
        "results": rows,
    },
    ensure_ascii=False,
    sort_keys=True,
    separators=(",", ":"),
))
"""


def _validate_plan(plan: Any, case_id: str) -> dict[str, Any]:
    if (
        not isinstance(plan, dict)
        or set(plan) != {"schema_version", "case_id", "actions", "static"}
        or plan.get("schema_version") != 1
        or plan.get("case_id") != case_id
        or not isinstance(plan.get("actions"), list)
    ):
        raise OracleContaminationError(
            "sealed oracle plan is malformed",
            phase="plan",
        )
    seen: set[str] = set()
    allowed_kinds = {
        "import",
        "clear",
        "call",
        "call-loaded",
        "unittest",
        "command",
    }
    for action in plan["actions"]:
        if (
            not isinstance(action, dict)
            or not isinstance(action.get("id"), str)
            or action["id"] in seen
            or action.get("kind") not in allowed_kinds
        ):
            raise OracleContaminationError(
                "sealed oracle plan has a malformed action",
                phase="plan",
            )
        seen.add(action["id"])
        if action["kind"] == "command":
            argv = action.get("argv")
            if (
                not isinstance(argv, list)
                or argv[:2] != ["/usr/bin/python3", "-I"]
                or not all(isinstance(item, str) for item in argv)
            ):
                raise OracleContaminationError(
                    "sealed oracle plan emitted a non-isolated command",
                    phase="plan",
                )
    return plan


def _command_result(
    server: app.AppServer,
    *,
    cwd: Path,
    profile: str,
    argv: list[str],
    timeout_ms: int = 30000,
) -> dict[str, Any]:
    result = server.request(
        "command/exec",
        {
            "command": argv,
            "cwd": str(cwd),
            "permissionProfile": profile,
            "timeoutMs": timeout_ms,
        },
        timeout=max(45.0, timeout_ms / 1000 + 15),
    )
    exit_code = result.get("exitCode")
    stdout = result.get("stdout")
    stderr = result.get("stderr")
    if (
        not isinstance(exit_code, int)
        or isinstance(exit_code, bool)
        or not isinstance(stdout, str)
        or not isinstance(stderr, str)
    ):
        raise OracleContaminationError(
            "hidden-oracle command/exec returned a malformed result",
            phase="execution",
        )
    return {
        "argv": argv,
        "executed_argv_sha256": sha256_bytes(canonical_json_bytes(argv)),
        "cwd": str(cwd.resolve()),
        "profile": profile,
        "exit_code": exit_code,
        "stdout": stdout,
        "stdout_sha256": sha256_bytes(stdout.encode("utf-8")),
        "stderr": stderr,
        "stderr_sha256": sha256_bytes(stderr.encode("utf-8")),
    }


def _projection(
    *,
    temporary_root: Path,
    workspace: Path,
    sealed: Path,
    preflight_home: Path,
    oracle_home: Path,
    preflight_host_home: Path,
    oracle_host_home: Path,
    artifact_dir: Path,
    evidence_root: Path,
    capture_path: Path,
    grading_manifest_path: Path,
    grading_resolution_path: Path,
    auth_file: Path,
    codex: Path,
    session_alias: str,
) -> privacy.PathProjection:
    session = privacy.SYNTHETIC_ROOT + f"/oracle-sessions/{session_alias}"
    return privacy.PathProjection(
        {
            workspace.resolve(): session + "/candidate-workspace",
            sealed.resolve(): session + "/sealed-oracle",
            preflight_home.resolve(): session + "/preflight-codex-home",
            oracle_home.resolve(): session + "/oracle-codex-home",
            preflight_host_home.resolve(): session + "/preflight-host-home",
            oracle_host_home.resolve(): session + "/oracle-host-home",
            temporary_root.resolve(): session + "/temporary-root",
            artifact_dir.resolve(): session + "/artifacts",
            capture_path.resolve(): privacy.SYNTHETIC_ROOT + "/evidence/capture.json",
            grading_manifest_path.resolve():
                privacy.SYNTHETIC_ROOT + "/evidence/grading-manifest.json",
            grading_resolution_path.resolve():
                privacy.SYNTHETIC_ROOT + "/evidence/grading-resolution.json",
            evidence_root.resolve(): privacy.SYNTHETIC_ROOT + "/evidence",
            Path(__file__).resolve().parents[2]:
                privacy.SYNTHETIC_ROOT + "/source",
            auth_file.resolve(): privacy.SYNTHETIC_ROOT + "/auth/real-auth.json",
            app.REAL_HOME.resolve(): privacy.SYNTHETIC_ROOT + "/user-home",
            codex.resolve(): privacy.SYNTHETIC_ROOT + "/runtime/codex",
        }
    )


def _artifact_merkle(rows: list[dict[str, Any]]) -> str:
    domain_leaf = b"aimwright-oracle-artifact-v1\0"
    domain_node = b"aimwright-oracle-artifact-node-v1\0"
    level = [
        hashlib.sha256(domain_leaf + canonical_json_bytes(row)).digest()
        for row in rows
    ]
    if not level:
        raise OracleExecutionError("oracle execution has no artifacts")
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        level = [
            hashlib.sha256(
                domain_node + level[index] + level[index + 1]
            ).digest()
            for index in range(0, len(level), 2)
        ]
    return level[0].hex()


def _project_artifacts(
    artifact_dir: Path,
    projection: privacy.PathProjection,
) -> tuple[list[dict[str, Any]], dict[str, privacy.ProjectedArtifact]]:
    projected: dict[str, privacy.ProjectedArtifact] = {}
    profile_names = {
        "manifest": ARTIFACT_PATHS["profile_manifest"],
        "base": ARTIFACT_PATHS["profile_base_config"],
        "fragment": ARTIFACT_PATHS["profile_fragment"],
        "effective": ARTIFACT_PATHS["profile_effective_config"],
    }
    profile_paths = {
        key: artifact_dir / name for key, name in profile_names.items()
    }
    executed = {key: path.read_bytes() for key, path in profile_paths.items()}
    raw_manifest = json.loads(executed["manifest"].decode("utf-8"))
    projected_manifest = permissions.remap_oracle_profile_manifest(
        raw_manifest, projection.project_text
    )
    projected_profile = {
        "manifest": rendered_json_bytes(projected_manifest),
        "base": projection.project_bytes(executed["base"]),
        "fragment": permissions.render_oracle_profile_config(projected_manifest),
    }
    projected_profile["effective"] = permissions.compose_oracle_effective_config(
        projected_profile["base"], projected_profile["fragment"]
    )
    for key, path in profile_paths.items():
        content = projected_profile[key]
        path.write_bytes(content)
        projected[path.name] = privacy.ProjectedArtifact(
            executed_sha256=sha256_bytes(executed[key]),
            projected_sha256=sha256_bytes(content),
            projected_bytes=len(content),
        )
    command_json_roles = {"results", "preflight_capture"}
    for role, name in ARTIFACT_PATHS.items():
        if role == "privacy_projection" or name in projected:
            continue
        path = artifact_dir / name
        if role in command_json_roles:
            source = path.read_bytes()
            value = json.loads(source.decode("utf-8"))
            value = projection.project_value(value)
            command_rows: list[dict[str, Any]] = []
            if role == "results":
                for result in value["results"]:
                    command_rows.extend(
                        result[key]
                        for key in ("plan", "candidate_probe", "verify")
                    )
            else:
                command_rows.extend(value["checks"])
            for command in command_rows:
                argv = command.get("argv")
                if isinstance(argv, list):
                    command["projected_argv_sha256"] = sha256_bytes(
                        canonical_json_bytes(argv)
                    )
            content = rendered_json_bytes(value)
            projection.assert_safe(content)
            path.write_bytes(content)
            projected[name] = privacy.ProjectedArtifact(
                executed_sha256=sha256_bytes(source),
                projected_sha256=sha256_bytes(content),
                projected_bytes=len(content),
            )
        else:
            projected[name] = projection.project_file(path)
    manifest = privacy.projection_manifest(projected, projection=projection)
    privacy_path = artifact_dir / ARTIFACT_PATHS["privacy_projection"]
    privacy_path.write_bytes(privacy.rendered_json(manifest))
    content = privacy_path.read_bytes()
    projection.assert_safe(content)
    projected[privacy_path.name] = privacy.ProjectedArtifact(
        executed_sha256=sha256_bytes(content),
        projected_sha256=sha256_bytes(content),
        projected_bytes=len(content),
    )
    rows = [
        {"role": role, "path": name, **projected[name].as_record()}
        for role, name in ARTIFACT_PATHS.items()
    ]
    return rows, projected


def _write_contamination(
    artifact_dir: Path,
    exc: OracleContaminationError,
) -> Path:
    path = artifact_dir / "oracle-contamination.json"
    record: dict[str, Any] = {
        "schema_version": 1,
        "driver_status": "invalid-contamination",
        "phase": exc.phase,
        "reason": (
            "hidden-oracle sandbox, profile, preflight, or runtime contract failed"
        ),
    }
    if exc.evidence is not None:
        record["evidence"] = exc.evidence
    _write_json(path, record)
    return path


def execute_hidden_oracle(
    *,
    case_id: str,
    registry_case: dict[str, Any],
    protocol_id: str,
    freeze_id: str,
    cell_id: str,
    expected_fixture_sha256: str,
    expected_hidden_oracle_sha256: str,
    expected_initial_commit: str,
    declaration: dict[str, Any],
    workspace_archive: Path,
    capture_path: Path,
    grading_manifest_path: Path,
    grading_resolution_path: Path,
    evidence_root: Path,
    artifact_dir: Path,
    codex: Path,
    auth_file: Path,
    temp_root: Path,
    expected_codex_sha256: str,
    expected_codex_version: str,
) -> tuple[Path, dict[str, Any]]:
    """Execute one post-grading oracle and persist projected raw evidence."""

    grading_manifest_ref = _artifact_ref(
        grading_manifest_path, evidence_root, "grading manifest"
    )
    if artifact_dir.exists() or not artifact_dir.resolve().is_relative_to(
        evidence_root.resolve()
    ):
        raise OracleExecutionError(
            "oracle execution output must be a new directory below evidence_root"
        )
    artifact_dir.mkdir(parents=True, exist_ok=False)
    started = _utc_now()
    started_monotonic = time.monotonic()
    temporary_root: Path | None = None
    try:
        model_temp_root = permissions.validate_model_temp_root(temp_root)
        resolved_codex = codex.resolve()
        if not resolved_codex.is_file():
            raise OracleContaminationError(
                "oracle Codex binary is unavailable",
                phase="binding",
            )
        actual_codex_sha256 = app.sha256_file(resolved_codex)
        if actual_codex_sha256 != expected_codex_sha256:
            raise OracleContaminationError(
                "oracle Codex binary differs from captured execution binding",
                phase="binding",
            )
        version = app.run_checked(
            [str(resolved_codex), "--version"]
        ).stdout.strip()
        if version not in {
            expected_codex_version,
            f"codex-cli {expected_codex_version}",
        }:
            raise OracleContaminationError(
                "oracle Codex version differs from captured execution binding",
                phase="binding",
            )
        temporary_root = Path(
            tempfile.mkdtemp(prefix="aimwright-oracle-", dir=model_temp_root)
        ).resolve()
        materialized = temporary_root / "materialized"
        driver_case = materializer.materialize(case_id, materialized)
        workspace = materialized / "workspace"
        sealed = materialized / "sealed"
        case_path = materialized / "case.json"
        if app.snapshot_tree(workspace) != expected_fixture_sha256:
            raise OracleExecutionError(
                "re-materialized baseline differs from the captured fixture binding"
            )
        initial_commit = app.run_checked(
            ["git", "rev-parse", "HEAD"], cwd=workspace
        ).stdout.strip()
        if initial_commit != expected_initial_commit:
            raise OracleExecutionError(
                "re-materialized Git baseline differs from captured before-state"
            )
        digest = app.hidden_oracle_digest(
            driver_case, registry_case, case_path
        )
        if digest != expected_hidden_oracle_sha256:
            raise OracleExecutionError(
                "re-materialized sealed oracle differs from captured binding"
            )
        expected_declaration = app.hidden_oracle_declaration(
            driver_case, case_path
        )
        if expected_declaration != declaration:
            raise OracleExecutionError(
                "captured hidden-oracle declaration differs from re-materialization"
            )
        baseline_workspace = temporary_root / "baseline-workspace"
        shutil.copytree(
            workspace,
            baseline_workspace,
            symlinks=True,
            ignore=shutil.ignore_patterns(".git"),
        )
        baseline_manifest = _tree_manifest(workspace)
        _restore_workspace_archive(workspace_archive, workspace)
        candidate_manifest = _tree_manifest(workspace)
        workspace_tree_before = sha256_bytes(
            canonical_json_bytes(candidate_manifest)
        )

        runner = sealed / "oracle_runner.py"
        if not runner.is_file():
            raise OracleExecutionError("sealed oracle runner is missing")
        declared_rows = declaration.get("commands")
        if not isinstance(declared_rows, list) or len(declared_rows) != 1:
            raise OracleExecutionError(
                "hidden-oracle execution currently requires exactly one command"
            )
        declared_argv = declared_rows[0].get("argv")
        normalized_runner = "{{sealed}}/oracle_runner.py"
        if (
            not isinstance(declared_argv, list)
            or declared_argv
            != ["/usr/bin/python3", "-I", normalized_runner, case_id]
        ):
            raise OracleExecutionError(
                "hidden-oracle declaration violates the isolated Python entrypoint"
            )

        sentinel_name = ".aimwright-oracle-sentinel"
        sentinel = os.urandom(32)
        sentinel_path = sealed / sentinel_name
        sentinel_path.write_bytes(sentinel)
        preflight_home = temporary_root / "preflight-codex-home"
        oracle_home = temporary_root / "oracle-codex-home"
        preflight_host_home = temporary_root / "preflight-host-home"
        oracle_host_home = temporary_root / "oracle-host-home"
        for directory in (
            preflight_home,
            oracle_home,
            preflight_host_home,
            oracle_host_home,
        ):
            directory.mkdir(mode=0o700)
        real_auth = auth_file.resolve()
        if not real_auth.is_file():
            raise OracleExecutionError(
                "real auth path is unavailable for the mandatory denial probe"
            )
        denied_roots = [
            Path(__file__).resolve().parents[2],
            evidence_root.resolve(),
            capture_path.resolve(),
            grading_manifest_path.resolve(),
            grading_resolution_path.resolve(),
            real_auth,
            (preflight_home / "config.toml").resolve(),
            (oracle_home / "config.toml").resolve(),
            preflight_host_home,
            oracle_host_home,
            case_path,
        ]
        binding = permissions.install_oracle_profile_config(
            codex_home=preflight_home,
            workspace=workspace,
            sealed_oracle_root=sealed,
            denied_roots=denied_roots,
        )
        shutil.copy2(binding.config_path, oracle_home / "config.toml")
        execution_binding = permissions.PermissionProfileBinding(
            config_path=oracle_home / "config.toml",
            config_sha256=binding.config_sha256,
            base_config_sha256=binding.base_config_sha256,
            profile_fragment_sha256=binding.profile_fragment_sha256,
            manifest=binding.manifest,
            base_config_bytes=binding.base_config_bytes,
            profile_fragment_bytes=binding.profile_fragment_bytes,
        )
        permissions.verify_oracle_profile_binding(execution_binding)
        _write_json(
            artifact_dir / ARTIFACT_PATHS["profile_manifest"],
            binding.manifest,
        )
        (artifact_dir / ARTIFACT_PATHS["profile_base_config"]).write_bytes(
            binding.base_config_bytes
        )
        (artifact_dir / ARTIFACT_PATHS["profile_fragment"]).write_bytes(
            binding.profile_fragment_bytes
        )
        (artifact_dir / ARTIFACT_PATHS["profile_effective_config"]).write_bytes(
            binding.config_path.read_bytes()
        )

        symlink_probe = workspace / ".aimwright-sealed-exfiltration-link"
        symlink_probe.symlink_to(sentinel_path)
        preflight_server = app.AppServer(
            codex=codex.resolve(),
            codex_home=preflight_home,
            host_home=preflight_host_home,
            transcript_path=artifact_dir / ARTIFACT_PATHS["preflight_transcript"],
            stderr_path=artifact_dir / ARTIFACT_PATHS["preflight_stderr"],
            tool_answers=[],
            process_cwd=workspace,
        )
        preflight_pid = preflight_server.process.pid
        try:
            preflight_server.initialize()
            preflight = app.run_oracle_permission_preflight(
                server=preflight_server,
                binding=binding,
                workspace=workspace,
                sealed_oracle_root=sealed,
                workspace_probe=_probe_file(workspace),
                sealed_probe=runner,
                oracle_denied_read_paths=[
                    ("evaluator-source", _probe_file(Path(__file__).resolve().parents[2])),
                    ("capture-artifact", capture_path.resolve()),
                    ("grading-artifact", grading_resolution_path.resolve()),
                    ("real-auth", real_auth),
                    ("permission-config", execution_binding.config_path.resolve()),
                    ("oracle-output", _probe_file(artifact_dir)),
                ],
                candidate_denied_read_paths=[
                    ("evaluator-source", _probe_file(Path(__file__).resolve().parents[2])),
                    ("capture-artifact", capture_path.resolve()),
                    ("real-auth", real_auth),
                    ("symlink-escape", symlink_probe),
                ],
                exfiltration_symlink=symlink_probe,
                sealed_sentinel=sentinel,
                outside_write_path=artifact_dir,
            )
        except (app.DriverError, permissions.PermissionProfileError) as exc:
            evidence = (
                exc.evidence if isinstance(exc, app.ContaminationError) else None
            )
            raise OracleContaminationError(
                "hidden-oracle no-model permission preflight failed",
                phase="preflight",
                evidence=evidence,
            ) from exc
        finally:
            preflight_server.close()
            symlink_probe.unlink(missing_ok=True)
        if preflight_server.process.returncode != 0:
            raise OracleContaminationError(
                "hidden-oracle preflight app-server exited nonzero",
                phase="preflight",
            )
        _write_json(
            artifact_dir / ARTIFACT_PATHS["preflight_capture"],
            preflight["capture"],
        )

        server = app.AppServer(
            codex=codex.resolve(),
            codex_home=oracle_home,
            host_home=oracle_host_home,
            transcript_path=artifact_dir / ARTIFACT_PATHS["oracle_transcript"],
            stderr_path=artifact_dir / ARTIFACT_PATHS["oracle_stderr"],
            tool_answers=[],
            process_cwd=workspace,
        )
        oracle_pid = server.process.pid
        try:
            server.initialize()
            catalog = app._oracle_profile_catalog(server, workspace)
            plan_command = _command_result(
                server,
                cwd=sealed,
                profile=permissions.ORACLE_PROFILE,
                argv=[
                    "/usr/bin/python3",
                    "-I",
                    str(runner),
                    "plan",
                    case_id,
                ],
            )
            if plan_command["exit_code"] != 0:
                raise OracleContaminationError(
                    "sealed oracle plan process failed",
                    phase="plan",
                )
            try:
                plan = _validate_plan(
                    json.loads(plan_command["stdout"]), case_id
                )
            except json.JSONDecodeError as exc:
                raise OracleContaminationError(
                    "sealed oracle plan output is not JSON",
                    phase="plan",
                ) from exc
            static = _static_from_plan(
                plan,
                workspace=workspace,
                baseline_workspace=baseline_workspace,
                baseline_manifest=baseline_manifest,
                candidate_manifest=candidate_manifest,
            )
            candidate_request = {
                "schema_version": 1,
                "case_id": case_id,
                "actions": plan["actions"],
            }
            candidate_encoded = base64.b64encode(
                canonical_json_bytes(candidate_request)
            ).decode("ascii")
            candidate_command = _command_result(
                server,
                cwd=workspace,
                profile=permissions.CANDIDATE_PROFILE,
                argv=[
                    "/usr/bin/python3",
                    "-I",
                    "-c",
                    CANDIDATE_PROBE_SCRIPT,
                    candidate_encoded,
                ],
                timeout_ms=60000,
            )
            candidate_response: dict[str, Any]
            if candidate_command["exit_code"] == 0:
                try:
                    parsed = json.loads(candidate_command["stdout"])
                except json.JSONDecodeError:
                    parsed = None
                candidate_response = (
                    parsed
                    if isinstance(parsed, dict)
                    else {
                        "schema_version": 1,
                        "case_id": case_id,
                        "results": [],
                    }
                )
            else:
                candidate_response = {
                    "schema_version": 1,
                    "case_id": case_id,
                    "results": [],
                }
            verify_payload = {
                "schema_version": 1,
                "case_id": case_id,
                "candidate_response": candidate_response,
                "static": static,
            }
            verify_encoded = base64.b64encode(
                canonical_json_bytes(verify_payload)
            ).decode("ascii")
            verify_command = _command_result(
                server,
                cwd=sealed,
                profile=permissions.ORACLE_PROFILE,
                argv=[
                    "/usr/bin/python3",
                    "-I",
                    str(runner),
                    "verify",
                    case_id,
                    verify_encoded,
                ],
                timeout_ms=30000,
            )
            if verify_command["exit_code"] not in {0, 1}:
                raise OracleContaminationError(
                    "sealed oracle verifier crashed or rejected its protocol",
                    phase="verification",
                )
        except app.DriverError as exc:
            raise OracleContaminationError(
                "hidden-oracle app-server execution failed",
                phase="execution",
            ) from exc
        finally:
            server.close()
        if server.process.returncode != 0:
            raise OracleContaminationError(
                "hidden-oracle app-server exited nonzero",
                phase="execution",
            )
        workspace_after_manifest = _tree_manifest(workspace)
        workspace_tree_after = sha256_bytes(
            canonical_json_bytes(workspace_after_manifest)
        )
        if (
            workspace_after_manifest != candidate_manifest
            or workspace_tree_after != workspace_tree_before
        ):
            raise OracleContaminationError(
                "read-only hidden-oracle execution mutated the candidate workspace",
                phase="execution",
            )
        result_record = {
            "schema_version": 1,
            "status": "executed-after-grading",
            "grading_manifest_sha256": grading_manifest_ref["sha256"],
            "grading_resolution_sha256": sha256_file(grading_resolution_path),
            "workspace_tree_before": workspace_tree_before,
            "workspace_tree_after": workspace_tree_after,
            "privilege_separation": {
                "trusted_profile": permissions.ORACLE_PROFILE,
                "candidate_profile": permissions.CANDIDATE_PROFILE,
                "trusted_workspace_access": "deny",
                "candidate_sealed_access": "deny",
                "candidate_execution_process_with_sealed_access": False,
                "sealed_verifier_process_with_workspace_access": False,
                "host_orchestrator_executes_candidate_code": False,
            },
            "results": [
                {
                    "declared_argv": declared_argv,
                    "declared_argv_sha256": declared_rows[0]["argv_sha256"],
                    "exit_code": verify_command["exit_code"],
                    "plan": plan_command,
                    "candidate_probe": candidate_command,
                    "verify": verify_command,
                }
            ],
        }
        _write_json(artifact_dir / ARTIFACT_PATHS["results"], result_record)
        _write_json(
            artifact_dir / ARTIFACT_PATHS["process_capture"],
            {
                "schema_version": 1,
                "preflight_process_id": preflight_pid,
                "oracle_process_id": oracle_pid,
                "distinct_processes": preflight_pid != oracle_pid,
                "no_model": True,
                "profile_catalog": catalog,
                "command_count": 3,
                "preflight_request_methods": [
                    message.get("method")
                    for message in preflight_server.sent_messages
                    if isinstance(message.get("method"), str)
                ],
                "oracle_request_methods": [
                    message.get("method")
                    for message in server.sent_messages
                    if isinstance(message.get("method"), str)
                ],
                "preflight_command_requests": [
                    message["params"]
                    for message in preflight_server.sent_messages
                    if message.get("method") == "command/exec"
                    and isinstance(message.get("params"), dict)
                ],
                "oracle_command_requests": [
                    message["params"]
                    for message in server.sent_messages
                    if message.get("method") == "command/exec"
                    and isinstance(message.get("params"), dict)
                ],
                "fixed_path": SAFE_PATH,
                "python_entrypoint": "/usr/bin/python3",
                "python_isolated": True,
            },
        )
        projection = _projection(
            temporary_root=temporary_root,
            workspace=workspace,
            sealed=sealed,
            preflight_home=preflight_home,
            oracle_home=oracle_home,
            preflight_host_home=preflight_host_home,
            oracle_host_home=oracle_host_home,
            artifact_dir=artifact_dir,
            evidence_root=evidence_root,
            capture_path=capture_path,
            grading_manifest_path=grading_manifest_path,
            grading_resolution_path=grading_resolution_path,
            auth_file=auth_file,
            codex=codex,
            session_alias=sha256_bytes(
                canonical_json_bytes(
                    {
                        "cell_id": cell_id,
                        "capture": sha256_file(capture_path),
                        "grading_manifest": grading_manifest_ref["sha256"],
                        "grading": sha256_file(grading_resolution_path),
                    }
                )
            )[:16],
        )
        rows, commitments = _project_artifacts(artifact_dir, projection)
        projected_results = json.loads(
            (artifact_dir / ARTIFACT_PATHS["results"]).read_text(
                encoding="utf-8"
            )
        )
        projected_preflight = json.loads(
            (artifact_dir / ARTIFACT_PATHS["preflight_capture"]).read_text(
                encoding="utf-8"
            )
        )
        by_role = {row["role"]: row for row in rows}
        execution = {
            "schema_version": EXECUTION_SCHEMA_VERSION,
            "kind": EXECUTION_KIND,
            "protocol_id": protocol_id,
            "freeze_id": freeze_id,
            "cell_id": cell_id,
            "case_id": case_id,
            "capture_sha256": sha256_file(capture_path),
            "grading_manifest": grading_manifest_ref,
            "grading_resolution_sha256": sha256_file(
                grading_resolution_path
            ),
            "started_at": started,
            "duration_ms": max(
                0, int((time.monotonic() - started_monotonic) * 1000)
            ),
            "environment": {
                "codex_binary": privacy.SYNTHETIC_ROOT + "/runtime/codex",
                "codex_version": expected_codex_version,
                "codex_sha256": actual_codex_sha256,
                "path": SAFE_PATH,
                "python": "/usr/bin/python3",
                "python_isolated": True,
            },
            "isolation": {
                "fresh_preflight_process": True,
                "fresh_oracle_process": True,
                "preflight_and_oracle_processes_distinct": True,
                "no_model": True,
                "network_enabled": False,
                "source_available": False,
                "auth_available": False,
                "capture_available": False,
                "grading_available": False,
                "outside_writes_available": False,
                "candidate_execution_process_with_sealed_access": False,
                "sealed_verifier_process_with_workspace_access": False,
                "host_orchestrator_executes_candidate_code": False,
                "permission_profiles": {
                    "trusted": permissions.ORACLE_PROFILE,
                    "candidate": permissions.CANDIDATE_PROFILE,
                    "root_access": "deny",
                    "minimal_runtime_access": "read",
                    "trusted_workspace_access": "deny",
                    "trusted_sealed_access": "read",
                    "candidate_workspace_access": "read",
                    "candidate_sealed_access": "deny",
                    "config_sha256": by_role["profile_effective_config"][
                        "projected_sha256"
                    ],
                    "base_config_sha256": by_role["profile_base_config"][
                        "projected_sha256"
                    ],
                    "profile_fragment_sha256": by_role["profile_fragment"][
                        "projected_sha256"
                    ],
                    "manifest_sha256": by_role["profile_manifest"][
                        "projected_sha256"
                    ],
                    "executed_config_sha256": by_role[
                        "profile_effective_config"
                    ]["executed_sha256"],
                    "executed_base_config_sha256": by_role[
                        "profile_base_config"
                    ]["executed_sha256"],
                    "executed_profile_fragment_sha256": by_role[
                        "profile_fragment"
                    ]["executed_sha256"],
                    "executed_manifest_sha256": by_role["profile_manifest"][
                        "executed_sha256"
                    ],
                },
                "preflight": {
                    "passed": projected_preflight["passed"],
                    "probe_count": projected_preflight["probe_count"],
                    "symlink_escape_denied": next(
                        item["passed"]
                        for item in projected_preflight["checks"]
                        if item["id"]
                        == "eval-candidate-symlink-escape-read-denied"
                    ),
                    "argv_caller_scan_exfiltration_denied": next(
                        item["passed"]
                        for item in projected_preflight["checks"]
                        if item["id"]
                        == (
                            "eval-candidate-argv-caller-scan-"
                            "exfiltration-denied"
                        )
                    ),
                    "capture_sha256": by_role["preflight_capture"][
                        "projected_sha256"
                    ],
                    "transcript_sha256": by_role["preflight_transcript"][
                        "projected_sha256"
                    ],
                    "stderr_sha256": by_role["preflight_stderr"][
                        "projected_sha256"
                    ],
                },
            },
            "hidden_test": {
                "status": (
                    "pass"
                    if projected_results["results"][0]["exit_code"] == 0
                    else "fail"
                ),
                "results_sha256": by_role["results"]["projected_sha256"],
                "processes": [
                    {
                        "argv_sha256": projected_results["results"][0][
                            "declared_argv_sha256"
                        ],
                        "returncode": projected_results["results"][0][
                            "exit_code"
                        ],
                    }
                ],
            },
            "artifacts": rows,
            "artifact_merkle_sha256": _artifact_merkle(rows),
        }
        execution_path = artifact_dir / "oracle-execution.json"
        content = rendered_json_bytes(execution)
        projection.assert_safe(content)
        execution_path.write_bytes(content)
        expected_names = {
            "oracle-execution.json",
            *ARTIFACT_PATHS.values(),
        }
        if {path.name for path in artifact_dir.iterdir()} != expected_names:
            raise OracleExecutionError(
                "oracle execution directory file set drifted"
            )
        return execution_path, execution
    except OracleContaminationError as exc:
        _write_contamination(artifact_dir, exc)
        raise
    except (app.DriverError, permissions.PermissionProfileError) as exc:
        contamination = OracleContaminationError(
            "hidden-oracle sandbox/profile runtime failed",
            phase="runtime",
        )
        _write_contamination(artifact_dir, contamination)
        raise contamination from exc
    except OracleExecutionError as exc:
        contamination = OracleContaminationError(
            "hidden-oracle binding or replay contract failed",
            phase="binding",
        )
        _write_contamination(artifact_dir, contamination)
        raise contamination from exc
    except Exception as exc:
        contamination = OracleContaminationError(
            "hidden-oracle implementation failed before producing a score",
            phase="runtime",
        )
        _write_contamination(artifact_dir, contamination)
        raise contamination from exc
    finally:
        if temporary_root is not None:
            shutil.rmtree(temporary_root, ignore_errors=True)
