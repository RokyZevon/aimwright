#!/usr/bin/env python3
"""Negative mutation tests for the repository validator."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Callable

from release_evidence import FIXED_EVIDENCE_PATHS, STAGE_PATHS
from validate import (
    CANDIDATE_README_STATUS,
    CANDIDATE_VERSION,
    RELEASE_README_STATUS,
    RELEASE_VERSION,
    Validator,
    validate_repository,
)


SOURCE_ROOT = Path(__file__).resolve().parents[1]


class ValidatorMutationTests(unittest.TestCase):
    maxDiff = None

    @staticmethod
    def promotion_evidence_refs() -> dict[str, object]:
        digest = "f" * 64
        refs: dict[str, object] = {
            field: {"path": path, "sha256": digest}
            for field, path in FIXED_EVIDENCE_PATHS.items()
        }
        refs["stage_manifests"] = {
            stage: {"path": path, "sha256": digest}
            for stage, path in STAGE_PATHS.items()
        }
        return refs

    def copy_fixture(self, destination: Path) -> Path:
        fixture = destination / "aimwright"
        shutil.copytree(
            SOURCE_ROOT,
            fixture,
            ignore=shutil.ignore_patterns(
                ".git", ".eval-runs", ".venv", "__pycache__", "*.pyc"
            ),
        )
        return fixture

    def assert_mutation_rejected(
        self,
        mutate: Callable[[Path], None],
        expected_fragment: str,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            fixture = self.copy_fixture(Path(temporary_directory))
            mutate(fixture)
            errors = validate_repository(fixture)
        self.assertTrue(
            any(expected_fragment in error for error in errors),
            f"expected diagnostic containing {expected_fragment!r}; got:\n"
            + "\n".join(errors),
        )

    def git(self, root: Path, *arguments: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(root), *arguments],
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()

    def initialize_candidate(
        self, fixture: Path
    ) -> tuple[str, str]:
        self.git(fixture, "init", "-q")
        self.git(fixture, "config", "user.name", "Validator Test")
        self.git(fixture, "config", "user.email", "validator@example.invalid")
        self.git(fixture, "add", "-A")
        self.git(fixture, "commit", "-qm", "freeze candidate")
        candidate_commit = self.git(fixture, "rev-parse", "HEAD")
        validator = Validator(fixture)
        candidate_entries = validator.filesystem_runtime_entries()
        assert candidate_entries is not None
        return candidate_commit, validator.hash_runtime_entries(candidate_entries)

    def create_incomplete_promotion(
        self,
        fixture: Path,
        candidate_commit: str,
        candidate_hash: str,
        *,
        evidence_commit: str | None = None,
        evidence_record: dict[str, object] | None = None,
    ) -> list[str]:
        if evidence_commit is not None:
            self.git(fixture, "checkout", "-qb", "promotion", candidate_commit)
        manifest_path = (
            fixture / "plugins" / "aimwright" / ".codex-plugin" / "plugin.json"
        )
        manifest_path.write_text(
            manifest_path.read_text(encoding="utf-8").replace(
                f'"version": "{CANDIDATE_VERSION}"',
                f'"version": "{RELEASE_VERSION}"',
                1,
            ),
            encoding="utf-8",
        )
        readme_path = fixture / "README.md"
        readme_path.write_text(
            readme_path.read_text(encoding="utf-8").replace(
                CANDIDATE_README_STATUS,
                RELEASE_README_STATUS,
                1,
            ),
            encoding="utf-8",
        )
        validator = Validator(fixture)
        release_entries = validator.filesystem_runtime_entries()
        assert release_entries is not None
        promotion = {
            "$schema": "./schemas/promotion.schema.json",
            "schema_version": 1,
            "candidate_version": CANDIDATE_VERSION,
            "release_version": RELEASE_VERSION,
            "candidate_commit": candidate_commit,
            "candidate_runtime_sha256": candidate_hash,
            "release_runtime_sha256": validator.hash_runtime_entries(release_entries),
            "evidence": evidence_record or {},
        }
        (fixture / "evals" / "promotion.json").write_text(
            json.dumps(promotion, indent=2) + "\n", encoding="utf-8"
        )
        self.git(fixture, "add", "-A")
        self.git(fixture, "commit", "-qm", "promote release")
        promotion_commit = self.git(fixture, "rev-parse", "HEAD")
        if evidence_commit is not None:
            self.git(fixture, "checkout", "-qb", "release-evidence", promotion_commit)
            self.git(
                fixture,
                "merge",
                "--no-ff",
                "-m",
                "integrate private evidence",
                evidence_commit,
            )
        return validate_repository(fixture)

    def test_public_promotion_commit_validates_hash_refs_without_private_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            fixture = self.copy_fixture(Path(temporary_directory))
            candidate_commit, candidate_hash = self.initialize_candidate(fixture)
            errors = self.create_incomplete_promotion(
                fixture,
                candidate_commit,
                candidate_hash,
                evidence_record=self.promotion_evidence_refs(),
            )
            promotion = self.git(fixture, "rev-parse", "HEAD")
            tree = set(
                self.git(fixture, "ls-tree", "-r", "--name-only", promotion).splitlines()
            )
        self.assertEqual([], errors)
        self.assertFalse("evals/seed-ceremony.json" in tree)
        self.assertFalse("evals/freeze.json" in tree)
        self.assertFalse(any(path.startswith("evals/release-evidence/") for path in tree))

    def test_public_promotion_commit_rejects_embedded_private_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            fixture = self.copy_fixture(Path(temporary_directory))
            candidate_commit, candidate_hash = self.initialize_candidate(fixture)
            self.create_incomplete_promotion(
                fixture,
                candidate_commit,
                candidate_hash,
                evidence_record=self.promotion_evidence_refs(),
            )
            leaked = fixture / "evals/release-evidence/leak.json"
            leaked.parent.mkdir(parents=True)
            leaked.write_text("{}\n")
            self.git(fixture, "add", leaked.relative_to(fixture).as_posix())
            self.git(fixture, "commit", "--amend", "--no-edit", "-q")
            errors = validate_repository(fixture)
        self.assertTrue(any("contains private evidence" in error for error in errors), errors)

    def test_promotion_rejects_unrelated_readme_edit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            fixture = self.copy_fixture(Path(temporary_directory))
            candidate_commit, candidate_hash = self.initialize_candidate(fixture)
            self.create_incomplete_promotion(
                fixture,
                candidate_commit,
                candidate_hash,
                evidence_record=self.promotion_evidence_refs(),
            )
            readme = fixture / "README.md"
            readme.write_text(
                readme.read_text(encoding="utf-8")
                + "\nUnreviewed promotion-only instruction.\n",
                encoding="utf-8",
            )
            self.git(fixture, "add", "README.md")
            self.git(fixture, "commit", "--amend", "--no-edit", "-q")
            errors = validate_repository(fixture)
        self.assertTrue(
            any(
                "promotion README may change only the deterministic release-status block"
                in error
                for error in errors
            ),
            errors,
        )

    def test_unmodified_repository_passes(self) -> None:
        self.assertEqual(validate_repository(SOURCE_ROOT), [])

    def test_development_formal_eight_word_overlap_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            development_path = root / "evals/development-smokes/cases.json"
            formal_path = root / "evals/core-cases.json"
            development = json.loads(
                development_path.read_text(encoding="utf-8")
            )
            formal = json.loads(formal_path.read_text(encoding="utf-8"))
            prompt = formal["cases"][0]["prompt"]
            development["cases"][0]["steps"][0]["prompt"] = (
                prompt["initial"] if isinstance(prompt, dict) else prompt
            )
            development_path.write_text(
                json.dumps(development, indent=2) + "\n",
                encoding="utf-8",
            )

        self.assert_mutation_rejected(mutate, "prompt overlap >=8 words")

    def test_development_registry_and_checker_fail_closed(self) -> None:
        def mutate_registry(root: Path) -> None:
            path = root / "evals/development-smokes/cases.json"
            registry = json.loads(path.read_text(encoding="utf-8"))
            registry["cases"][0]["steps"][0]["skill_interventions"][
                "superpowers"
            ] = None
            path.write_text(
                json.dumps(registry, indent=2) + "\n",
                encoding="utf-8",
            )

        self.assert_mutation_rejected(
            mutate_registry,
            "plugin interventions are not matched",
        )

        def remove_checker(root: Path) -> None:
            (root / "evals/development-smokes/scripts/check_separation.py").unlink()

        self.assert_mutation_rejected(
            remove_checker,
            "development/formal separation failed closed",
        )

    def test_ci_cannot_drop_development_separation_or_no_model_tests(self) -> None:
        def mutate(root: Path) -> None:
            path = root / ".github/workflows/validate.yml"
            text = path.read_text(encoding="utf-8")
            path.write_text(
                text.replace(
                    "          python evals/development-smokes/scripts/check_separation.py\n",
                    "",
                    1,
                ),
                encoding="utf-8",
            )

        self.assert_mutation_rejected(
            mutate,
            "development-smoke-no-model-validation commands drifted",
        )

    def test_official_plugin_contract_mutation_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            path = root / "plugins" / "aimwright" / ".codex-plugin" / "plugin.json"
            manifest = json.loads(path.read_text(encoding="utf-8"))
            manifest["unsupported"] = True
            path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        self.assert_mutation_rejected(mutate, "not accepted by the official plugin contract")

    def test_forbidden_manifest_runtime_mutation_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            path = root / "plugins" / "aimwright" / ".codex-plugin" / "plugin.json"
            manifest = json.loads(path.read_text(encoding="utf-8"))
            manifest["mcpServers"] = ".mcp.json"
            path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        self.assert_mutation_rejected(mutate, "forbidden runtime field `mcpServers`")

    def test_official_skill_name_mutation_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            path = (
                root
                / "plugins"
                / "aimwright"
                / "skills"
                / "trace-failure"
                / "SKILL.md"
            )
            text = path.read_text(encoding="utf-8")
            path.write_text(
                text.replace("name: trace-failure", "name: TraceFailure", 1),
                encoding="utf-8",
            )

        self.assert_mutation_rejected(mutate, "name must be lowercase hyphen-case")

    def test_marketplace_path_escape_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            path = root / ".agents" / "plugins" / "marketplace.json"
            marketplace = json.loads(path.read_text(encoding="utf-8"))
            marketplace["plugins"][0]["source"]["path"] = "../elsewhere"
            path.write_text(json.dumps(marketplace, indent=2) + "\n", encoding="utf-8")

        self.assert_mutation_rejected(mutate, "source.path must stay inside the repository")

    def test_missing_registered_skill_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            shutil.rmtree(
                root / "plugins" / "aimwright" / "skills" / "prove-outcome"
            )

        self.assert_mutation_rejected(mutate, "skill registry mismatch")

    def test_hidden_extra_skill_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            hidden_skill = root / "plugins" / "aimwright" / "skills" / ".extra"
            hidden_skill.mkdir()

        self.assert_mutation_rejected(mutate, "skill registry mismatch")

    def test_runtime_script_mutation_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            scripts = (
                root
                / "plugins"
                / "aimwright"
                / "skills"
                / "shape-goal"
                / "scripts"
            )
            scripts.mkdir()
            (scripts / "bootstrap.py").write_text("print('unexpected')\n", encoding="utf-8")

        self.assert_mutation_rejected(mutate, "forbidden runtime component exists")

    def test_unregistered_runtime_file_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            path = (
                root
                / "plugins"
                / "aimwright"
                / "skills"
                / "shape-goal"
                / "references"
                / "rogue.md"
            )
            path.write_text("unregistered runtime expansion\n", encoding="utf-8")

        self.assert_mutation_rejected(mutate, "unregistered runtime files")

    def test_candidate_version_drift_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            path = root / "evals" / "protocol-v1.json"
            protocol = json.loads(path.read_text(encoding="utf-8"))
            protocol["candidate_version"] = "0.0.1"
            path.write_text(json.dumps(protocol, indent=2) + "\n", encoding="utf-8")

        self.assert_mutation_rejected(mutate, "candidate_version must remain frozen")

    def test_release_target_drift_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            path = root / "evals" / "protocol-v1.json"
            protocol = json.loads(path.read_text(encoding="utf-8"))
            protocol["protocol_id"] = "aimwright-v0.2.0-effectiveness-v1"
            path.write_text(json.dumps(protocol, indent=2) + "\n", encoding="utf-8")

            readme = root / "README.md"
            readme.write_text(
                readme.read_text(encoding="utf-8").replace("v0.1.0", "v0.2.0"),
                encoding="utf-8",
            )
            spec = root / ".aimwright" / "goals" / "first-release" / "spec.md"
            spec.write_text(
                spec.read_text(encoding="utf-8").replace("v0.1.0", "v0.2.0"),
                encoding="utf-8",
            )

        self.assert_mutation_rejected(
            mutate, "protocol_id must remain aimwright-v0.1.0-effectiveness-v1"
        )

    def test_packaged_notice_attribution_mutation_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            path = root / "plugins" / "aimwright" / "NOTICE"
            text = path.read_text(encoding="utf-8")
            path.write_text(text.replace("Prime Radiant", "the original team"), encoding="utf-8")

        self.assert_mutation_rejected(mutate, "missing acknowledgement of Prime Radiant")

    def test_packaged_license_drift_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            path = root / "plugins" / "aimwright" / "LICENSE"
            path.write_text(
                path.read_text(encoding="utf-8") + "\nlocal change\n",
                encoding="utf-8",
            )

        self.assert_mutation_rejected(mutate, "packaged LICENSE must be byte-identical")

    def test_coordinated_fake_license_mutation_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            fake_license = b"MIT License\n\nThis is not the MIT license.\n"
            (root / "LICENSE").write_bytes(fake_license)
            (root / "plugins" / "aimwright" / "LICENSE").write_bytes(fake_license)

        self.assert_mutation_rejected(mutate, "canonical project MIT license")

    def test_agent_registry_prompt_mutation_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            path = (
                root
                / "plugins"
                / "aimwright"
                / "skills"
                / "prove-outcome"
                / "agents"
                / "openai.yaml"
            )
            text = path.read_text(encoding="utf-8")
            path.write_text(text.replace("$prove-outcome", "the skill"), encoding="utf-8")

        self.assert_mutation_rejected(mutate, "must explicitly name $prove-outcome")

    def test_release_without_bound_evidence_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            fixture = self.copy_fixture(Path(temporary_directory))
            self.git(fixture, "init", "-q")
            self.git(fixture, "config", "user.name", "Validator Test")
            self.git(fixture, "config", "user.email", "validator@example.invalid")
            self.git(fixture, "add", "-A")
            self.git(fixture, "commit", "-qm", "freeze candidate")
            candidate_commit = self.git(fixture, "rev-parse", "HEAD")

            validator = Validator(fixture)
            candidate_entries = validator.filesystem_runtime_entries()
            self.assertIsNotNone(candidate_entries)
            assert candidate_entries is not None
            candidate_hash = validator.hash_runtime_entries(candidate_entries)

            amendments_path = fixture / "evals" / "amendments.md"
            amendments_path.write_text(
                amendments_path.read_text(encoding="utf-8")
                + "\nUnfrozen post-candidate protocol mutation.\n",
                encoding="utf-8",
            )
            self.git(fixture, "add", "evals/amendments.md")
            self.git(fixture, "commit", "-qm", "mutate evaluation after candidate")

            evidence_commit = self.git(fixture, "rev-parse", "HEAD")
            self.git(fixture, "checkout", "-qb", "promotion", candidate_commit)
            manifest_path = (
                fixture
                / "plugins"
                / "aimwright"
                / ".codex-plugin"
                / "plugin.json"
            )
            manifest_text = manifest_path.read_text(encoding="utf-8")
            manifest_path.write_text(
                manifest_text.replace(
                    f'"version": "{CANDIDATE_VERSION}"',
                    f'"version": "{RELEASE_VERSION}"',
                    1,
                ),
                encoding="utf-8",
            )
            readme_path = fixture / "README.md"
            readme_path.write_text(
                readme_path.read_text(encoding="utf-8").replace(
                    CANDIDATE_README_STATUS,
                    RELEASE_README_STATUS,
                    1,
                ),
                encoding="utf-8",
            )

            release_entries = validator.filesystem_runtime_entries()
            self.assertIsNotNone(release_entries)
            assert release_entries is not None
            release_hash = validator.hash_runtime_entries(release_entries)
            promotion = {
                "schema_version": 1,
                "candidate_version": CANDIDATE_VERSION,
                "release_version": RELEASE_VERSION,
                "candidate_commit": candidate_commit,
                "candidate_runtime_sha256": candidate_hash,
                "release_runtime_sha256": release_hash,
            }
            promotion_path = fixture / "evals" / "promotion.json"
            promotion_path.write_text(
                json.dumps(promotion, indent=2) + "\n", encoding="utf-8"
            )
            self.git(fixture, "add", "-A")
            self.git(fixture, "commit", "-qm", "promote release")
            promotion_commit = self.git(fixture, "rev-parse", "HEAD")
            self.git(fixture, "checkout", "-qb", "release-evidence", promotion_commit)
            self.git(
                fixture,
                "merge",
                "--no-ff",
                "-m",
                "integrate private evidence",
                evidence_commit,
            )

            errors = validate_repository(fixture)
        self.assertTrue(
            any("missing fields" in error and "evidence" in error for error in errors),
            errors,
        )
        self.assertTrue(
            any("promotion.json.$schema" in error for error in errors),
            errors,
        )
        self.assertTrue(
            any(
                "evidence parent may contain only" in error
                and "evals/amendments.md" in error
                for error in errors
            ),
            errors,
        )

    def test_private_evidence_integration_merge_is_valid_topology(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            fixture = self.copy_fixture(Path(temporary_directory))
            candidate_commit, candidate_hash = self.initialize_candidate(fixture)
            evidence = fixture / "evals" / "release-evidence" / "placeholder.json"
            evidence.parent.mkdir(parents=True)
            evidence.write_text("{}\n", encoding="utf-8")
            self.git(fixture, "add", "evals/release-evidence/placeholder.json")
            self.git(fixture, "commit", "-qm", "commit release evidence")
            evidence_commit = self.git(fixture, "rev-parse", "HEAD")
            self.assertNotEqual(candidate_commit, evidence_commit)
            errors = self.create_incomplete_promotion(
                fixture,
                candidate_commit,
                candidate_hash,
                evidence_commit=evidence_commit,
            )
        self.assertFalse(any("direct single-parent child" in error for error in errors), errors)
        self.assertFalse(any("integration merge" in error for error in errors), errors)
        self.assertFalse(any("evidence parent runtime differs" in error for error in errors), errors)
        self.assertFalse(any("forbidden paths" in error for error in errors), errors)

    def test_evidence_commit_cannot_mutate_frozen_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            fixture = self.copy_fixture(Path(temporary_directory))
            candidate_commit, candidate_hash = self.initialize_candidate(fixture)
            skill = fixture / "plugins" / "aimwright" / "skills" / "prove-outcome" / "SKILL.md"
            skill.write_text(
                skill.read_text(encoding="utf-8") + "\npost-freeze mutation\n",
                encoding="utf-8",
            )
            self.git(fixture, "add", skill.relative_to(fixture).as_posix())
            self.git(fixture, "commit", "-qm", "mutate runtime while adding evidence")
            evidence_commit = self.git(fixture, "rev-parse", "HEAD")
            errors = self.create_incomplete_promotion(
                fixture,
                candidate_commit,
                candidate_hash,
                evidence_commit=evidence_commit,
            )
        self.assertTrue(any("evidence parent runtime differs" in error for error in errors), errors)
        self.assertTrue(any("forbidden paths" in error for error in errors), errors)

    def test_evidence_commit_rejects_legacy_unbound_results_tree(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            fixture = self.copy_fixture(Path(temporary_directory))
            candidate_commit, candidate_hash = self.initialize_candidate(fixture)
            legacy_result = fixture / "evals" / "results" / "unbound.json"
            legacy_result.parent.mkdir(parents=True)
            legacy_result.write_text("{}\n", encoding="utf-8")
            self.git(fixture, "add", "-f", "evals/results/unbound.json")
            self.git(fixture, "commit", "-qm", "add unbound legacy result")
            evidence_commit = self.git(fixture, "rev-parse", "HEAD")
            errors = self.create_incomplete_promotion(
                fixture,
                candidate_commit,
                candidate_hash,
                evidence_commit=evidence_commit,
            )
        self.assertTrue(
            any(
                "forbidden paths" in error and "evals/results/unbound.json" in error
                for error in errors
            ),
            errors,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
