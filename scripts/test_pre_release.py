#!/usr/bin/env python3
"""Mutation tests for the private pre-release decision boundary."""

from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from capture_pre_release_evidence import (
    PROMOTION_CI_PATHS,
    PROMOTION_INSTALL_PATHS,
    VALIDATION_REF_PATHS,
)
from capture_release_evidence import github_evidence_projection
from release_evidence import PROTOCOL_ID, ReleaseEvidenceValidator
import test_release_evidence as release_tests
from validate_pre_release import (
    PRIVATE_FROZEN_EVIDENCE_PATHS,
    PreReleaseValidator,
    evidence_branch_path_allowed,
)


PROMOTION = release_tests.CANDIDATE
FREEZE_ID = release_tests.FREEZE_ID
TAG_SHA = "e" * 40
VALIDATION_REF = f"validation-v0.1.0-{PROMOTION[:12]}"
EVIDENCE_HEAD = "d" * 40


class PreReleaseMutationTests(unittest.TestCase):
    @staticmethod
    def now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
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
    def private_frozen_bundle(root: Path) -> None:
        evals = root / "evals"
        evals.mkdir(parents=True, exist_ok=True)
        ceremony = {"record": "one-shot"}
        ceremony_bytes = (
            json.dumps(ceremony, indent=2, sort_keys=True).encode("utf-8") + b"\n"
        )
        (evals / "seed-ceremony.json").write_bytes(ceremony_bytes)
        ceremony_binding = {
            "path": "evals/seed-ceremony.json",
            "file_sha256": hashlib.sha256(ceremony_bytes).hexdigest(),
            "record": ceremony,
        }
        order = {
            "candidate_version": "0.0.0",
            "execution_bindings": {},
            "freeze_id": FREEZE_ID,
            "input_fingerprint_sha256": "1" * 64,
            "protocol_id": PROTOCOL_ID,
            "randomization": {"seed_hex": "2" * 64},
            "seed_ceremony": ceremony_binding,
        }
        order_bytes = (
            json.dumps(order, indent=2, sort_keys=True).encode("utf-8") + b"\n"
        )
        (evals / "run-order.json").write_bytes(order_bytes)
        frozen = {
            **order,
            "run_order": {
                "path": "evals/run-order.json",
                "sha256": hashlib.sha256(order_bytes).hexdigest(),
            },
        }
        (evals / "freeze.json").write_bytes(
            json.dumps(frozen, indent=2, sort_keys=True).encode("utf-8") + b"\n"
        )

    @staticmethod
    def frozen_git(root: Path, *, promotion_contains: str | None = None):
        def run(*arguments: str, **_: object) -> SimpleNamespace:
            if arguments[:2] == ("cat-file", "-e"):
                target = arguments[2]
                if target.startswith(f"{PROMOTION}:"):
                    relative = target.split(":", 1)[1]
                    return SimpleNamespace(
                        returncode=0 if relative == promotion_contains else 1,
                        stdout=b"",
                        stderr=b"",
                    )
                return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
            if arguments[0] == "show":
                relative = arguments[-1].split(":", 1)[1]
                return SimpleNamespace(
                    returncode=0,
                    stdout=(root / relative).read_bytes(),
                    stderr=b"",
                )
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        return run

    @staticmethod
    def committed_bytes(root: Path):
        def read(*arguments: str) -> bytes:
            target = arguments[-1]
            if ":" not in target:
                return b""
            path = root / target.split(":", 1)[1]
            return path.read_bytes() if path.is_file() else b""

        return read

    def lifecycle_fixture(
        self, root: Path
    ) -> tuple[PreReleaseValidator, ReleaseEvidenceValidator, dict[str, object]]:
        tag = {
            "tag": VALIDATION_REF,
            "sha": TAG_SHA,
            "message": "Aimwright private pre-release validation ref",
            "object": {"sha": PROMOTION, "type": "commit", "url": "https://api.invalid/commit"},
            "url": "https://api.invalid/tag",
        }
        ref = {
            "ref": f"refs/tags/{VALIDATION_REF}",
            "object": {"sha": TAG_SHA, "type": "tag", "url": "https://api.invalid/tag"},
        }
        projected_tag = github_evidence_projection("tag_object", tag)
        projected_ref = github_evidence_projection("created_ref", ref)
        now = self.now()
        deletion = {
            "argv": [
                "gh", "api", "--method", "DELETE",
                f"repos/RokyZevon/aimwright/git/ref/tags/{VALIDATION_REF}",
            ],
            "started_at": now,
            "finished_at": now,
            "exit_code": 0,
            "stdout": "",
            "stderr": "",
        }
        artifacts = {
            "tag_object": self.write_json(
                root, VALIDATION_REF_PATHS["tag_object"], projected_tag
            ),
            "created_ref": self.write_json(
                root, VALIDATION_REF_PATHS["created_ref"], projected_ref
            ),
            "fetched_ref": self.write_json(
                root, VALIDATION_REF_PATHS["fetched_ref"], projected_ref
            ),
            "fetched_tag": self.write_json(
                root, VALIDATION_REF_PATHS["fetched_tag"], projected_tag
            ),
            "deletion": self.write_json(root, VALIDATION_REF_PATHS["deletion"], deletion),
        }
        lifecycle: dict[str, object] = {
            "schema_version": 1,
            "protocol_id": PROTOCOL_ID,
            "freeze_id": FREEZE_ID,
            "promotion_commit": PROMOTION,
            "repository": "RokyZevon/aimwright",
            "validation_ref": VALIDATION_REF,
            "tag_object_sha": TAG_SHA,
            "artifacts": artifacts,
            "deleted_at": now,
        }
        pre = PreReleaseValidator(root)
        pre.validate_schema = lambda value, schema, label: None
        pre.github_ref_absent = lambda ref_name, label: None
        gate = ReleaseEvidenceValidator(
            root,
            promotion_commit=PROMOTION,
            candidate_commit=PROMOTION,
            expected_installed_payload_sha256="f" * 64,
            evidence_commit="d" * 40,
        )
        gate.git_bytes = self.committed_bytes(root)
        return pre, gate, lifecycle

    def test_private_frozen_bundle_is_exactly_allowed_bound_and_not_promoted(self) -> None:
        self.assertEqual(
            {
                "evals/seed-ceremony.json",
                "evals/freeze.json",
                "evals/run-order.json",
            },
            set(PRIVATE_FROZEN_EVIDENCE_PATHS),
        )
        self.assertTrue(
            evidence_branch_path_allowed(
                "evals/seed-ceremony.json",
                "evals/release-evidence/",
            )
        )
        self.assertFalse(
            evidence_branch_path_allowed(
                "evals/seed-ceremony.json.backup",
                "evals/release-evidence/",
            )
        )
        with tempfile.TemporaryDirectory(prefix="isolated-frozen-bundle-") as temporary:
            root = Path(temporary)
            self.private_frozen_bundle(root)
            validator = PreReleaseValidator(root)
            validator.git = self.frozen_git(root)
            validator.validate_private_frozen_bundle(
                promotion_commit=PROMOTION,
                evidence_head=EVIDENCE_HEAD,
            )
            self.assertEqual([], validator.errors)

            ceremony_path = root / "evals/seed-ceremony.json"
            ceremony_path.write_bytes(ceremony_path.read_bytes() + b"\n")
            validator = PreReleaseValidator(root)
            validator.git = self.frozen_git(root)
            validator.validate_private_frozen_bundle(
                promotion_commit=PROMOTION,
                evidence_head=EVIDENCE_HEAD,
            )
            self.assertTrue(
                any("not canonical JSON" in error for error in validator.errors),
                validator.errors,
            )
            ceremony_path.write_bytes(
                json.dumps(
                    {"record": "substituted"},
                    indent=2,
                    sort_keys=True,
                ).encode("utf-8")
                + b"\n"
            )
            validator = PreReleaseValidator(root)
            validator.git = self.frozen_git(root)
            validator.validate_private_frozen_bundle(
                promotion_commit=PROMOTION,
                evidence_head=EVIDENCE_HEAD,
            )
            self.assertTrue(
                any("not identically bound" in error for error in validator.errors),
                validator.errors,
            )

    def test_promotion_main_tag_tree_must_not_contain_seed_ceremony(self) -> None:
        with tempfile.TemporaryDirectory(prefix="isolated-promoted-seed-") as temporary:
            root = Path(temporary)
            self.private_frozen_bundle(root)
            validator = PreReleaseValidator(root)
            validator.git = self.frozen_git(
                root,
                promotion_contains="evals/seed-ceremony.json",
            )
            validator.validate_private_frozen_bundle(
                promotion_commit=PROMOTION,
                evidence_head=EVIDENCE_HEAD,
            )
            self.assertTrue(
                any(
                    "promotion/main/tag tree" in error
                    and "seed-ceremony.json" in error
                    for error in validator.errors
                ),
                validator.errors,
            )

    def test_annotated_validation_ref_lifecycle_passes_and_mutations_fail(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-validation-ref-") as temporary:
            root = Path(temporary)
            pre, gate, lifecycle = self.lifecycle_fixture(root)
            result = pre.validate_lifecycle(
                gate, lifecycle, freeze_id=FREEZE_ID, promotion_commit=PROMOTION
            )
            self.assertEqual(VALIDATION_REF, result)
            self.assertEqual([], pre.errors + gate.errors)

        with tempfile.TemporaryDirectory(prefix="aimwright-validation-ref-mutation-") as temporary:
            root = Path(temporary)
            pre, gate, lifecycle = self.lifecycle_fixture(root)
            tag_ref = lifecycle["artifacts"]["tag_object"]
            tag_path = root / tag_ref["path"]
            tag = json.loads(tag_path.read_text(encoding="utf-8"))
            tag["object"]["sha"] = "b" * 40
            lifecycle["artifacts"]["tag_object"] = self.write_json(
                root, VALIDATION_REF_PATHS["tag_object"], tag
            )
            pre.validate_lifecycle(
                gate, lifecycle, freeze_id=FREEZE_ID, promotion_commit=PROMOTION
            )
            self.assertTrue(
                any("does not bind the promotion commit" in error for error in pre.errors),
                pre.errors,
            )

    def test_generic_promotion_install_and_ci_reuse_raw_verifiers(self) -> None:
        helper = release_tests.ReleaseEvidenceMutationTests()
        with tempfile.TemporaryDirectory(prefix="aimwright-promotion-install-") as temporary:
            root = Path(temporary)
            gate, evidence, _, _ = helper.private_install_fixture(root, version="0.1.0")
            evidence["promotion_commit"] = evidence.pop("candidate_commit")
            evidence["subject_kind"] = "promotion"
            evidence["subject_version"] = "0.1.0"
            gate.validate_installation(
                evidence,
                FREEZE_ID,
                expected_commit=PROMOTION,
                expected_version="0.1.0",
                expected_ref=PROMOTION,
                commit_field="promotion_commit",
                subject_kind="promotion",
                paths={
                    "transcript": "evals/release-evidence/private-install/command-transcript.json",
                    "before": "evals/release-evidence/private-install/codex-home-before.json",
                    "installed": "evals/release-evidence/private-install/codex-home-installed.json",
                    "after": "evals/release-evidence/private-install/codex-home-after.json",
                },
            )
            self.assertEqual([], gate.errors)

        with tempfile.TemporaryDirectory(prefix="aimwright-promotion-ci-") as temporary:
            root = Path(temporary)
            gate, evidence, _, _ = helper.ci_fixture(root)
            evidence["promotion_commit"] = evidence.pop("candidate_commit")
            evidence["subject_kind"] = "promotion"
            evidence["subject_version"] = "0.1.0"
            gate.validate_ci(
                evidence,
                FREEZE_ID,
                expected_commit=PROMOTION,
                commit_field="promotion_commit",
                subject_kind="promotion",
                expected_version="0.1.0",
                api_paths={
                    "repository": "evals/release-evidence/ci/github-repository.json",
                    "run": "evals/release-evidence/ci/github-run.json",
                    "check_suites": "evals/release-evidence/ci/github-check-suites.json",
                    "jobs": "evals/release-evidence/ci/github-jobs.json",
                },
            )
            self.assertEqual([], gate.errors)

    def test_remote_absence_requires_a_real_github_404(self) -> None:
        pre = PreReleaseValidator(Path.cwd())
        with mock.patch(
            "validate_pre_release.subprocess.run",
            return_value=SimpleNamespace(returncode=1, stdout=b"", stderr=b"network down"),
        ):
            pre.github_ref_absent("tags/v0.1.0", "final tag")
        self.assertTrue(any("HTTP 404" in error for error in pre.errors), pre.errors)

        pre = PreReleaseValidator(Path.cwd())
        with mock.patch(
            "validate_pre_release.subprocess.run",
            return_value=SimpleNamespace(
                returncode=1, stdout=b"", stderr=b"gh: Not Found (HTTP 404)"
            ),
        ):
            pre.github_ref_absent("tags/v0.1.0", "final tag")
        self.assertEqual([], pre.errors)

    def test_untrusted_evidence_checkout_fails_before_loading_its_code(self) -> None:
        pre = PreReleaseValidator(
            Path.cwd(),
            final_tag_policy="matching",
            expected_promotion=PROMOTION,
        )
        with (
            mock.patch(
                "validate_pre_release.validate_repository",
                return_value=["workflow bytes changed"],
            ),
            mock.patch.object(pre, "load_json") as load_json,
        ):
            errors = pre.validate()
        load_json.assert_not_called()
        self.assertTrue(
            any("workflow bytes changed" in error for error in errors),
            errors,
        )

    def final_tag_fixture(
        self,
    ) -> tuple[
        PreReleaseValidator,
        ReleaseEvidenceValidator,
        dict[str, object],
    ]:
        now = self.now()
        tag_ref = {
            "ref": "refs/tags/v0.1.0",
            "object": {"sha": TAG_SHA, "type": "tag"},
        }
        tag = {
            "tag": "v0.1.0",
            "sha": TAG_SHA,
            "message": "Aimwright v0.1.0",
            "object": {"sha": PROMOTION, "type": "commit"},
            "tagger": {"date": now},
        }
        run = {
            "id": 1234,
            "head_sha": EVIDENCE_HEAD,
            "head_branch": "release-evidence/v0.1.0",
            "path": ".github/workflows/validate.yml@refs/heads/release-evidence/v0.1.0",
            "event": "push",
            "status": "completed",
            "conclusion": "success",
            "updated_at": now,
        }
        jobs = {
            "total_count": 1,
            "jobs": [
                {
                    "run_id": run["id"],
                    "head_sha": EVIDENCE_HEAD,
                    "status": "completed",
                    "conclusion": "success",
                    "steps": [
                        {
                            "name": "private-pre-release-readiness",
                            "status": "completed",
                            "conclusion": "success",
                        }
                    ],
                }
            ],
        }
        responses: dict[str, object] = {
            "repos/RokyZevon/aimwright/git/ref/tags/v0.1.0": tag_ref,
            f"repos/RokyZevon/aimwright/git/tags/{TAG_SHA}": tag,
            (
                "repos/RokyZevon/aimwright/actions/workflows/validate.yml/runs"
                f"?head_sha={EVIDENCE_HEAD}&event=push&status=success&per_page=100"
            ): {"total_count": 1, "workflow_runs": [run]},
            (
                f"repos/RokyZevon/aimwright/actions/runs/{run['id']}"
                "/jobs?filter=latest&per_page=100"
            ): jobs,
        }
        pre = PreReleaseValidator(
            Path.cwd(),
            final_tag_policy="matching",
            expected_promotion=PROMOTION,
        )
        gate = ReleaseEvidenceValidator(
            Path.cwd(),
            promotion_commit=PROMOTION,
            candidate_commit=PROMOTION,
            expected_installed_payload_sha256="f" * 64,
            evidence_commit=EVIDENCE_HEAD,
        )
        gate.github_api_get = lambda endpoint: copy.deepcopy(responses.get(endpoint))
        return pre, gate, responses

    def test_final_tag_binds_prior_green_evidence_run(self) -> None:
        pre, gate, _ = self.final_tag_fixture()
        pre.validate_final_tag_binding(
            gate,
            evidence_head=EVIDENCE_HEAD,
            promotion_commit=PROMOTION,
        )
        self.assertEqual([], pre.errors + gate.errors)

    def test_final_tag_rejects_fabricated_hash_only_promotion(self) -> None:
        pre, gate, _ = self.final_tag_fixture()
        pre.expected_promotion = "b" * 40
        pre.validate_final_tag_binding(
            gate,
            evidence_head=EVIDENCE_HEAD,
            promotion_commit=PROMOTION,
        )
        self.assertTrue(
            any("differs from the pre-release attestation" in error for error in pre.errors),
            pre.errors,
        )

    def test_final_tag_rejects_missing_readiness_step(self) -> None:
        pre, gate, responses = self.final_tag_fixture()
        jobs_key = (
            "repos/RokyZevon/aimwright/actions/runs/1234"
            "/jobs?filter=latest&per_page=100"
        )
        jobs = responses[jobs_key]
        jobs["jobs"][0]["steps"][0]["conclusion"] = "failure"
        gate.github_api_get = lambda endpoint: copy.deepcopy(responses.get(endpoint))
        pre.validate_final_tag_binding(
            gate,
            evidence_head=EVIDENCE_HEAD,
            promotion_commit=PROMOTION,
        )
        self.assertTrue(
            any("no successful prior evidence-branch workflow" in error for error in pre.errors),
            pre.errors,
        )

    def test_final_tag_rejects_wrong_target(self) -> None:
        pre, gate, responses = self.final_tag_fixture()
        tag_key = f"repos/RokyZevon/aimwright/git/tags/{TAG_SHA}"
        tag = responses[tag_key]
        tag["object"]["sha"] = "b" * 40
        gate.github_api_get = lambda endpoint: copy.deepcopy(responses.get(endpoint))
        pre.validate_final_tag_binding(
            gate,
            evidence_head=EVIDENCE_HEAD,
            promotion_commit=PROMOTION,
        )
        self.assertTrue(
            any("does not bind the exact verified promotion" in error for error in pre.errors),
            pre.errors,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
