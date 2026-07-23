#!/usr/bin/env python3
"""Capture private pre-release evidence without creating ``v0.1.0``.

The promotion commit is addressed by its exact SHA.  A temporary annotated
validation ref may be created only to prove Git-ref resolution; it is deleted
before a successful lifecycle record is written.  This script never creates or
pushes the final release tag.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Sequence

from capture_release_evidence import (
    CODEX_BINARY_PLACEHOLDER,
    CODEX_HOME_PLACEHOLDER,
    CaptureError,
    PLUGIN_ID,
    PROTOCOL_ID,
    REPOSITORY,
    REPOSITORY_URL,
    REQUIRED_CI_CHECKS,
    USER_HOME_PLACEHOLDER,
    artifact_ref,
    codex_command_projection,
    full_sha,
    github_evidence_projection,
    installed_payload_hash,
    parse_json_bytes,
    path_below,
    rendered_json,
    redact_local_values,
    repository_root,
    require_success,
    run_raw,
    sha256_bytes,
    sha256_file,
    sha256_value,
    snapshot,
    utc_now,
    write_once,
)


RELEASE_VERSION = "0.1.0"
OUTPUT_RELATIVE = Path("evals/pre-release-evidence")
PROMOTION_INSTALL_PATHS = {
    "transcript": "evals/pre-release-evidence/promotion-install/command-transcript.json",
    "before": "evals/pre-release-evidence/promotion-install/codex-home-before.json",
    "installed": "evals/pre-release-evidence/promotion-install/codex-home-installed.json",
    "after": "evals/pre-release-evidence/promotion-install/codex-home-after.json",
}
VALIDATION_INSTALL_PATHS = {
    "transcript": "evals/pre-release-evidence/validation-ref-install/command-transcript.json",
    "before": "evals/pre-release-evidence/validation-ref-install/codex-home-before.json",
    "installed": "evals/pre-release-evidence/validation-ref-install/codex-home-installed.json",
    "after": "evals/pre-release-evidence/validation-ref-install/codex-home-after.json",
}
PROMOTION_CI_PATHS = {
    "repository": "evals/pre-release-evidence/promotion-ci/github-repository.json",
    "run": "evals/pre-release-evidence/promotion-ci/github-run.json",
    "check_suites": "evals/pre-release-evidence/promotion-ci/github-check-suites.json",
    "jobs": "evals/pre-release-evidence/promotion-ci/github-jobs.json",
}
VALIDATION_REF_PATHS = {
    "tag_object": "evals/pre-release-evidence/validation-ref/github-tag-object.json",
    "created_ref": "evals/pre-release-evidence/validation-ref/github-created-ref.json",
    "fetched_ref": "evals/pre-release-evidence/validation-ref/github-fetched-ref.json",
    "fetched_tag": "evals/pre-release-evidence/validation-ref/github-fetched-tag.json",
    "deletion": "evals/pre-release-evidence/validation-ref/deletion-command.json",
}
ATTESTATION_INPUTS = {
    "promotion_installation": "evals/pre-release-evidence/promotion-installation.json",
    "promotion_ci": "evals/pre-release-evidence/promotion-ci.json",
    "validation_ref_installation": "evals/pre-release-evidence/validation-ref-installation.json",
    "validation_ref_lifecycle": "evals/pre-release-evidence/validation-ref-lifecycle.json",
}


def git_bytes(root: Path, *arguments: str) -> bytes:
    completed = subprocess.run(
        ["git", "-C", str(root), *arguments],
        check=False,
        capture_output=True,
    )
    if completed.returncode != 0:
        raise CaptureError(
            f"Git pre-release check failed: {' '.join(arguments)}: "
            f"{completed.stderr.decode('utf-8', errors='replace').strip()}"
        )
    return completed.stdout


def promotion_record(root: Path, commit: str) -> dict[str, Any]:
    raw = git_bytes(root, "show", f"{commit}:evals/promotion.json")
    record = parse_json_bytes(raw, "promotion record")
    if record.get("release_version") != RELEASE_VERSION:
        raise CaptureError("promotion record does not identify release version 0.1.0")
    manifest = parse_json_bytes(
        git_bytes(
            root,
            "show",
            f"{commit}:plugins/aimwright/.codex-plugin/plugin.json",
        ),
        "promotion plugin manifest",
    )
    if manifest.get("version") != RELEASE_VERSION:
        raise CaptureError("promotion plugin manifest is not version 0.1.0")
    return record


def promotion_runtime_hash(root: Path, commit: str) -> str:
    prefix = "plugins/aimwright/"
    listing = git_bytes(
        root, "ls-tree", "-r", "--name-only", commit, "--", "plugins/aimwright"
    ).decode("utf-8", errors="strict")
    entries: dict[str, bytes] = {}
    for repository_path in listing.splitlines():
        if not repository_path.startswith(prefix):
            raise CaptureError(f"promotion runtime listing escaped {prefix}")
        entries[repository_path.removeprefix(prefix)] = git_bytes(
            root, "show", f"{commit}:{repository_path}"
        )
    if not entries:
        raise CaptureError("promotion commit contains no Aimwright plugin payload")
    digest = hashlib.sha256()
    for relative, content in sorted(entries.items()):
        encoded = relative.encode("utf-8")
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return digest.hexdigest()


def output_root(root: Path, requested: Path) -> Path:
    resolved = requested.resolve()
    expected = (root / OUTPUT_RELATIVE).resolve()
    if resolved != expected:
        raise CaptureError("pre-release evidence must use evals/pre-release-evidence")
    return resolved


def capture_installation(
    *,
    root: Path,
    destination: Path,
    summary_path: Path,
    codex: Path,
    freeze_id: str,
    promotion_commit: str,
    requested_ref: str,
    subject_kind: str,
) -> dict[str, Any]:
    codex = codex.resolve()
    if not codex.is_file():
        raise CaptureError(f"Codex executable is unavailable: {codex}")
    with tempfile.TemporaryDirectory(prefix="aimwright-pre-release-install-") as temporary:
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
                str(codex), "plugin", "marketplace", "add", REPOSITORY,
                "--ref", requested_ref, "--json",
            ],
            json_output=True,
        )
        source_root = path_below(codex_home, added.get("installedRoot"), "installedRoot")
        resolved_commit = execute(
            "source-resolve", ["git", "-C", str(source_root), "rev-parse", "HEAD"]
        )
        if resolved_commit != promotion_commit:
            raise CaptureError(
                f"marketplace resolved {resolved_commit!r}, not {promotion_commit}"
            )
        execute(
            "plugin-available",
            [str(codex), "plugin", "list", "--marketplace", "aimwright", "--available", "--json"],
            json_output=True,
        )
        installed = execute(
            "plugin-add", [str(codex), "plugin", "add", PLUGIN_ID, "--json"],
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
            "plugin-remove", [str(codex), "plugin", "remove", PLUGIN_ID, "--json"],
            json_output=True,
        )
        execute(
            "marketplace-remove",
            [str(codex), "plugin", "marketplace", "remove", "aimwright", "--json"],
            json_output=True,
        )
        execute(
            "plugin-final", [str(codex), "plugin", "list", "--available", "--json"],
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
            "freeze_id": freeze_id,
            "promotion_commit": promotion_commit,
            "subject_kind": subject_kind,
            "subject_version": RELEASE_VERSION,
            "repository": REPOSITORY_URL,
            "repository_visibility": "private",
            "requested_ref": requested_ref,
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
        write_once(summary_path, rendered_json(summary))
        return summary


def gh_raw(
    argv: Sequence[str], label: str, *, projection: str
) -> tuple[dict[str, Any], bytes, dict[str, Any]]:
    record, stdout = run_raw(argv)
    require_success(record, label)
    raw = parse_json_bytes(stdout, label)
    projected = github_evidence_projection(projection, raw)
    return record, rendered_json(projected), projected


def capture_promotion_install(args: argparse.Namespace) -> None:
    root = repository_root()
    promotion_record(root, args.promotion_commit)
    output = output_root(root, args.output_root)
    capture_installation(
        root=root,
        destination=output / "promotion-install",
        summary_path=output / "promotion-installation.json",
        codex=args.codex,
        freeze_id=args.freeze_id,
        promotion_commit=args.promotion_commit,
        requested_ref=args.promotion_commit,
        subject_kind="promotion",
    )


def capture_promotion_ci(args: argparse.Namespace) -> None:
    root = repository_root()
    promotion_record(root, args.promotion_commit)
    output = output_root(root, args.output_root)
    destination = output / "promotion-ci"
    endpoints = {
        "repository": f"repos/{REPOSITORY}",
        "run": f"repos/{REPOSITORY}/actions/runs/{args.run_id}",
        "check_suites": (
            f"repos/{REPOSITORY}/commits/{args.promotion_commit}/check-suites?per_page=100"
        ),
        "jobs": f"repos/{REPOSITORY}/actions/runs/{args.run_id}/jobs?filter=latest&per_page=100",
    }
    payloads: dict[str, dict[str, Any]] = {}
    refs: dict[str, dict[str, str]] = {}
    for name, endpoint in endpoints.items():
        _, raw, parsed = gh_raw(
            ["gh", "api", "--method", "GET", endpoint],
            f"GitHub {name}",
            projection=name,
        )
        path = destination / f"github-{name.replace('_', '-')}.json"
        write_once(path, raw)
        payloads[name] = parsed
        refs[name] = artifact_ref(path, root)
    run = payloads["run"]
    if run.get("head_sha") != args.promotion_commit:
        raise CaptureError("GitHub Actions run does not target the promotion commit")
    workflow = git_bytes(
        root, "show", f"{args.promotion_commit}:.github/workflows/validate.yml"
    )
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
        "promotion_commit": args.promotion_commit,
        "subject_kind": "promotion",
        "subject_version": RELEASE_VERSION,
        "provider": "github-actions",
        "repository": REPOSITORY,
        "repository_visibility": (
            "private" if payloads["repository"].get("private") is True else "public"
        ),
        "workflow_path": ".github/workflows/validate.yml",
        "workflow_sha256": sha256_bytes(workflow),
        "run_id": args.run_id,
        "run_attempt": run.get("run_attempt"),
        "head_sha": run.get("head_sha"),
        "conclusion": run.get("conclusion"),
        "checks": checks,
        "github_api": refs,
        "run_url": run.get("html_url"),
        "captured_at": utc_now(),
    }
    write_once(output / "promotion-ci.json", rendered_json(summary))


def capture_validation_ref(args: argparse.Namespace) -> None:
    root = repository_root()
    promotion_record(root, args.promotion_commit)
    output = output_root(root, args.output_root)
    expected_ref = f"validation-v0.1.0-{args.promotion_commit[:12]}"
    if args.validation_ref != expected_ref:
        raise CaptureError(f"validation ref must be {expected_ref}")
    tag_endpoint = f"repos/{REPOSITORY}/git/tags"
    ref_endpoint = f"repos/{REPOSITORY}/git/refs"
    exact_ref_endpoint = f"repos/{REPOSITORY}/git/ref/tags/{args.validation_ref}"
    created = False
    deletion_record: dict[str, Any] | None = None
    try:
        _, tag_raw, tag = gh_raw(
            [
                "gh", "api", "--method", "POST", tag_endpoint,
                "-f", f"tag={args.validation_ref}",
                "-f", "message=Aimwright private pre-release validation ref",
                "-f", f"object={args.promotion_commit}",
                "-f", "type=commit",
            ],
            "create annotated validation tag object",
            projection="tag_object",
        )
        tag_sha = tag.get("sha")
        if not isinstance(tag_sha, str):
            raise CaptureError("GitHub did not return an annotated tag object SHA")
        _, created_ref_raw, created_ref = gh_raw(
            [
                "gh", "api", "--method", "POST", ref_endpoint,
                "-f", f"ref=refs/tags/{args.validation_ref}",
                "-f", f"sha={tag_sha}",
            ],
            "create validation ref",
            projection="created_ref",
        )
        created = True
        _, fetched_ref_raw, _ = gh_raw(
            ["gh", "api", "--method", "GET", exact_ref_endpoint],
            "fetch validation ref",
            projection="fetched_ref",
        )
        fetched_tag_endpoint = f"repos/{REPOSITORY}/git/tags/{tag_sha}"
        _, fetched_tag_raw, _ = gh_raw(
            ["gh", "api", "--method", "GET", fetched_tag_endpoint],
            "fetch annotated validation tag",
            projection="fetched_tag",
        )
        capture_installation(
            root=root,
            destination=output / "validation-ref-install",
            summary_path=output / "validation-ref-installation.json",
            codex=args.codex,
            freeze_id=args.freeze_id,
            promotion_commit=args.promotion_commit,
            requested_ref=args.validation_ref,
            subject_kind="validation-ref",
        )
    finally:
        if created:
            deletion_record, _ = run_raw(
                ["gh", "api", "--method", "DELETE", exact_ref_endpoint]
            )
    if deletion_record is None:
        raise CaptureError("validation ref was not created and therefore cannot be attested")
    require_success(deletion_record, "delete validation ref")

    raw_values = {
        "tag_object": tag_raw,
        "created_ref": created_ref_raw,
        "fetched_ref": fetched_ref_raw,
        "fetched_tag": fetched_tag_raw,
    }
    refs: dict[str, dict[str, str]] = {}
    for name, raw in raw_values.items():
        path = root / VALIDATION_REF_PATHS[name]
        write_once(path, raw)
        refs[name] = artifact_ref(path, root)
    deletion_path = root / VALIDATION_REF_PATHS["deletion"]
    write_once(deletion_path, rendered_json(deletion_record))
    refs["deletion"] = artifact_ref(deletion_path, root)
    lifecycle = {
        "schema_version": 1,
        "protocol_id": PROTOCOL_ID,
        "freeze_id": args.freeze_id,
        "promotion_commit": args.promotion_commit,
        "repository": REPOSITORY,
        "validation_ref": args.validation_ref,
        "tag_object_sha": tag.get("sha"),
        "artifacts": refs,
        "deleted_at": utc_now(),
    }
    write_once(output / "validation-ref-lifecycle.json", rendered_json(lifecycle))


def create_attestation(args: argparse.Namespace) -> None:
    root = repository_root()
    record = promotion_record(root, args.promotion_commit)
    output = output_root(root, args.output_root)
    candidate_commit = record.get("candidate_commit")
    if not isinstance(candidate_commit, str) or len(candidate_commit) != 40:
        raise CaptureError("promotion record has no full candidate commit")
    refs: dict[str, dict[str, str]] = {}
    for name, relative in ATTESTATION_INPUTS.items():
        path = root / relative
        if not path.is_file():
            raise CaptureError(f"pre-release evidence input is missing: {relative}")
        refs[name] = artifact_ref(path, root)
    attestation = {
        "$schema": "../schemas/pre-release-attestation.schema.json",
        "schema_version": 1,
        "protocol_id": PROTOCOL_ID,
        "freeze_id": args.freeze_id,
        "candidate_commit": candidate_commit,
        "promotion_commit": args.promotion_commit,
        "release_version": RELEASE_VERSION,
        "promotion_runtime_sha256": promotion_runtime_hash(root, args.promotion_commit),
        "evidence": refs,
    }
    write_once(output / "attestation.json", rendered_json(attestation))


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("promotion-install", "promotion-ci", "validation-ref", "attest"):
        command = subparsers.add_parser(name)
        command.add_argument("--promotion-commit", required=True, type=full_sha)
        command.add_argument("--freeze-id", required=True, type=sha256_value)
        command.add_argument(
            "--output-root", type=Path, default=OUTPUT_RELATIVE
        )
        if name in {"promotion-install", "validation-ref"}:
            command.add_argument("--codex", type=Path, required=True)
        if name == "promotion-ci":
            command.add_argument("--run-id", required=True, type=int)
        if name == "validation-ref":
            command.add_argument("--validation-ref", required=True)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.command == "promotion-install":
            capture_promotion_install(args)
        elif args.command == "promotion-ci":
            capture_promotion_ci(args)
        elif args.command == "attest":
            create_attestation(args)
        else:
            capture_validation_ref(args)
    except (CaptureError, OSError, UnicodeError) as exc:
        print(f"pre-release capture error: {exc}", file=os.sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
