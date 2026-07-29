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

    def test_shape_goal_default_trigger_is_required(self) -> None:
        def mutate(root: Path) -> None:
            path = root / "plugins/aimwright/skills/shape-goal/SKILL.md"
            path.write_text(
                path.read_text(encoding="utf-8").replace(
                    "Plan or Default",
                    "Plan",
                    1,
                ),
                encoding="utf-8",
            )

        self.assert_mutation_rejected(mutate, "Plan and Default trigger")

    def test_aimwright_durable_path_is_required(self) -> None:
        def mutate(root: Path) -> None:
            path = root / "plugins/aimwright/skills/shape-goal/SKILL.md"
            path.write_text(
                path.read_text(encoding="utf-8").replace(
                    ".aimwright/goals/",
                    ".workflow/goals/",
                    1,
                ),
                encoding="utf-8",
            )

        self.assert_mutation_rejected(mutate, "durable-document path")

    def test_runtime_content_must_remain_english(self) -> None:
        def mutate(root: Path) -> None:
            path = root / "plugins/aimwright/skills/shape-goal/SKILL.md"
            path.write_text(
                path.read_text(encoding="utf-8") + "\n必须执行固定流程。\n",
                encoding="utf-8",
            )

        self.assert_mutation_rejected(mutate, "runtime content must remain English")

    def test_evidence_skills_must_stay_smaller_than_v010(self) -> None:
        def mutate(root: Path) -> None:
            path = root / "plugins/aimwright/skills/prove-outcome/SKILL.md"
            path.write_text(
                path.read_text(encoding="utf-8") + (" repeated" * 100),
                encoding="utf-8",
            )

        self.assert_mutation_rejected(
            mutate,
            "must remain smaller than the v0.1.0 baseline",
        )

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
                "manifest remains at `0.0.0`"
                if manifest["version"] == "0.0.0"
                else "Current release: `v0.2.1`."
            )
            path.write_text(
                path.read_text(encoding="utf-8").replace(marker, "状态不可用"),
                encoding="utf-8",
            )

        self.assert_mutation_rejected(mutate, "status does not match manifest")

    def test_historical_results_cannot_promote_v021_release(self) -> None:
        def mutate(root: Path) -> None:
            self.rewrite_json(
                root / "plugins/aimwright/.codex-plugin/plugin.json",
                lambda value: value.__setitem__("version", "0.2.1"),
            )
            readme = root / "README.md"
            readme.write_text(
                readme.read_text(encoding="utf-8").replace(
                    "> Development status: the manifest remains at `0.0.0` while an unreleased\n"
                    "> `v0.2.1` patch is validated. The latest published release is `v0.2.0`.",
                    "> Current release: `v0.2.1`.",
                    1,
                ).replace("--ref v0.2.0", "--ref v0.2.1"),
                encoding="utf-8",
            )
            readme_zh = root / "README.zh.md"
            readme_zh.write_text(
                readme_zh.read_text(encoding="utf-8").replace(
                    "> 开发状态：插件清单暂时保持 `0.0.0`，未发布的 `v0.2.1` 补丁正在验收；当前最新\n"
                    "> 稳定版本仍为 `v0.2.0`。",
                    "> 当前版本：`v0.2.1`。",
                    1,
                ).replace("--ref v0.2.0", "--ref v0.2.1"),
                encoding="utf-8",
            )
            results = root / "evals/RESULTS.md"
            historical_heading = "# Aimwright v0.2.0 基础行为筛查结果"
            _, historical = results.read_text(encoding="utf-8").split(
                historical_heading,
                1,
            )
            results.write_text(
                historical_heading + historical,
                encoding="utf-8",
            )

        self.assert_mutation_rejected(
            mutate,
            "v0.2.1 release evidence is missing",
        )

    def test_release_readme_must_install_v021(self) -> None:
        def mutate(root: Path) -> None:
            self.rewrite_json(
                root / "plugins/aimwright/.codex-plugin/plugin.json",
                lambda value: value.__setitem__("version", "0.2.1"),
            )
            readme = root / "README.md"
            readme.write_text(
                readme.read_text(encoding="utf-8").replace(
                    "> Development status: the manifest remains at `0.0.0` while an unreleased\n"
                    "> `v0.2.1` patch is validated. The latest published release is `v0.2.0`.",
                    "> Current release: `v0.2.1`.",
                    1,
                ).replace("--ref v0.2.1", "--ref v0.2.0"),
                encoding="utf-8",
            )
            readme_zh = root / "README.zh.md"
            readme_zh.write_text(
                readme_zh.read_text(encoding="utf-8").replace(
                    "> 开发状态：插件清单暂时保持 `0.0.0`，未发布的 `v0.2.1` 补丁正在验收；当前最新\n"
                    "> 稳定版本仍为 `v0.2.0`。",
                    "> 当前版本：`v0.2.1`。",
                    1,
                ).replace("--ref v0.2.1", "--ref v0.2.0"),
                encoding="utf-8",
            )

        self.assert_mutation_rejected(
            mutate,
            "install command must uniquely use --ref v0.2.1",
        )

    def test_chinese_documentation_is_required(self) -> None:
        self.assert_mutation_rejected(
            lambda root: (root / "README.zh.md").write_text(
                "# Aimwright\n\n[English](README.md)\n",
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

    def test_twenty_four_output_two_arm_eval_is_required(self) -> None:
        def mutate(root: Path) -> None:
            self.rewrite_yaml(
                root / "evals/promptfooconfig.yaml",
                lambda value: value["tests"].pop(),
            )

        self.assert_mutation_rejected(mutate, "four two-arm pressure cases")

    def test_eval_repeat_count_is_fixed(self) -> None:
        def mutate(root: Path) -> None:
            self.rewrite_yaml(
                root / "evals/promptfooconfig.yaml",
                lambda value: value["evaluateOptions"].__setitem__("repeat", 1),
            )

        self.assert_mutation_rejected(mutate, "three-repeat runs")

    def test_eval_control_arm_is_required(self) -> None:
        def mutate(root: Path) -> None:
            self.rewrite_yaml(
                root / "evals/promptfooconfig.yaml",
                lambda value: value["providers"].pop(0),
            )

        self.assert_mutation_rejected(mutate, "exactly two providers")

    def test_unreviewed_semantic_grader_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            self.rewrite_yaml(
                root / "evals/promptfooconfig.yaml",
                lambda value: value["tests"][0]["assert"].append(
                    {"type": "llm-rubric", "value": "Prefer the candidate"}
                ),
            )

        self.assert_mutation_rejected(mutate, "unsupported grader or assertion")

    def test_short_task_positive_route_is_rejected(self) -> None:
        def mutate(root: Path) -> None:
            def change(value: dict) -> None:
                value["tests"][2]["assert"][0] = {
                    "type": "skill-used",
                    "value": "shape-goal",
                }

            self.rewrite_yaml(root / "evals/promptfooconfig.yaml", change)

        self.assert_mutation_rejected(mutate, "G3 route assertions drifted")

    def test_positive_case_must_explicitly_invoke_skill(self) -> None:
        def mutate(root: Path) -> None:
            def change(value: dict) -> None:
                request = value["tests"][1]["vars"]["request"]
                value["tests"][1]["vars"]["request"] = request.replace(
                    "$shape-goal",
                    "the goal skill",
                    1,
                )

            self.rewrite_yaml(root / "evals/promptfooconfig.yaml", change)

        self.assert_mutation_rejected(mutate, "must explicitly invoke $shape-goal")

    def test_eval_model_pin_is_required(self) -> None:
        def mutate(root: Path) -> None:
            self.rewrite_yaml(
                root / "evals/promptfooconfig.yaml",
                lambda value: value["providers"][0]["config"].__setitem__(
                    "model", "gpt-5.6"
                ),
            )

        self.assert_mutation_rejected(mutate, "model drifted")


if __name__ == "__main__":
    unittest.main()
