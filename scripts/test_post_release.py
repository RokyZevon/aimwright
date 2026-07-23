#!/usr/bin/env python3
"""Mutation tests for final-tag postcondition evidence and guarded cleanup."""

from __future__ import annotations

import copy
import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import test_release_evidence as release_tests
from capture_post_release_evidence import (
    FINAL_TAG,
    TAG_CI_CHECKS,
    TAG_POINTER_PATHS,
    cleanup_failed_tag,
)
from capture_release_evidence import CaptureError, github_evidence_projection
from release_evidence import PROTOCOL_ID, ReleaseEvidenceValidator
from validate_post_release import PostReleaseValidator


PROMOTION = release_tests.CANDIDATE
FREEZE_ID = release_tests.FREEZE_ID
PRE_COMMIT = "b" * 40
TAG_SHA = "e" * 40


class PostReleaseMutationTests(unittest.TestCase):
    @staticmethod
    def timestamp(delta: timedelta = timedelta()) -> str:
        return (datetime.now(timezone.utc) + delta).isoformat(timespec="seconds").replace(
            "+00:00", "Z"
        )

    @staticmethod
    def write_json(root: Path, relative: str, value: object) -> dict[str, str]:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        content = (json.dumps(value, indent=2) + "\n").encode("utf-8")
        path.write_bytes(content)
        return {"path": relative, "sha256": hashlib.sha256(content).hexdigest()}

    @staticmethod
    def committed_bytes(root: Path):
        def read(*arguments: str) -> bytes:
            target = arguments[-1]
            if ":" not in target:
                return b""
            path = root / target.split(":", 1)[1]
            return path.read_bytes() if path.is_file() else b""

        return read

    def pointer_fixture(
        self, root: Path
    ) -> tuple[PostReleaseValidator, ReleaseEvidenceValidator, dict[str, object]]:
        pre_updated = self.timestamp(timedelta(minutes=-2))
        tag_date = self.timestamp(timedelta(minutes=-1))
        captured_at = self.timestamp()
        repository = {"id": 1, "full_name": "RokyZevon/aimwright", "private": True}
        ref = {
            "ref": f"refs/tags/{FINAL_TAG}",
            "object": {"sha": TAG_SHA, "type": "tag", "url": "https://api.invalid/tag"},
        }
        tag = {
            "tag": FINAL_TAG,
            "sha": TAG_SHA,
            "message": "Aimwright v0.1.0",
            "tagger": {"name": "Test", "email": "test@example.invalid", "date": tag_date},
            "object": {"sha": PROMOTION, "type": "commit", "url": "https://api.invalid/commit"},
        }
        pre_run = {
            "id": 10,
            "head_sha": PRE_COMMIT,
            "event": "push",
            "status": "completed",
            "conclusion": "success",
            "updated_at": pre_updated,
            "repository": {"full_name": "RokyZevon/aimwright"},
        }
        pre_jobs = {
            "total_count": 1,
            "jobs": [{
                "id": 11,
                "run_id": 10,
                "head_sha": PRE_COMMIT,
                "status": "completed",
                "conclusion": "success",
                "steps": [{"name": "private-pre-release-readiness", "conclusion": "success"}],
            }],
        }
        payloads = {
            "repository": repository,
            "ref": ref,
            "tag": tag,
            "pre_release_run": pre_run,
            "pre_release_jobs": pre_jobs,
        }
        artifacts = {
            name: self.write_json(
                root,
                TAG_POINTER_PATHS[name],
                github_evidence_projection(name, value),
            )
            for name, value in payloads.items()
        }
        summary: dict[str, object] = {
            "schema_version": 1,
            "protocol_id": PROTOCOL_ID,
            "freeze_id": FREEZE_ID,
            "candidate_commit": "c" * 40,
            "promotion_commit": PROMOTION,
            "release_version": "0.1.0",
            "tag_name": FINAL_TAG,
            "tag_object_sha": TAG_SHA,
            "pre_release_attestation_commit": PRE_COMMIT,
            "pre_release_run_id": 10,
            "artifacts": artifacts,
            "captured_at": captured_at,
        }
        post = PostReleaseValidator(root)
        post.validate_schema = lambda value, schema, label: None
        post.git_text = lambda *arguments: PRE_COMMIT
        gate = ReleaseEvidenceValidator(
            root,
            promotion_commit=PROMOTION,
            candidate_commit=PROMOTION,
            expected_installed_payload_sha256="f" * 64,
            evidence_commit="d" * 40,
        )
        gate.git_bytes = self.committed_bytes(root)

        def live(endpoint: str):
            if "/git/ref/tags/" in endpoint:
                return copy.deepcopy(ref)
            if "/git/tags/" in endpoint:
                return copy.deepcopy(tag)
            if endpoint.endswith("/jobs?filter=latest&per_page=100"):
                return copy.deepcopy(pre_jobs)
            if "/actions/runs/" in endpoint:
                return copy.deepcopy(pre_run)
            return copy.deepcopy(repository)

        gate.github_api_get = live
        return post, gate, summary

    def test_final_pointer_binds_pre_gate_then_annotated_promotion_target(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-post-pointer-") as temporary:
            root = Path(temporary)
            post, gate, summary = self.pointer_fixture(root)
            tag_date, pre_updated = post.validate_pointer(
                gate,
                summary,
                freeze_id=FREEZE_ID,
                candidate_commit="c" * 40,
                promotion_commit=PROMOTION,
            )
            self.assertIsNotNone(tag_date)
            self.assertIsNotNone(pre_updated)
            self.assertEqual([], post.errors + gate.errors)

        with tempfile.TemporaryDirectory(prefix="aimwright-post-pointer-mutation-") as temporary:
            root = Path(temporary)
            post, gate, summary = self.pointer_fixture(root)
            summary["promotion_commit"] = "9" * 40
            post.validate_pointer(
                gate,
                summary,
                freeze_id=FREEZE_ID,
                candidate_commit="c" * 40,
                promotion_commit=PROMOTION,
            )
            self.assertTrue(any("identity is invalid" in error for error in post.errors), post.errors)

    def test_post_release_cannot_modify_or_delete_pre_release_evidence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-post-immutable-") as temporary:
            validator = PostReleaseValidator(Path(temporary))
            current = "d" * 40

            def git_text(*arguments: str):
                if arguments[:2] == ("rev-parse", f"{PRE_COMMIT}:evals/pre-release-evidence"):
                    return "tree-sha"
                if arguments[:2] == ("rev-parse", f"{current}:evals/pre-release-evidence"):
                    return "tree-sha"
                if arguments[:2] == ("diff", "--name-only"):
                    return "evals/post-release-evidence/attestation.json"
                return None

            validator.git_text = git_text
            validator.git = lambda *arguments, **kwargs: SimpleNamespace(returncode=0)
            validator.validate_pre_release_evidence_immutability(
                pre_ready_head=PRE_COMMIT,
                current_head=current,
            )
            self.assertEqual([], validator.errors)

            validator = PostReleaseValidator(Path(temporary))

            def changed_git_text(*arguments: str):
                if arguments[:2] == ("rev-parse", f"{PRE_COMMIT}:evals/pre-release-evidence"):
                    return "green-tree"
                if arguments[:2] == ("rev-parse", f"{current}:evals/pre-release-evidence"):
                    return "mutated-tree"
                if arguments[:2] == ("diff", "--name-only"):
                    return (
                        "evals/pre-release-evidence/attestation.json\n"
                        "evals/post-release-evidence/attestation.json"
                    )
                return None

            validator.git_text = changed_git_text

            def changed_git(*arguments: str, **kwargs):
                if arguments[:2] == ("diff", "--exit-code"):
                    return SimpleNamespace(returncode=1)
                return SimpleNamespace(returncode=0)

            validator.git = changed_git
            validator.validate_pre_release_evidence_immutability(
                pre_ready_head=PRE_COMMIT,
                current_head=current,
            )
            self.assertTrue(
                any("green pre-release evidence tree" in error for error in validator.errors),
                validator.errors,
            )
            self.assertTrue(
                any("exact green pre-release evidence bytes" in error for error in validator.errors),
                validator.errors,
            )
            self.assertTrue(
                any("may change only" in error for error in validator.errors),
                validator.errors,
            )

            validator = PostReleaseValidator(Path(temporary))

            def ceremony_changed_git_text(*arguments: str):
                if arguments[:2] == (
                    "rev-parse",
                    f"{PRE_COMMIT}:evals/pre-release-evidence",
                ):
                    return "tree-sha"
                if arguments[:2] == (
                    "rev-parse",
                    f"{current}:evals/pre-release-evidence",
                ):
                    return "tree-sha"
                if arguments[:2] == ("diff", "--name-only"):
                    return (
                        "evals/seed-ceremony.json\n"
                        "evals/post-release-evidence/attestation.json"
                    )
                return None

            validator.git_text = ceremony_changed_git_text
            validator.git = lambda *arguments, **kwargs: SimpleNamespace(
                returncode=0
            )
            validator.validate_pre_release_evidence_immutability(
                pre_ready_head=PRE_COMMIT,
                current_head=current,
            )
            self.assertTrue(
                any(
                    "evals/seed-ceremony.json" in error
                    and "may change only" in error
                    for error in validator.errors
                ),
                validator.errors,
            )

    def test_tag_ci_requires_private_pre_release_binding_step(self) -> None:
        helper = release_tests.ReleaseEvidenceMutationTests()
        with tempfile.TemporaryDirectory(prefix="aimwright-tag-ci-") as temporary:
            root = Path(temporary)
            gate, evidence, payloads, _ = helper.ci_fixture(root)
            extra = {
                "name": "final-tag-private-pre-release-binding",
                "status": "completed",
                "conclusion": "success",
                "number": len(payloads["jobs"]["jobs"][0]["steps"]) + 1,
            }
            payloads["jobs"]["jobs"][0]["steps"].append(extra)
            jobs_path = root / "evals/release-evidence/ci/github-jobs.json"
            jobs_ref = helper.write_json(jobs_path, payloads["jobs"])
            jobs_ref["path"] = jobs_path.relative_to(root).as_posix()
            evidence["github_api"]["jobs"] = jobs_ref
            evidence["checks"].append(
                {"name": extra["name"], "conclusion": extra["conclusion"]}
            )
            evidence["promotion_commit"] = evidence.pop("candidate_commit")
            evidence["subject_kind"] = "release-tag"
            evidence["subject_version"] = "0.1.0"
            gate.validate_ci(
                evidence,
                FREEZE_ID,
                expected_commit=PROMOTION,
                commit_field="promotion_commit",
                subject_kind="release-tag",
                expected_version="0.1.0",
                required_checks=TAG_CI_CHECKS,
            )
            self.assertEqual([], gate.errors)

            payloads["jobs"]["jobs"][0]["steps"][-1]["conclusion"] = "skipped"
            jobs_ref = helper.write_json(jobs_path, payloads["jobs"])
            jobs_ref["path"] = jobs_path.relative_to(root).as_posix()
            evidence["github_api"]["jobs"] = jobs_ref
            gate = ReleaseEvidenceValidator(
                root,
                promotion_commit="d" * 40,
                candidate_commit=PROMOTION,
                expected_installed_payload_sha256="f" * 64,
            )
            gate.git_bytes = helper.committed_bytes(root)
            gate.github_api_get = lambda endpoint: copy.deepcopy(
                payloads[
                    "jobs" if "/jobs?" in endpoint else
                    "check_suites" if "/check-suites?" in endpoint else
                    "run" if "/actions/runs/" in endpoint else
                    "repository"
                ]
            )
            gate.validate_ci(
                evidence,
                FREEZE_ID,
                expected_commit=PROMOTION,
                commit_field="promotion_commit",
                subject_kind="release-tag",
                expected_version="0.1.0",
                required_checks=TAG_CI_CHECKS,
            )
            self.assertTrue(any("required CI steps" in error for error in gate.errors), gate.errors)

    def test_cleanup_is_explicit_private_annotated_and_exact_target_only(self) -> None:
        args = SimpleNamespace(
            promotion_commit=PROMOTION,
            confirm_unannounced_private_tag=False,
        )
        with self.assertRaisesRegex(CaptureError, "requires"):
            cleanup_failed_tag(args)

        args.confirm_unannounced_private_tag = True
        responses = iter([
            ({"private": True}),
            ({"object": {"sha": TAG_SHA, "type": "tag"}}),
            ({"tag": FINAL_TAG, "object": {"sha": PROMOTION, "type": "commit"}}),
        ])
        deleted: list[list[str]] = []

        def fake_gh(argv, label, *, projection):
            value = next(responses)
            projected = github_evidence_projection(projection, value)
            return {}, json.dumps(projected).encode(), projected

        def fake_run(argv):
            deleted.append(list(argv))
            return {"exit_code": 0, "stderr": ""}, b""

        with (
            mock.patch("capture_post_release_evidence.repository_root", return_value=Path.cwd()),
            mock.patch("capture_post_release_evidence.promotion_record", return_value={}),
            mock.patch("capture_post_release_evidence.gh_raw", side_effect=fake_gh),
            mock.patch("capture_post_release_evidence.run_raw", side_effect=fake_run),
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                cleanup_failed_tag(args)
        self.assertEqual(
            [["gh", "api", "--method", "DELETE", "repos/RokyZevon/aimwright/git/ref/tags/v0.1.0"]],
            deleted,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
