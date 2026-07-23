#!/usr/bin/env python3
"""Validate final-tag postconditions before Aimwright's Goal can complete."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any, Sequence

from capture_post_release_evidence import (
    ATTESTATION_INPUTS,
    EVIDENCE_BRANCH,
    FINAL_TAG,
    TAG_CI_CHECKS,
    TAG_CI_PATHS,
    TAG_INSTALL_PATHS,
    TAG_POINTER_PATHS,
)
from capture_pre_release_evidence import RELEASE_VERSION
from capture_release_evidence import github_evidence_projection
from release_evidence import PROTOCOL_ID, REPOSITORY, ReleaseEvidenceValidator
from validate import Validator, validate_repository
from validate_pre_release import (
    COMMIT_RE,
    EVIDENCE_PREFIX,
    PreReleaseValidator,
    SHA256_RE,
    evidence_branch_path_allowed,
)


ATTESTATION_PATH = "evals/post-release-evidence/attestation.json"
POST_PREFIX = "evals/post-release-evidence/"
PRE_ATTESTATION_PATH = "evals/pre-release-evidence/attestation.json"


class PostReleaseValidator(PreReleaseValidator):
    def validate_pre_release_evidence_immutability(
        self,
        *,
        pre_ready_head: str,
        current_head: str,
    ) -> None:
        """Keep the exact green pre-release tree immutable after its CI run."""

        ancestry = self.git(
            "merge-base",
            "--is-ancestor",
            pre_ready_head,
            current_head,
            accepted={0, 1},
        )
        if ancestry.returncode != 0:
            self.fail("successful pre-release evidence HEAD must be an ancestor")
            return
        pre_tree = self.git_text(
            "rev-parse", f"{pre_ready_head}:evals/pre-release-evidence"
        )
        current_tree = self.git_text(
            "rev-parse", f"{current_head}:evals/pre-release-evidence"
        )
        if pre_tree is None or current_tree is None or pre_tree != current_tree:
            self.fail(
                "post-release HEAD changed or deleted the green pre-release evidence tree"
            )
        unchanged = self.git(
            "diff",
            "--exit-code",
            pre_ready_head,
            current_head,
            "--",
            "evals/pre-release-evidence",
            accepted={0, 1},
        )
        if unchanged.returncode != 0:
            self.fail(
                "post-release HEAD differs from the exact green pre-release evidence bytes"
            )
        changed = self.git_text(
            "diff", "--name-only", pre_ready_head, current_head
        )
        if changed is not None:
            forbidden = [
                path
                for path in changed.splitlines()
                if path and not path.startswith(POST_PREFIX)
            ]
            if forbidden:
                self.fail(
                    "commits after the green pre-release HEAD may change only "
                    f"{POST_PREFIX}: {forbidden}"
                )

    def validate_pointer(
        self,
        gate: ReleaseEvidenceValidator,
        raw: dict[str, Any],
        *,
        freeze_id: str,
        candidate_commit: str,
        promotion_commit: str,
    ) -> tuple[Any | None, Any | None]:
        self.validate_schema(raw, "release-tag-pointer.schema.json", "release tag pointer")
        if (
            raw.get("protocol_id") != PROTOCOL_ID
            or raw.get("freeze_id") != freeze_id
            or raw.get("candidate_commit") != candidate_commit
            or raw.get("promotion_commit") != promotion_commit
            or raw.get("release_version") != RELEASE_VERSION
            or raw.get("tag_name") != FINAL_TAG
        ):
            self.fail("release tag pointer identity is invalid")
        pre_commit = self.git_text(
            "log", "--diff-filter=A", "-1", "--format=%H", "--", PRE_ATTESTATION_PATH
        )
        if raw.get("pre_release_attestation_commit") != pre_commit:
            self.fail("release tag pointer does not bind the pre-release attestation commit")
        artifacts = raw.get("artifacts")
        if not isinstance(artifacts, dict):
            self.fail("release tag pointer artifacts are missing")
            return None, None
        captured: dict[str, dict[str, Any]] = {}
        for name, path in TAG_POINTER_PATHS.items():
            value = gate.bound_json(
                artifacts.get(name), f"release tag pointer {name}", expected_path=path
            )
            if value is not None:
                captured[name] = value
        if set(captured) != set(TAG_POINTER_PATHS):
            return None, None
        repository = captured["repository"]
        ref = captured["ref"]
        tag = captured["tag"]
        pre_run = captured["pre_release_run"]
        pre_jobs = captured["pre_release_jobs"]
        if repository.get("full_name") != REPOSITORY or repository.get("private") is not True:
            self.fail("release tag pointer repository is not the canonical private repository")
        ref_object = ref.get("object")
        if (
            ref.get("ref") != f"refs/tags/{FINAL_TAG}"
            or not isinstance(ref_object, dict)
            or ref_object.get("type") != "tag"
            or ref_object.get("sha") != raw.get("tag_object_sha")
        ):
            self.fail("v0.1.0 ref does not identify the captured annotated tag object")
        target = tag.get("object")
        if (
            tag.get("tag") != FINAL_TAG
            or tag.get("sha") != raw.get("tag_object_sha")
            or not isinstance(target, dict)
            or target.get("type") != "commit"
            or target.get("sha") != promotion_commit
        ):
            self.fail("annotated v0.1.0 does not target the verified promotion commit")
        tagger = tag.get("tagger")
        tag_date = (
            gate.require_timestamp(tagger, "date", "annotated v0.1.0 tagger")
            if isinstance(tagger, dict)
            else None
        )
        if not isinstance(tagger, dict):
            self.fail("annotated v0.1.0 has no tagger timestamp")

        if (
            pre_run.get("id") != raw.get("pre_release_run_id")
            or pre_run.get("head_sha") != pre_commit
            or pre_run.get("event") != "push"
            or pre_run.get("status") != "completed"
            or pre_run.get("conclusion") != "success"
            or not isinstance(pre_run.get("repository"), dict)
            or pre_run["repository"].get("full_name") != REPOSITORY
        ):
            self.fail("captured pre-release CI run is not a successful evidence-branch run")
        jobs = pre_jobs.get("jobs")
        total = pre_jobs.get("total_count")
        if (
            not isinstance(jobs, list)
            or isinstance(total, bool)
            or not isinstance(total, int)
            or total != len(jobs)
        ):
            self.fail("captured pre-release jobs payload is incomplete")
            jobs = []
        readiness = [
            step
            for job in jobs
            if isinstance(job, dict)
            and job.get("run_id") == pre_run.get("id")
            and job.get("head_sha") == pre_commit
            and job.get("status") == "completed"
            and job.get("conclusion") == "success"
            for step in job.get("steps", [])
            if isinstance(step, dict) and step.get("name") == "private-pre-release-readiness"
        ]
        if len(readiness) != 1 or readiness[0].get("conclusion") != "success":
            self.fail("private pre-release readiness did not succeed exactly once")
        pre_updated = gate.require_timestamp(
            pre_run, "updated_at", "pre-release CI run", max_age=timedelta(days=7)
        )
        if tag_date is not None and pre_updated is not None and tag_date < pre_updated:
            self.fail("v0.1.0 was annotated before the pre-release gate completed")
        captured_at = gate.require_timestamp(
            raw, "captured_at", "release tag pointer", max_age=timedelta(hours=24)
        )
        if tag_date is not None and captured_at is not None and captured_at < tag_date:
            self.fail("release tag pointer capture predates the annotated tag")

        endpoints = {
            "repository": f"repos/{REPOSITORY}",
            "ref": f"repos/{REPOSITORY}/git/ref/tags/{FINAL_TAG}",
            "tag": f"repos/{REPOSITORY}/git/tags/{raw.get('tag_object_sha')}",
            "pre_release_run": f"repos/{REPOSITORY}/actions/runs/{raw.get('pre_release_run_id')}",
            "pre_release_jobs": (
                f"repos/{REPOSITORY}/actions/runs/{raw.get('pre_release_run_id')}"
                "/jobs?filter=latest&per_page=100"
            ),
        }
        live = {name: gate.github_api_get(endpoint) for name, endpoint in endpoints.items()}
        if any(value is None for value in live.values()):
            self.fail("release tag pointer requires a successful live GitHub re-query")
        else:
            for name in endpoints:
                live_value = github_evidence_projection(name, live[name])
                captured_value = captured[name]
                if gate.canonical_json(live_value) != gate.canonical_json(captured_value):
                    self.fail(f"captured release tag {name} differs from live GitHub")
        return tag_date, pre_updated

    def validate(self) -> list[str]:
        self.errors.extend(
            f"repository/promotion gate: {error}" for error in validate_repository(self.root)
        )
        attestation_path = self.root / ATTESTATION_PATH
        attestation = self.load_json(attestation_path, "post-release attestation")
        if attestation is None:
            return self.errors
        self.committed_head(ATTESTATION_PATH, attestation_path.read_bytes())
        self.validate_schema(
            attestation, "post-release-attestation.schema.json", "post-release attestation"
        )
        promotion_commit = attestation.get("promotion_commit")
        candidate_commit = attestation.get("candidate_commit")
        freeze_id = attestation.get("freeze_id")
        if not isinstance(promotion_commit, str) or COMMIT_RE.fullmatch(promotion_commit) is None:
            self.fail("post-release promotion_commit must be a full Git SHA")
            return self.errors
        if not isinstance(candidate_commit, str) or COMMIT_RE.fullmatch(candidate_commit) is None:
            self.fail("post-release candidate_commit must be a full Git SHA")
            return self.errors
        if not isinstance(freeze_id, str) or SHA256_RE.fullmatch(freeze_id) is None:
            self.fail("post-release freeze_id must be a SHA-256")
            return self.errors
        head = self.git_text("rev-parse", "HEAD")
        if head is None or COMMIT_RE.fullmatch(head) is None:
            return self.errors
        self.validate_private_frozen_bundle(
            promotion_commit=promotion_commit,
            evidence_head=head,
        )
        ancestry = self.git("merge-base", "--is-ancestor", promotion_commit, head, accepted={0, 1})
        if ancestry.returncode != 0:
            self.fail("promotion commit must be an ancestor of post-release evidence HEAD")
        changed = self.git_text("diff", "--name-only", promotion_commit, head)
        if changed is not None:
            allowed = ("evals/release-evidence/", EVIDENCE_PREFIX, POST_PREFIX)
            forbidden = [
                path
                for path in changed.splitlines()
                if not evidence_branch_path_allowed(path, *allowed)
            ]
            if forbidden:
                self.fail(f"post-release evidence branch changed forbidden paths: {forbidden}")
        try:
            promotion_record = json.loads(
                self.git("show", f"{promotion_commit}:evals/promotion.json").stdout.decode("utf-8")
            )
            freeze = json.loads((self.root / "evals/freeze.json").read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            self.fail(f"cannot load promotion/freeze identity: {exc}")
            return self.errors
        if (
            not isinstance(promotion_record, dict)
            or promotion_record.get("candidate_commit") != candidate_commit
            or promotion_record.get("release_version") != RELEASE_VERSION
            or not isinstance(freeze, dict)
            or freeze.get("freeze_id") != freeze_id
        ):
            self.fail("post-release attestation identity differs from promotion/freeze")

        validator = Validator(self.root)
        promotion_entries = validator.git_runtime_entries(promotion_commit)
        current_entries = validator.filesystem_runtime_entries()
        if promotion_entries is None or current_entries is None:
            self.errors.extend(validator.errors)
            return self.errors
        promotion_runtime = validator.hash_runtime_entries(promotion_entries)
        if (
            attestation.get("promotion_runtime_sha256") != promotion_runtime
            or validator.hash_runtime_entries(current_entries) != promotion_runtime
        ):
            self.fail("post-release runtime differs from the verified promotion commit")
        installed_payload = validator.hash_installed_plugin_entries(promotion_entries)
        gate = ReleaseEvidenceValidator(
            self.root,
            promotion_commit=promotion_commit,
            candidate_commit=promotion_commit,
            expected_installed_payload_sha256=installed_payload,
            evidence_commit=head,
        )
        refs = attestation.get("evidence")
        if not isinstance(refs, dict):
            self.fail("post-release evidence references are missing")
            return self.errors
        loaded: dict[str, dict[str, Any]] = {}
        for name, path in ATTESTATION_INPUTS.items():
            value = gate.bound_json(refs.get(name), f"post-release {name}", expected_path=path)
            if value is not None:
                loaded[name] = value
        if set(loaded) != set(ATTESTATION_INPUTS):
            self.errors.extend(gate.errors)
            return self.errors
        self.validate_schema(
            loaded["tag_installation"],
            "post-release-installation.schema.json",
            "final-tag installation evidence",
        )
        self.validate_schema(loaded["tag_ci"], "post-release-ci.schema.json", "final-tag CI evidence")
        tag_date, _ = self.validate_pointer(
            gate,
            loaded["tag_pointer"],
            freeze_id=freeze_id,
            candidate_commit=candidate_commit,
            promotion_commit=promotion_commit,
        )
        pre_ready_head = loaded["tag_pointer"].get(
            "pre_release_attestation_commit"
        )
        if (
            not isinstance(pre_ready_head, str)
            or COMMIT_RE.fullmatch(pre_ready_head) is None
        ):
            self.fail("post-release pointer omits the green pre-release HEAD")
        else:
            self.validate_pre_release_evidence_immutability(
                pre_ready_head=pre_ready_head,
                current_head=head,
            )
        gate.validate_installation(
            loaded["tag_installation"],
            freeze_id,
            expected_commit=promotion_commit,
            expected_version=RELEASE_VERSION,
            expected_ref=FINAL_TAG,
            commit_field="promotion_commit",
            subject_kind="release-tag",
            paths=TAG_INSTALL_PATHS,
            label="final-tag installation evidence",
        )
        tag_ci = dict(loaded["tag_ci"])
        if tag_ci.pop("tag_name", None) != FINAL_TAG:
            self.fail("final-tag CI summary does not identify v0.1.0")
        gate.validate_ci(
            tag_ci,
            freeze_id,
            expected_commit=promotion_commit,
            commit_field="promotion_commit",
            subject_kind="release-tag",
            expected_version=RELEASE_VERSION,
            api_paths=TAG_CI_PATHS,
            label="final-tag CI evidence",
            required_checks=TAG_CI_CHECKS,
        )
        raw_run = gate.bound_json(
            loaded["tag_ci"].get("github_api", {}).get("run"),
            "final-tag projected workflow run",
            expected_path=TAG_CI_PATHS["run"],
        )
        if raw_run is not None:
            if raw_run.get("event") != "push":
                self.fail("final-tag workflow must be a push event")
            run_created = gate.require_timestamp(raw_run, "created_at", "final-tag CI run")
            if tag_date is not None and run_created is not None and run_created < tag_date:
                self.fail("final-tag CI run predates the annotated tag")
        transcript = gate.bound_json(
            loaded["tag_installation"].get("transcript"),
            "final-tag installation transcript ordering",
            expected_path=TAG_INSTALL_PATHS["transcript"],
        )
        if transcript is not None:
            commands = transcript.get("commands")
            first = commands[0] if isinstance(commands, list) and commands else None
            started = (
                gate.require_timestamp(first, "started_at", "final-tag installation first command")
                if isinstance(first, dict)
                else None
            )
            if tag_date is not None and started is not None and started < tag_date:
                self.fail("final-tag installation predates the annotated tag")
        self.errors.extend(gate.errors)

        branch = gate.github_api_get(f"repos/{REPOSITORY}/git/ref/heads/{EVIDENCE_BRANCH}")
        branch_object = branch.get("object") if isinstance(branch, dict) else None
        if not isinstance(branch_object, dict) or branch_object.get("sha") != head:
            self.fail(f"private {EVIDENCE_BRANCH} must persist post-release evidence HEAD")
        main = gate.github_api_get(f"repos/{REPOSITORY}/git/ref/heads/main")
        main_object = main.get("object") if isinstance(main, dict) else None
        if not isinstance(main_object, dict) or main_object.get("sha") != promotion_commit:
            self.fail("main must fast-forward to the verified promotion commit")
        return self.errors


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    errors = PostReleaseValidator(args.root).validate()
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        print(
            "POST-RELEASE CONFIRMATION FAILED: keep the Goal incomplete and, if the "
            "private tag was not announced, run the guarded cleanup command.",
            file=sys.stderr,
        )
        return 1
    print("OK: v0.1.0 pointer, tag CI, fresh install/uninstall, and evidence branch all pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
