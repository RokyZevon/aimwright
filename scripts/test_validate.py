#!/usr/bin/env python3
"""Focused mutation tests for Aimwright's repository validator."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Callable

import yaml

from validate import validate_repository


SOURCE_ROOT = Path(__file__).resolve().parents[1]


class ValidatorMutationTests(unittest.TestCase):
    maxDiff = None

    def copy_fixture(self, destination: Path) -> Path:
        fixture = destination / "aimwright"
        shutil.copytree(
            SOURCE_ROOT,
            fixture,
            ignore=shutil.ignore_patterns(
                ".git",
                ".promptfoo",
                ".runtime",
                ".workspaces",
                "__pycache__",
                "*.pyc",
                "node_modules",
                "results",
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
            f"expected {expected_fragment!r}; got:\n" + "\n".join(errors),
        )

    @staticmethod
    def rewrite_json(path: Path, mutate: Callable[[dict], None]) -> None:
        value = json.loads(path.read_text(encoding="utf-8"))
        mutate(value)
        path.write_text(
            json.dumps(value, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    @staticmethod
    def rewrite_yaml(path: Path, mutate: Callable[[dict], None]) -> None:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
        mutate(value)
        path.write_text(yaml.safe_dump(value, sort_keys=False), encoding="utf-8")

    def test_unmodified_repository_passes(self) -> None:
        self.assertEqual([], validate_repository(SOURCE_ROOT))

    def test_unexpected_runtime_file_is_rejected(self) -> None:
        self.assert_mutation_rejected(
            lambda root: (root / "plugins/aimwright/skills/README.md").write_text(
                "extra\n", encoding="utf-8"
            ),
            "unexpected packaged file",
        )

    def test_runtime_script_directory_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            directory = root / "plugins/aimwright/scripts"
            directory.mkdir()
            (directory / "run.py").write_text("pass\n", encoding="utf-8")

        self.assert_mutation_rejected(mutate, "forbidden runtime mechanism")

    def test_manifest_hook_is_rejected(self) -> None:
        self.assert_mutation_rejected(
            lambda root: self.rewrite_json(
                root / "plugins/aimwright/.codex-plugin/plugin.json",
                lambda value: value.__setitem__("hooks", "./hooks.json"),
            ),
            "unsupported fields",
        )

    def test_marketplace_policy_drift_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            self.rewrite_json(
                root / ".agents/plugins/marketplace.json",
                lambda value: value["plugins"][0]["policy"].__setitem__(
                    "installation", "INSTALLED_BY_DEFAULT"
                ),
            )

        self.assert_mutation_rejected(mutate, "canonical Aimwright entry")

    def test_skill_frontmatter_name_mismatch_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            path = root / "plugins/aimwright/skills/shape-goal/SKILL.md"
            path.write_text(
                path.read_text(encoding="utf-8").replace(
                    "name: shape-goal", "name: shape-goals", 1
                ),
                encoding="utf-8",
            )

        self.assert_mutation_rejected(mutate, "skill name must match")

    def test_skill_negative_trigger_boundary_is_required(self) -> None:
        def mutate(root: Path) -> None:
            path = root / "plugins/aimwright/skills/trace-failure/SKILL.md"
            path.write_text(
                path.read_text(encoding="utf-8").replace("Do not use", "Avoid", 1),
                encoding="utf-8",
            )

        self.assert_mutation_rejected(mutate, "negative trigger boundary")

    def test_acknowledgement_is_required(self) -> None:
        def mutate(root: Path) -> None:
            path = root / "NOTICE"
            path.write_text(
                path.read_text(encoding="utf-8").replace("Prime Radiant", "upstream"),
                encoding="utf-8",
            )

        self.assert_mutation_rejected(mutate, "missing acknowledgement of Prime Radiant")

    def test_readme_status_must_match_manifest(self) -> None:
        def mutate(root: Path) -> None:
            manifest = json.loads(
                (
                    root / "plugins/aimwright/.codex-plugin/plugin.json"
                ).read_text(encoding="utf-8")
            )
            path = root / "README.md"
            marker = (
                "未发布的 `0.0.0` 候选版本"
                if manifest["version"] == "0.0.0"
                else "当前版本：`0.1.0`"
            )
            path.write_text(
                path.read_text(encoding="utf-8").replace(marker, "状态不可用"),
                encoding="utf-8",
            )

        self.assert_mutation_rejected(mutate, "status does not match manifest")

    def test_chinese_documentation_is_required(self) -> None:
        self.assert_mutation_rejected(
            lambda root: (root / "docs/research.md").write_text(
                "# Research basis\n\nEnglish-only documentation.\n",
                encoding="utf-8",
            ),
            "user-facing documentation must remain Chinese",
        )

    def test_custom_eval_file_is_rejected(self) -> None:
        self.assert_mutation_rejected(
            lambda root: (root / "evals/custom_runner.py").write_text(
                "pass\n", encoding="utf-8"
            ),
            "unexpected custom eval machinery",
        )

    def test_eval_dependency_drift_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            self.rewrite_json(
                root / "evals/package.json",
                lambda value: value["devDependencies"].__setitem__(
                    "promptfoo", "^0.121.19"
                ),
            )

        self.assert_mutation_rejected(mutate, "dependencies must be exactly pinned")

    def test_custom_promptfoo_provider_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            self.rewrite_yaml(
                root / "evals/promptfooconfig.yaml",
                lambda value: value["providers"][0].__setitem__(
                    "id", "file://custom-provider.js"
                ),
            )

        self.assert_mutation_rejected(mutate, "only the built-in openai:codex-sdk")

    def test_fifteen_cell_smoke_is_required(self) -> None:
        def mutate(root: Path) -> None:
            self.rewrite_yaml(
                root / "evals/promptfooconfig.yaml",
                lambda value: value["tests"].pop(),
            )

        self.assert_mutation_rejected(mutate, "five split three-arm cases")


if __name__ == "__main__":
    unittest.main()
