#!/usr/bin/env python3
"""Capture privacy-minimized machine evidence for v0.1.0 Goal completion.

This script never creates the final tag.  Its cleanup command deletes only a
private, unannounced ``v0.1.0`` whose annotated target is the explicitly supplied
promotion commit.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path
from typing import Any, Sequence

from capture_pre_release_evidence import (
    RELEASE_VERSION,
    capture_installation,
    gh_raw,
    git_bytes,
    promotion_record,
    promotion_runtime_hash,
)
from capture_release_evidence import (
    CaptureError,
    PROTOCOL_ID,
    REPOSITORY,
    REQUIRED_CI_CHECKS,
    artifact_ref,
    full_sha,
    parse_json_bytes,
    rendered_json,
    repository_root,
    run_raw,
    sha256_bytes,
    sha256_value,
    utc_now,
    write_once,
)


FINAL_TAG = "v0.1.0"
EVIDENCE_BRANCH = "release-evidence/v0.1.0"
OUTPUT_RELATIVE = Path("evals/post-release-evidence")
TAG_CI_CHECKS = REQUIRED_CI_CHECKS | {"final-tag-private-pre-release-binding"}
TAG_INSTALL_PATHS = {
    "transcript": "evals/post-release-evidence/tag-install/command-transcript.json",
    "before": "evals/post-release-evidence/tag-install/codex-home-before.json",
    "installed": "evals/post-release-evidence/tag-install/codex-home-installed.json",
    "after": "evals/post-release-evidence/tag-install/codex-home-after.json",
}
TAG_CI_PATHS = {
    "repository": "evals/post-release-evidence/tag-ci/github-repository.json",
    "run": "evals/post-release-evidence/tag-ci/github-run.json",
    "check_suites": "evals/post-release-evidence/tag-ci/github-check-suites.json",
    "jobs": "evals/post-release-evidence/tag-ci/github-jobs.json",
}
TAG_POINTER_PATHS = {
    "repository": "evals/post-release-evidence/tag-pointer/github-repository.json",
    "ref": "evals/post-release-evidence/tag-pointer/github-ref.json",
    "tag": "evals/post-release-evidence/tag-pointer/github-tag.json",
    "pre_release_run": "evals/post-release-evidence/tag-pointer/pre-release-run.json",
    "pre_release_jobs": "evals/post-release-evidence/tag-pointer/pre-release-jobs.json",
}
ATTESTATION_INPUTS = {
    "tag_installation": "evals/post-release-evidence/tag-installation.json",
    "tag_ci": "evals/post-release-evidence/tag-ci.json",
    "tag_pointer": "evals/post-release-evidence/tag-pointer.json",
}


def output_root(root: Path, requested: Path) -> Path:
    resolved = requested.resolve()
    expected = (root / OUTPUT_RELATIVE).resolve()
    if resolved != expected:
        raise CaptureError("post-release evidence must use evals/post-release-evidence")
    return resolved


def pre_release_attestation_commit(root: Path) -> str:
    value = git_bytes(
        root,
        "log",
        "--diff-filter=A",
        "-1",
        "--format=%H",
        "--",
        "evals/pre-release-evidence/attestation.json",
    ).decode("ascii", errors="strict").strip()
    if len(value) != 40:
        raise CaptureError("cannot derive the committed pre-release attestation")
    return value


def capture_tag_install(args: argparse.Namespace) -> None:
    root = repository_root()
    promotion_record(root, args.promotion_commit)
    output = output_root(root, args.output_root)
    capture_installation(
        root=root,
        destination=output / "tag-install",
        summary_path=output / "tag-installation.json",
        codex=args.codex,
        freeze_id=args.freeze_id,
        promotion_commit=args.promotion_commit,
        requested_ref=FINAL_TAG,
        subject_kind="release-tag",
    )


def capture_tag_ci(args: argparse.Namespace) -> None:
    root = repository_root()
    promotion_record(root, args.promotion_commit)
    output = output_root(root, args.output_root)
    destination = output / "tag-ci"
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
            f"tag CI {name}",
            projection=name,
        )
        path = destination / f"github-{name.replace('_', '-')}.json"
        write_once(path, raw)
        refs[name] = artifact_ref(path, root)
        payloads[name] = parsed
    run = payloads["run"]
    if (
        run.get("head_sha") != args.promotion_commit
        or run.get("event") != "push"
        or run.get("status") != "completed"
        or run.get("conclusion") != "success"
    ):
        raise CaptureError("GitHub Actions run is not a successful tag-push run")
    checks: list[dict[str, str]] = []
    for job in payloads["jobs"].get("jobs", []):
        if not isinstance(job, dict):
            continue
        for step in job.get("steps", []):
            if (
                isinstance(step, dict)
                and isinstance(step.get("name"), str)
                and step["name"] in TAG_CI_CHECKS
            ):
                checks.append(
                    {"name": step["name"], "conclusion": str(step.get("conclusion"))}
                )
    if {item["name"] for item in checks if item["conclusion"] == "success"} != TAG_CI_CHECKS:
        raise CaptureError("tag CI did not run every required step, including ref attestation")
    workflow = git_bytes(
        root, "show", f"{args.promotion_commit}:.github/workflows/validate.yml"
    )
    summary = {
        "schema_version": 2,
        "protocol_id": PROTOCOL_ID,
        "freeze_id": args.freeze_id,
        "promotion_commit": args.promotion_commit,
        "subject_kind": "release-tag",
        "subject_version": RELEASE_VERSION,
        "tag_name": FINAL_TAG,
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
    write_once(output / "tag-ci.json", rendered_json(summary))


def capture_tag_pointer(args: argparse.Namespace) -> None:
    root = repository_root()
    promotion_record(root, args.promotion_commit)
    output = output_root(root, args.output_root)
    pre_commit = pre_release_attestation_commit(root)
    endpoints = {
        "repository": f"repos/{REPOSITORY}",
        "ref": f"repos/{REPOSITORY}/git/ref/tags/{FINAL_TAG}",
        "pre_release_run": f"repos/{REPOSITORY}/actions/runs/{args.pre_release_run_id}",
        "pre_release_jobs": (
            f"repos/{REPOSITORY}/actions/runs/{args.pre_release_run_id}/jobs?filter=latest&per_page=100"
        ),
    }
    raws: dict[str, bytes] = {}
    payloads: dict[str, dict[str, Any]] = {}
    for name, endpoint in endpoints.items():
        _, raw, parsed = gh_raw(
            ["gh", "api", "--method", "GET", endpoint],
            f"post-release {name}",
            projection=name,
        )
        raws[name] = raw
        payloads[name] = parsed
    ref_object = payloads["ref"].get("object")
    if not isinstance(ref_object, dict) or ref_object.get("type") != "tag":
        raise CaptureError("v0.1.0 must be an annotated Git tag")
    tag_sha = ref_object.get("sha")
    if not isinstance(tag_sha, str):
        raise CaptureError("annotated v0.1.0 tag object SHA is missing")
    _, tag_raw, tag = gh_raw(
        ["gh", "api", "--method", "GET", f"repos/{REPOSITORY}/git/tags/{tag_sha}"],
        "post-release annotated tag",
        projection="tag",
    )
    raws["tag"] = tag_raw
    tag_target = tag.get("object")
    if (
        tag.get("tag") != FINAL_TAG
        or not isinstance(tag_target, dict)
        or tag_target.get("type") != "commit"
        or tag_target.get("sha") != args.promotion_commit
    ):
        raise CaptureError("annotated v0.1.0 does not target the promotion commit")
    pre_run = payloads["pre_release_run"]
    if (
        pre_run.get("head_sha") != pre_commit
        or pre_run.get("status") != "completed"
        or pre_run.get("conclusion") != "success"
    ):
        raise CaptureError("pre-release evidence-branch CI did not pass")
    pre_steps = [
        step
        for job in payloads["pre_release_jobs"].get("jobs", [])
        if isinstance(job, dict)
        for step in job.get("steps", [])
        if isinstance(step, dict) and step.get("name") == "private-pre-release-readiness"
    ]
    if len(pre_steps) != 1 or pre_steps[0].get("conclusion") != "success":
        raise CaptureError("pre-release readiness gate did not succeed exactly once")

    refs: dict[str, dict[str, str]] = {}
    for name, raw in raws.items():
        path = root / TAG_POINTER_PATHS[name]
        write_once(path, raw)
        refs[name] = artifact_ref(path, root)
    summary = {
        "schema_version": 1,
        "protocol_id": PROTOCOL_ID,
        "freeze_id": args.freeze_id,
        "candidate_commit": promotion_record(root, args.promotion_commit).get("candidate_commit"),
        "promotion_commit": args.promotion_commit,
        "release_version": RELEASE_VERSION,
        "tag_name": FINAL_TAG,
        "tag_object_sha": tag_sha,
        "pre_release_attestation_commit": pre_commit,
        "pre_release_run_id": args.pre_release_run_id,
        "artifacts": refs,
        "captured_at": utc_now(),
    }
    write_once(output / "tag-pointer.json", rendered_json(summary))


def create_attestation(args: argparse.Namespace) -> None:
    root = repository_root()
    record = promotion_record(root, args.promotion_commit)
    output = output_root(root, args.output_root)
    refs: dict[str, dict[str, str]] = {}
    for name, relative in ATTESTATION_INPUTS.items():
        path = root / relative
        if not path.is_file():
            raise CaptureError(f"post-release evidence input is missing: {relative}")
        refs[name] = artifact_ref(path, root)
    attestation = {
        "$schema": "../schemas/post-release-attestation.schema.json",
        "schema_version": 1,
        "protocol_id": PROTOCOL_ID,
        "freeze_id": args.freeze_id,
        "candidate_commit": record.get("candidate_commit"),
        "promotion_commit": args.promotion_commit,
        "release_version": RELEASE_VERSION,
        "promotion_runtime_sha256": promotion_runtime_hash(root, args.promotion_commit),
        "evidence": refs,
    }
    write_once(output / "attestation.json", rendered_json(attestation))


def cleanup_failed_tag(args: argparse.Namespace) -> None:
    if not args.confirm_unannounced_private_tag:
        raise CaptureError(
            "cleanup requires --confirm-unannounced-private-tag"
        )
    root = repository_root()
    promotion_record(root, args.promotion_commit)
    _, _, repository = gh_raw(
        ["gh", "api", "--method", "GET", f"repos/{REPOSITORY}"],
        "private repository",
        projection="repository",
    )
    if repository.get("private") is not True:
        raise CaptureError("refusing cleanup because the repository is not private")
    ref_endpoint = f"repos/{REPOSITORY}/git/ref/tags/{FINAL_TAG}"
    _, _, ref = gh_raw(
        ["gh", "api", "--method", "GET", ref_endpoint],
        "final tag ref",
        projection="ref",
    )
    ref_object = ref.get("object")
    if not isinstance(ref_object, dict) or ref_object.get("type") != "tag":
        raise CaptureError("refusing cleanup because v0.1.0 is not annotated")
    _, _, tag = gh_raw(
        [
            "gh", "api", "--method", "GET",
            f"repos/{REPOSITORY}/git/tags/{ref_object.get('sha')}",
        ],
        "final annotated tag",
        projection="tag",
    )
    target = tag.get("object")
    if (
        tag.get("tag") != FINAL_TAG
        or not isinstance(target, dict)
        or target.get("type") != "commit"
        or target.get("sha") != args.promotion_commit
    ):
        raise CaptureError("refusing cleanup because v0.1.0 targets another commit")
    record, _ = run_raw(["gh", "api", "--method", "DELETE", ref_endpoint])
    if record.get("exit_code") != 0:
        raise CaptureError(f"private final-tag cleanup failed: {record.get('stderr')}")
    print("Deleted the unannounced private v0.1.0 tag; Goal remains incomplete.")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("tag-install", "tag-ci", "tag-pointer", "attest", "cleanup-failed-tag"):
        command = subparsers.add_parser(name)
        command.add_argument("--promotion-commit", required=True, type=full_sha)
        if name not in {"cleanup-failed-tag"}:
            command.add_argument("--freeze-id", required=True, type=sha256_value)
            command.add_argument("--output-root", type=Path, default=OUTPUT_RELATIVE)
        if name == "tag-install":
            command.add_argument("--codex", type=Path, required=True)
        if name == "tag-ci":
            command.add_argument("--run-id", type=int, required=True)
        if name == "tag-pointer":
            command.add_argument("--pre-release-run-id", type=int, required=True)
        if name == "cleanup-failed-tag":
            command.add_argument("--confirm-unannounced-private-tag", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.command == "tag-install":
            capture_tag_install(args)
        elif args.command == "tag-ci":
            capture_tag_ci(args)
        elif args.command == "tag-pointer":
            capture_tag_pointer(args)
        elif args.command == "attest":
            create_attestation(args)
        else:
            cleanup_failed_tag(args)
    except (CaptureError, OSError, UnicodeError) as exc:
        print(f"post-release capture error: {exc}", file=os.sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
