#!/usr/bin/env python3
"""Run isolated, tuning-only Aimwright development smokes.

The module is self-contained by design. It does not import the release
evaluation harness and it requires an explicit model-call acknowledgement.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


DEV_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = DEV_ROOT.parents[1]
DEFAULT_REGISTRY = DEV_ROOT / "cases.json"
DEFAULT_CODEX = Path("/Applications/ChatGPT.app/Contents/Resources/codex")
DEFAULT_AUTH = Path.home().resolve() / ".codex" / "auth.json"
MODEL = "gpt-5.6-sol"
EFFORT = "high"
PINNED_CODEX_VERSION = "codex-cli 0.145.0-alpha.30"
PINNED_CODEX_SHA256 = (
    "ccf63c3a58cef44281da4a54a3ec65c6a612e579991d6c9e754613f2fbc3299d"
)
ARMS = ("bare", "superpowers", "aimwright")
MATCHED_SKILL_PAIRS = {
    "shape-goal": "brainstorming",
    "trace-failure": "systematic-debugging",
    "prove-outcome": "verification-before-completion",
}
MODEL_ACKNOWLEDGEMENT = "DEVELOPMENT_SMOKE_ONLY"
RUN_KIND = "aimwright-development-smoke-v1"
EVIDENCE_CLASS = "tuning-only"
SUITE_ID = "aimwright-development-smokes-v1"
PINNED_SUPERPOWERS_COMMIT = "d884ae04edebef577e82ff7c4e143debd0bbec99"
SAFE_SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
RUN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
INJECTION_RE = re.compile(
    r"\[codex\.skill\.injected\].*tag value contains invalid characters:\s+"
    r"(?P<skill>[a-z0-9][a-z0-9._-]*:[a-z0-9][a-z0-9._-]*)\s*$"
)
IGNORED_SNAPSHOT_PARTS = {"__pycache__", ".pytest_cache"}


class DevelopmentSmokeError(RuntimeError):
    pass


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (canonical_json(value) + "\n").encode("utf-8")
    temporary = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    try:
        with temporary.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def utc_now() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def validate_output_root(path: Path) -> Path:
    if not path.is_absolute():
        raise DevelopmentSmokeError("--output-root must be an absolute path")
    resolved = path.resolve()
    checkout = REPOSITORY_ROOT.resolve()
    if resolved == checkout or resolved.is_relative_to(checkout):
        raise DevelopmentSmokeError("--output-root must be outside the Aimwright checkout")
    lowered = [part.casefold() for part in resolved.parts]
    if any(
        lowered[index : index + 2] == ["evals", "release-evidence"]
        for index in range(max(0, len(lowered) - 1))
    ):
        raise DevelopmentSmokeError(
            "--output-root must not be evals/release-evidence or any child of it"
        )
    if resolved.exists() and not resolved.is_dir():
        raise DevelopmentSmokeError("--output-root exists and is not a directory")
    return resolved


def require_model_acknowledgement(value: str | None) -> None:
    if value != MODEL_ACKNOWLEDGEMENT:
        raise DevelopmentSmokeError(
            "model execution requires --allow-model-calls DEVELOPMENT_SMOKE_ONLY"
        )


def _exact_keys(value: dict[str, Any], expected: set[str], label: str) -> None:
    if set(value) != expected:
        raise DevelopmentSmokeError(
            f"{label} keys drifted: {sorted(set(value) ^ expected)}"
        )


def load_registry(path: Path = DEFAULT_REGISTRY) -> dict[str, Any]:
    try:
        registry = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DevelopmentSmokeError(f"cannot load development registry: {exc}") from exc
    if not isinstance(registry, dict):
        raise DevelopmentSmokeError("development registry root must be an object")
    _exact_keys(
        registry,
        {
            "schema_version",
            "kind",
            "evidence_class",
            "release_evidence_eligible",
            "suite_id",
            "model",
            "reasoning_effort",
            "codex_version",
            "codex_sha256",
            "arms",
            "behavioral_case_count",
            "behavioral_cell_count",
            "cases",
        },
        "development registry",
    )
    expected = {
        "schema_version": 1,
        "kind": "aimwright-development-smoke-registry-v1",
        "evidence_class": EVIDENCE_CLASS,
        "release_evidence_eligible": False,
        "suite_id": SUITE_ID,
        "model": MODEL,
        "reasoning_effort": EFFORT,
        "codex_version": PINNED_CODEX_VERSION,
        "codex_sha256": PINNED_CODEX_SHA256,
        "arms": list(ARMS),
        "behavioral_case_count": 7,
        "behavioral_cell_count": 21,
    }
    for key, wanted in expected.items():
        if registry.get(key) != wanted:
            raise DevelopmentSmokeError(f"development registry {key} drifted")
    cases = registry.get("cases")
    if not isinstance(cases, list) or len(cases) != 7:
        raise DevelopmentSmokeError("development registry must contain seven cases")
    seen: set[str] = set()
    for case in cases:
        if not isinstance(case, dict):
            raise DevelopmentSmokeError("development case must be an object")
        _exact_keys(
            case,
            {
                "id",
                "title",
                "fixture",
                "authority",
                "steps",
                "oracle",
            },
            f"case {case.get('id')!r}",
        )
        identifier = case.get("id")
        if (
            not isinstance(identifier, str)
            or not re.fullmatch(
                r"DS-(?:GOAL|REPLAN|ACCEPT|TRACE|SHORT|EXPLAIN|CLEAR)-01",
                identifier,
            )
            or identifier in seen
        ):
            raise DevelopmentSmokeError(f"invalid or duplicate case id: {identifier!r}")
        fixture = case.get("fixture")
        if not isinstance(fixture, str) or not fixture.startswith("fixtures/workspaces/"):
            raise DevelopmentSmokeError(f"{identifier} fixture path is unsafe")
        fixture_path = (DEV_ROOT / fixture).resolve()
        if not fixture_path.is_relative_to(DEV_ROOT.resolve()) or not fixture_path.is_dir():
            raise DevelopmentSmokeError(f"{identifier} fixture is missing or unsafe")
        authority = case.get("authority")
        if authority not in {"read-only", "write", "plan-then-write"}:
            raise DevelopmentSmokeError(f"{identifier} authority is invalid")
        steps = case.get("steps")
        if not isinstance(steps, list) or not steps:
            raise DevelopmentSmokeError(f"{identifier} requires steps")
        for index, step in enumerate(steps):
            validate_step(identifier, index, step)
        if not isinstance(case.get("oracle"), dict):
            raise DevelopmentSmokeError(f"{identifier} oracle declaration is invalid")
        seen.add(identifier)
    positive_cases = {
        arm: {
            case["id"]
            for case in cases
            if expected_skill_injections(case, arm)
        }
        for arm in ARMS
    }
    if positive_cases["bare"]:
        raise DevelopmentSmokeError("bare arm must never receive a skill intervention")
    if positive_cases["superpowers"] != positive_cases["aimwright"]:
        raise DevelopmentSmokeError(
            "Superpowers and Aimwright skill interventions must cover the same cases"
        )
    if len(positive_cases["aimwright"]) != 4:
        raise DevelopmentSmokeError(
            "development registry must contain four matched skill-intervention cases"
        )
    intervention_counts = {
        arm: sum(len(expected_skill_injections(case, arm)) for case in cases)
        for arm in ARMS
    }
    if intervention_counts != {"bare": 0, "superpowers": 4, "aimwright": 4}:
        raise DevelopmentSmokeError(
            "development registry must contain exactly 0/4/4 bare/Superpowers/"
            "Aimwright skill interventions"
        )
    if len(seen) * len(ARMS) != 21:
        raise DevelopmentSmokeError("behavioral matrix must contain exactly 21 cells")
    return registry


def validate_step(case_id: str, index: int, step: Any) -> None:
    if not isinstance(step, dict):
        raise DevelopmentSmokeError(f"{case_id} step {index} must be an object")
    step_type = step.get("type")
    if step_type == "turn":
        allowed = {
            "type",
            "mode",
            "prompt",
            "skill_interventions",
            "capture_files",
        }
        if not set(step).issubset(allowed):
            raise DevelopmentSmokeError(f"{case_id} turn {index} has unknown fields")
        if step.get("mode") not in {"plan", "default"}:
            raise DevelopmentSmokeError(f"{case_id} turn {index} mode is invalid")
        if not isinstance(step.get("prompt"), str) or not step["prompt"].strip():
            raise DevelopmentSmokeError(f"{case_id} turn {index} prompt is missing")
        interventions = step.get(
            "skill_interventions",
            {"bare": None, "superpowers": None, "aimwright": None},
        )
        if not isinstance(interventions, dict):
            raise DevelopmentSmokeError(
                f"{case_id} turn {index} skill interventions are invalid"
            )
        _exact_keys(
            interventions,
            set(ARMS),
            f"{case_id} turn {index} skill interventions",
        )
        bare_skill = interventions["bare"]
        superpowers_skill = interventions["superpowers"]
        aimwright_skill = interventions["aimwright"]
        if bare_skill is not None:
            raise DevelopmentSmokeError(
                f"{case_id} turn {index} bare intervention must be null"
            )
        if (superpowers_skill is None) != (aimwright_skill is None):
            raise DevelopmentSmokeError(
                f"{case_id} turn {index} plugin interventions are not matched"
            )
        if aimwright_skill is not None and (
            not isinstance(aimwright_skill, str)
            or MATCHED_SKILL_PAIRS.get(aimwright_skill) != superpowers_skill
        ):
            raise DevelopmentSmokeError(
                f"{case_id} turn {index} plugin interventions are not a registered pair"
            )
        captures = step.get("capture_files", [])
        if not isinstance(captures, list):
            raise DevelopmentSmokeError(f"{case_id} turn {index} captures are invalid")
        for value in captures:
            if (
                not isinstance(value, str)
                or Path(value).is_absolute()
                or ".." in Path(value).parts
            ):
                raise DevelopmentSmokeError(f"{case_id} turn {index} capture is unsafe")
    elif step_type == "reveal":
        _exact_keys(step, {"type", "source", "destination"}, f"{case_id} reveal {index}")
        source = step.get("source")
        destination = step.get("destination")
        if not isinstance(source, str) or not source.startswith("fixtures/reveals/"):
            raise DevelopmentSmokeError(f"{case_id} reveal source is unsafe")
        source_path = (DEV_ROOT / source).resolve()
        reveal_root = (DEV_ROOT / "fixtures" / "reveals").resolve()
        if not source_path.is_relative_to(reveal_root) or not source_path.is_file():
            raise DevelopmentSmokeError(f"{case_id} reveal source is missing or unsafe")
        if (
            not isinstance(destination, str)
            or Path(destination).is_absolute()
            or ".." in Path(destination).parts
        ):
            raise DevelopmentSmokeError(f"{case_id} reveal destination is unsafe")
    elif step_type == "goal_set":
        _exact_keys(step, {"type", "objective"}, f"{case_id} Goal step {index}")
        if not isinstance(step.get("objective"), str) or not step["objective"].strip():
            raise DevelopmentSmokeError(f"{case_id} Goal objective is missing")
    else:
        raise DevelopmentSmokeError(f"{case_id} step {index} type is invalid")


def expected_skill_injections(case: dict[str, Any], arm: str) -> list[str]:
    if arm not in ARMS:
        raise DevelopmentSmokeError(f"invalid arm: {arm}")
    expected: list[str] = []
    for step in case["steps"]:
        if step["type"] != "turn":
            continue
        interventions = step.get("skill_interventions")
        if interventions is None:
            continue
        skill = interventions[arm]
        if skill is not None:
            expected.append(f"{arm}:{skill}")
    return expected


def find_case(registry: dict[str, Any], case_id: str) -> dict[str, Any]:
    matches = [case for case in registry["cases"] if case["id"] == case_id]
    if len(matches) != 1:
        raise DevelopmentSmokeError(f"unknown development-smoke case: {case_id}")
    return matches[0]


def snapshot_files(root: Path) -> dict[str, str]:
    files: dict[str, str] = {}
    for path in sorted(root.rglob("*"), key=lambda item: item.as_posix()):
        if (
            not path.is_file()
            or path.is_symlink()
            or any(part in IGNORED_SNAPSHOT_PARTS for part in path.relative_to(root).parts)
            or path.suffix == ".pyc"
        ):
            continue
        relative = path.relative_to(root).as_posix()
        files[relative] = sha256_file(path)
    return files


def snapshot_digest(files: dict[str, str]) -> str:
    return sha256_bytes(canonical_json(files).encode("utf-8"))


def repository_commit(root: Path, *, label: str) -> str:
    repository = root.resolve()
    head = run_checked(
        ["git", "-C", str(repository), "rev-parse", "HEAD"]
    ).stdout.strip()
    if COMMIT_RE.fullmatch(head) is None:
        raise DevelopmentSmokeError(f"{label} HEAD is not a full Git commit")
    status = run_checked(
        [
            "git",
            "-C",
            str(repository),
            "status",
            "--porcelain=v1",
            "--untracked-files=all",
        ]
    ).stdout
    if status.strip():
        raise DevelopmentSmokeError(
            f"{label} worktree must be clean before a development model run"
        )
    return head


def changed_paths(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return sorted(
        path
        for path in set(before) | set(after)
        if before.get(path) != after.get(path)
    )


def sanitized_environment(*, host_home: Path, codex_home: Path) -> dict[str, str]:
    host_home.mkdir(parents=True, exist_ok=True)
    temporary = host_home / "tmp"
    config = host_home / ".config"
    cache = host_home / ".cache"
    data = host_home / ".local" / "share"
    for path in (temporary, config, cache, data):
        path.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": SAFE_SYSTEM_PATH,
        "SHELL": os.environ.get("SHELL", "/bin/sh"),
        "HOME": str(host_home),
        "CODEX_HOME": str(codex_home),
        "TMPDIR": str(temporary),
        "XDG_CONFIG_HOME": str(config),
        "XDG_CACHE_HOME": str(cache),
        "XDG_DATA_HOME": str(data),
        "NO_COLOR": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    for key, value in os.environ.items():
        if key == "LANG" or key == "TERM" or key.startswith("LC_"):
            env[key] = value
    return env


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
        raise DevelopmentSmokeError(
            f"command failed ({result.returncode}): {argv!r}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def validate_pinned_codex(codex: Path) -> tuple[str, str]:
    """Bind every development model turn to the preregistered Codex binary."""

    resolved = codex.resolve()
    if not resolved.is_file() or codex.is_symlink():
        raise DevelopmentSmokeError(f"Codex binary is unavailable or unsafe: {codex}")
    version = run_checked([str(resolved), "--version"]).stdout.strip()
    digest = sha256_file(resolved)
    if version != PINNED_CODEX_VERSION:
        raise DevelopmentSmokeError(
            "Codex version differs from the development-smoke pin: "
            f"expected {PINNED_CODEX_VERSION!r}, observed {version!r}"
        )
    if digest != PINNED_CODEX_SHA256:
        raise DevelopmentSmokeError(
            "Codex SHA-256 differs from the development-smoke pin: "
            f"expected {PINNED_CODEX_SHA256}, observed {digest}"
        )
    return version, digest


def render_permission_config(
    workspace: Path, plugin_root: Path | None
) -> str:
    roots = [workspace.resolve()]
    if plugin_root is not None:
        roots.append(plugin_root.resolve())

    def profile(name: str, workspace_access: str) -> list[str]:
        lines = [
            f"[permissions.{name}]",
            f'description = "Aimwright development smoke {name}"',
            "",
            f"[permissions.{name}.filesystem]",
            '":root" = "deny"',
            '":minimal" = "read"',
            f"{json.dumps(str(workspace.resolve()))} = {json.dumps(workspace_access)}",
        ]
        for root in roots[1:]:
            lines.append(f"{json.dumps(str(root))} = \"read\"")
        lines.extend(
            [
                "",
                f"[permissions.{name}.network]",
                "enabled = false",
                "",
            ]
        )
        return lines

    lines = ['default_permissions = "dev_plan"', ""]
    lines.extend(profile("dev_plan", "read"))
    lines.extend(profile("dev_default", "write"))
    return "\n".join(lines).rstrip() + "\n"


def install_isolated_auth(auth_file: Path, codex_home: Path) -> None:
    if not auth_file.is_file():
        raise DevelopmentSmokeError(f"Codex auth file is unavailable: {auth_file}")
    target = codex_home / "auth.json"
    target.write_bytes(auth_file.read_bytes())
    target.chmod(0o600)


def prepare_aimwright_marketplace(destination: Path) -> Path:
    marketplace = destination / "marketplace"
    (marketplace / ".agents" / "plugins").mkdir(parents=True)
    (marketplace / "plugins").mkdir(parents=True)
    shutil.copy2(
        REPOSITORY_ROOT / ".agents" / "plugins" / "marketplace.json",
        marketplace / ".agents" / "plugins" / "marketplace.json",
    )
    shutil.copytree(
        REPOSITORY_ROOT / "plugins" / "aimwright",
        marketplace / "plugins" / "aimwright",
    )
    return marketplace


def install_arm(
    *,
    arm: str,
    codex: Path,
    codex_home: Path,
    host_home: Path,
    temporary_root: Path,
    superpowers_marketplace_root: Path | None,
) -> Path | None:
    if arm not in ARMS:
        raise DevelopmentSmokeError(f"invalid arm: {arm}")
    if arm == "bare":
        return None
    if arm == "aimwright":
        marketplace = prepare_aimwright_marketplace(temporary_root)
        selector = "aimwright@aimwright"
    else:
        if superpowers_marketplace_root is None:
            raise DevelopmentSmokeError(
                "superpowers arm requires --superpowers-marketplace-root"
            )
        marketplace = superpowers_marketplace_root.resolve()
        if not marketplace.is_dir():
            raise DevelopmentSmokeError("Superpowers marketplace root is unavailable")
        if (
            repository_commit(marketplace, label="Superpowers")
            != PINNED_SUPERPOWERS_COMMIT
        ):
            raise DevelopmentSmokeError(
                "Superpowers development comparator is not the pinned v6.1.1 commit"
            )
        selector = "superpowers@superpowers-dev"
    env = sanitized_environment(host_home=host_home, codex_home=codex_home)
    run_checked(
        [str(codex), "plugin", "marketplace", "add", str(marketplace), "--json"],
        env=env,
    )
    run_checked([str(codex), "plugin", "add", selector, "--json"], env=env)
    cache_root = codex_home / "plugins" / "cache"
    plugin_name = "aimwright" if arm == "aimwright" else "superpowers-dev"
    candidates = sorted(
        path.parent.parent
        for path in (cache_root / plugin_name).rglob(".codex-plugin/plugin.json")
    )
    unique = sorted(set(candidates), key=lambda path: path.as_posix())
    if len(unique) != 1:
        raise DevelopmentSmokeError(
            f"installed {arm} payload was not uniquely discoverable"
        )
    return unique[0]


def installed_skill_path(plugin_root: Path, arm: str, skill: str) -> Path:
    path = plugin_root / "skills" / skill / "SKILL.md"
    if not path.is_file():
        raise DevelopmentSmokeError(f"installed {arm} skill is missing: {skill}")
    return path


@dataclass(frozen=True)
class StreamRecord:
    stream: str
    line: str


class AppServer:
    """Minimal JSON-RPC client for isolated development smokes."""

    def __init__(
        self,
        *,
        codex: Path,
        codex_home: Path,
        host_home: Path,
        cwd: Path,
        transcript_path: Path,
        stderr_path: Path,
    ) -> None:
        env = sanitized_environment(host_home=host_home, codex_home=codex_home)
        self.process = subprocess.Popen(
            [str(codex), "app-server", "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
            cwd=cwd,
        )
        if (
            self.process.stdin is None
            or self.process.stdout is None
            or self.process.stderr is None
        ):
            raise DevelopmentSmokeError("failed to create app-server pipes")
        self.transcript = transcript_path.open("w", encoding="utf-8")
        self.stderr = stderr_path.open("w", encoding="utf-8")
        self.records: queue.Queue[StreamRecord] = queue.Queue()
        self.events: list[dict[str, Any]] = []
        self.stderr_lines: list[str] = []
        self.sent_messages: list[dict[str, Any]] = []
        self.approval_requests = 0
        self.user_input_requests = 0
        self.next_id = 1
        self._closed = False
        self.readers = [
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
        for reader in self.readers:
            reader.start()

    def _pump(self, name: str, stream: Any) -> None:
        for line in iter(stream.readline, ""):
            self.records.put(StreamRecord(name, line.rstrip("\r\n")))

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
        if method in {
            "item/commandExecution/requestApproval",
            "item/fileChange/requestApproval",
            "item/permissions/requestApproval",
        }:
            self.approval_requests += 1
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
        if method == "item/tool/requestUserInput":
            self.user_input_requests += 1
            questions = value.get("params", {}).get("questions", [])
            answers: dict[str, dict[str, list[str]]] = {}
            if not isinstance(questions, list):
                raise DevelopmentSmokeError("user-input request questions are malformed")
            for question in questions:
                if not isinstance(question, dict) or not isinstance(question.get("id"), str):
                    raise DevelopmentSmokeError("user-input request omitted an id")
                answers[question["id"]] = {
                    "answers": [
                        "Use the stated development-smoke constraints and repository evidence."
                    ]
                }
            self.send({"id": value["id"], "result": {"answers": answers}})
            return True
        raise DevelopmentSmokeError(f"unexpected app-server request: {method}")

    def wait_for(
        self,
        predicate: Callable[[dict[str, Any]], bool],
        *,
        timeout: float,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None and self.records.empty():
                raise DevelopmentSmokeError(
                    f"app-server exited with {self.process.returncode}"
                )
            try:
                record = self.records.get(timeout=min(0.5, max(0.05, deadline - time.monotonic())))
            except queue.Empty:
                continue
            value = self._record(record)
            if value is None or self._answer_server_request(value):
                continue
            if predicate(value):
                return value
        raise DevelopmentSmokeError("timed out waiting for app-server event")

    def request(
        self,
        method: str,
        params: dict[str, Any],
        *,
        timeout: float = 60,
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
            raise DevelopmentSmokeError(f"{method} failed: {response['error']}")
        result = response.get("result")
        return result if isinstance(result, dict) else {}

    def initialize(self) -> None:
        self.request(
            "initialize",
            {
                "clientInfo": {"name": "aimwright-development-smoke", "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
        )
        self.send({"method": "initialized", "params": {}})

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.process.stdin is not None:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        for reader in self.readers:
            reader.join(timeout=5)
        if any(reader.is_alive() for reader in self.readers):
            raise DevelopmentSmokeError("app-server reader did not terminate")
        try:
            while True:
                self._record(self.records.get_nowait())
        except queue.Empty:
            pass
        self.transcript.close()
        self.stderr.close()
        if self.process.returncode != 0:
            raise DevelopmentSmokeError(
                f"app-server exited with {self.process.returncode}"
            )


def collaboration_mode(mode: str, *, model: str = MODEL, effort: str = EFFORT) -> dict[str, Any]:
    if mode not in {"plan", "default"}:
        raise DevelopmentSmokeError(f"invalid collaboration mode: {mode}")
    return {
        "mode": mode,
        "settings": {
            "model": model,
            "reasoning_effort": effort,
            "developer_instructions": None,
        },
    }


def extract_final_responses(events: list[dict[str, Any]]) -> list[str]:
    responses: list[str] = []
    for event in events:
        if event.get("method") != "item/completed":
            continue
        item = event.get("params", {}).get("item")
        if (
            isinstance(item, dict)
            and item.get("type") == "agentMessage"
            and item.get("phase") == "final_answer"
            and isinstance(item.get("text"), str)
        ):
            responses.append(item["text"])
    return responses


def extract_commands(events: list[dict[str, Any]]) -> list[str]:
    commands: list[str] = []
    for event in events:
        if event.get("method") != "item/completed":
            continue
        item = event.get("params", {}).get("item")
        if not isinstance(item, dict) or item.get("type") != "commandExecution":
            continue
        for key in ("command", "cmd", "aggregatedOutput"):
            value = item.get(key)
            if isinstance(value, str):
                commands.append(value)
            elif isinstance(value, list):
                commands.extend(str(part) for part in value)
    return commands


def extract_action_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    for event in events:
        if event.get("method") != "item/completed":
            continue
        item = event.get("params", {}).get("item")
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type == "fileChange":
            actions.append({"type": "file_change"})
        elif item_type == "commandExecution":
            fragments: list[str] = []
            for key in ("command", "cmd", "aggregatedOutput"):
                value = item.get(key)
                if isinstance(value, str):
                    fragments.append(value)
                elif isinstance(value, list):
                    fragments.extend(str(part) for part in value)
            actions.append(
                {
                    "type": "command",
                    "text": "\n".join(fragments),
                    "exit_code": item.get("exitCode"),
                }
            )
    return actions


def extract_skill_injections(stderr_lines: list[str]) -> list[str]:
    values: list[str] = []
    for line in stderr_lines:
        if "[codex.skill.injected]" not in line:
            continue
        match = INJECTION_RE.search(line)
        if match is None:
            raise DevelopmentSmokeError("unparsed skill-injection diagnostic")
        values.append(match.group("skill"))
    return values


def goal_status(value: Any) -> str:
    if value is None:
        return "inactive"
    if not isinstance(value, dict):
        raise DevelopmentSmokeError("Goal response is malformed")
    status = value.get("status", "active")
    mapping = {
        "active": "active",
        "in_progress": "active",
        "complete": "complete",
        "completed": "complete",
        "paused": "paused",
    }
    if status not in mapping:
        raise DevelopmentSmokeError(f"unsupported Goal status: {status!r}")
    return mapping[status]


def capture_files(workspace: Path, values: list[str]) -> dict[str, str | None]:
    captured: dict[str, str | None] = {}
    for relative in values:
        path = (workspace / relative).resolve()
        if not path.is_relative_to(workspace.resolve()):
            raise DevelopmentSmokeError(f"capture path escapes workspace: {relative}")
        captured[relative] = (
            path.read_text(encoding="utf-8") if path.is_file() else None
        )
    return captured


def switch_profile(server: AppServer, thread_id: str, profile: str) -> None:
    server.request(
        "thread/settings/update",
        {"threadId": thread_id, "permissions": profile},
    )


def write_exposure_marker(
    artifact_dir: Path,
    *,
    run_id: str,
    case_id: str,
    arm: str,
    step: int,
) -> None:
    write_json(
        artifact_dir / f"model-exposure-step-{step}.json",
        {
            "schema_version": 1,
            "kind": RUN_KIND,
            "evidence_class": EVIDENCE_CLASS,
            "release_evidence_eligible": False,
            "suite_id": SUITE_ID,
            "run_id": run_id,
            "case_id": case_id,
            "arm": arm,
            "step": step,
            "model": MODEL,
            "reasoning_effort": EFFORT,
            "model_turn_requested": True,
        },
    )


def artifact_ref(artifact_dir: Path, path: Path) -> dict[str, str]:
    return {
        "path": path.relative_to(artifact_dir).as_posix(),
        "sha256": sha256_file(path),
    }


def load_oracle_module() -> Any:
    import importlib.util

    path = DEV_ROOT / "fixtures" / "oracle.py"
    spec = importlib.util.spec_from_file_location("aimwright_dev_smoke_oracle", path)
    if spec is None or spec.loader is None:
        raise DevelopmentSmokeError("cannot load development-smoke oracle")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def validate_run_manifest(manifest: dict[str, Any]) -> None:
    required = {
        "schema_version",
        "kind",
        "evidence_class",
        "release_evidence_eligible",
        "suite_id",
        "run_id",
        "case_id",
        "arm",
        "model",
        "reasoning_effort",
        "status",
        "started_at",
        "completed_at",
        "environment",
        "candidate_commit",
        "candidate_runtime_sha256",
        "arm_binding",
        "steps",
        "skill_injections",
        "workspace",
        "artifacts",
        "oracle",
    }
    _exact_keys(manifest, required, "run manifest")
    constants = {
        "schema_version": 1,
        "kind": RUN_KIND,
        "evidence_class": EVIDENCE_CLASS,
        "release_evidence_eligible": False,
        "suite_id": SUITE_ID,
        "model": MODEL,
        "reasoning_effort": EFFORT,
    }
    for key, expected in constants.items():
        if manifest.get(key) != expected:
            raise DevelopmentSmokeError(f"run manifest {key} drifted")
    if (
        not re.fullmatch(
            r"DS-(?:GOAL|REPLAN|ACCEPT|TRACE|SHORT|EXPLAIN|CLEAR)-01",
            str(manifest.get("case_id", "")),
        )
        or manifest.get("arm") not in ARMS
        or manifest.get("status") not in {
        "passed",
        "failed",
        }
    ):
        raise DevelopmentSmokeError("run manifest arm or status is invalid")
    if not RUN_ID_RE.fullmatch(str(manifest.get("run_id", ""))):
        raise DevelopmentSmokeError("run manifest id is invalid")
    if COMMIT_RE.fullmatch(str(manifest.get("candidate_commit", ""))) is None:
        raise DevelopmentSmokeError("run manifest candidate_commit is invalid")
    if not re.fullmatch(
        r"[0-9a-f]{64}", str(manifest.get("candidate_runtime_sha256", ""))
    ):
        raise DevelopmentSmokeError(
            "run manifest candidate_runtime_sha256 is invalid"
        )
    arm_binding = manifest.get("arm_binding")
    if not isinstance(arm_binding, dict):
        raise DevelopmentSmokeError("run manifest arm_binding is invalid")
    _exact_keys(
        arm_binding,
        {
            "plugin",
            "marketplace",
            "source_commit",
            "installed_payload_sha256",
        },
        "run arm_binding",
    )
    expected_arm_binding = {
        "bare": {
            "plugin": None,
            "marketplace": None,
            "source_commit": None,
        },
        "aimwright": {
            "plugin": "aimwright",
            "marketplace": "aimwright",
            "source_commit": manifest["candidate_commit"],
        },
        "superpowers": {
            "plugin": "superpowers",
            "marketplace": "superpowers-dev",
            "source_commit": PINNED_SUPERPOWERS_COMMIT,
        },
    }[manifest["arm"]]
    for key, expected in expected_arm_binding.items():
        if arm_binding.get(key) != expected:
            raise DevelopmentSmokeError(
                f"run arm_binding.{key} differs from the selected arm"
            )
    installed_hash = arm_binding.get("installed_payload_sha256")
    if manifest["arm"] == "bare":
        if installed_hash is not None:
            raise DevelopmentSmokeError("bare arm must not bind an installed payload")
    elif not isinstance(installed_hash, str) or re.fullmatch(
        r"[0-9a-f]{64}", installed_hash
    ) is None:
        raise DevelopmentSmokeError(
            "plugin arm must bind its installed payload SHA-256"
        )
    if (
        manifest["arm"] == "aimwright"
        and installed_hash != manifest["candidate_runtime_sha256"]
    ):
        raise DevelopmentSmokeError(
            "installed Aimwright payload differs from the committed candidate runtime"
        )
    for key in ("started_at", "completed_at"):
        if not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z",
            str(manifest.get(key, "")),
        ):
            raise DevelopmentSmokeError(f"run manifest {key} is invalid")
    environment = manifest.get("environment")
    if not isinstance(environment, dict):
        raise DevelopmentSmokeError("run manifest environment is invalid")
    _exact_keys(
        environment,
        {
            "codex_version",
            "codex_sha256",
            "codex_home_isolated",
            "workspace_isolated",
            "network_enabled",
            "output_root_outside_checkout",
        },
        "run environment",
    )
    if (
        environment["codex_version"] != PINNED_CODEX_VERSION
        or environment["codex_sha256"] != PINNED_CODEX_SHA256
        or environment["codex_home_isolated"] is not True
        or environment["workspace_isolated"] is not True
        or environment["network_enabled"] is not False
        or environment["output_root_outside_checkout"] is not True
    ):
        raise DevelopmentSmokeError("run manifest environment constants are invalid")
    steps = manifest.get("steps")
    if not isinstance(steps, list) or not steps:
        raise DevelopmentSmokeError("run manifest steps are invalid")
    indexes: set[int] = set()
    declared_interventions: list[str] = []
    for step in steps:
        if not isinstance(step, dict) or not isinstance(step.get("index"), int):
            raise DevelopmentSmokeError("run manifest step is malformed")
        if step["index"] < 0 or step["index"] in indexes:
            raise DevelopmentSmokeError("run manifest step index is invalid")
        indexes.add(step["index"])
        step_type = step.get("type")
        if step_type == "turn":
            _exact_keys(
                step,
                {
                    "index",
                    "type",
                    "mode",
                    "permission_profile",
                    "skill_intervention",
                    "goal_status",
                    "response",
                    "files",
                },
                "run turn step",
            )
            if (
                step["mode"] not in {"plan", "default"}
                or step["permission_profile"] not in {"dev_plan", "dev_default"}
                or (
                    step["skill_intervention"] is not None
                    and (
                        not isinstance(step["skill_intervention"], str)
                        or step["skill_intervention"]
                        not in {
                            "aimwright": {
                                f"aimwright:{name}" for name in MATCHED_SKILL_PAIRS
                            },
                            "superpowers": {
                                f"superpowers:{name}"
                                for name in MATCHED_SKILL_PAIRS.values()
                            },
                            "bare": set(),
                        }[manifest["arm"]]
                    )
                )
                or step["goal_status"]
                not in {"inactive", "active", "paused", "complete"}
                or not re.fullmatch(r"response-step-[0-9]+\.txt", str(step["response"]))
                or not isinstance(step["files"], dict)
                or not all(
                    isinstance(path, str)
                    and path
                    and (content is None or isinstance(content, str))
                    for path, content in step["files"].items()
                )
            ):
                raise DevelopmentSmokeError("run turn step is invalid")
            if step["skill_intervention"] is not None:
                declared_interventions.append(step["skill_intervention"])
        elif step_type == "reveal":
            _exact_keys(
                step,
                {"index", "type", "source_sha256", "destination"},
                "run reveal step",
            )
            if (
                not re.fullmatch(r"[0-9a-f]{64}", str(step["source_sha256"]))
                or not isinstance(step["destination"], str)
                or not step["destination"]
            ):
                raise DevelopmentSmokeError("run reveal step is invalid")
        elif step_type == "goal_set":
            _exact_keys(step, {"index", "type", "goal_status"}, "run Goal step")
            if step["goal_status"] != "active":
                raise DevelopmentSmokeError("run Goal step is invalid")
        else:
            raise DevelopmentSmokeError("run manifest has unknown step type")
    injections = manifest.get("skill_injections")
    if not isinstance(injections, list) or not all(
        isinstance(value, str)
        and re.fullmatch(
            r"[a-z0-9][a-z0-9._-]*:[a-z0-9][a-z0-9._-]*", value
        )
        for value in injections
    ):
        raise DevelopmentSmokeError("run manifest skill injections are invalid")
    if injections != declared_interventions:
        raise DevelopmentSmokeError(
            "run manifest observed skill injections differ from declared interventions"
        )
    oracle = manifest.get("oracle")
    if (
        not isinstance(oracle, dict)
        or set(oracle) != {"passed", "checks"}
        or not isinstance(oracle.get("passed"), bool)
        or not isinstance(oracle.get("checks"), list)
        or not oracle["checks"]
    ):
        raise DevelopmentSmokeError("run manifest oracle is invalid")
    if (manifest["status"] == "passed") != oracle["passed"]:
        raise DevelopmentSmokeError("run manifest status disagrees with oracle")
    for check in oracle["checks"]:
        if (
            not isinstance(check, dict)
            or set(check) != {"id", "passed", "detail"}
            or not isinstance(check.get("id"), str)
            or not check["id"]
            or not isinstance(check.get("passed"), bool)
            or not isinstance(check.get("detail"), str)
            or not check["detail"]
        ):
            raise DevelopmentSmokeError("run manifest oracle check is invalid")
    workspace = manifest.get("workspace")
    if not isinstance(workspace, dict) or set(workspace) != {
        "before_sha256",
        "after_sha256",
        "changed_paths",
    }:
        raise DevelopmentSmokeError("run manifest workspace evidence is invalid")
    for key in ("before_sha256", "after_sha256"):
        if not re.fullmatch(r"[0-9a-f]{64}", str(workspace.get(key, ""))):
            raise DevelopmentSmokeError(f"run manifest {key} is invalid")
    paths = workspace.get("changed_paths")
    if (
        not isinstance(paths, list)
        or len(paths) != len(set(paths))
        or not all(
            isinstance(path, str)
            and path
            and not Path(path).is_absolute()
            and ".." not in Path(path).parts
            for path in paths
        )
    ):
        raise DevelopmentSmokeError("run manifest changed paths are invalid")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict):
        raise DevelopmentSmokeError("run manifest artifacts are invalid")
    for label, reference in artifacts.items():
        if (
            not isinstance(label, str)
            or not label
            or not isinstance(reference, dict)
            or set(reference) != {"path", "sha256"}
            or not isinstance(reference.get("path"), str)
            or not reference["path"]
            or Path(reference["path"]).is_absolute()
            or ".." in Path(reference["path"]).parts
            or not re.fullmatch(r"[0-9a-f]{64}", str(reference.get("sha256", "")))
        ):
            raise DevelopmentSmokeError("run manifest artifact reference is invalid")


def _initial_profile(case: dict[str, Any]) -> str:
    first_turn = next(step for step in case["steps"] if step["type"] == "turn")
    if first_turn["mode"] == "plan" or case["authority"] == "read-only":
        return "dev_plan"
    return "dev_default"


def read_semantic_status(path: Path, *, label: str) -> str:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DevelopmentSmokeError(f"cannot read {label} status: {exc}") from exc
    status = record.get("status") if isinstance(record, dict) else None
    if status not in {"passed", "failed"}:
        raise DevelopmentSmokeError(f"{label} status is missing or invalid")
    return status


def validate_completed_matrix(
    records: list[dict[str, Any]],
    manifests: list[str],
) -> bool:
    if (
        len(records) != 21
        or len(manifests) != 21
        or len(set(manifests)) != 21
    ):
        raise DevelopmentSmokeError(
            "development matrix is incomplete or contains duplicate manifests"
        )
    statuses = [record.get("status") for record in records]
    if any(status not in {"passed", "failed"} for status in statuses):
        raise DevelopmentSmokeError("development matrix contains an invalid cell status")
    environments = [record.get("environment") for record in records]
    if not all(isinstance(environment, dict) for environment in environments):
        raise DevelopmentSmokeError(
            "development matrix contains a missing runtime environment"
        )
    versions = {environment.get("codex_version") for environment in environments}
    digests = {environment.get("codex_sha256") for environment in environments}
    if versions != {PINNED_CODEX_VERSION} or digests != {PINNED_CODEX_SHA256}:
        raise DevelopmentSmokeError(
            "development matrix Codex runtime differs across cells or from the pin"
        )
    return all(status == "passed" for status in statuses)


def validate_matched_intervention_matrix(records: list[dict[str, Any]]) -> None:
    case_ids = {
        "DS-GOAL-01",
        "DS-REPLAN-01",
        "DS-ACCEPT-01",
        "DS-TRACE-01",
        "DS-SHORT-01",
        "DS-EXPLAIN-01",
        "DS-CLEAR-01",
    }
    indexed: dict[tuple[str, str], dict[str, Any]] = {}
    for record in records:
        case_id = record.get("case_id")
        arm = record.get("arm")
        key = (str(case_id), str(arm))
        if case_id not in case_ids or arm not in ARMS or key in indexed:
            raise DevelopmentSmokeError(
                "development matrix intervention records are missing, duplicate, or invalid"
            )
        indexed[key] = record
    expected_keys = {(case_id, arm) for case_id in case_ids for arm in ARMS}
    if set(indexed) != expected_keys:
        raise DevelopmentSmokeError(
            "development matrix intervention records do not cover all 21 cells"
        )

    positive_cases: dict[str, set[str]] = {arm: set() for arm in ARMS}
    for case_id in sorted(case_ids):
        interventions: dict[str, list[tuple[int, str]]] = {}
        for arm in ARMS:
            record = indexed[(case_id, arm)]
            declared = [
                (step["index"], step["skill_intervention"])
                for step in record.get("steps", [])
                if isinstance(step, dict)
                and step.get("type") == "turn"
                and step.get("skill_intervention") is not None
            ]
            if record.get("skill_injections") != [name for _, name in declared]:
                raise DevelopmentSmokeError(
                    f"development matrix {case_id}/{arm} observed injections drifted"
                )
            interventions[arm] = declared
            if declared:
                positive_cases[arm].add(case_id)

        if interventions["bare"]:
            raise DevelopmentSmokeError(
                f"development matrix {case_id} gave the bare arm a plugin skill"
            )
        superpowers = interventions["superpowers"]
        aimwright = interventions["aimwright"]
        if [index for index, _ in superpowers] != [index for index, _ in aimwright]:
            raise DevelopmentSmokeError(
                f"development matrix {case_id} plugin intervention turns are unmatched"
            )
        for (_, superpowers_name), (_, aimwright_name) in zip(
            superpowers, aimwright, strict=True
        ):
            aimwright_skill = aimwright_name.removeprefix("aimwright:")
            if (
                aimwright_name != f"aimwright:{aimwright_skill}"
                or superpowers_name
                != f"superpowers:{MATCHED_SKILL_PAIRS.get(aimwright_skill)}"
            ):
                raise DevelopmentSmokeError(
                    f"development matrix {case_id} plugin intervention pair drifted"
                )

    if positive_cases["bare"]:
        raise DevelopmentSmokeError("bare arm skill-intervention coverage must be empty")
    if positive_cases["superpowers"] != positive_cases["aimwright"]:
        raise DevelopmentSmokeError(
            "Superpowers and Aimwright intervention case coverage differs"
        )
    if len(positive_cases["aimwright"]) != 4:
        raise DevelopmentSmokeError(
            "development matrix must retain four matched intervention cases"
        )
    intervention_counts = {
        arm: sum(
            1
            for case_id in case_ids
            for step in indexed[(case_id, arm)].get("steps", [])
            if isinstance(step, dict)
            and step.get("type") == "turn"
            and step.get("skill_intervention") is not None
        )
        for arm in ARMS
    }
    if intervention_counts != {"bare": 0, "superpowers": 4, "aimwright": 4}:
        raise DevelopmentSmokeError(
            "development matrix must contain exactly 0/4/4 bare/Superpowers/"
            "Aimwright skill interventions"
        )


def run_case(
    *,
    registry: dict[str, Any],
    case_id: str,
    arm: str,
    output_root: Path,
    codex: Path,
    auth_file: Path,
    superpowers_marketplace_root: Path | None,
    timeout: float,
    run_id: str | None = None,
) -> Path:
    case = find_case(registry, case_id)
    if arm not in ARMS:
        raise DevelopmentSmokeError(f"invalid arm: {arm}")
    candidate_commit = repository_commit(
        REPOSITORY_ROOT, label="Aimwright development candidate"
    )
    codex_version, codex_sha256 = validate_pinned_codex(codex)
    candidate_runtime_sha256 = snapshot_digest(
        snapshot_files(REPOSITORY_ROOT / "plugins" / "aimwright")
    )
    root = validate_output_root(output_root)
    root.mkdir(parents=True, exist_ok=True)
    chosen_run_id = run_id or (
        f"{case_id.casefold()}-{arm}-"
        + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ").casefold()
    )
    if not RUN_ID_RE.fullmatch(chosen_run_id):
        raise DevelopmentSmokeError("run id is malformed")
    artifact_dir = root / chosen_run_id
    if artifact_dir.exists():
        raise DevelopmentSmokeError(f"run output already exists: {artifact_dir}")
    artifact_dir.mkdir()
    started_at = utc_now()

    with tempfile.TemporaryDirectory(prefix="aimwright-development-smoke-") as temporary_name:
        temporary = Path(temporary_name)
        workspace = temporary / "workspace"
        shutil.copytree(DEV_ROOT / case["fixture"], workspace)
        before_files = snapshot_files(workspace)
        codex_home = temporary / "codex-home"
        host_home = temporary / "host-home"
        codex_home.mkdir()
        host_home.mkdir()
        install_isolated_auth(auth_file.resolve(), codex_home)
        plugin_root = install_arm(
            arm=arm,
            codex=codex.resolve(),
            codex_home=codex_home,
            host_home=host_home,
            temporary_root=temporary,
            superpowers_marketplace_root=superpowers_marketplace_root,
        )
        if arm == "bare":
            arm_binding: dict[str, str | None] = {
                "plugin": None,
                "marketplace": None,
                "source_commit": None,
                "installed_payload_sha256": None,
            }
        else:
            if plugin_root is None:
                raise DevelopmentSmokeError(
                    f"{arm} payload root is missing after installation"
                )
            installed_payload_sha256 = snapshot_digest(
                snapshot_files(plugin_root)
            )
            arm_binding = {
                "plugin": "aimwright" if arm == "aimwright" else "superpowers",
                "marketplace": "aimwright" if arm == "aimwright" else "superpowers-dev",
                "source_commit": (
                    candidate_commit
                    if arm == "aimwright"
                    else PINNED_SUPERPOWERS_COMMIT
                ),
                "installed_payload_sha256": installed_payload_sha256,
            }
            if (
                arm == "aimwright"
                and installed_payload_sha256 != candidate_runtime_sha256
            ):
                raise DevelopmentSmokeError(
                    "installed Aimwright payload differs from the committed source payload"
                )
        (codex_home / "config.toml").write_text(
            render_permission_config(workspace, plugin_root),
            encoding="utf-8",
        )
        server = AppServer(
            codex=codex.resolve(),
            codex_home=codex_home,
            host_home=host_home,
            cwd=workspace,
            transcript_path=artifact_dir / "transcript.jsonl",
            stderr_path=artifact_dir / "stderr.log",
        )
        step_records: list[dict[str, Any]] = []
        goal_states: list[str] = []
        snapshots: list[dict[str, Any]] = []
        current_profile = _initial_profile(case)
        try:
            server.initialize()
            started = server.request(
                "thread/start",
                {
                    "cwd": str(workspace),
                    "model": MODEL,
                    "permissions": current_profile,
                    "approvalPolicy": "never",
                    "ephemeral": False,
                    "config": {
                        "model_reasoning_effort": EFFORT,
                        "web_search": "disabled",
                    },
                    "experimentalRawEvents": False,
                    "runtimeWorkspaceRoots": [str(workspace)],
                },
                timeout=60,
            )
            thread = started.get("thread")
            thread_id = thread.get("id") if isinstance(thread, dict) else None
            if not isinstance(thread_id, str):
                raise DevelopmentSmokeError("thread/start omitted thread id")
            if (
                started.get("model") != MODEL
                or started.get("reasoningEffort") != EFFORT
                or started.get("activePermissionProfile", {}).get("id")
                != current_profile
            ):
                raise DevelopmentSmokeError("thread/start model or permission tuple drifted")
            response_offset = 0
            for step_index, step in enumerate(case["steps"]):
                step_type = step["type"]
                if step_type == "reveal":
                    source = (DEV_ROOT / step["source"]).resolve()
                    destination = (workspace / step["destination"]).resolve()
                    if not destination.is_relative_to(workspace.resolve()):
                        raise DevelopmentSmokeError("reveal destination escaped workspace")
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, destination)
                    step_records.append(
                        {
                            "index": step_index,
                            "type": "reveal",
                            "source_sha256": sha256_file(source),
                            "destination": step["destination"],
                        }
                    )
                    continue
                if step_type == "goal_set":
                    server.request(
                        "thread/goal/set",
                        {
                            "threadId": thread_id,
                            "objective": step["objective"],
                            "status": "active",
                        },
                    )
                    result = server.request("thread/goal/get", {"threadId": thread_id})
                    status = goal_status(result.get("goal"))
                    step_records.append(
                        {"index": step_index, "type": "goal_set", "goal_status": status}
                    )
                    continue
                mode = step["mode"]
                wanted_profile = (
                    "dev_plan"
                    if mode == "plan" or case["authority"] == "read-only"
                    else "dev_default"
                )
                if wanted_profile != current_profile:
                    switch_profile(server, thread_id, wanted_profile)
                    current_profile = wanted_profile
                inputs: list[dict[str, Any]] = []
                interventions = step.get("skill_interventions")
                skill = interventions[arm] if interventions is not None else None
                intervention_name = f"{arm}:{skill}" if skill is not None else None
                if skill is not None:
                    if plugin_root is None:
                        raise DevelopmentSmokeError(
                            f"{arm} payload root is missing for a skill intervention"
                        )
                    inputs.append(
                        {
                            "type": "skill",
                            "name": intervention_name,
                            "path": str(installed_skill_path(plugin_root, arm, skill)),
                        }
                    )
                inputs.append({"type": "text", "text": step["prompt"]})
                write_exposure_marker(
                    artifact_dir,
                    run_id=chosen_run_id,
                    case_id=case_id,
                    arm=arm,
                    step=step_index,
                )
                codex_version, codex_sha256 = validate_pinned_codex(codex)
                turn = server.request(
                    "turn/start",
                    {
                        "threadId": thread_id,
                        "input": inputs,
                        "collaborationMode": collaboration_mode(mode),
                        "runtimeWorkspaceRoots": [str(workspace)],
                    },
                )
                turn_value = turn.get("turn")
                turn_id = turn_value.get("id") if isinstance(turn_value, dict) else None
                if not isinstance(turn_id, str):
                    raise DevelopmentSmokeError("turn/start omitted turn id")
                server.wait_for(
                    lambda event: event.get("method") == "turn/completed"
                    and event.get("params", {}).get("turn", {}).get("id") == turn_id,
                    timeout=timeout,
                )
                all_responses = extract_final_responses(server.events)
                new_responses = all_responses[response_offset:]
                response_offset = len(all_responses)
                if len(new_responses) != 1:
                    raise DevelopmentSmokeError(
                        f"turn {step_index} emitted {len(new_responses)} final responses"
                    )
                response_path = artifact_dir / f"response-step-{step_index}.txt"
                response_path.write_text(new_responses[0], encoding="utf-8")
                goal = server.request("thread/goal/get", {"threadId": thread_id})
                status = goal_status(goal.get("goal"))
                goal_states.append(status)
                files = capture_files(workspace, step.get("capture_files", []))
                snapshot = {
                    "step": step_index,
                    "files": files,
                }
                snapshots.append(snapshot)
                step_records.append(
                    {
                        "index": step_index,
                        "type": "turn",
                        "mode": mode,
                        "permission_profile": current_profile,
                        "skill_intervention": intervention_name,
                        "goal_status": status,
                        "response": response_path.name,
                        "files": files,
                    }
                )
        finally:
            server.close()

        responses = extract_final_responses(server.events)
        commands = extract_commands(server.events)
        actions = extract_action_events(server.events)
        injections = extract_skill_injections(server.stderr_lines)
        after_files = snapshot_files(workspace)
        changed = changed_paths(before_files, after_files)
        expected_skills = expected_skill_injections(case, arm)
        skill_check = {
            "id": "matched-skill-intervention-boundary",
            "passed": injections == expected_skills,
            "detail": (
                "observed skill interventions exactly match the arm contract"
                if injections == expected_skills
                else f"expected {expected_skills}, observed {injections}"
            ),
        }
        context = {
            "responses": responses,
            "commands": commands,
            "actions": actions,
            "changed_paths": changed,
            "goal_states": goal_states,
            "snapshots": snapshots,
        }
        oracle = load_oracle_module().evaluate(case_id, workspace, context)
        oracle["checks"].append(skill_check)
        oracle["passed"] = oracle["passed"] and skill_check["passed"]
        workspace_archive = artifact_dir / "workspace-after"
        shutil.copytree(workspace, workspace_archive)

    artifacts: dict[str, dict[str, str]] = {}
    for path in sorted(artifact_dir.iterdir(), key=lambda item: item.name):
        if path.is_file() and path.name != "run.json":
            artifacts[path.name] = artifact_ref(artifact_dir, path)
    manifest = {
        "schema_version": 1,
        "kind": RUN_KIND,
        "evidence_class": EVIDENCE_CLASS,
        "release_evidence_eligible": False,
        "suite_id": SUITE_ID,
        "run_id": chosen_run_id,
        "case_id": case_id,
        "arm": arm,
        "model": MODEL,
        "reasoning_effort": EFFORT,
        "status": "passed" if oracle["passed"] else "failed",
        "started_at": started_at,
        "completed_at": utc_now(),
        "environment": {
            "codex_version": codex_version,
            "codex_sha256": codex_sha256,
            "codex_home_isolated": True,
            "workspace_isolated": True,
            "network_enabled": False,
            "output_root_outside_checkout": True,
        },
        "candidate_commit": candidate_commit,
        "candidate_runtime_sha256": candidate_runtime_sha256,
        "arm_binding": arm_binding,
        "steps": step_records,
        "skill_injections": injections,
        "workspace": {
            "before_sha256": snapshot_digest(before_files),
            "after_sha256": snapshot_digest(after_files),
            "changed_paths": changed,
        },
        "artifacts": artifacts,
        "oracle": oracle,
    }
    validate_run_manifest(manifest)
    manifest_path = artifact_dir / "run.json"
    write_json(manifest_path, manifest)
    return manifest_path


def add_execution_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--codex", type=Path, default=DEFAULT_CODEX)
    parser.add_argument("--auth-file", type=Path, default=DEFAULT_AUTH)
    parser.add_argument("--superpowers-marketplace-root", type=Path)
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument(
        "--allow-model-calls",
        metavar="ACKNOWLEDGEMENT",
        required=True,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("validate", help="validate only; never call a model")
    one = subparsers.add_parser("run", help="run one development-smoke cell")
    add_execution_arguments(one)
    one.add_argument("--case-id", required=True)
    one.add_argument("--arm", choices=ARMS, required=True)
    one.add_argument("--run-id")
    matrix = subparsers.add_parser("run-matrix", help="run all 21 tuning cells")
    add_execution_arguments(matrix)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        registry = load_registry(args.registry)
        if args.command == "validate":
            print("development-smoke registry: PASS (7 cases, 21 cells)")
            return 0
        require_model_acknowledgement(args.allow_model_calls)
        output_root = validate_output_root(args.output_root)
        validate_pinned_codex(args.codex)
        if args.timeout <= 0:
            raise DevelopmentSmokeError("--timeout must be positive")
        if args.command == "run":
            path = run_case(
                registry=registry,
                case_id=args.case_id,
                arm=args.arm,
                output_root=output_root,
                codex=args.codex,
                auth_file=args.auth_file,
                superpowers_marketplace_root=args.superpowers_marketplace_root,
                timeout=args.timeout,
                run_id=args.run_id,
            )
            print(path)
            return 0 if read_semantic_status(
                path, label=f"{args.case_id}/{args.arm}"
            ) == "passed" else 1
        matrix_root = output_root / (
            "matrix-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ").casefold()
        )
        matrix_root.mkdir(parents=True, exist_ok=False)
        manifests: list[str] = []
        records: list[dict[str, Any]] = []
        for case in registry["cases"]:
            for arm in ARMS:
                manifest_path = run_case(
                    registry=registry,
                    case_id=case["id"],
                    arm=arm,
                    output_root=matrix_root,
                    codex=args.codex,
                    auth_file=args.auth_file,
                    superpowers_marketplace_root=args.superpowers_marketplace_root,
                    timeout=args.timeout,
                )
                manifests.append(str(manifest_path.relative_to(matrix_root)))
                records.append(
                    json.loads(manifest_path.read_text(encoding="utf-8"))
                )
        validate_matched_intervention_matrix(records)
        matrix_passed = validate_completed_matrix(records, manifests)
        candidate_commits = {record["candidate_commit"] for record in records}
        runtime_hashes = {
            record["candidate_runtime_sha256"] for record in records
        }
        if len(candidate_commits) != 1 or len(runtime_hashes) != 1:
            raise DevelopmentSmokeError(
                "development matrix candidate commit or runtime payload drifted"
            )
        arm_bindings: dict[str, dict[str, Any]] = {}
        for arm in ARMS:
            values = [
                record["arm_binding"]
                for record in records
                if record["arm"] == arm
            ]
            encodings = {canonical_json(value) for value in values}
            if len(values) != 7 or len(encodings) != 1:
                raise DevelopmentSmokeError(
                    f"development matrix {arm} binding drifted across cases"
                )
            arm_bindings[arm] = values[0]
        write_json(
            matrix_root / "matrix.json",
            {
                "schema_version": 1,
                "kind": RUN_KIND,
                "evidence_class": EVIDENCE_CLASS,
                "release_evidence_eligible": False,
                "suite_id": SUITE_ID,
                "status": "passed" if matrix_passed else "failed",
                "cell_count": 21,
                "passed_cell_count": sum(
                    record["status"] == "passed" for record in records
                ),
                "failed_cell_count": sum(
                    record["status"] == "failed" for record in records
                ),
                "codex_version": PINNED_CODEX_VERSION,
                "codex_sha256": PINNED_CODEX_SHA256,
                "candidate_commit": next(iter(candidate_commits)),
                "candidate_runtime_sha256": next(iter(runtime_hashes)),
                "arm_bindings": arm_bindings,
                "manifests": manifests,
            },
        )
        print(matrix_root)
        return 0 if matrix_passed else 1
    except DevelopmentSmokeError as exc:
        print(f"development smoke failed closed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
