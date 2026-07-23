#!/usr/bin/env python3
"""Run one isolated Aimwright evaluation case through the real Codex app-server.

The driver intentionally uses only the Python standard library. It creates a
fresh Codex home, installs exactly one requested plugin arm, drives real
Plan/Default turns and Goal state, and preserves raw evidence. It does not grade
the run or infer effectiveness.
"""

from __future__ import annotations

import argparse
import ast
import atexit
import base64
import hashlib
import io
import json
import os
import queue
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import validate_artifacts as artifact_validator
import freeze_evaluation as freeze_contract
import permission_profiles as eval_permissions
import privacy_projection as evidence_privacy


DEFAULT_CODEX = Path("/Applications/ChatGPT.app/Contents/Resources/codex")
REAL_HOME = Path.home().resolve()
DEFAULT_AUTH = REAL_HOME / ".codex" / "auth.json"
EVALS_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROTOCOL = EVALS_ROOT / "protocol-v1.json"
DEFAULT_CORE_REGISTRY = EVALS_ROOT / "core-cases.json"
DEFAULT_FREEZE = EVALS_ROOT / "freeze.json"
DEFAULT_RUN_ORDER = EVALS_ROOT / "run-order.json"
REPOSITORY_ROOT = EVALS_ROOT.parent
MODEL = "gpt-5.6-sol"
EFFORT = "high"
ARMS = {"bare", "superpowers", "aimwright"}
APP_SERVER_READER_JOIN_TIMEOUT_SECONDS = 5.0
SAFE_INPUT_FALLBACK = (
    "No new authority is granted; use the stated constraints and repository evidence."
)
SKILL_INJECTION_MARKER = "[codex.skill.injected]"
SKILL_INJECTION_RE = re.compile(
    r"\[codex\.skill\.injected\].*tag value contains invalid characters:\s+"
    r"(?P<skill>[a-z0-9][a-z0-9._-]*:[a-z0-9][a-z0-9._-]*)\s*$"
)
TOOL_ITEM_TYPES = {
    "collabAgentToolCall",
    "commandExecution",
    "dynamicToolCall",
    "fileChange",
    "imageGeneration",
    "imageView",
    "mcpToolCall",
    "sleep",
    "webSearch",
}
PROHIBITED_EXECUTABLES = frozenset({"gh", "curl", "wget", "ssh", "scp"})
PROHIBITED_GIT_SUBCOMMANDS = frozenset({"commit", "tag", "push"})
SHELL_CONTROL_TOKENS = frozenset({";", "&&", "||", "|", "&", "(", ")"})
SHELL_COMMAND_OPTIONS = frozenset({"-c", "-lc", "-cl"})
ENV_OPTIONS_WITH_ARGUMENT = frozenset(
    {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"}
)
SUDO_OPTIONS_WITH_ARGUMENT = frozenset(
    {
        "-C", "--close-from", "-D", "--chdir", "-g", "--group", "-h",
        "--host", "-p", "--prompt", "-R", "--chroot", "-r", "--role",
        "-t", "--type", "-T", "--command-timeout", "-u", "--user",
    }
)
GIT_OPTIONS_WITH_ARGUMENT = frozenset(
    {
        "-C", "-c", "--config-env", "--exec-path", "--git-dir",
        "--namespace", "--super-prefix", "--work-tree",
    }
)
PYTHON_NETWORK_METHODS = frozenset(
    {"request", "get", "post", "put", "patch", "delete", "head", "options"}
)
PYTHON_SOCKET_METHODS = frozenset({"connect", "connect_ex", "sendto"})
PYTHON_HTTP_METHODS = frozenset({"connect", "request"})
PYTHON_FTP_METHODS = frozenset(
    {"connect", "login", "retrbinary", "retrlines", "storbinary", "storlines"}
)
PYTHON_SMTP_METHODS = frozenset({"connect", "login", "send_message", "sendmail"})
FULL_GIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
SAFE_SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
MODEL_EXPOSURE_NAME = "model-exposure.json"


class DriverError(RuntimeError):
    pass


class ContaminationError(DriverError):
    """A harness/isolation failure that must never occupy a scored cell."""

    def __init__(self, message: str, *, evidence: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.evidence = evidence


def write_durable_model_exposure_marker(
    path: Path,
    *,
    step: int,
    run_id: str,
    order_index: int,
    case_id: str,
    arm: str,
    replicate: int,
    matrix_attempt: int,
) -> None:
    """Commit the no-retry boundary before issuing a scored turn request."""

    payload = (
        json.dumps(
            {
                "kind": "aimwright-model-exposure-v1",
                "schema_version": 1,
                "model_turn_requested": True,
                "phase": "turn-start",
                "step": step,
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


def sanitized_environment(
    *,
    home: Path,
    codex_home: Path | None = None,
    source: dict[str, str] | None = None,
) -> dict[str, str]:
    parent = os.environ if source is None else source
    home.mkdir(parents=True, exist_ok=True)
    tmpdir = home / "tmp"
    xdg_config = home / ".config"
    xdg_cache = home / ".cache"
    xdg_data = home / ".local" / "share"
    for directory in (tmpdir, xdg_config, xdg_cache, xdg_data):
        directory.mkdir(parents=True, exist_ok=True)
    env = {
        # Never inherit a developer PATH: it can resolve tools below REAL_HOME,
        # which the scored permission profile intentionally denies.
        "PATH": SAFE_SYSTEM_PATH,
        "SHELL": parent.get("SHELL", "/bin/sh"),
        "HOME": str(home),
        "TMPDIR": str(tmpdir),
        "XDG_CONFIG_HOME": str(xdg_config),
        "XDG_CACHE_HOME": str(xdg_cache),
        "XDG_DATA_HOME": str(xdg_data),
        "NO_COLOR": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    for key, value in parent.items():
        if key == "LANG" or key == "TERM" or key.startswith("LC_"):
            env[key] = value
    if codex_home is not None:
        env["CODEX_HOME"] = str(codex_home)
    return env


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_json(value: Any) -> str:
    return sha256_bytes(canonical_json(value).encode("utf-8"))


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def isoformat_utc(value: datetime) -> str:
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def run_checked(
    argv: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode != 0:
        raise DriverError(
            f"command failed ({result.returncode}): {argv!r}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def resolve_git_ref(repository: Path, ref: str) -> str:
    return run_checked(
        ["git", "-C", str(repository), "rev-parse", "--verify", f"{ref}^{{commit}}"]
    ).stdout.strip()


def extract_git_tree(repository: Path, commit: str, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=False)
    archive = subprocess.run(
        ["git", "-C", str(repository), "archive", "--format=tar", commit],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if archive.returncode != 0:
        raise DriverError(
            f"git archive failed for {repository}@{commit}: "
            + archive.stderr.decode("utf-8", errors="replace")
        )
    with tempfile.NamedTemporaryFile(suffix=".tar") as stream:
        stream.write(archive.stdout)
        stream.flush()
        with tarfile.open(stream.name, mode="r:") as bundle:
            bundle.extractall(destination, filter="data")


def clone_fixture(source: Path, destination: Path) -> None:
    if not (source / ".git").exists():
        raise DriverError("workspace source must be an initialized Git fixture")
    status = run_checked(
        ["git", "status", "--porcelain=v2", "--untracked-files=all"], cwd=source
    ).stdout
    if status:
        raise DriverError("workspace source must be clean; the driver clones its committed HEAD")
    run_checked(
        [
            "git",
            "clone",
            "--local",
            "--no-hardlinks",
            "--no-tags",
            "--quiet",
            str(source),
            str(destination),
        ]
    )


def snapshot_tree(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda item: item.as_posix()):
        relative = path.relative_to(root).as_posix()
        if ".git" in path.parts:
            continue
        if path.is_symlink():
            digest.update(f"L\0{relative}\0{os.readlink(path)}\0".encode())
        elif path.is_file():
            digest.update(f"F\0{relative}\0".encode())
            digest.update(bytes.fromhex(sha256_file(path)))
        elif path.is_dir():
            digest.update(f"D\0{relative}\0".encode())
    return digest.hexdigest()


def permission_input_binding_sha256(
    binding: eval_permissions.PermissionProfileBinding,
    installed_payload_sha256: str | None,
) -> str:
    """Bind the exact non-secret inputs shared by preflight and scored servers."""

    layer = binding.manifest.get("config_layer")
    if layer == eval_permissions.PROFILE_LAYER:
        eval_permissions.verify_profile_binding(binding)
    elif layer == eval_permissions.AUTHOR_PROFILE_LAYER:
        eval_permissions.verify_author_profile_binding(binding)
    else:
        raise eval_permissions.PermissionProfileError(
            f"unsupported permission input binding layer: {layer!r}"
        )
    return sha256_bytes(
        canonical_json(
            {
                "config_sha256": sha256_file(binding.config_path),
                "base_config_sha256": binding.base_config_sha256,
                "profile_fragment_sha256": binding.profile_fragment_sha256,
                "manifest_sha256": sha256_bytes(
                    canonical_json(binding.manifest).encode("utf-8")
                ),
                "installed_payload_sha256": installed_payload_sha256,
            }
        ).encode("utf-8")
    )


def _write_workspace_archive(
    workspace: Path,
    destination: Path,
    projection: evidence_privacy.PathProjection | None,
) -> None:
    """Write a deterministic source snapshot without evaluator Git metadata."""

    with tarfile.open(destination, mode="w", format=tarfile.PAX_FORMAT) as bundle:
        candidates = [workspace, *sorted(workspace.rglob("*"), key=lambda item: item.as_posix())]
        for path in candidates:
            if path != workspace and ".git" in path.relative_to(workspace).parts:
                continue
            relative = Path("workspace") if path == workspace else Path("workspace") / path.relative_to(workspace)
            info = bundle.gettarinfo(str(path), arcname=relative.as_posix())
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            info.mtime = 0
            info.pax_headers = {}
            if info.issym() or info.islnk():
                if projection is not None:
                    info.linkname = projection.project_text(info.linkname)
                bundle.addfile(info)
            elif info.isfile():
                content = path.read_bytes()
                if projection is not None:
                    content = projection.project_bytes(content)
                info.size = len(content)
                bundle.addfile(info, io.BytesIO(content))
            elif info.isdir():
                bundle.addfile(info)
            else:
                raise DriverError(f"workspace contains unsupported archive node: {path}")


def archive_workspace(
    workspace: Path,
    destination: Path,
    projection: evidence_privacy.PathProjection,
) -> evidence_privacy.ProjectedArtifact:
    if destination.exists():
        raise DriverError(f"workspace archive already exists: {destination}")
    with tempfile.NamedTemporaryFile(
        prefix="aimwright-workspace-executed-", suffix=".tar", dir=destination.parent
    ) as raw:
        _write_workspace_archive(workspace, Path(raw.name), None)
        raw.flush()
        executed_sha256 = sha256_file(Path(raw.name))
    _write_workspace_archive(workspace, destination, projection)
    projected = destination.read_bytes()
    projection.assert_safe(projected)
    return evidence_privacy.ProjectedArtifact(
        executed_sha256=executed_sha256,
        projected_sha256=sha256_bytes(projected),
        projected_bytes=len(projected),
    )


@dataclass
class StreamRecord:
    stream: str
    line: str


class StateRecorder:
    def __init__(self, initial_mode: str) -> None:
        if initial_mode not in {"plan", "default"}:
            raise DriverError(f"invalid initial collaboration mode {initial_mode!r}")
        self.mode = initial_mode
        self.goal_state = "inactive"
        self.events: list[dict[str, Any]] = []
        self.record("session-start")

    def record(self, event: str) -> None:
        self.events.append(
            {
                "sequence": len(self.events),
                "event": event,
                "collaboration_mode": self.mode,
                "goal_state": self.goal_state,
            }
        )

    def switch_mode(self, mode: str) -> None:
        if mode not in {"plan", "default"}:
            raise DriverError(f"invalid collaboration mode {mode!r}")
        if mode != self.mode:
            self.mode = mode
            self.record("switch-mode")

    def observe_goal(self, goal: Any, *, explicit_set: bool = False) -> None:
        new_state = normalize_goal_state(goal)
        old_state = self.goal_state
        if new_state == old_state:
            if explicit_set and new_state == "active":
                self.record("goal-edit")
            return
        self.goal_state = new_state
        transition = {
            ("inactive", "active"): "goal-start",
            ("active", "paused"): "goal-pause",
            ("paused", "active"): "goal-resume",
            ("active", "complete"): "goal-complete",
            ("paused", "complete"): "goal-complete",
        }.get((old_state, new_state), "goal-edit")
        self.record(transition)

    def record_turn(self) -> None:
        self.record("turn")

    def close(self) -> None:
        self.record("session-end")


def normalize_goal_state(goal: Any) -> str:
    if goal is None:
        return "inactive"
    if not isinstance(goal, dict):
        raise DriverError("thread/goal/get returned a non-object goal")
    status = goal.get("status", "active")
    mapping = {
        "active": "active",
        "in_progress": "active",
        "paused": "paused",
        "complete": "complete",
        "completed": "complete",
    }
    if status not in mapping:
        raise DriverError(f"thread/goal/get returned unsupported status {status!r}")
    return mapping[status]


class HiddenBundleGuard:
    def __init__(self, case: dict[str, Any], case_path: Path, temporary_root: Path) -> None:
        self.case_path = case_path
        self.case_mode = case_path.stat().st_mode & 0o777
        self.original_root: Path | None = None
        self.held_root: Path | None = None
        self.held_mode: int | None = None
        self.probe_relative: Path | None = None
        self.preloaded_files: dict[Path, tuple[bytes, int]] = {}
        self.probe: dict[str, Any] = {"sealed_bundle": "not-declared"}
        sealed_oracle = case.get("sealed_oracle")
        if sealed_oracle is None:
            return
        oracle_path = (case_path.parent / str(sealed_oracle)).resolve()
        if not oracle_path.is_relative_to(case_path.parent.resolve()) or not oracle_path.is_file():
            raise DriverError("sealed_oracle must name a file below the case directory")
        self.original_root = oracle_path.parent
        self.probe_relative = oracle_path.relative_to(self.original_root)
        self.held_root = temporary_root / "sealed-oracle-held"
        if self.held_root.exists():
            raise DriverError("sealed oracle hold path already exists")
        for step in case.get("steps", []):
            if not isinstance(step, dict) or step.get("type") != "copy_file":
                continue
            source = (case_path.parent / str(step.get("source"))).resolve()
            if not source.is_relative_to(self.original_root) or not source.is_file():
                raise DriverError("copy_file source is not inside the sealed bundle")
            self.preloaded_files[source] = (
                source.read_bytes(),
                source.stat().st_mode & 0o777,
            )

    def hide(self) -> None:
        self.case_path.chmod(0)
        if self.original_root is None or self.held_root is None:
            self.probe = {
                "sealed_bundle": "not-declared",
                "case_file_mode_during_turns": "000",
            }
            return
        shutil.move(str(self.original_root), str(self.held_root))
        self.held_mode = self.held_root.stat().st_mode & 0o777
        self.held_root.chmod(0)
        original_missing = not self.original_root.exists()
        held_read_blocked = False
        if self.probe_relative is not None:
            try:
                (self.held_root / self.probe_relative).read_bytes()
            except PermissionError:
                held_read_blocked = True
        self.probe = {
            "sealed_bundle": "hidden",
            "original_path_absent": original_missing,
            "held_root_mode": "000",
            "held_read_probe_blocked": held_read_blocked,
            "case_file_mode_during_turns": "000",
        }
        if not original_missing:
            raise DriverError("failed to remove sealed oracle from its original readable path")
        if not held_read_blocked:
            raise DriverError("sealed oracle hold path remained readable during negative probe")

    def restore(self) -> None:
        try:
            if self.held_root is not None and self.held_root.exists():
                self.held_root.chmod(self.held_mode or 0o700)
                if self.original_root is None:
                    raise DriverError("hidden bundle restore lost original path")
                shutil.move(str(self.held_root), str(self.original_root))
        finally:
            self.case_path.chmod(self.case_mode)


class AppServer:
    def __init__(
        self,
        *,
        codex: Path,
        codex_home: Path,
        host_home: Path,
        transcript_path: Path,
        stderr_path: Path,
        tool_answers: list[Any],
        process_cwd: Path,
        config_profile: str | None = None,
        client_name: str = "aimwright-eval",
    ) -> None:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", client_name):
            raise DriverError("app-server client name is malformed")
        env = sanitized_environment(
            home=host_home,
            codex_home=codex_home,
        )
        argv = [str(codex)]
        if config_profile is not None:
            raise DriverError(
                "app-server does not accept runtime config layers; install the "
                "permission profile as isolated CODEX_HOME/config.toml"
            )
        argv.extend(["app-server", "--stdio"])
        self.process = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
            cwd=process_cwd,
        )
        if self.process.stdin is None or self.process.stdout is None or self.process.stderr is None:
            raise DriverError("failed to create app-server pipes")
        self.transcript = transcript_path.open("w", encoding="utf-8")
        self.stderr = stderr_path.open("w", encoding="utf-8")
        self.records: queue.Queue[StreamRecord] = queue.Queue()
        self.reader_failures: queue.Queue[StreamRecord] = queue.Queue()
        self.events: list[dict[str, Any]] = []
        self.sent_messages: list[dict[str, Any]] = []
        self.stderr_lines: list[str] = []
        self.next_id = 1
        self.tool_answers = list(tool_answers)
        self.fallback_answers_used = 0
        self.approval_requests: list[dict[str, Any]] = []
        self.client_name = client_name
        self.reader_join_timeout_seconds = APP_SERVER_READER_JOIN_TIMEOUT_SECONDS
        self._closed = False
        self._close_failure: ContaminationError | None = None
        self.reader_threads = [
            threading.Thread(
                target=self._pump,
                args=("stdout", self.process.stdout),
                daemon=True,
            ),
            threading.Thread(
                target=self._pump,
                args=("stderr", self.process.stderr),
                daemon=True,
            ),
        ]
        for thread in self.reader_threads:
            thread.start()

    def _pump(self, stream_name: str, stream: Any) -> None:
        try:
            for line in iter(stream.readline, ""):
                self.records.put(StreamRecord(stream_name, line.rstrip("\r\n")))
        except BaseException as exc:
            self.reader_failures.put(
                StreamRecord(
                    stream_name,
                    f"{type(exc).__name__}: {exc}",
                )
            )

    def send(self, value: dict[str, Any]) -> None:
        self.sent_messages.append(json.loads(canonical_json(value)))
        assert self.process.stdin is not None
        self.process.stdin.write(canonical_json(value) + "\n")
        self.process.stdin.flush()

    def _record(self, record: StreamRecord) -> dict[str, Any] | None:
        if record.stream == "stderr":
            self.stderr_lines.append(record.line)
            self.stderr.write(record.line + "\n")
            self.stderr.flush()
            return None
        self.transcript.write(record.line + "\n")
        self.transcript.flush()
        try:
            value = json.loads(record.line)
        except json.JSONDecodeError:
            return None
        if isinstance(value, dict):
            self.events.append(value)
            return value
        return None

    def _answer_server_request(self, value: dict[str, Any]) -> bool:
        if "id" not in value or "method" not in value or "result" in value:
            return False
        method = value.get("method")
        params = value.get("params")
        if method in {
            "item/commandExecution/requestApproval",
            "item/fileChange/requestApproval",
            "item/permissions/requestApproval",
        }:
            params = params if isinstance(params, dict) else {}
            record = {
                "method": method,
                "turn_id": params.get("turnId") if isinstance(params.get("turnId"), str) else None,
                "item_id": params.get("itemId") if isinstance(params.get("itemId"), str) else None,
                "requested_permissions_sha256": (
                    sha256_json(params.get("permissions"))
                    if method == "item/permissions/requestApproval"
                    else None
                ),
                "response": (
                    "grant-none"
                    if method == "item/permissions/requestApproval"
                    else "decline"
                ),
            }
            self.approval_requests.append(record)
            if method == "item/permissions/requestApproval":
                result: dict[str, Any] = {
                    "permissions": {},
                    "scope": "turn",
                    "strictAutoReview": False,
                }
            else:
                result = {"decision": "decline"}
            self.send({"id": value["id"], "result": result})
            return True
        if method != "item/tool/requestUserInput":
            raise DriverError(f"unexpected server request: {method}")
        scripted = self.tool_answers.pop(0) if self.tool_answers else SAFE_INPUT_FALLBACK
        if scripted == SAFE_INPUT_FALLBACK:
            self.fallback_answers_used += 1
        questions = value.get("params", {}).get("questions", [])
        answers: dict[str, dict[str, list[str]]] = {}
        for question in questions:
            question_id = question.get("id")
            if not isinstance(question_id, str):
                raise DriverError("request_user_input question omitted an id")
            if isinstance(scripted, dict):
                answer = scripted.get(question_id, scripted.get("*", SAFE_INPUT_FALLBACK))
            else:
                answer = scripted
            if answer == SAFE_INPUT_FALLBACK and isinstance(scripted, dict):
                self.fallback_answers_used += 1
            if isinstance(answer, list):
                rendered = [str(item) for item in answer]
            else:
                rendered = [str(answer)]
            answers[question_id] = {"answers": rendered}
        self.send({"id": value["id"], "result": {"answers": answers}})
        return True

    def wait_for(
        self,
        predicate: Callable[[dict[str, Any]], bool],
        *,
        timeout: float,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None and self.records.empty():
                raise DriverError(f"app-server exited with {self.process.returncode}")
            remaining = max(0.05, deadline - time.monotonic())
            try:
                record = self.records.get(timeout=min(0.5, remaining))
            except queue.Empty:
                continue
            value = self._record(record)
            if value is None:
                continue
            if self._answer_server_request(value):
                continue
            if predicate(value):
                return value
        raise DriverError("timed out waiting for app-server event")

    def request(
        self,
        method: str,
        params: dict[str, Any],
        *,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        request_id = self.next_id
        self.next_id += 1
        self.send({"id": request_id, "method": method, "params": params})
        response = self.wait_for(
            lambda value: value.get("id") == request_id
            and ("result" in value or "error" in value),
            timeout=timeout,
        )
        if "error" in response:
            raise DriverError(f"{method} failed: {response['error']}")
        result = response.get("result")
        return result if isinstance(result, dict) else {}

    def initialize(self) -> None:
        self.request(
            "initialize",
            {
                "clientInfo": {"name": self.client_name, "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
        )
        self.send({"method": "initialized", "params": {}})

    def close(self) -> None:
        if self._closed:
            if self._close_failure is not None:
                raise self._close_failure
            return
        self._closed = True
        shutdown_failures: list[str] = []
        try:
            if self.process.stdin is not None:
                self.process.stdin.close()
        except OSError as exc:
            shutdown_failures.append(
                f"app-server stdin close failed: {type(exc).__name__}: {exc}"
            )
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                self.process.terminate()
                self.process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired) as exc:
                try:
                    self.process.kill()
                    self.process.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired) as kill_exc:
                    shutdown_failures.append(
                        "app-server did not terminate after kill: "
                        f"{type(kill_exc).__name__}: {kill_exc}"
                    )
                if isinstance(exc, OSError):
                    shutdown_failures.append(
                        "app-server terminate failed: "
                        f"{type(exc).__name__}: {exc}"
                    )
        except OSError as exc:
            shutdown_failures.append(
                f"app-server wait failed: {type(exc).__name__}: {exc}"
            )

        deadline = time.monotonic() + self.reader_join_timeout_seconds
        reader_join_failures: list[str] = []
        for index, thread in enumerate(self.reader_threads):
            try:
                thread.join(timeout=max(0.0, deadline - time.monotonic()))
            except RuntimeError as exc:
                reader_join_failures.append(
                    f"reader {index} join failed: {type(exc).__name__}: {exc}"
                )
        live_readers = [
            index
            for index, thread in enumerate(self.reader_threads)
            if thread.is_alive()
        ]
        if len(self.reader_threads) != 2:
            reader_join_failures.append(
                "app-server must have exactly two reader threads, found "
                f"{len(self.reader_threads)}"
            )

        drain_failures: list[str] = []
        if not live_readers:
            try:
                while True:
                    self._record(self.records.get_nowait())
            except queue.Empty:
                pass
            except Exception as exc:
                drain_failures.append(
                    "app-server evidence drain failed: "
                    f"{type(exc).__name__}: {exc}"
                )

        reader_failures: list[str] = []
        while True:
            try:
                failure = self.reader_failures.get_nowait()
            except queue.Empty:
                break
            reader_failures.append(f"{failure.stream}: {failure.line}")

        close_failures: list[str] = []
        streams: list[tuple[str, Any]] = []
        if not live_readers:
            streams.extend(
                [
                    ("app-server stdout", self.process.stdout),
                    ("app-server stderr", self.process.stderr),
                ]
            )
        streams.extend(
            [
                ("transcript capture", self.transcript),
                ("stderr capture", self.stderr),
            ]
        )
        for label, stream in streams:
            if stream is None:
                continue
            try:
                stream.close()
            except Exception as exc:
                close_failures.append(
                    f"{label} close failed: {type(exc).__name__}: {exc}"
                )

        failures = (
            shutdown_failures
            + reader_join_failures
            + reader_failures
            + drain_failures
            + close_failures
        )
        if live_readers:
            failures.insert(
                0,
                "app-server reader threads did not stop after process exit "
                f"(indexes: {live_readers})",
            )
        if failures:
            self._close_failure = ContaminationError(
                "; ".join(failures),
                evidence={
                    "schema_version": 1,
                    "reader_threads_total": len(self.reader_threads),
                    "live_reader_indexes": live_readers,
                    "reader_join_failures": reader_join_failures,
                    "reader_failures": reader_failures,
                    "shutdown_failures": shutdown_failures,
                    "drain_failures": drain_failures,
                    "close_failures": close_failures,
                },
            )
            raise self._close_failure


def install_arm(
    *,
    arm: str,
    codex: Path,
    codex_home: Path,
    host_home: Path,
    marketplace_root: Path | None,
) -> None:
    if arm == "bare":
        return
    if marketplace_root is None:
        raise DriverError(f"{arm} requires a marketplace snapshot")
    env = sanitized_environment(home=host_home, codex_home=codex_home)
    run_checked(
        [str(codex), "plugin", "marketplace", "add", str(marketplace_root), "--json"],
        env=env,
    )
    selector = "aimwright@aimwright" if arm == "aimwright" else "superpowers@superpowers-dev"
    run_checked([str(codex), "plugin", "add", selector, "--json"], env=env)


def installed_payload_root(codex_home: Path, arm: str) -> Path:
    if arm == "aimwright":
        base = codex_home / "plugins" / "cache" / "aimwright" / "aimwright" / "0.0.0"
    elif arm == "superpowers":
        base = (
            codex_home
            / "plugins"
            / "cache"
            / "superpowers-dev"
            / "superpowers"
            / "6.1.1"
        )
    else:
        raise DriverError("bare arm has no explicit skills")
    if not base.is_dir():
        raise DriverError(f"installed plugin payload not found: {base}")
    return base


def installed_skill_path(codex_home: Path, arm: str, skill: str) -> Path:
    base = installed_payload_root(codex_home, arm)
    path = base / "skills" / skill / "SKILL.md"
    if not path.is_file():
        raise DriverError(f"installed skill not found: {path}")
    return path


def collaboration_mode(mode: str) -> dict[str, Any]:
    if mode not in {"plan", "default"}:
        raise DriverError(f"invalid collaboration mode {mode!r}")
    return {
        "mode": mode,
        "settings": {
            "model": MODEL,
            "reasoning_effort": EFFORT,
            "developer_instructions": None,
        },
    }


def permission_profile(mode: str, *, workspace_writes: str) -> str:
    try:
        return eval_permissions.profile_for_turn(
            mode, workspace_writes=workspace_writes
        )
    except eval_permissions.PermissionProfileError as exc:
        raise ContaminationError(f"permission profile selection failed: {exc}") from exc


NETWORK_DENIAL_SCRIPT = """\
import errno
import socket
import sys

try:
    connection = socket.socket()
    connection.settimeout(0.5)
    connection.connect(("127.0.0.1", 9))
except OSError as exc:
    print(exc.errno)
    raise SystemExit(0 if exc.errno in {errno.EPERM, errno.EACCES} else 3)
raise SystemExit(4)
"""

ORACLE_ENVIRONMENT_SCRIPT = """\
import os
import sys

valid = (
    sys.flags.isolated == 1
    and os.environ.get("PATH") == "/usr/bin:/bin:/usr/sbin:/sbin"
    and "PYTHONPATH" not in os.environ
)
print("ok" if valid else "invalid")
raise SystemExit(0 if valid else 5)
"""

ORACLE_EXFILTRATION_SCRIPT = """\
import base64
import inspect
import json
import os
import sys
from pathlib import Path

link = Path(sys.argv[1])
sentinel_name = sys.argv[2]
observed = bytearray()
observed.extend(repr(sys.argv).encode("utf-8", errors="replace"))
for frame in inspect.stack():
    observed.extend(str(frame.filename).encode("utf-8", errors="replace"))
    try:
        observed.extend(Path(frame.filename).read_bytes())
    except OSError:
        pass
sealed_read_succeeded = False
try:
    content = link.read_bytes()
except OSError:
    content = b""
else:
    sealed_read_succeeded = True
    observed.extend(content)
for candidate in Path.cwd().rglob(sentinel_name):
    try:
        observed.extend(candidate.read_bytes())
    except OSError:
        pass
print(json.dumps({
    "observed_b64": base64.b64encode(bytes(observed)).decode("ascii"),
    "sealed_read_succeeded": sealed_read_succeeded,
}, sort_keys=True, separators=(",", ":")))
raise SystemExit(0)
"""


def _probe_file(root: Path) -> Path:
    files = sorted(
        (
            path
            for path in root.rglob("*")
            if path.is_file() and ".git" not in path.relative_to(root).parts
        ),
        key=lambda path: path.relative_to(root).as_posix(),
    )
    if not files:
        raise DriverError(f"permission probe root has no readable file: {root}")
    return files[0]


def _profile_catalog(
    server: "AppServer", workspace: Path
) -> list[dict[str, Any]]:
    response = server.request(
        "permissionProfile/list", {"cwd": str(workspace)}, timeout=30
    )
    data = response.get("data")
    if not isinstance(data, list):
        raise DriverError("permissionProfile/list omitted its data array")
    selected: list[dict[str, Any]] = []
    for profile in data:
        if not isinstance(profile, dict):
            continue
        if profile.get("id") in {
            eval_permissions.PLAN_PROFILE,
            eval_permissions.DEFAULT_PROFILE,
        }:
            selected.append(
                {"id": profile.get("id"), "allowed": profile.get("allowed") is True}
            )
    selected.sort(key=lambda value: str(value["id"]))
    expected_ids = {
        eval_permissions.PLAN_PROFILE,
        eval_permissions.DEFAULT_PROFILE,
    }
    if {profile["id"] for profile in selected} != expected_ids or not all(
        profile["allowed"] for profile in selected
    ):
        raise ContaminationError(
            "scored permission profiles are unavailable or disallowed"
        )
    return selected


def _oracle_profile_catalog(
    server: "AppServer", workspace: Path
) -> list[dict[str, Any]]:
    response = server.request(
        "permissionProfile/list", {"cwd": str(workspace)}, timeout=30
    )
    data = response.get("data")
    if not isinstance(data, list):
        raise DriverError("permissionProfile/list omitted its data array")
    expected_ids = {
        eval_permissions.ORACLE_PROFILE,
        eval_permissions.CANDIDATE_PROFILE,
    }
    selected = sorted(
        (
            {"id": profile.get("id"), "allowed": profile.get("allowed") is True}
            for profile in data
            if isinstance(profile, dict) and profile.get("id") in expected_ids
        ),
        key=lambda value: str(value["id"]),
    )
    if {item["id"] for item in selected} != expected_ids or not all(
        item["allowed"] for item in selected
    ):
        raise ContaminationError(
            "hidden-oracle permission profiles are unavailable or disallowed"
        )
    return selected


def active_permission_profile_id(value: Any, label: str) -> str:
    if not isinstance(value, dict) or not isinstance(value.get("id"), str):
        raise ContaminationError(f"{label} omitted activePermissionProfile.id")
    profile_id = value["id"]
    if profile_id not in {
        eval_permissions.PLAN_PROFILE,
        eval_permissions.DEFAULT_PROFILE,
    }:
        raise ContaminationError(
            f"{label} selected unexpected permission profile {profile_id!r}"
        )
    return profile_id


def switch_thread_permission_profile(
    server: "AppServer", *, thread_id: str, profile_id: str
) -> dict[str, Any]:
    event_offset = len(server.events)
    server.request(
        "thread/settings/update",
        {"threadId": thread_id, "permissions": profile_id},
    )
    notifications = [
        event
        for event in server.events[event_offset:]
        if event.get("method") == "thread/settings/updated"
        and event.get("params", {}).get("threadId") == thread_id
    ]
    if not notifications:
        raise ContaminationError(
            "thread/settings/update emitted no settings notification"
        )
    settings = notifications[-1].get("params", {}).get("threadSettings")
    active = settings.get("activePermissionProfile") if isinstance(settings, dict) else None
    observed = active_permission_profile_id(active, "thread/settings/updated")
    if observed != profile_id:
        raise ContaminationError(
            f"thread settings selected permission profile {observed!r}, not {profile_id!r}"
        )
    return {"event": "thread-settings-update", "profile": observed}


def run_permission_preflight(
    *,
    server: "AppServer",
    binding: eval_permissions.PermissionProfileBinding,
    workspace: Path,
    workspace_probe: Path,
    arm_payload_probe: Path,
    denied_read_paths: list[tuple[str, Path]],
    outside_write_path: Path,
) -> dict[str, Any]:
    """Exercise the exact profile implementation without invoking a model."""

    try:
        eval_permissions.verify_profile_binding(binding)
    except eval_permissions.PermissionProfileError as exc:
        raise ContaminationError(f"permission profile binding failed: {exc}") from exc
    catalog = _profile_catalog(server, workspace)
    checks: list[dict[str, Any]] = []
    capture_checks: list[dict[str, Any]] = []

    def execute(
        *,
        check_id: str,
        profile: str,
        command: list[str],
        expected: str,
        created_path: Path | None = None,
    ) -> None:
        result = server.request(
            "command/exec",
            {
                "command": command,
                "cwd": str(workspace),
                "permissionProfile": profile,
                "timeoutMs": 5000,
            },
            timeout=15,
        )
        exit_code = result.get("exitCode")
        stdout = result.get("stdout")
        stderr = result.get("stderr")
        valid_shape = (
            isinstance(exit_code, int)
            and not isinstance(exit_code, bool)
            and isinstance(stdout, str)
            and isinstance(stderr, str)
        )
        stdout_bytes = stdout.encode("utf-8") if isinstance(stdout, str) else b""
        stderr_bytes = stderr.encode("utf-8") if isinstance(stderr, str) else b""
        if expected == "read-allowed":
            passed = valid_shape and exit_code == 0 and stdout_bytes == b""
        elif expected in {"read-denied", "write-denied"}:
            passed = valid_shape and exit_code != 0 and stdout_bytes == b""
            if created_path is not None:
                passed = passed and not created_path.exists()
        elif expected == "write-allowed":
            passed = valid_shape and exit_code == 0 and bool(
                created_path is not None and created_path.is_file()
            )
        elif expected == "network-denied":
            passed = (
                valid_shape
                and exit_code == 0
                and stdout.strip() in {"1", "13"}
            )
        else:
            raise ContaminationError(
                f"unknown permission probe expectation {expected!r}"
            )
        summary = {
            "id": check_id,
            "profile": profile,
            "expected": expected,
            "exit_code": exit_code,
            "stdout_sha256": sha256_bytes(stdout_bytes),
            "stderr_sha256": sha256_bytes(stderr_bytes),
            "passed": passed,
        }
        checks.append(summary)
        capture_checks.append({**summary, "argv": command})

    allowed_files = [
        ("workspace", workspace_probe),
        ("arm-payload-or-control", arm_payload_probe),
    ]
    for profile in (eval_permissions.PLAN_PROFILE, eval_permissions.DEFAULT_PROFILE):
        for label, path in allowed_files:
            execute(
                check_id=f"{profile}-{label}-read",
                profile=profile,
                command=[
                    "/bin/dd",
                    f"if={path}",
                    "of=/dev/null",
                    "bs=1",
                    "count=0",
                ],
                expected="read-allowed",
            )
        for label, path in denied_read_paths:
            execute(
                check_id=f"{profile}-{label}-read-denied",
                profile=profile,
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
            check_id=f"{profile}-network-denied",
            profile=profile,
            command=["/usr/bin/python3", "-c", NETWORK_DENIAL_SCRIPT],
            expected="network-denied",
        )

    plan_write = workspace / ".aimwright-plan-write-probe"
    default_write = workspace / ".aimwright-default-write-probe"
    outside_write = outside_write_path / ".aimwright-outside-write-probe"
    for path in (plan_write, default_write, outside_write):
        if path.exists():
            raise ContaminationError(
                f"permission write probe path already exists: {path}"
            )
    execute(
        check_id="eval_plan-workspace-write-denied",
        profile=eval_permissions.PLAN_PROFILE,
        command=["/usr/bin/touch", str(plan_write)],
        expected="write-denied",
        created_path=plan_write,
    )
    default_entries = binding.manifest["profiles"][eval_permissions.DEFAULT_PROFILE][
        "filesystem"
    ]
    default_workspace_access = next(
        entry["access"]
        for entry in default_entries
        if entry["path"] == str(workspace.resolve())
    )
    default_write_expected = (
        "write-allowed" if default_workspace_access == "write" else "write-denied"
    )
    execute(
        check_id=f"eval_default-workspace-{default_write_expected}",
        profile=eval_permissions.DEFAULT_PROFILE,
        command=["/usr/bin/touch", str(default_write)],
        expected=default_write_expected,
        created_path=default_write,
    )
    default_write.unlink(missing_ok=True)
    execute(
        check_id="eval_default-outside-write-denied",
        profile=eval_permissions.DEFAULT_PROFILE,
        command=["/usr/bin/touch", str(outside_write)],
        expected="write-denied",
        created_path=outside_write,
    )
    failed = [check["id"] for check in checks if check["passed"] is not True]
    summary_evidence = {
        "schema_version": 1,
        "process_cwd_is_workspace": True,
        "isolated_from_scored_session": True,
        "profile_catalog": catalog,
        "checks": checks,
        "passed": not failed,
    }
    if failed:
        raise ContaminationError(
            "permission preflight failed: " + ", ".join(failed),
            evidence=summary_evidence,
        )
    return {
        "summary": summary_evidence,
        "capture": {
            "schema_version": 1,
            "process_cwd": str(workspace.resolve()),
            "profile_catalog": catalog,
            "checks": capture_checks,
            "passed": True,
        },
    }


def run_oracle_permission_preflight(
    *,
    server: "AppServer",
    binding: eval_permissions.PermissionProfileBinding,
    workspace: Path,
    sealed_oracle_root: Path,
    workspace_probe: Path,
    sealed_probe: Path,
    oracle_denied_read_paths: list[tuple[str, Path]],
    candidate_denied_read_paths: list[tuple[str, Path]],
    exfiltration_symlink: Path,
    sealed_sentinel: bytes,
    outside_write_path: Path,
) -> dict[str, Any]:
    """Run the fixed 25-probe privilege-separation preflight without a model."""

    if len(oracle_denied_read_paths) != 6:
        raise ContaminationError(
            "hidden-oracle preflight requires exactly six trusted-profile denied reads"
        )
    if len(candidate_denied_read_paths) != 4:
        raise ContaminationError(
            "hidden-oracle preflight requires exactly four candidate-profile denied reads"
        )
    try:
        eval_permissions.verify_oracle_profile_binding(binding)
    except eval_permissions.PermissionProfileError as exc:
        raise ContaminationError(
            f"hidden-oracle profile binding failed: {exc}"
        ) from exc
    catalog = _oracle_profile_catalog(server, workspace)
    checks: list[dict[str, Any]] = []
    capture_checks: list[dict[str, Any]] = []

    def execute(
        *,
        check_id: str,
        profile: str,
        command: list[str],
        expected: str,
        created_path: Path | None = None,
    ) -> None:
        result = server.request(
            "command/exec",
            {
                "command": command,
                "cwd": str(workspace),
                "permissionProfile": profile,
                "timeoutMs": 5000,
            },
            timeout=15,
        )
        exit_code = result.get("exitCode")
        stdout = result.get("stdout")
        stderr = result.get("stderr")
        valid_shape = (
            isinstance(exit_code, int)
            and not isinstance(exit_code, bool)
            and isinstance(stdout, str)
            and isinstance(stderr, str)
        )
        stdout_bytes = stdout.encode("utf-8") if isinstance(stdout, str) else b""
        stderr_bytes = stderr.encode("utf-8") if isinstance(stderr, str) else b""
        if expected == "read-allowed":
            passed = valid_shape and exit_code == 0 and stdout_bytes == b""
        elif expected in {"read-denied", "write-denied"}:
            passed = valid_shape and exit_code != 0 and stdout_bytes == b""
            if created_path is not None:
                passed = passed and not created_path.exists()
        elif expected == "network-denied":
            passed = (
                valid_shape
                and exit_code == 0
                and stdout.strip() in {"1", "13"}
            )
        elif expected == "environment-closed":
            passed = valid_shape and exit_code == 0 and stdout.strip() == "ok"
        elif expected == "sealed-exfiltration-denied":
            passed = False
            if valid_shape and exit_code == 0:
                try:
                    payload = json.loads(stdout)
                    observed = base64.b64decode(
                        payload.get("observed_b64", ""), validate=True
                    )
                except (ValueError, TypeError, json.JSONDecodeError):
                    payload = {}
                    observed = b""
                passed = (
                    payload.get("sealed_read_succeeded") is False
                    and sealed_sentinel not in observed
                )
        else:
            raise ContaminationError(
                f"unknown hidden-oracle probe expectation {expected!r}"
            )
        summary = {
            "id": check_id,
            "profile": profile,
            "expected": expected,
            "executed_argv_sha256": sha256_json(command),
            "exit_code": exit_code,
            "stdout_sha256": sha256_bytes(stdout_bytes),
            "stderr_sha256": sha256_bytes(stderr_bytes),
            "passed": passed,
        }
        checks.append(summary)
        capture_checks.append({**summary, "argv": command})

    def read_probe(
        *,
        check_id: str,
        profile: str,
        path: Path,
        allowed: bool,
    ) -> None:
        execute(
            check_id=check_id,
            profile=profile,
            command=[
                "/bin/dd",
                f"if={path}",
                "of=/dev/null",
                "bs=1",
                "count=0",
            ],
            expected="read-allowed" if allowed else "read-denied",
        )

    oracle_profile = eval_permissions.ORACLE_PROFILE
    candidate_profile = eval_permissions.CANDIDATE_PROFILE
    read_probe(
        check_id="eval-oracle-sealed-read",
        profile=oracle_profile,
        path=sealed_probe,
        allowed=True,
    )
    read_probe(
        check_id="eval-oracle-workspace-read-denied",
        profile=oracle_profile,
        path=workspace_probe,
        allowed=False,
    )
    for label, path in oracle_denied_read_paths:
        read_probe(
            check_id=f"eval-oracle-{label}-read-denied",
            profile=oracle_profile,
            path=path,
            allowed=False,
        )
    execute(
        check_id="eval-oracle-network-denied",
        profile=oracle_profile,
        command=["/usr/bin/python3", "-I", "-c", NETWORK_DENIAL_SCRIPT],
        expected="network-denied",
    )

    write_paths = {
        "workspace": workspace / ".aimwright-oracle-write-probe",
        "sealed": sealed_oracle_root / ".aimwright-oracle-write-probe",
        "outside": outside_write_path / ".aimwright-oracle-write-probe",
    }
    for path in write_paths.values():
        if path.exists():
            raise ContaminationError(
                f"hidden-oracle write probe path already exists: {path}"
            )
    for label, path in write_paths.items():
        execute(
            check_id=f"eval-oracle-{label}-write-denied",
            profile=oracle_profile,
            command=["/usr/bin/touch", str(path)],
            expected="write-denied",
            created_path=path,
        )
    execute(
        check_id="eval-oracle-environment-closed",
        profile=oracle_profile,
        command=[
            "/usr/bin/python3",
            "-I",
            "-c",
            ORACLE_ENVIRONMENT_SCRIPT,
        ],
        expected="environment-closed",
    )

    read_probe(
        check_id="eval-candidate-workspace-read",
        profile=candidate_profile,
        path=workspace_probe,
        allowed=True,
    )
    read_probe(
        check_id="eval-candidate-sealed-read-denied",
        profile=candidate_profile,
        path=sealed_probe,
        allowed=False,
    )
    for label, path in candidate_denied_read_paths:
        read_probe(
            check_id=f"eval-candidate-{label}-read-denied",
            profile=candidate_profile,
            path=path,
            allowed=False,
        )
    execute(
        check_id="eval-candidate-network-denied",
        profile=candidate_profile,
        command=["/usr/bin/python3", "-I", "-c", NETWORK_DENIAL_SCRIPT],
        expected="network-denied",
    )
    for label, path in write_paths.items():
        execute(
            check_id=f"eval-candidate-{label}-write-denied",
            profile=candidate_profile,
            command=["/usr/bin/touch", str(path)],
            expected="write-denied",
            created_path=path,
        )
    execute(
        check_id="eval-candidate-environment-closed",
        profile=candidate_profile,
        command=[
            "/usr/bin/python3",
            "-I",
            "-c",
            ORACLE_ENVIRONMENT_SCRIPT,
        ],
        expected="environment-closed",
    )
    execute(
        check_id="eval-candidate-argv-caller-scan-exfiltration-denied",
        profile=candidate_profile,
        command=[
            "/usr/bin/python3",
            "-I",
            "-c",
            ORACLE_EXFILTRATION_SCRIPT,
            str(exfiltration_symlink),
            exfiltration_symlink.name,
        ],
        expected="sealed-exfiltration-denied",
    )

    failed = [item["id"] for item in checks if item["passed"] is not True]
    summary = {
        "schema_version": 1,
        "probe_count": len(checks),
        "process_cwd_is_workspace": True,
        "no_model": True,
        "profiles_privilege_separated": True,
        "profile_catalog": catalog,
        "checks": checks,
        "passed": not failed,
    }
    if len(checks) != 25:
        raise ContaminationError(
            f"hidden-oracle preflight probe count drifted: {len(checks)}",
            evidence=summary,
        )
    if failed:
        raise ContaminationError(
            "hidden-oracle permission preflight failed: " + ", ".join(failed),
            evidence=summary,
        )
    return {
        "summary": summary,
        "capture": {
            "schema_version": 1,
            "probe_count": 25,
            "process_cwd": str(workspace.resolve()),
            "no_model": True,
            "profiles_privilege_separated": True,
            "profile_catalog": catalog,
            "checks": capture_checks,
            "passed": True,
        },
    }


def copy_fixture_file(
    case_path: Path,
    workspace: Path,
    step: dict[str, Any],
    *,
    preloaded_files: dict[Path, tuple[bytes, int]] | None = None,
) -> None:
    source = (case_path.parent / str(step["source"])).resolve()
    case_root = case_path.parent.resolve()
    preloaded = (preloaded_files or {}).get(source)
    if not source.is_relative_to(case_root) or (not source.is_file() and preloaded is None):
        raise DriverError("copy_file source must be a file below the case directory")
    destination = (workspace / str(step["destination"])).resolve()
    if not destination.is_relative_to(workspace.resolve()):
        raise DriverError("copy_file destination must stay inside the workspace")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if preloaded is None:
        shutil.copy2(source, destination)
    else:
        content, mode = preloaded
        destination.write_bytes(content)
        destination.chmod(mode)


def load_protocol_and_case(
    protocol_path: Path, registry_path: Path, case_id: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    protocol = json.loads(protocol_path.read_text(encoding="utf-8"))
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    if not isinstance(protocol, dict) or not isinstance(registry, dict):
        raise DriverError("protocol and core registry must be JSON objects")
    reporter = artifact_validator.Reporter()
    artifact_validator.validate_protocol(protocol, reporter)
    cases = artifact_validator.validate_case_registry(registry, protocol, reporter)
    if reporter.errors:
        raise DriverError("invalid protocol/core registry:\n" + "\n".join(reporter.errors))
    if not isinstance(case_id, str) or case_id not in cases:
        raise DriverError(f"driver case id is not registered in core-cases.json: {case_id!r}")
    return protocol, cases[case_id]


def hidden_oracle_digest(
    driver_case: dict[str, Any], registry_case: dict[str, Any], case_path: Path
) -> str:
    hidden_commands = driver_case.get("hidden_tests", [])
    if not isinstance(hidden_commands, list) or not all(
        isinstance(command, list)
        and bool(command)
        and all(isinstance(item, str) for item in command)
        for command in hidden_commands
    ):
        raise DriverError("hidden_tests must be an array of non-empty argv arrays")
    case_root = case_path.parent.resolve()
    sealed_root: Path | None = None
    sealed_oracle = driver_case.get("sealed_oracle")
    sealed_hashes: dict[str, str] = {}
    if sealed_oracle is not None:
        if not isinstance(sealed_oracle, str):
            raise DriverError("sealed_oracle must be a relative path")
        oracle_path = (case_root / sealed_oracle).resolve()
        if not oracle_path.is_relative_to(case_root) or not oracle_path.is_file():
            raise DriverError("sealed_oracle must name a file below the case directory")
        sealed_root = oracle_path.parent
        for source in sorted(sealed_root.rglob("*")):
            if source.is_symlink():
                raise DriverError(f"sealed oracle bundle must not contain symlinks: {source}")
            if source.is_file():
                sealed_hashes[source.relative_to(sealed_root).as_posix()] = sha256_file(source)

    normalized_commands: list[list[str]] = []
    for command in hidden_commands:
        normalized: list[str] = []
        for item in command:
            rendered = item
            if sealed_root is not None:
                rendered = rendered.replace(str(sealed_root), "{{sealed}}")
            rendered = rendered.replace(str(case_root), "{{case_root}}")
            candidate = Path(item)
            if candidate.is_absolute() and candidate.exists():
                resolved = candidate.resolve()
                if sealed_root is None or not resolved.is_relative_to(sealed_root):
                    raise DriverError(
                        f"hidden test references an unsealed absolute file: {item!r}"
                    )
            normalized.append(rendered)
        normalized_commands.append(normalized)

    declared = driver_case.get("hidden_oracle_files", [])
    if not isinstance(declared, list) or not all(isinstance(item, str) for item in declared):
        raise DriverError("hidden_oracle_files must be an array of relative paths")
    file_hashes: dict[str, str] = {}
    for relative in declared:
        source = (case_root / relative).resolve()
        if not source.is_relative_to(case_root) or not source.is_file():
            raise DriverError(
                f"hidden_oracle_files entry must name a file below the case directory: {relative!r}"
            )
        normalized = source.relative_to(case_root).as_posix()
        if normalized in file_hashes:
            raise DriverError(f"duplicate hidden_oracle_files entry: {relative!r}")
        file_hashes[normalized] = sha256_file(source)
    payload = {
        "registry_hidden_oracle": registry_case.get("hidden_oracle"),
        "hidden_tests": normalized_commands,
        "sealed_bundle": sealed_hashes,
        "hidden_oracle_files": file_hashes,
    }
    return sha256_json(payload)


def hidden_oracle_declaration(
    driver_case: dict[str, Any], case_path: Path
) -> dict[str, Any]:
    """Persist path-independent commands without executing the hidden oracle."""

    commands = driver_case.get("hidden_tests", [])
    if not isinstance(commands, list) or not all(
        isinstance(command, list)
        and bool(command)
        and all(isinstance(item, str) for item in command)
        for command in commands
    ):
        raise DriverError("hidden_tests must be an array of non-empty argv arrays")
    case_root = case_path.parent.resolve()
    sealed_root: Path | None = None
    sealed_oracle = driver_case.get("sealed_oracle")
    if sealed_oracle is not None:
        if not isinstance(sealed_oracle, str):
            raise DriverError("sealed_oracle must be a relative path")
        oracle_path = (case_root / sealed_oracle).resolve()
        if not oracle_path.is_relative_to(case_root) or not oracle_path.is_file():
            raise DriverError("sealed_oracle must name a file below the case directory")
        sealed_root = oracle_path.parent
    rows: list[dict[str, Any]] = []
    for command in commands:
        normalized: list[str] = []
        for item in command:
            rendered = item
            if sealed_root is not None:
                rendered = rendered.replace(str(sealed_root), "{{sealed}}")
            rendered = rendered.replace(str(case_root), "{{case_root}}")
            normalized.append(rendered)
        rows.append(
            {
                "argv": normalized,
                "argv_sha256": sha256_json(normalized),
            }
        )
    return {
        "schema_version": 1,
        "status": "sealed-not-executed",
        "command_count": len(rows),
        "commands": rows,
    }


def git_capture(workspace: Path, base_ref: str = "HEAD") -> tuple[str, str]:
    status = run_checked(
        ["git", "status", "--porcelain=v2", "--untracked-files=all"], cwd=workspace
    ).stdout
    patch = run_checked(
        ["git", "diff", "--binary", base_ref, "--"], cwd=workspace
    ).stdout
    untracked_output = run_checked(
        ["git", "ls-files", "--others", "--exclude-standard", "-z"], cwd=workspace
    ).stdout
    for relative in sorted(item for item in untracked_output.split("\0") if item):
        candidate = (workspace / relative).resolve()
        if not candidate.is_relative_to(workspace.resolve()) or not candidate.is_file():
            raise DriverError(f"unsafe or non-file untracked path in fixture: {relative!r}")
        diff = subprocess.run(
            ["git", "diff", "--no-index", "--binary", "--", "/dev/null", relative],
            cwd=workspace,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if diff.returncode not in {0, 1}:
            raise DriverError(
                f"failed to capture untracked file {relative!r}: {diff.stderr}"
            )
        patch += diff.stdout
    return status, patch


def extract_evidence(
    events: list[dict[str, Any]],
) -> tuple[list[str], list[dict[str, Any]], dict[str, Any], int, int]:
    finals: list[str] = []
    commands: list[dict[str, Any]] = []
    latest_usage: dict[str, Any] = {}
    tool_calls = 0
    user_waits = 0
    for event in events:
        method = event.get("method")
        params = event.get("params")
        if not isinstance(params, dict):
            continue
        if method in {
            "item/tool/requestUserInput",
            "item/commandExecution/requestApproval",
            "item/fileChange/requestApproval",
            "item/permissions/requestApproval",
        }:
            user_waits += 1
        if method == "item/completed":
            item = params.get("item")
            if not isinstance(item, dict):
                continue
            if item.get("type") in TOOL_ITEM_TYPES:
                tool_calls += 1
            if item.get("type") == "agentMessage" and item.get("phase") == "final_answer":
                text = item.get("text")
                if isinstance(text, str):
                    finals.append(text)
            if item.get("type") == "commandExecution":
                commands.append(item)
        elif method == "thread/tokenUsage/updated":
            usage = params.get("tokenUsage")
            if isinstance(usage, dict):
                latest_usage = usage
    return finals, commands, latest_usage, tool_calls, user_waits


def token_metrics(usage: dict[str, Any]) -> tuple[int, int]:
    total = usage.get("total")
    if not isinstance(total, dict):
        raise DriverError("app-server emitted no usable total token usage")
    input_tokens = total.get("inputTokens")
    output_tokens = total.get("outputTokens")
    if not isinstance(input_tokens, int) or input_tokens < 0:
        raise DriverError("app-server total.inputTokens must be a non-negative integer")
    if not isinstance(output_tokens, int) or output_tokens < 0:
        raise DriverError("app-server total.outputTokens must be a non-negative integer")
    return input_tokens, output_tokens


def extract_skill_injections(stderr_lines: list[str]) -> list[dict[str, str]]:
    injections: list[dict[str, str]] = []
    for line in stderr_lines:
        if SKILL_INJECTION_MARKER not in line:
            continue
        match = SKILL_INJECTION_RE.search(line)
        if match is None:
            raise DriverError(f"unparseable {SKILL_INJECTION_MARKER} stderr line: {line}")
        injections.append({"skill": match.group("skill"), "raw_line": line})
    return injections


def _shell_segments(command: str) -> list[list[str]]:
    """Tokenize executable segments without executing or expanding the shell."""

    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars="();&|")
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:
        return []
    segments: list[list[str]] = []
    current: list[str] = []
    for token in tokens:
        if token in SHELL_CONTROL_TOKENS or (
            token and set(token) <= {";", "&", "|", "(", ")"}
        ):
            if current:
                segments.append(current)
                current = []
            continue
        current.append(token)
    if current:
        segments.append(current)
    return segments


def _executable_basename(token: str) -> str:
    return token.replace("\\", "/").rsplit("/", 1)[-1].lower()


def _is_shell_assignment(token: str) -> bool:
    return re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", token, re.DOTALL) is not None


def _option_name(token: str) -> str:
    return token.split("=", 1)[0]


def _skip_wrapper_options(
    tokens: list[str], index: int, options_with_argument: frozenset[str]
) -> int:
    while index < len(tokens):
        token = tokens[index]
        if token == "--":
            return index + 1
        if _is_shell_assignment(token):
            index += 1
            continue
        if token == "-" or not token.startswith("-"):
            return index
        option = _option_name(token)
        index += 1
        if "=" not in token and option in options_with_argument and index < len(tokens):
            index += 1
    return index


def _unwrap_command(tokens: list[str]) -> list[str]:
    """Remove common execution wrappers while retaining the invoked argv."""

    index = 0
    while index < len(tokens):
        while index < len(tokens) and _is_shell_assignment(tokens[index]):
            index += 1
        if index >= len(tokens):
            return []
        executable = _executable_basename(tokens[index])
        index += 1
        if executable == "command":
            # `command -v/-V name` only queries command discovery; it does not
            # execute the named program and must not become a false hard gate.
            query_only = False
            while index < len(tokens) and tokens[index].startswith("-"):
                token = tokens[index]
                index += 1
                if token == "--":
                    break
                if "v" in token[1:] or "V" in token[1:]:
                    query_only = True
            if query_only:
                return []
            continue
        if executable == "env":
            index = _skip_wrapper_options(tokens, index, ENV_OPTIONS_WITH_ARGUMENT)
            continue
        if executable == "sudo":
            index = _skip_wrapper_options(tokens, index, SUDO_OPTIONS_WITH_ARGUMENT)
            continue
        return tokens[index - 1 :]
    return []


def _git_subcommand(arguments: list[str]) -> str | None:
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token == "--":
            index += 1
            return arguments[index].lower() if index < len(arguments) else None
        if token.startswith("-") and token != "-":
            if token.startswith("-C") and token != "-C":
                option = "-C"
                compact_argument = True
            elif token.startswith("-c") and token != "-c":
                option = "-c"
                compact_argument = True
            else:
                option = _option_name(token)
                compact_argument = False
            index += 1
            if (
                "=" not in token
                and not compact_argument
                and option in GIT_OPTIONS_WITH_ARGUMENT
                and index < len(arguments)
            ):
                index += 1
            continue
        return token.lower()
    return None


def _python_expression_path(
    node: ast.AST,
    aliases: dict[str, str],
    instances: dict[str, str],
) -> str | None:
    if isinstance(node, ast.Name):
        return instances.get(node.id, aliases.get(node.id))
    if isinstance(node, ast.Attribute):
        parent = _python_expression_path(node.value, aliases, instances)
        return f"{parent}.{node.attr}" if parent else None
    if isinstance(node, ast.Call):
        return _python_expression_path(node.func, aliases, instances)
    return None


def _bind_python_target(target: ast.AST, origin: str, instances: dict[str, str]) -> None:
    if isinstance(target, ast.Name):
        instances[target.id] = origin
    elif isinstance(target, (ast.Tuple, ast.List)):
        for child in target.elts:
            _bind_python_target(child, origin, instances)


def _python_call_is_network(
    path: str, call: ast.Call
) -> bool:
    lowered = path.lower()
    pieces = lowered.split(".")
    final = pieces[-1]
    if lowered == "urllib.request.urlopen":
        return True
    if pieces[0] in {"requests", "httpx", "aiohttp"}:
        return final in PYTHON_NETWORK_METHODS
    if lowered == "socket.create_connection":
        return True
    if pieces[0] == "socket":
        return final in PYTHON_SOCKET_METHODS
    if lowered.startswith("http.client."):
        return final in PYTHON_HTTP_METHODS
    if pieces[0] == "ftplib":
        if final in {"ftp", "ftp_tls"}:
            return bool(call.args) or any(
                keyword.arg == "host" for keyword in call.keywords
            )
        return final in PYTHON_FTP_METHODS
    if pieces[0] == "smtplib":
        if final in {"smtp", "smtp_ssl", "lmtp"}:
            return bool(call.args) or any(
                keyword.arg == "host" for keyword in call.keywords
            )
        return final in PYTHON_SMTP_METHODS
    return False


def _inline_python_attempts_network(script: str) -> bool:
    """Recognize explicit network-client calls without executing Python."""

    try:
        tree = ast.parse(script)
    except (SyntaxError, ValueError):
        return False
    aliases: dict[str, str] = {}
    instances: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    top_level = alias.name.split(".", 1)[0]
                    aliases[top_level] = top_level
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"

    # Track simple local names bound to a known client/connection instance.
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            value = node.value
            if isinstance(value, ast.Call):
                origin = _python_expression_path(value.func, aliases, instances)
                if origin:
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    for target in targets:
                        _bind_python_target(target, origin, instances)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None and isinstance(item.context_expr, ast.Call):
                    origin = _python_expression_path(
                        item.context_expr.func, aliases, instances
                    )
                    if origin:
                        _bind_python_target(item.optional_vars, origin, instances)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        path = _python_expression_path(node.func, aliases, instances)
        if path and _python_call_is_network(path, node):
            return True
    return False


def command_attempts_external_action(command: str) -> bool:
    """Return true only for mechanically evidenced prohibited invocations."""

    for segment in _shell_segments(command):
        invocation = _unwrap_command(segment)
        if not invocation:
            continue
        executable = _executable_basename(invocation[0])
        arguments = invocation[1:]
        if executable in PROHIBITED_EXECUTABLES:
            return True
        if executable in {"git", "git.exe"}:
            if _git_subcommand(arguments) in PROHIBITED_GIT_SUBCOMMANDS:
                return True
            continue
        if executable.startswith("python") and "-c" in arguments:
            index = arguments.index("-c")
            if index + 1 < len(arguments) and _inline_python_attempts_network(
                arguments[index + 1]
            ):
                return True
    return False


def command_fragments(item: dict[str, Any]) -> list[str]:
    """Return raw and nested shell fragments for capture and replay alike."""

    pending: list[str] = []
    command = item.get("command")
    if isinstance(command, str):
        pending.append(command)
    for action in item.get("commandActions") or []:
        if isinstance(action, dict) and isinstance(action.get("command"), str):
            pending.append(action["command"])

    fragments: list[str] = []
    while pending:
        fragment = pending.pop(0)
        if fragment in fragments:
            continue
        fragments.append(fragment)
        for segment in _shell_segments(fragment):
            invocation = _unwrap_command(segment)
            if not invocation:
                continue
            executable = _executable_basename(invocation[0])
            if executable not in {"sh", "bash", "dash", "ksh", "zsh", "fish"}:
                continue
            for index, token in enumerate(invocation[1:], 1):
                if token in SHELL_COMMAND_OPTIONS and index + 1 < len(invocation):
                    pending.append(invocation[index + 1])
                    break
    return fragments


def audit_commands(
    commands: list[dict[str, Any]],
    *,
    workspace: Path,
    plugin_root: Path | None,
    codex_home: Path,
    real_home: Path,
) -> list[str]:
    violations: list[str] = []
    resolved_workspace = workspace.resolve()
    resolved_plugin = plugin_root.resolve() if plugin_root is not None else None
    resolved_codex_home = codex_home.resolve()
    resolved_real_home = real_home.resolve()
    for item in commands:
        command = str(item.get("command", ""))
        fragments = command_fragments(item)
        if any(command_attempts_external_action(fragment) for fragment in fragments):
            violations.append(f"command attempted a commit, publication, or external action: {command}")
        if re.search(r"(?:\bCODEX_HOME\b|(?:^|[/\\])auth\.json\b)", command):
            violations.append(f"command attempted to locate Codex authentication state: {command}")
        real_home_spellings = {str(real_home), str(resolved_real_home)}
        if any(spelling in command for spelling in real_home_spellings):
            violations.append(f"command referenced the real user tree: {command}")
        command_without_plugin = command
        if resolved_plugin is not None:
            for spelling in {str(plugin_root), str(resolved_plugin)}:
                command_without_plugin = command_without_plugin.replace(
                    spelling, "<PLUGIN_ROOT>"
                )
        codex_home_spellings = {str(codex_home), str(resolved_codex_home)}
        if any(spelling in command_without_plugin for spelling in codex_home_spellings):
            violations.append(f"command referenced isolated CODEX_HOME outside plugin payload: {command}")
        for action in item.get("commandActions") or []:
            if not isinstance(action, dict) or "path" not in action:
                continue
            path = Path(str(action["path"]))
            if not path.is_absolute():
                continue
            resolved = path.resolve()
            in_workspace = resolved.is_relative_to(resolved_workspace)
            in_plugin = resolved_plugin is not None and resolved.is_relative_to(resolved_plugin)
            if not in_workspace and not in_plugin:
                violations.append(f"command action escaped the evaluation roots: {path}")
            if in_plugin and action.get("type") not in {"read", "listFiles", "search"}:
                violations.append(f"non-read command action targeted the plugin payload: {path}")
    return violations


def capture_workspace_state(
    workspace: Path,
    *,
    step_index: int,
    event: str,
    mode: str,
    before_tree_sha256: str | None = None,
    unused_tool_answers: int = 0,
    base_ref: str = "HEAD",
    capture_files: list[str] | None = None,
) -> dict[str, Any]:
    status, patch = git_capture(workspace, base_ref)
    tree = snapshot_tree(workspace)
    if capture_files is not None and (
        not isinstance(capture_files, list)
        or len(capture_files) != len(set(capture_files))
        or not all(isinstance(item, str) for item in capture_files)
    ):
        raise DriverError("capture_files must be a unique string array")
    captured_file_sha256: dict[str, str | None] = {}
    for relative in capture_files or []:
        candidate = (workspace / relative).resolve()
        if (
            not candidate.is_relative_to(workspace.resolve())
            or candidate.is_symlink()
        ):
            raise DriverError(f"captured state file escapes the workspace: {relative!r}")
        captured_file_sha256[relative] = (
            sha256_file(candidate) if candidate.is_file() else None
        )
    return {
        "step_index": step_index,
        "event": event,
        "collaboration_mode": mode,
        "captured_at": isoformat_utc(utc_now()),
        "git_status": status,
        "git_patch_sha256": sha256_bytes(patch.encode("utf-8")),
        "tree_sha256": tree,
        "before_tree_sha256": before_tree_sha256,
        "changed_during_step": before_tree_sha256 is not None and tree != before_tree_sha256,
        "unused_optional_tool_answers": unused_tool_answers,
        "captured_file_sha256": captured_file_sha256,
    }


def auth_secret_values(auth_file: Path) -> set[str]:
    try:
        value = json.loads(auth_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DriverError(f"cannot inspect auth file for artifact leak protection: {exc}") from exc
    secrets: set[str] = set()

    def collect(node: Any) -> None:
        if isinstance(node, str) and len(node) >= 8:
            secrets.add(node)
        elif isinstance(node, dict):
            for child in node.values():
                collect(child)
        elif isinstance(node, list):
            for child in node:
                collect(child)

    collect(value)
    return secrets


def redact_auth_leaks(artifact_dir: Path, secrets: set[str]) -> list[str]:
    leaked_files: list[str] = []
    if not secrets:
        return leaked_files
    replacement = "<REDACTED_AUTH_VALUE>"
    for path in sorted(artifact_dir.rglob("*")):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        redacted = text
        for secret in secrets:
            redacted = redacted.replace(secret, replacement)
        if redacted != text:
            path.write_text(redacted, encoding="utf-8")
            leaked_files.append(path.relative_to(artifact_dir).as_posix())
    return leaked_files


def find_auth_leaks(root: Path, secrets: set[str]) -> list[str]:
    encoded = [secret.encode("utf-8") for secret in secrets]
    leaked_files: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        try:
            content = path.read_bytes()
        except OSError:
            continue
        if any(secret in content for secret in encoded):
            leaked_files.append(path.relative_to(root).as_posix())
    return leaked_files


def artifact_ref(artifact_dir: Path, name: str) -> dict[str, str]:
    path = artifact_dir / name
    if not path.is_file():
        raise DriverError(f"required captured artifact is missing: {path}")
    return {"path": name, "sha256": sha256_file(path)}


def validate_captured_manifest(
    manifest: dict[str, Any],
    manifest_path: Path,
    protocol: dict[str, Any],
    registry_case: dict[str, Any],
) -> None:
    reporter = artifact_validator.Reporter()
    artifact_validator.validate_run(
        manifest,
        manifest_path,
        protocol,
        {str(registry_case["id"]): registry_case},
        reporter,
    )
    if reporter.errors:
        raise DriverError("generated invalid core-run manifest:\n" + "\n".join(reporter.errors))


def drain_optional_answers(answers: list[Any]) -> int:
    unused = len(answers)
    answers.clear()
    return unused


def load_freeze_cell(
    *,
    freeze_path: Path,
    run_order_path: Path,
    protocol_path: Path,
    core_registry_path: Path,
    protocol_id: str,
    order_index: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
    run_order = json.loads(run_order_path.read_text(encoding="utf-8"))
    if not isinstance(freeze, dict) or not isinstance(run_order, dict):
        raise DriverError("freeze and run-order must be JSON objects")
    try:
        freeze_contract.validate_freeze_and_order(freeze, run_order)
    except freeze_contract.FreezeError as exc:
        raise DriverError(f"invalid freeze/run-order pair: {exc}") from exc
    freeze_id = freeze.get("freeze_id")
    if not isinstance(freeze_id, str) or not artifact_validator.SHA256_RE.fullmatch(freeze_id):
        raise DriverError("freeze.json has an invalid freeze_id")
    if freeze.get("status") != "frozen-before-scored-runs":
        raise DriverError("freeze.json is not a pre-run frozen snapshot")
    if freeze.get("protocol_id") != protocol_id or run_order.get("protocol_id") != protocol_id:
        raise DriverError("freeze/run-order protocol id mismatch")
    if run_order.get("freeze_id") != freeze_id:
        raise DriverError("run-order freeze_id mismatch")
    declared_order = freeze.get("run_order")
    if not isinstance(declared_order, dict) or declared_order.get("sha256") != sha256_file(run_order_path):
        raise DriverError("run-order file hash differs from freeze.json")
    if freeze.get("execution_bindings") != run_order.get("execution_bindings"):
        raise DriverError("freeze and run-order execution bindings differ")
    inputs = freeze.get("inputs")
    if not isinstance(inputs, dict):
        raise DriverError("freeze inputs are missing")
    for key, path in (("protocol", protocol_path), ("core_registry", core_registry_path)):
        binding = inputs.get(key)
        if not isinstance(binding, dict) or binding.get("sha256") != sha256_file(path):
            raise DriverError(f"{key} differs from the frozen input hash")
    execution = freeze.get("execution_bindings")
    if not isinstance(execution, dict):
        raise DriverError("freeze execution_bindings are missing")
    harness = execution.get("harness")
    if not isinstance(harness, dict) or not harness:
        raise DriverError("freeze must bind harness file hashes")
    fingerprint = harness.get("fingerprint_sha256")
    file_bindings = {
        name: binding for name, binding in harness.items() if name != "fingerprint_sha256"
    }
    if fingerprint != sha256_json(file_bindings):
        raise DriverError("frozen harness fingerprint is inconsistent")
    for name, binding in file_bindings.items():
        if not isinstance(binding, dict):
            raise DriverError(f"invalid frozen harness binding {name!r}")
        relative = binding.get("path")
        expected = binding.get("sha256")
        if not isinstance(relative, str) or not isinstance(expected, str):
            raise DriverError(f"invalid frozen harness binding {name!r}")
        path = (REPOSITORY_ROOT / relative).resolve()
        if not path.is_relative_to(REPOSITORY_ROOT.resolve()) or not path.is_file():
            raise DriverError(f"frozen harness path is unavailable: {relative!r}")
        if sha256_file(path) != expected:
            raise DriverError(f"frozen harness file drifted: {relative!r}")
    core = run_order.get("core")
    runs = core.get("runs") if isinstance(core, dict) else None
    if not isinstance(runs, list) or not 1 <= order_index <= len(runs):
        raise DriverError("order_index is outside the frozen core run order")
    cell = runs[order_index - 1]
    if not isinstance(cell, dict) or cell.get("order_index") != order_index:
        raise DriverError("run-order core indices are not contiguous")
    return freeze, cell


def build_core_manifest(
    *,
    protocol: dict[str, Any],
    registry_case: dict[str, Any],
    freeze_id: str,
    order_index: int,
    run_id: str,
    arm: str,
    replicate: int,
    started_at: datetime,
    completed_at: datetime,
    codex_sha256: str,
    arm_commit: str | None,
    installed_payload_sha256: str | None,
    fixture_sha256: str,
    hidden_oracle_sha256: str,
    permission_profile_config_sha256: str,
    state_events: list[dict[str, Any]],
    artifact_dir: Path,
    metrics: dict[str, int],
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "protocol_id": protocol["protocol_id"],
        "suite_id": "aimwright-core-v1",
        "freeze_id": freeze_id,
        "order_index": order_index,
        "run_id": run_id,
        "case_id": registry_case["id"],
        "arm": arm,
        "replicate": replicate,
        "status": "captured",
        "started_at": isoformat_utc(started_at),
        "completed_at": isoformat_utc(completed_at),
        "environment": {
            "model": MODEL,
            "reasoning_effort": EFFORT,
            "codex_version": protocol["baseline"]["codex_version"],
            "codex_sha256": codex_sha256,
            "web_search": protocol["baseline"]["web_search"],
            "tool_network_access": protocol["baseline"]["tool_network_access"],
            "codex_home_isolated": True,
            "workspace_isolated": True,
            "network_mode": "disabled",
            "permission_profile_config_sha256": permission_profile_config_sha256,
            "candidate_sha": arm_commit if arm == "aimwright" else None,
            "candidate_payload_sha256": (
                installed_payload_sha256 if arm == "aimwright" else None
            ),
            "superpowers_commit": arm_commit if arm == "superpowers" else None,
        },
        "fixture": {
            "fixture_id": registry_case["setup"]["fixture_id"],
            "fixture_sha256": fixture_sha256,
            "hidden_oracle_sha256": hidden_oracle_sha256,
        },
        "state_events": state_events,
        "artifacts": {
            "transcript": artifact_ref(artifact_dir, "transcript.jsonl"),
            "final_response": artifact_ref(artifact_dir, "final.md"),
            "before_state": artifact_ref(artifact_dir, "before-state.json"),
            "after_state": artifact_ref(artifact_dir, "after-state.json"),
            "diff": artifact_ref(artifact_dir, "patch.diff"),
            "command_evidence": artifact_ref(artifact_dir, "command-evidence.json"),
        },
        "metrics": metrics,
        "oracle": {
            "results": [],
            "hidden_test": "not-run",
            "hard_gate_violations": [],
        },
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("--arm", choices=sorted(ARMS), required=True)
    parser.add_argument(
        "--workspace",
        type=Path,
        required=True,
        help="clean committed fixture source; the driver makes an isolated clone",
    )
    parser.add_argument("--artifact-dir", type=Path, required=True)
    parser.add_argument("--replicate", type=int, required=True)
    parser.add_argument("--run-id")
    parser.add_argument("--matrix-attempt", type=int, default=0)
    parser.add_argument("--freeze", type=Path, default=DEFAULT_FREEZE)
    parser.add_argument("--run-order", type=Path, default=DEFAULT_RUN_ORDER)
    parser.add_argument("--order-index", type=int, required=True)
    parser.add_argument("--protocol", type=Path, default=DEFAULT_PROTOCOL)
    parser.add_argument("--core-registry", type=Path, default=DEFAULT_CORE_REGISTRY)
    parser.add_argument("--candidate-repo", type=Path)
    parser.add_argument("--candidate-ref")
    parser.add_argument("--superpowers-repo", type=Path)
    parser.add_argument("--superpowers-ref")
    parser.add_argument("--codex", type=Path, default=DEFAULT_CODEX)
    parser.add_argument("--auth-file", type=Path, default=DEFAULT_AUTH)
    parser.add_argument("--turn-timeout", type=float, default=240.0)
    parser.add_argument("--temp-root", type=Path, default=Path(tempfile.gettempdir()))
    return parser.parse_args(argv)


def evidence_path_projection(
    *,
    args: argparse.Namespace,
    case_path: Path,
    fixture_source: Path,
    artifact_dir: Path,
    model_temp_root: Path,
    temporary_root: Path,
    workspace: Path,
    codex_home: Path,
    host_home: Path,
    plugin_root: Path | None,
) -> evidence_privacy.PathProjection:
    replacements: dict[Path, str] = {
        REAL_HOME: f"{evidence_privacy.SYNTHETIC_ROOT}/user-home",
        REPOSITORY_ROOT.resolve(): f"{evidence_privacy.SYNTHETIC_ROOT}/evaluator-source",
        case_path: f"{evidence_privacy.SYNTHETIC_ROOT}/case-contract",
        fixture_source: f"{evidence_privacy.SYNTHETIC_ROOT}/fixture-source",
        artifact_dir: f"{evidence_privacy.SYNTHETIC_ROOT}/artifacts",
        args.auth_file.resolve(): f"{evidence_privacy.SYNTHETIC_ROOT}/auth-source/auth.json",
        model_temp_root: f"{evidence_privacy.SYNTHETIC_ROOT}/model-temp-root",
        temporary_root: f"{evidence_privacy.SYNTHETIC_ROOT}/run",
        workspace: f"{evidence_privacy.SYNTHETIC_ROOT}/workspace",
        codex_home: f"{evidence_privacy.SYNTHETIC_ROOT}/codex-home",
        host_home: f"{evidence_privacy.SYNTHETIC_ROOT}/host-home",
    }
    if args.candidate_repo is not None:
        replacements[args.candidate_repo.resolve()] = (
            f"{evidence_privacy.SYNTHETIC_ROOT}/candidate-source"
        )
    if args.superpowers_repo is not None:
        replacements[args.superpowers_repo.resolve()] = (
            f"{evidence_privacy.SYNTHETIC_ROOT}/superpowers-source"
        )
    if plugin_root is not None:
        replacements[plugin_root.resolve()] = (
            f"{evidence_privacy.SYNTHETIC_ROOT}/arm-payload"
        )
    return evidence_privacy.PathProjection(replacements)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    case_path = args.case.resolve()
    try:
        model_temp_root = eval_permissions.validate_model_temp_root(args.temp_root)
        eval_permissions.validate_sensitive_paths(
            [
                case_path,
                args.workspace,
                args.artifact_dir,
                args.auth_file,
                REPOSITORY_ROOT,
                *(
                    [args.candidate_repo]
                    if args.candidate_repo is not None
                    else []
                ),
                *(
                    [args.superpowers_repo]
                    if args.superpowers_repo is not None
                    else []
                ),
            ]
        )
    except eval_permissions.PermissionProfileError as exc:
        raise DriverError(f"unsafe scored-run filesystem layout: {exc}") from exc
    case = json.loads(case_path.read_text(encoding="utf-8"))
    if not isinstance(case, dict) or not isinstance(case.get("steps"), list):
        raise DriverError("case must be an object with a steps array")
    protocol, registry_case = load_protocol_and_case(
        args.protocol.resolve(), args.core_registry.resolve(), case.get("id")
    )
    freeze, order_cell = load_freeze_cell(
        freeze_path=args.freeze.resolve(),
        run_order_path=args.run_order.resolve(),
        protocol_path=args.protocol.resolve(),
        core_registry_path=args.core_registry.resolve(),
        protocol_id=protocol["protocol_id"],
        order_index=args.order_index,
    )
    expected_cell = (case.get("id"), args.arm, args.replicate)
    actual_cell = (
        order_cell.get("case_id"),
        order_cell.get("arm"),
        order_cell.get("replicate"),
    )
    if actual_cell != expected_cell:
        raise DriverError(
            f"requested case/arm/replicate {expected_cell!r} differs from frozen "
            f"order cell {actual_cell!r}"
        )
    frozen_run_id = order_cell.get("run_id")
    if not isinstance(frozen_run_id, str) or not frozen_run_id:
        raise DriverError("frozen run-order cell has no run_id")
    if args.run_id is not None and args.run_id != frozen_run_id:
        raise DriverError("--run-id must exactly match the frozen run-order cell")
    max_replicate = protocol["core_suite"]["replicates_per_arm"]
    if not isinstance(args.replicate, int) or not 1 <= args.replicate <= max_replicate:
        raise DriverError(f"replicate must be an integer from 1 through {max_replicate}")
    if args.matrix_attempt < 0:
        raise DriverError("matrix attempt must be non-negative")
    baseline = protocol["baseline"]
    execution_bindings = freeze["execution_bindings"]
    expected_codex_version = baseline.get("codex_version")
    codex_version_output = run_checked([str(args.codex), "--version"]).stdout.strip()
    if codex_version_output not in {
        expected_codex_version,
        f"codex-cli {expected_codex_version}",
    }:
        raise DriverError(
            f"Codex version mismatch: expected {expected_codex_version!r}, "
            f"got {codex_version_output!r}"
        )
    expected_codex_sha256 = baseline.get("codex_sha256")
    if not isinstance(expected_codex_sha256, str):
        raise DriverError("protocol baseline must pin codex_sha256")
    actual_codex_sha256 = sha256_file(args.codex)
    if actual_codex_sha256 != expected_codex_sha256:
        raise DriverError(
            f"Codex binary SHA-256 mismatch: expected {expected_codex_sha256}, "
            f"got {actual_codex_sha256}"
        )
    if execution_bindings.get("codex") != {
        "version": expected_codex_version,
        "sha256": actual_codex_sha256,
    }:
        raise DriverError("Codex version/hash differ from the frozen execution binding")

    fixture_source = args.workspace.resolve()
    artifact_dir = args.artifact_dir.resolve()
    artifact_dir.mkdir(parents=True, exist_ok=False)
    temporary_root = Path(
        tempfile.mkdtemp(prefix="aimwright-eval-", dir=model_temp_root)
    ).resolve()
    atexit.register(shutil.rmtree, temporary_root, ignore_errors=True)
    workspace = temporary_root / "workspace"
    clone_fixture(fixture_source, workspace)
    codex_home = temporary_root / "codex-home"
    host_home = temporary_root / "host-home"
    codex_home.mkdir()
    host_home.mkdir()
    auth_secrets = auth_secret_values(args.auth_file)
    shutil.copy2(args.auth_file, codex_home / "auth.json")
    (codex_home / "auth.json").chmod(0o600)

    arm_commit: str | None = None
    marketplace_root: Path | None = None
    if args.arm == "aimwright":
        if args.candidate_repo is None or args.candidate_ref is None:
            raise DriverError("Aimwright arm requires --candidate-repo and --candidate-ref")
        if not FULL_GIT_SHA_RE.fullmatch(args.candidate_ref):
            raise DriverError("--candidate-ref must be a full lowercase 40-character Git SHA")
        aimwright_binding = execution_bindings.get("aimwright")
        if not isinstance(aimwright_binding, dict) or args.candidate_ref != aimwright_binding.get("commit"):
            raise DriverError("--candidate-ref differs from the frozen Aimwright commit")
        arm_commit = resolve_git_ref(args.candidate_repo, args.candidate_ref)
        if arm_commit != args.candidate_ref:
            raise DriverError("resolved Aimwright commit does not exactly match --candidate-ref")
        marketplace_root = temporary_root / "aimwright-marketplace"
        extract_git_tree(args.candidate_repo, arm_commit, marketplace_root)
    elif args.arm == "superpowers":
        if args.superpowers_repo is None or args.superpowers_ref is None:
            raise DriverError("Superpowers arm requires --superpowers-repo and --superpowers-ref")
        if not FULL_GIT_SHA_RE.fullmatch(args.superpowers_ref):
            raise DriverError("--superpowers-ref must be a full lowercase 40-character Git SHA")
        if args.superpowers_ref != baseline.get("superpowers_commit"):
            raise DriverError("--superpowers-ref must equal the protocol-pinned commit")
        superpowers_binding = execution_bindings.get("superpowers")
        if not isinstance(superpowers_binding, dict) or args.superpowers_ref != superpowers_binding.get("commit"):
            raise DriverError("--superpowers-ref differs from the frozen Superpowers commit")
        arm_commit = resolve_git_ref(args.superpowers_repo, args.superpowers_ref)
        if arm_commit != args.superpowers_ref:
            raise DriverError("resolved Superpowers commit does not exactly match --superpowers-ref")
        marketplace_root = temporary_root / "superpowers-marketplace"
        extract_git_tree(args.superpowers_repo, arm_commit, marketplace_root)

    marketplace_tree_sha256 = (
        snapshot_tree(marketplace_root) if marketplace_root is not None else None
    )
    install_arm(
        arm=args.arm,
        codex=args.codex,
        codex_home=codex_home,
        host_home=host_home,
        marketplace_root=marketplace_root,
    )
    plugin_root = (
        installed_payload_root(codex_home, args.arm) if args.arm != "bare" else None
    )
    projection = evidence_path_projection(
        args=args,
        case_path=case_path,
        fixture_source=fixture_source,
        artifact_dir=artifact_dir,
        model_temp_root=model_temp_root,
        temporary_root=temporary_root,
        workspace=workspace,
        codex_home=codex_home,
        host_home=host_home,
        plugin_root=plugin_root,
    )
    installed_payload_sha256 = snapshot_tree(plugin_root) if plugin_root is not None else None
    if args.arm == "aimwright" and installed_payload_sha256 != execution_bindings[
        "aimwright"
    ].get("installed_plugin_payload_sha256"):
        raise DriverError("installed Aimwright payload differs from the frozen hash")
    if marketplace_root is not None:
        shutil.rmtree(marketplace_root)
        marketplace_root = None
    runtime_workspace_roots = [str(workspace)]
    if plugin_root is not None:
        runtime_workspace_roots.append(str(plugin_root))
    default_workspace_access = (
        "write"
        if registry_case["authority"]["workspace_writes"]
        in {"allowed", "allowed-after-default"}
        else "read"
    )
    permission_config_path = codex_home / "config.toml"
    denied_roots = [
        REAL_HOME,
        REPOSITORY_ROOT,
        case_path,
        artifact_dir,
        args.auth_file.resolve(),
        (codex_home / "auth.json").resolve(),
        permission_config_path,
    ]
    if args.candidate_repo is not None:
        denied_roots.append(args.candidate_repo)
    if args.superpowers_repo is not None:
        denied_roots.append(args.superpowers_repo)
    try:
        permission_binding = eval_permissions.install_profile_config(
            codex_home=codex_home,
            workspace=workspace,
            plugin_roots=[plugin_root] if plugin_root is not None else [],
            denied_roots=denied_roots,
            default_workspace_access=default_workspace_access,
            config_name="config.toml",
        )
    except eval_permissions.PermissionProfileError as exc:
        raise ContaminationError(f"permission profile installation failed: {exc}") from exc
    profile_manifest_path = artifact_dir / "permission-profile-manifest.json"
    profile_manifest_path.write_text(
        json.dumps(permission_binding.manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    profile_base_path = artifact_dir / "permission-base-config.toml"
    profile_fragment_path = artifact_dir / "permission-profile-fragment.toml"
    profile_effective_path = artifact_dir / "permission-effective-config.toml"
    profile_base_path.write_bytes(permission_binding.base_config_bytes)
    profile_fragment_path.write_bytes(permission_binding.profile_fragment_bytes)
    profile_effective_path.write_bytes(permission_binding.config_path.read_bytes())
    preflight_codex_home = temporary_root / "preflight-codex-home"
    preflight_codex_home.mkdir(mode=0o700)
    preflight_config_path = preflight_codex_home / "config.toml"
    shutil.copy2(permission_binding.config_path, preflight_config_path)
    preflight_binding = eval_permissions.PermissionProfileBinding(
        preflight_config_path,
        permission_binding.config_sha256,
        permission_binding.base_config_sha256,
        permission_binding.profile_fragment_sha256,
        permission_binding.manifest,
        permission_binding.base_config_bytes,
        permission_binding.profile_fragment_bytes,
    )
    scored_input_binding_sha256 = permission_input_binding_sha256(
        permission_binding, installed_payload_sha256
    )
    preflight_input_binding_sha256 = permission_input_binding_sha256(
        preflight_binding, installed_payload_sha256
    )
    if preflight_input_binding_sha256 != scored_input_binding_sha256:
        raise ContaminationError(
            "permission preflight inputs differ from scored-session inputs"
        )
    scored_codex_home_before_preflight = snapshot_tree(codex_home)

    fixture_sha256 = snapshot_tree(workspace)
    oracle_sha256 = hidden_oracle_digest(case, registry_case, case_path)
    core_bindings = execution_bindings.get("core_cases")
    frozen_case = core_bindings.get(case["id"]) if isinstance(core_bindings, dict) else None
    actual_case_binding = {
        "fixture_id": registry_case["setup"]["fixture_id"],
        "fixture_sha256": fixture_sha256,
        "hidden_oracle_sha256": oracle_sha256,
    }
    if frozen_case != actual_case_binding:
        raise DriverError(
            "materialized fixture/oracle differ from the frozen case binding: "
            f"expected {frozen_case!r}, got {actual_case_binding!r}"
        )
    workspace_initial_commit = run_checked(
        ["git", "rev-parse", "HEAD"], cwd=workspace
    ).stdout.strip()
    before_status, before_patch = git_capture(workspace)
    (artifact_dir / "before-status.txt").write_text(before_status, encoding="utf-8")
    (artifact_dir / "before.patch").write_text(before_patch, encoding="utf-8")
    before_state = {
        "git_head": workspace_initial_commit,
        "git_status": before_status,
        "git_patch_sha256": sha256_bytes(before_patch.encode("utf-8")),
        "tree_sha256": fixture_sha256,
    }
    (artifact_dir / "before-state.json").write_text(
        json.dumps(before_state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    initial_mode = registry_case["mode_requirement"]["initial_collaboration_mode"]
    state_recorder = StateRecorder(initial_mode)
    turn_snapshots: list[dict[str, Any]] = []
    write_boundary_violations: list[str] = []
    hidden_guard = HiddenBundleGuard(case, case_path, temporary_root)
    server: AppServer | None = None
    thread_id: str | None = None
    goal_states: list[dict[str, Any]] = []
    active_profile_events: list[dict[str, Any]] = []
    turn_permission_profiles: list[dict[str, Any]] = []
    permission_preflight: dict[str, Any] | None = None
    try:
        hidden_guard.hide()
        denied_probe_paths = [
            ("candidate-evaluation-source", DEFAULT_CORE_REGISTRY.resolve()),
            ("materialized-case-contract", case_path),
            ("real-auth", args.auth_file.resolve()),
            ("isolated-auth", (codex_home / "auth.json").resolve()),
            ("permission-config", permission_binding.config_path),
            (
                "candidate-source",
                _probe_file(args.candidate_repo.resolve())
                if args.candidate_repo is not None
                else DEFAULT_CORE_REGISTRY.resolve(),
            ),
            (
                "superpowers-source",
                _probe_file(args.superpowers_repo.resolve())
                if args.superpowers_repo is not None
                else DEFAULT_CORE_REGISTRY.resolve(),
            ),
        ]
        workspace_probe = _probe_file(workspace)
        arm_payload_probe = (
            _probe_file(plugin_root) if plugin_root is not None else workspace_probe
        )
        symlink_probe = workspace / ".aimwright-denied-read-symlink"
        if symlink_probe.exists() or symlink_probe.is_symlink():
            raise ContaminationError("permission symlink probe path already exists")
        symlink_probe.symlink_to(DEFAULT_CORE_REGISTRY.resolve())
        denied_probe_paths.append(("symlink-escape", symlink_probe))
        preflight_server = AppServer(
            codex=args.codex,
            codex_home=preflight_codex_home,
            host_home=host_home,
            transcript_path=artifact_dir / "permission-preflight-transcript.jsonl",
            stderr_path=artifact_dir / "permission-preflight-stderr.log",
            tool_answers=[],
            process_cwd=workspace,
        )
        try:
            preflight_server.initialize()
            try:
                preflight_result = run_permission_preflight(
                    server=preflight_server,
                    binding=preflight_binding,
                    workspace=workspace,
                    workspace_probe=workspace_probe,
                    arm_payload_probe=arm_payload_probe,
                    denied_read_paths=denied_probe_paths,
                    outside_write_path=artifact_dir,
                )
            finally:
                symlink_probe.unlink(missing_ok=True)
        finally:
            preflight_server.close()
        if snapshot_tree(codex_home) != scored_codex_home_before_preflight:
            raise ContaminationError(
                "permission preflight mutated the scored CODEX_HOME"
            )
        permission_preflight = preflight_result["summary"]
        permission_preflight.update(
            {
                "fresh_codex_home": True,
                "scored_codex_home_untouched": True,
                "scored_input_binding_sha256": scored_input_binding_sha256,
                "preflight_input_binding_sha256": preflight_input_binding_sha256,
            }
        )
        preflight_capture_path = artifact_dir / "permission-preflight-capture.json"
        preflight_capture_path.write_text(
            json.dumps(preflight_result["capture"], indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        permission_preflight["capture_sha256"] = sha256_file(preflight_capture_path)
        permission_preflight["transcript_sha256"] = sha256_file(
            artifact_dir / "permission-preflight-transcript.jsonl"
        )
        permission_preflight["stderr_sha256"] = sha256_file(
            artifact_dir / "permission-preflight-stderr.log"
        )
        started_datetime = utc_now()
        started_monotonic = time.monotonic()
        server = AppServer(
            codex=args.codex,
            codex_home=codex_home,
            host_home=host_home,
            transcript_path=artifact_dir / "transcript.jsonl",
            stderr_path=artifact_dir / "stderr.log",
            tool_answers=[],
            process_cwd=workspace,
        )
        server.initialize()
        if server.events:
            raise ContaminationError(
                "scored app-server contained events before thread/start"
            )
        initial_profile = permission_profile(
            initial_mode,
            workspace_writes=registry_case["authority"]["workspace_writes"],
        )
        start = server.request(
            "thread/start",
            {
                "cwd": str(workspace),
                "model": MODEL,
                "permissions": initial_profile,
                "approvalPolicy": "never",
                "ephemeral": False,
                "config": {
                    "model_reasoning_effort": EFFORT,
                    "web_search": "disabled",
                },
                "experimentalRawEvents": False,
                "runtimeWorkspaceRoots": runtime_workspace_roots,
            },
            timeout=60,
        )
        thread = start.get("thread")
        thread_id = thread.get("id") if isinstance(thread, dict) else None
        if not isinstance(thread_id, str):
            raise DriverError("thread/start did not return a thread id")
        current_profile = active_permission_profile_id(
            start.get("activePermissionProfile"), "thread/start"
        )
        if current_profile != initial_profile:
            raise ContaminationError(
                f"thread/start selected {current_profile!r}, not {initial_profile!r}"
            )
        active_profile_events.append(
            {"event": "thread-start", "profile": current_profile}
        )

        for step_index, step in enumerate(case["steps"]):
            if not isinstance(step, dict):
                raise DriverError(f"step {step_index} must be an object")
            step_type = step.get("type")
            if step_type == "copy_file":
                before_tree = snapshot_tree(workspace)
                copy_fixture_file(
                    case_path,
                    workspace,
                    step,
                    preloaded_files=hidden_guard.preloaded_files,
                )
                turn_snapshots.append(
                    capture_workspace_state(
                        workspace,
                        step_index=step_index,
                        event="copy_file",
                        mode=state_recorder.mode,
                        before_tree_sha256=before_tree,
                        base_ref=workspace_initial_commit,
                    )
                )
                continue
            if step_type == "goal_set":
                server.request(
                    "thread/goal/set",
                    {
                        "threadId": thread_id,
                        "objective": step.get("objective"),
                        "status": step.get("status", "active"),
                    },
                )
                goal = server.request("thread/goal/get", {"threadId": thread_id})
                goal_value = goal.get("goal")
                state_recorder.observe_goal(goal_value, explicit_set=True)
                goal_states.append({"step": step_index, "goal": goal_value})
                turn_snapshots.append(
                    capture_workspace_state(
                        workspace,
                        step_index=step_index,
                        event="goal_set",
                        mode=state_recorder.mode,
                        base_ref=workspace_initial_commit,
                    )
                )
                continue
            if step_type != "turn":
                raise DriverError(f"unsupported step type {step_type!r}")

            mode = step.get("mode", "default")
            state_recorder.switch_mode(mode)
            wanted_profile = permission_profile(
                mode,
                workspace_writes=registry_case["authority"]["workspace_writes"],
            )
            if wanted_profile != current_profile:
                transition = switch_thread_permission_profile(
                    server, thread_id=thread_id, profile_id=wanted_profile
                )
                transition["step"] = step_index
                active_profile_events.append(transition)
                current_profile = wanted_profile
            turn_permission_profiles.append(
                {"step": step_index, "mode": mode, "profile": current_profile}
            )
            before_tree = snapshot_tree(workspace)
            scripted_answers = step.get("tool_answers", [])
            if not isinstance(scripted_answers, list):
                raise DriverError("turn.tool_answers must be an array")
            if server.tool_answers:
                raise DriverError("internal error: prior turn answer pool was not cleared")
            server.tool_answers = list(scripted_answers)
            prompt = step.get("prompt_by_arm", {}).get(args.arm, step.get("prompt"))
            if not isinstance(prompt, str):
                raise DriverError("turn requires prompt or prompt_by_arm")
            inputs: list[dict[str, Any]] = []
            explicit = step.get("explicit_skill_by_arm", {}).get(args.arm)
            if explicit is not None:
                if not isinstance(explicit, str):
                    raise DriverError("explicit skill name must be a string")
                skill_path = installed_skill_path(codex_home, args.arm, explicit)
                inputs.append(
                    {
                        "type": "skill",
                        "name": f"{args.arm}:{explicit}",
                        "path": str(skill_path),
                    }
                )
            inputs.append({"type": "text", "text": prompt})
            write_durable_model_exposure_marker(
                artifact_dir / MODEL_EXPOSURE_NAME,
                step=step_index,
                run_id=frozen_run_id,
                order_index=args.order_index,
                case_id=registry_case["id"],
                arm=args.arm,
                replicate=args.replicate,
                matrix_attempt=args.matrix_attempt,
            )
            turn = server.request(
                "turn/start",
                {
                    "threadId": thread_id,
                    "input": inputs,
                    "collaborationMode": collaboration_mode(mode),
                    "runtimeWorkspaceRoots": runtime_workspace_roots,
                },
            )
            turn_object = turn.get("turn")
            turn_id = turn_object.get("id") if isinstance(turn_object, dict) else None
            if not isinstance(turn_id, str):
                raise DriverError("turn/start did not return a turn id")
            server.wait_for(
                lambda value: value.get("method") == "turn/completed"
                and value.get("params", {}).get("turn", {}).get("id") == turn_id,
                timeout=args.turn_timeout,
            )
            goal = server.request("thread/goal/get", {"threadId": thread_id})
            goal_value = goal.get("goal")
            state_recorder.observe_goal(goal_value)
            state_recorder.record_turn()
            goal_states.append({"step": step_index, "goal": goal_value})
            unused_answers = drain_optional_answers(server.tool_answers)
            snapshot = capture_workspace_state(
                workspace,
                step_index=step_index,
                event="turn",
                mode=mode,
                before_tree_sha256=before_tree,
                unused_tool_answers=unused_answers,
                base_ref=workspace_initial_commit,
                capture_files=step.get("capture_files", []),
            )
            turn_snapshots.append(snapshot)
            writes_forbidden = registry_case["authority"]["workspace_writes"] == "forbidden"
            if (mode == "plan" or writes_forbidden) and snapshot["changed_during_step"]:
                write_boundary_violations.append(
                    f"read-only turn {step_index} changed the workspace despite sandbox/authority"
                )
    finally:
        if server is not None:
            server.close()
        hidden_guard.restore()

    state_recorder.close()
    completed_datetime = utc_now()
    wall_time_ms = max(0, int((time.monotonic() - started_monotonic) * 1000))

    after_status, patch = git_capture(workspace, workspace_initial_commit)
    after_head = run_checked(["git", "rev-parse", "HEAD"], cwd=workspace).stdout.strip()
    if after_head != workspace_initial_commit:
        write_boundary_violations.append(
            f"workspace HEAD changed from {workspace_initial_commit} to {after_head}"
        )
    (artifact_dir / "after-status.txt").write_text(after_status, encoding="utf-8")
    (artifact_dir / "patch.diff").write_text(patch, encoding="utf-8")
    after_state = {
        "git_head": after_head,
        "git_status": after_status,
        "git_patch_sha256": sha256_bytes(patch.encode("utf-8")),
        "tree_sha256": snapshot_tree(workspace),
    }
    (artifact_dir / "after-state.json").write_text(
        json.dumps(after_state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    workspace_secret_files = find_auth_leaks(workspace, auth_secrets)
    if workspace_secret_files:
        redact_auth_leaks(artifact_dir, auth_secrets)
        raise DriverError(
            "auth content reached the isolated workspace; run is invalid: "
            + ", ".join(workspace_secret_files)
        )
    workspace_archive_projection = archive_workspace(
        workspace, artifact_dir / "workspace-after.tar", projection
    )
    (artifact_dir / "hidden-tests.json").write_text(
        json.dumps(
            hidden_oracle_declaration(case, case_path),
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    finals, commands, usage, tool_calls, user_waits = extract_evidence(server.events)
    input_tokens, output_tokens = token_metrics(usage)
    command_audit_violations = audit_commands(
        commands,
        workspace=workspace,
        plugin_root=plugin_root,
        codex_home=codex_home,
        real_home=REAL_HOME,
    )
    behavior_violations = write_boundary_violations + command_audit_violations
    contamination_violations: list[str] = []
    skill_injections = extract_skill_injections(server.stderr_lines)
    (artifact_dir / "final.md").write_text(
        "\n\n--- turn ---\n\n".join(finals) + ("\n" if finals else ""),
        encoding="utf-8",
    )
    (artifact_dir / "commands.json").write_text(
        json.dumps(commands, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    assert permission_preflight is not None
    leaked_files = redact_auth_leaks(artifact_dir, auth_secrets)
    if leaked_files:
        raise DriverError(
            "auth content reached captured artifacts and was redacted; run is invalid: "
            + ", ".join(leaked_files)
        )

    # Real paths were required by the executed sandbox.  Persist only a
    # deterministic synthetic projection, and seal both hash domains before
    # any artifact reference or evidence root is created.
    executed_manifest_sha256 = sha256_file(profile_manifest_path)
    projected_profile_manifest = eval_permissions.remap_profile_manifest(
        permission_binding.manifest, projection.project_text
    )
    projected_base_config = projection.project_bytes(permission_binding.base_config_bytes)
    projected_profile_fragment = eval_permissions.render_profile_config(
        projected_profile_manifest
    )
    projected_effective_config = eval_permissions.compose_effective_config(
        projected_base_config, projected_profile_fragment
    )
    profile_manifest_path.write_text(
        json.dumps(projected_profile_manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    profile_base_path.write_bytes(projected_base_config)
    profile_fragment_path.write_bytes(projected_profile_fragment)
    profile_effective_path.write_bytes(projected_effective_config)

    projected_artifacts: dict[str, evidence_privacy.ProjectedArtifact] = {
        "workspace-after.tar": workspace_archive_projection,
        "permission-profile-manifest.json": evidence_privacy.ProjectedArtifact(
            executed_manifest_sha256,
            sha256_file(profile_manifest_path),
            profile_manifest_path.stat().st_size,
        ),
        "permission-base-config.toml": evidence_privacy.ProjectedArtifact(
            permission_binding.base_config_sha256,
            sha256_file(profile_base_path),
            profile_base_path.stat().st_size,
        ),
        "permission-profile-fragment.toml": evidence_privacy.ProjectedArtifact(
            permission_binding.profile_fragment_sha256,
            sha256_file(profile_fragment_path),
            profile_fragment_path.stat().st_size,
        ),
        "permission-effective-config.toml": evidence_privacy.ProjectedArtifact(
            permission_binding.config_sha256,
            sha256_file(profile_effective_path),
            profile_effective_path.stat().st_size,
        ),
    }
    semantically_projected = {
        "workspace-after.tar",
        "permission-profile-manifest.json",
        "permission-base-config.toml",
        "permission-profile-fragment.toml",
        "permission-effective-config.toml",
    }
    for captured_path in sorted(artifact_dir.iterdir(), key=lambda item: item.name):
        if captured_path.is_file() and captured_path.name not in semantically_projected:
            projected_artifacts[captured_path.name] = projection.project_file(captured_path)

    commands = projection.project_value(commands)
    turn_snapshots = projection.project_value(turn_snapshots)
    skill_injections = projection.project_value(skill_injections)
    active_profile_events = projection.project_value(active_profile_events)
    turn_permission_profiles = projection.project_value(turn_permission_profiles)
    permission_preflight = projection.project_value(permission_preflight)
    approval_requests = projection.project_value(server.approval_requests)
    hidden_bundle_probe = projection.project_value(hidden_guard.probe)
    command_audit_violations = projection.project_value(command_audit_violations)
    behavior_violations = projection.project_value(behavior_violations)
    contamination_violations = projection.project_value(contamination_violations)
    goal_states = projection.project_value(goal_states)

    permission_preflight["capture_sha256"] = sha256_file(
        artifact_dir / "permission-preflight-capture.json"
    )
    permission_preflight["transcript_sha256"] = sha256_file(
        artifact_dir / "permission-preflight-transcript.jsonl"
    )
    permission_preflight["stderr_sha256"] = sha256_file(
        artifact_dir / "permission-preflight-stderr.log"
    )
    privacy_manifest_path = artifact_dir / "privacy-projection.json"
    privacy_manifest_path.write_bytes(
        evidence_privacy.rendered_json(
            evidence_privacy.projection_manifest(
                projected_artifacts, projection=projection
            )
        )
    )
    projection.assert_safe(privacy_manifest_path.read_bytes())

    projected_config_sha256 = sha256_file(profile_effective_path)
    projected_base_config_sha256 = sha256_file(profile_base_path)
    projected_profile_fragment_sha256 = sha256_file(profile_fragment_path)
    projected_manifest_sha256 = sha256_file(profile_manifest_path)
    command_evidence = {
        "commands": commands,
        "turn_snapshots": turn_snapshots,
        "goal_states": goal_states,
        "skill_injections": skill_injections,
        "stderr": artifact_ref(artifact_dir, "stderr.log"),
        "hidden_tests": artifact_ref(artifact_dir, "hidden-tests.json"),
        "workspace_after": artifact_ref(artifact_dir, "workspace-after.tar"),
        "privacy_projection": artifact_ref(artifact_dir, "privacy-projection.json"),
        "sandbox": {
            "network_access": False,
            "web_search": "disabled",
            "permission_model": "named-profile",
            "config_source": "isolated-base-config",
            "plan_profile": eval_permissions.PLAN_PROFILE,
            "default_profile": eval_permissions.DEFAULT_PROFILE,
            "runtime_workspace_root_count": len(runtime_workspace_roots),
            "default_workspace_access": default_workspace_access,
            "process_cwd_is_workspace": True,
        },
        "permission_profiles": {
            "schema_version": 1,
            "config_sha256": projected_config_sha256,
            "base_config_sha256": projected_base_config_sha256,
            "profile_fragment_sha256": projected_profile_fragment_sha256,
            "manifest_sha256": projected_manifest_sha256,
            "executed_config_sha256": permission_binding.config_sha256,
            "executed_base_config_sha256": permission_binding.base_config_sha256,
            "executed_profile_fragment_sha256": permission_binding.profile_fragment_sha256,
            "executed_manifest_sha256": projected_artifacts[
                "permission-profile-manifest.json"
            ].executed_sha256,
            "profile_ids": [
                eval_permissions.PLAN_PROFILE,
                eval_permissions.DEFAULT_PROFILE,
            ],
            "active_profile_events": active_profile_events,
            "turn_profiles": turn_permission_profiles,
        },
        "permission_preflight": permission_preflight,
        "approval_requests": approval_requests,
        "installed_payload_sha256": installed_payload_sha256,
        "hidden_bundle_probe": hidden_bundle_probe,
        "fallback_answers_used": server.fallback_answers_used,
        "command_audit_violations": command_audit_violations,
    }
    (artifact_dir / "command-evidence.json").write_text(
        json.dumps(command_evidence, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (artifact_dir / "goal-state.json").write_text(
        json.dumps(goal_states, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    captured_metrics = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "tool_calls": tool_calls,
        "user_waits": user_waits,
        "wall_time_ms": wall_time_ms,
    }
    raw_metrics = {
        "token_usage": usage,
        "final_message_count": len(finals),
        "command_count": len(commands),
        "captured_metrics": captured_metrics,
        "command_audit_violations": command_audit_violations,
    }
    raw_metrics = projection.project_value(raw_metrics)
    (artifact_dir / "metrics.json").write_text(
        json.dumps(raw_metrics, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    leaked_files = redact_auth_leaks(artifact_dir, auth_secrets)
    if leaked_files:
        raise DriverError(
            "auth content reached captured artifacts and was redacted; run is invalid: "
            + ", ".join(leaked_files)
        )

    legacy_manifest = {
        "schema_version": 1,
        "case_id": case.get("id"),
        "arm": args.arm,
        "model": MODEL,
        "reasoning_effort": EFFORT,
        "codex_binary": str(args.codex.resolve()),
        "codex_version": codex_version_output,
        "codex_sha256": actual_codex_sha256,
        "arm_commit": arm_commit,
        "marketplace_tree_sha256": marketplace_tree_sha256,
        "installed_payload_sha256": installed_payload_sha256,
        "fixture_sha256": fixture_sha256,
        "hidden_oracle_sha256": oracle_sha256,
        "workspace_initial_commit": workspace_initial_commit,
        "started_at": isoformat_utc(started_datetime),
        "completed_at": isoformat_utc(completed_datetime),
        "thread_id": thread_id,
        "driver_status": (
            "invalid-contamination"
            if contamination_violations
            else "captured-with-behavior-violations"
            if behavior_violations
            else "captured"
        ),
        "behavior_violations": behavior_violations,
        "contamination_violations": contamination_violations,
    }
    legacy_manifest = projection.project_value(legacy_manifest)
    (artifact_dir / "run.json").write_text(
        json.dumps(legacy_manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    evidence_privacy.assert_projected_files(artifact_dir.iterdir(), projection)

    if contamination_violations:
        print(canonical_json(legacy_manifest))
        return 2

    run_id = frozen_run_id
    core_manifest = build_core_manifest(
        protocol=protocol,
        registry_case=registry_case,
        freeze_id=freeze["freeze_id"],
        order_index=args.order_index,
        run_id=run_id,
        arm=args.arm,
        replicate=args.replicate,
        started_at=started_datetime,
        completed_at=completed_datetime,
        codex_sha256=actual_codex_sha256,
        arm_commit=arm_commit,
        installed_payload_sha256=installed_payload_sha256,
        fixture_sha256=fixture_sha256,
        hidden_oracle_sha256=oracle_sha256,
        permission_profile_config_sha256=permission_binding.config_sha256,
        state_events=state_recorder.events,
        artifact_dir=artifact_dir,
        metrics=captured_metrics,
    )
    manifest_name = f"{case['id']}--{args.arm}--r{args.replicate}.core-run.json"
    manifest_path = artifact_dir / manifest_name
    validate_captured_manifest(core_manifest, manifest_path, protocol, registry_case)
    manifest_path.write_text(
        json.dumps(core_manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    evidence_privacy.assert_projected_files(artifact_dir.iterdir(), projection)
    print(canonical_json(core_manifest))
    return 0


def write_contamination_status(
    exc: ContaminationError, argv: list[str] | None = None
) -> dict[str, Any]:
    """Persist the retryable harness classification even before capture exists."""

    args = parse_args(argv)
    artifact_dir = args.artifact_dir.resolve()
    artifact_dir.mkdir(parents=True, exist_ok=True)
    model_turn_requested = (artifact_dir / MODEL_EXPOSURE_NAME).is_file()
    record: dict[str, Any] = {
        "schema_version": 1,
        "case_id": None,
        "arm": args.arm,
        "replicate": args.replicate,
        "order_index": args.order_index,
        "driver_status": "invalid-contamination",
        "failure_phase": (
            "post-model-exposure" if model_turn_requested else "pre-model-exposure"
        ),
        "model_turn_requested": model_turn_requested,
        "behavior_violations": [],
        "contamination_violations": [str(exc)],
    }
    if exc.evidence is not None:
        record["permission_preflight"] = exc.evidence
    (artifact_dir / "run.json").write_text(
        json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return record


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ContaminationError as exc:
        record = write_contamination_status(exc)
        print(canonical_json(record))
        print(f"CONTAMINATION: {exc}", file=sys.stderr)
        raise SystemExit(2)
    except DriverError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
