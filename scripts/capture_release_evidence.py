#!/usr/bin/env python3
"""Capture privacy-minimized machine evidence used by Aimwright's release gate.

This script never promotes or publishes a release.  It only creates append-only
evidence below ``evals/release-evidence``.  The release validator independently
replays every binding and, for CI, queries GitHub again at promotion time.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Sequence


REPOSITORY = "RokyZevon/aimwright"
REPOSITORY_URL = f"https://github.com/{REPOSITORY}"
PROTOCOL_ID = "aimwright-v0.1.0-effectiveness-v1"
PLUGIN_ID = "aimwright@aimwright"
SHA256_HEX_LENGTH = 64
REQUIRED_CI_CHECKS = {
    "repository-validator",
    "validator-mutation-tests",
    "evaluation-input-validator",
    "evaluation-harness-unit-tests",
    "official-plugin-validator",
    "official-skill-validators",
}
CODEX_BINARY_PLACEHOLDER = "<CODEX_BINARY>"
CODEX_HOME_PLACEHOLDER = "<CODEX_HOME>"
USER_HOME_PLACEHOLDER = "<USER_HOME>"

# These checks intentionally target reusable credentials rather than ordinary
# words such as "token" that legitimately occur in the synthetic evaluation
# cases.  Captures also reject account-bearing GitHub fields and local-user
# paths, so evidence can never be committed merely because the repository is
# private today.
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
EVIDENCE_DIRECTORIES = (
    "evals/release-evidence",
    "evals/pre-release-evidence",
    "evals/post-release-evidence",
)
EVIDENCE_FILES = (
    "evals/seed-ceremony.json",
    "evals/freeze.json",
    "evals/run-order.json",
)
SENSITIVE_PUBLIC_FILENAMES = {
    ".env",
    ".npmrc",
    ".pypirc",
    "auth.json",
    "credentials.json",
}


class CaptureError(RuntimeError):
    """Raised when a release-evidence capture cannot be trusted."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def rendered_json(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def redact_local_values(value: Any, replacements: dict[str, str]) -> Any:
    """Return a deep copy with known local paths replaced before serialization."""

    ordered = sorted(
        ((source, replacement) for source, replacement in replacements.items() if source),
        key=lambda item: len(item[0]),
        reverse=True,
    )

    def redact(node: Any) -> Any:
        if isinstance(node, dict):
            return {key: redact(child) for key, child in node.items()}
        if isinstance(node, list):
            return [redact(child) for child in node]
        if isinstance(node, str):
            for source, replacement in ordered:
                node = node.replace(source, replacement)
            return node
        return copy.deepcopy(node)

    return redact(value)


def evidence_privacy_errors(content: bytes) -> list[str]:
    """Find credentials, account fields, and local-user paths in persisted bytes."""

    # Binary workspace artifacts are allowed in the evaluation chain.  ASCII
    # credential and path patterns remain detectable without requiring the
    # complete file to be valid UTF-8.
    text = content.decode("utf-8", errors="ignore")
    errors: list[str] = []
    if SENSITIVE_JSON_FIELD_RE.search(text):
        errors.append("contains a credential-bearing JSON field")
    if ACCOUNT_JSON_FIELD_RE.search(text):
        errors.append("contains a GitHub account identity field")
    for pattern in SECRET_PATTERNS:
        if pattern.search(text):
            errors.append("contains a reusable-credential pattern")
            break
    for pattern in LOCAL_PATH_PATTERNS:
        if pattern.search(text):
            errors.append("contains a local user or temporary path")
            break
    return errors


def development_evidence_errors(content: bytes) -> list[str]:
    """Reject tuning-only development records from formal release evidence."""

    try:
        value = json.loads(content.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return []

    found = False

    def inspect(node: Any) -> None:
        nonlocal found
        if found:
            return
        if isinstance(node, dict):
            kind = node.get("kind")
            if (
                node.get("evidence_class") == "tuning-only"
                or (
                    isinstance(kind, str)
                    and kind.startswith("aimwright-development-")
                )
            ):
                found = True
                return
            for child in node.values():
                inspect(child)
        elif isinstance(node, list):
            for child in node:
                inspect(child)

    inspect(value)
    return (
        ["contains tuning-only development evidence that is ineligible for release"]
        if found
        else []
    )


def assert_public_safe_bytes(content: bytes, label: str) -> None:
    errors = evidence_privacy_errors(content)
    if errors:
        raise CaptureError(f"refusing unsafe {label}: {', '.join(errors)}")


def scan_evidence_tree(root: Path) -> list[str]:
    """Return privacy and file-shape errors for every persisted evidence byte."""

    resolved_root = root.resolve()
    errors: list[str] = []
    for relative_directory in EVIDENCE_DIRECTORIES:
        directory = resolved_root / relative_directory
        if not directory.exists():
            continue
        if directory.is_symlink() or not directory.is_dir():
            errors.append(f"{relative_directory}: evidence root must be a real directory")
            continue
        for path in sorted(directory.rglob("*")):
            relative = path.relative_to(resolved_root).as_posix()
            if path.is_symlink():
                errors.append(f"{relative}: evidence symlinks are forbidden")
                continue
            if path.is_dir():
                continue
            if not path.is_file():
                errors.append(f"{relative}: evidence special nodes are forbidden")
                continue
            try:
                content = path.read_bytes()
            except OSError as exc:
                errors.append(f"{relative}: cannot read evidence bytes: {exc}")
                continue
            errors.extend(
                f"{relative}: {message}" for message in evidence_privacy_errors(content)
            )
            errors.extend(
                f"{relative}: {message}"
                for message in development_evidence_errors(content)
            )
    for relative in EVIDENCE_FILES:
        path = resolved_root / relative
        if not path.exists():
            continue
        if path.is_symlink() or not path.is_file():
            errors.append(f"{relative}: evidence input must be a regular file")
            continue
        try:
            content = path.read_bytes()
        except OSError as exc:
            errors.append(f"{relative}: cannot read evidence bytes: {exc}")
            continue
        errors.extend(
            f"{relative}: {message}" for message in evidence_privacy_errors(content)
        )
    return errors


def scan_public_payload(root: Path) -> list[str]:
    """Scan the main/tag payload for credential values and machine-local paths."""

    resolved_root = root.resolve()
    excluded_roots = tuple((resolved_root / relative).resolve() for relative in EVIDENCE_DIRECTORIES)
    excluded_files = {(resolved_root / relative).resolve() for relative in EVIDENCE_FILES}
    errors: list[str] = []
    ignored_parts = {
        ".git",
        ".eval-runs",
        ".venv",
        "__pycache__",
        "prompt-author-execution",
    }
    for path in sorted(resolved_root.rglob("*")):
        if ignored_parts.intersection(path.parts):
            continue
        resolved = path.resolve()
        if any(resolved == base or resolved.is_relative_to(base) for base in excluded_roots):
            continue
        if resolved in excluded_files:
            continue
        if path.is_symlink() or not path.is_file():
            continue
        relative = path.relative_to(resolved_root).as_posix()
        if path.name.lower() in SENSITIVE_PUBLIC_FILENAMES:
            errors.append(f"{relative}: credential-bearing filenames are forbidden")
            continue
        try:
            text = path.read_bytes().decode("utf-8", errors="ignore")
        except OSError as exc:
            errors.append(f"{relative}: cannot read public payload bytes: {exc}")
            continue
        for pattern in SECRET_PATTERNS:
            if pattern.search(text):
                errors.append(f"{relative}: contains a reusable-credential pattern")
                break
        for pattern in LOCAL_PATH_PATTERNS:
            if pattern.search(text):
                errors.append(f"{relative}: contains a local user or temporary path")
                break
    return errors


def github_evidence_projection(kind: str, value: dict[str, Any]) -> dict[str, Any]:
    """Keep only fields needed for deterministic release verification.

    Full GitHub responses include actor profiles, author emails, avatars, and
    other mutable metadata.  They are unnecessary to prove the release gates.
    """

    if kind == "repository":
        return {key: value.get(key) for key in ("id", "full_name", "private")}
    if kind in {"run", "pre_release_run"}:
        projected = {
            key: value.get(key)
            for key in (
                "id", "run_attempt", "head_sha", "status", "conclusion", "path",
                "event", "html_url", "check_suite_url", "created_at", "updated_at",
            )
        }
        repository = value.get("repository")
        projected["repository"] = {
            "full_name": repository.get("full_name") if isinstance(repository, dict) else None
        }
        return projected
    if kind == "check_suites":
        suites = value.get("check_suites")
        projected_suites = []
        if isinstance(suites, list):
            for suite in suites:
                if not isinstance(suite, dict):
                    projected_suites.append({})
                    continue
                app = suite.get("app")
                projected_suites.append(
                    {
                        key: suite.get(key)
                        for key in ("id", "url", "head_sha", "status", "conclusion")
                    }
                    | {
                        "app": {
                            "slug": app.get("slug") if isinstance(app, dict) else None
                        }
                    }
                )
        return {"total_count": value.get("total_count"), "check_suites": projected_suites}
    if kind in {"jobs", "pre_release_jobs"}:
        jobs = value.get("jobs")
        projected_jobs = []
        if isinstance(jobs, list):
            for job in jobs:
                if not isinstance(job, dict):
                    projected_jobs.append({})
                    continue
                steps = job.get("steps")
                projected_steps = []
                if isinstance(steps, list):
                    for step in steps:
                        if isinstance(step, dict):
                            projected_steps.append(
                                {
                                    key: step.get(key)
                                    for key in ("name", "status", "conclusion", "number")
                                }
                            )
                        else:
                            projected_steps.append({})
                projected_jobs.append(
                    {
                        key: job.get(key)
                        for key in ("id", "run_id", "head_sha", "name", "status", "conclusion")
                    }
                    | {"steps": projected_steps}
                )
        return {"total_count": value.get("total_count"), "jobs": projected_jobs}
    if kind in {"ref", "created_ref", "fetched_ref"}:
        obj = value.get("object")
        return {
            "ref": value.get("ref"),
            "object": {
                "type": obj.get("type") if isinstance(obj, dict) else None,
                "sha": obj.get("sha") if isinstance(obj, dict) else None,
            },
        }
    if kind in {"tag", "tag_object", "fetched_tag"}:
        obj = value.get("object")
        tagger = value.get("tagger")
        return {
            key: value.get(key) for key in ("sha", "tag", "message")
        } | {
            "object": {
                "type": obj.get("type") if isinstance(obj, dict) else None,
                "sha": obj.get("sha") if isinstance(obj, dict) else None,
            },
            "tagger": {
                "date": tagger.get("date") if isinstance(tagger, dict) else None
            },
        }
    raise CaptureError(f"unsupported GitHub evidence projection: {kind}")


def codex_command_projection(identifier: str, value: dict[str, Any]) -> dict[str, Any]:
    """Keep only Codex CLI output fields required by install verification."""

    def plugin(item: Any) -> dict[str, Any]:
        if not isinstance(item, dict):
            return {}
        source = item.get("marketplaceSource")
        return {
            key: item.get(key)
            for key in ("pluginId", "version", "installed", "enabled")
        } | {
            "marketplaceSource": {
                "sourceType": source.get("sourceType") if isinstance(source, dict) else None
            }
        }

    if identifier == "marketplace-add":
        return {
            key: value.get(key)
            for key in ("marketplaceName", "installedRoot", "alreadyAdded")
        }
    if identifier in {"plugin-available", "plugin-installed", "plugin-final"}:
        return {
            collection: [plugin(item) for item in value.get(collection, [])]
            if isinstance(value.get(collection), list)
            else []
            for collection in ("installed", "available")
        }
    if identifier == "plugin-add":
        return {
            key: value.get(key) for key in ("pluginId", "version", "installedPath")
        }
    if identifier == "plugin-remove":
        return {"pluginId": value.get("pluginId")}
    if identifier == "marketplace-remove":
        return {
            key: value.get(key) for key in ("marketplaceName", "installedRoot")
        }
    raise CaptureError(f"unsupported Codex command projection: {identifier}")


def write_once(path: Path, content: bytes) -> None:
    assert_public_safe_bytes(content, str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError as exc:
        raise CaptureError(f"refusing to overwrite release evidence: {path}") from exc


def repository_root() -> Path:
    completed = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise CaptureError(f"cannot locate Git repository: {completed.stderr.strip()}")
    return Path(completed.stdout.strip()).resolve()


def artifact_ref(path: Path, root: Path) -> dict[str, str]:
    resolved = path.resolve()
    try:
        relative = resolved.relative_to(root.resolve()).as_posix()
    except ValueError as exc:
        raise CaptureError(f"evidence artifact escapes repository: {resolved}") from exc
    return {"path": relative, "sha256": sha256_file(resolved)}


def parse_json_bytes(content: bytes, label: str) -> dict[str, Any]:
    try:
        value = json.loads(content.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise CaptureError(f"{label} did not return UTF-8 JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise CaptureError(f"{label} did not return a JSON object")
    return value


def run_raw(argv: Sequence[str], *, env: dict[str, str] | None = None) -> tuple[dict[str, Any], bytes]:
    started = utc_now()
    completed = subprocess.run(
        list(argv),
        check=False,
        capture_output=True,
        env=env,
    )
    finished = utc_now()
    record = {
        "argv": list(argv),
        "started_at": started,
        "finished_at": finished,
        "exit_code": completed.returncode,
        "stdout": completed.stdout.decode("utf-8", errors="strict"),
        "stderr": completed.stderr.decode("utf-8", errors="strict"),
    }
    return record, completed.stdout


def require_success(record: dict[str, Any], label: str) -> None:
    if record.get("exit_code") != 0:
        raise CaptureError(
            f"{label} failed with status {record.get('exit_code')}: "
            f"{str(record.get('stderr', '')).strip()}"
        )


def snapshot(root: Path, stage: str) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            raise CaptureError(f"CODEX_HOME snapshot contains a symlink: {relative}")
        if path.is_dir():
            records.append({"path": relative, "kind": "directory"})
        elif path.is_file():
            records.append(
                {
                    "path": relative,
                    "kind": "file",
                    "bytes": path.stat().st_size,
                    "sha256": sha256_file(path),
                }
            )
        else:
            raise CaptureError(f"CODEX_HOME snapshot contains a special node: {relative}")
    return {
        "schema_version": 1,
        "stage": stage,
        "records": records,
        "tree_sha256": sha256_bytes(canonical_json(records)),
    }


def installed_payload_hash(installed_root: Path) -> str:
    records: list[tuple[str, str, str | None]] = []
    for path in installed_root.rglob("*"):
        relative = path.relative_to(installed_root).as_posix()
        if path.is_symlink():
            raise CaptureError(f"installed plugin contains a symlink: {relative}")
        if path.is_dir():
            records.append((relative, "directory", None))
        elif path.is_file():
            records.append((relative, "file", sha256_file(path)))
        else:
            raise CaptureError(f"installed plugin contains a special node: {relative}")
    digest = hashlib.sha256()
    for relative, kind, content_hash in sorted(records):
        if kind == "directory":
            digest.update(f"D\0{relative}\0".encode("utf-8"))
        else:
            digest.update(f"F\0{relative}\0".encode("utf-8"))
            assert content_hash is not None
            digest.update(bytes.fromhex(content_hash))
    return digest.hexdigest()


def path_below(root: Path, raw: Any, label: str) -> Path:
    if not isinstance(raw, str) or not raw:
        raise CaptureError(f"{label} is missing")
    path = Path(raw).resolve()
    if not path.is_relative_to(root.resolve()):
        raise CaptureError(f"{label} is outside fresh CODEX_HOME: {path}")
    return path


def capture_private_install(args: argparse.Namespace) -> None:
    root = repository_root()
    output_root = args.output_root.resolve()
    if output_root != (root / "evals" / "release-evidence").resolve():
        raise CaptureError("release evidence must use evals/release-evidence")
    destination = output_root / "private-install"
    codex = args.codex.resolve()
    if not codex.is_file():
        raise CaptureError(f"Codex executable is unavailable: {codex}")
    with tempfile.TemporaryDirectory(prefix="aimwright-private-install-") as temporary:
        codex_home = Path(temporary).resolve()
        before = snapshot(codex_home, "before")
        env = os.environ.copy()
        env["CODEX_HOME"] = str(codex_home)
        env["GIT_TERMINAL_PROMPT"] = "0"
        commands: list[dict[str, Any]] = []

        def execute(identifier: str, argv: Sequence[str], *, json_output: bool = False) -> Any:
            record, stdout = run_raw(argv, env=env)
            record = {"id": identifier, **record}
            require_success(record, identifier)
            if json_output:
                projected = codex_command_projection(
                    identifier, parse_json_bytes(stdout, identifier)
                )
                record["stdout"] = rendered_json(projected).decode("utf-8")
                record["stderr"] = ""
                commands.append(record)
                return projected
            commands.append(record)
            return stdout.decode("utf-8", errors="strict").strip()

        codex_version = execute("codex-version", [str(codex), "--version"])
        added = execute(
            "marketplace-add",
            [
                str(codex),
                "plugin",
                "marketplace",
                "add",
                REPOSITORY,
                "--ref",
                args.candidate_commit,
                "--json",
            ],
            json_output=True,
        )
        source_root = path_below(codex_home, added.get("installedRoot"), "installedRoot")
        resolved_commit = execute(
            "source-resolve",
            ["git", "-C", str(source_root), "rev-parse", "HEAD"],
        )
        if resolved_commit != args.candidate_commit:
            raise CaptureError(
                f"marketplace resolved {resolved_commit!r}, not {args.candidate_commit}"
            )
        execute(
            "plugin-available",
            [str(codex), "plugin", "list", "--marketplace", "aimwright", "--available", "--json"],
            json_output=True,
        )
        installed = execute(
            "plugin-add",
            [str(codex), "plugin", "add", PLUGIN_ID, "--json"],
            json_output=True,
        )
        installed_root = path_below(
            codex_home, installed.get("installedPath"), "installedPath"
        )
        payload_hash = installed_payload_hash(installed_root)
        execute(
            "plugin-installed",
            [str(codex), "plugin", "list", "--marketplace", "aimwright", "--json"],
            json_output=True,
        )
        installed_snapshot = snapshot(codex_home, "installed")
        execute(
            "plugin-remove",
            [str(codex), "plugin", "remove", PLUGIN_ID, "--json"],
            json_output=True,
        )
        execute(
            "marketplace-remove",
            [str(codex), "plugin", "marketplace", "remove", "aimwright", "--json"],
            json_output=True,
        )
        execute(
            "plugin-final",
            [str(codex), "plugin", "list", "--available", "--json"],
            json_output=True,
        )
        after = snapshot(codex_home, "after")

        before_path = destination / "codex-home-before.json"
        installed_path = destination / "codex-home-installed.json"
        after_path = destination / "codex-home-after.json"
        transcript_path = destination / "command-transcript.json"
        write_once(before_path, rendered_json(before))
        write_once(installed_path, rendered_json(installed_snapshot))
        write_once(after_path, rendered_json(after))
        transcript = {
            "schema_version": 1,
            "codex_path": str(codex),
            "codex_sha256": sha256_file(codex),
            "codex_version": codex_version,
            "codex_home": str(codex_home),
            "source_root": str(source_root),
            "installed_root": str(installed_root),
            "commands": commands,
        }
        transcript = redact_local_values(
            transcript,
            {
                str(codex): CODEX_BINARY_PLACEHOLDER,
                str(codex_home): CODEX_HOME_PLACEHOLDER,
                str(Path.home().resolve()): USER_HOME_PLACEHOLDER,
            },
        )
        write_once(transcript_path, rendered_json(transcript))
        summary = {
            "schema_version": 2,
            "protocol_id": PROTOCOL_ID,
            "freeze_id": args.freeze_id,
            "candidate_commit": args.candidate_commit,
            "repository": REPOSITORY_URL,
            "repository_visibility": "private",
            "requested_ref": args.candidate_commit,
            "resolved_commit": resolved_commit,
            "codex_version": codex_version,
            "installed_plugin_payload_sha256": payload_hash,
            "transcript": artifact_ref(transcript_path, root),
            "snapshots": {
                "before": artifact_ref(before_path, root),
                "installed": artifact_ref(installed_path, root),
                "after": artifact_ref(after_path, root),
            },
            "captured_at": utc_now(),
        }
        write_once(output_root / "private-installation.json", rendered_json(summary))


def gh_api(endpoint: str, kind: str) -> tuple[bytes, dict[str, Any]]:
    completed = subprocess.run(
        ["gh", "api", "--method", "GET", endpoint],
        check=False,
        capture_output=True,
    )
    if completed.returncode != 0:
        raise CaptureError(
            f"GitHub API query failed for {endpoint}: "
            f"{completed.stderr.decode('utf-8', errors='replace').strip()}"
        )
    raw = parse_json_bytes(completed.stdout, endpoint)
    projected = github_evidence_projection(kind, raw)
    content = rendered_json(projected)
    assert_public_safe_bytes(content, f"GitHub {kind} projection")
    return content, projected


def capture_ci(args: argparse.Namespace) -> None:
    root = repository_root()
    output_root = args.output_root.resolve()
    if output_root != (root / "evals" / "release-evidence").resolve():
        raise CaptureError("release evidence must use evals/release-evidence")
    destination = output_root / "ci"
    endpoints = {
        "repository": f"repos/{REPOSITORY}",
        "run": f"repos/{REPOSITORY}/actions/runs/{args.run_id}",
        "check_suites": (
            f"repos/{REPOSITORY}/commits/{args.candidate_commit}/check-suites?per_page=100"
        ),
        "jobs": f"repos/{REPOSITORY}/actions/runs/{args.run_id}/jobs?filter=latest&per_page=100",
    }
    payloads: dict[str, dict[str, Any]] = {}
    refs: dict[str, dict[str, str]] = {}
    for name, endpoint in endpoints.items():
        raw, parsed = gh_api(endpoint, name)
        path = destination / f"github-{name.replace('_', '-')}.json"
        write_once(path, raw)
        payloads[name] = parsed
        refs[name] = artifact_ref(path, root)
    run = payloads["run"]
    if run.get("head_sha") != args.candidate_commit:
        raise CaptureError("GitHub Actions run does not target the candidate commit")
    workflow = subprocess.run(
        ["git", "show", f"{args.candidate_commit}:.github/workflows/validate.yml"],
        cwd=root,
        check=False,
        capture_output=True,
    )
    if workflow.returncode != 0:
        raise CaptureError("candidate workflow is unavailable from Git")
    checks: list[dict[str, str]] = []
    for job in payloads["jobs"].get("jobs", []):
        if not isinstance(job, dict):
            continue
        for step in job.get("steps", []):
            if (
                isinstance(step, dict)
                and isinstance(step.get("name"), str)
                and step["name"] in REQUIRED_CI_CHECKS
            ):
                checks.append(
                    {"name": step["name"], "conclusion": str(step.get("conclusion"))}
                )
    summary = {
        "schema_version": 2,
        "protocol_id": PROTOCOL_ID,
        "freeze_id": args.freeze_id,
        "candidate_commit": args.candidate_commit,
        "provider": "github-actions",
        "repository": REPOSITORY,
        "repository_visibility": (
            "private" if payloads["repository"].get("private") is True else "public"
        ),
        "workflow_path": ".github/workflows/validate.yml",
        "workflow_sha256": sha256_bytes(workflow.stdout),
        "run_id": args.run_id,
        "run_attempt": run.get("run_attempt"),
        "head_sha": run.get("head_sha"),
        "conclusion": run.get("conclusion"),
        "checks": checks,
        "github_api": refs,
        "run_url": run.get("html_url"),
        "captured_at": utc_now(),
    }
    write_once(output_root / "ci.json", rendered_json(summary))


def full_sha(value: str) -> str:
    lowered = value.lower()
    if len(lowered) != 40 or any(character not in "0123456789abcdef" for character in lowered):
        raise argparse.ArgumentTypeError("must be a full lowercase Git SHA-1")
    return lowered


def sha256_value(value: str) -> str:
    lowered = value.lower()
    if len(lowered) != SHA256_HEX_LENGTH or any(
        character not in "0123456789abcdef" for character in lowered
    ):
        raise argparse.ArgumentTypeError("must be a lowercase SHA-256")
    return lowered


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    private = subparsers.add_parser("private-install")
    private.add_argument("--candidate-commit", required=True, type=full_sha)
    private.add_argument("--freeze-id", required=True, type=sha256_value)
    private.add_argument("--codex", type=Path, required=True)
    private.add_argument(
        "--output-root", type=Path, default=Path("evals/release-evidence")
    )
    ci = subparsers.add_parser("ci")
    ci.add_argument("--candidate-commit", required=True, type=full_sha)
    ci.add_argument("--freeze-id", required=True, type=sha256_value)
    ci.add_argument("--run-id", required=True, type=int)
    ci.add_argument("--output-root", type=Path, default=Path("evals/release-evidence"))
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.command == "private-install":
            capture_private_install(args)
        else:
            capture_ci(args)
    except (CaptureError, OSError, UnicodeError) as exc:
        print(f"capture error: {exc}", file=os.sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
