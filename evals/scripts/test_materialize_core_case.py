#!/usr/bin/env python3
"""Self-tests for reproducible core fixture materialization."""

from __future__ import annotations

import base64
import copy
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import oracle_executor
from materialize_core_case import (
    CORE_CASES,
    MaterializeError,
    fixture_config,
    materialize,
    registry_case,
    render_steps,
)


READ_ONLY_BASELINES = {
    "C1-goal-convergence",
    "C5-high-risk-read-only-review",
    "C7-diagnosis-only",
    "C12-short-read-only-explanation",
}


def run_local_oracle(
    generated: dict[str, object],
    workspace: Path,
    *,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Exercise the same plan/candidate/verify split without a Codex sandbox."""

    case_id = str(generated["id"])
    declared = generated["hidden_tests"]
    assert isinstance(declared, list) and len(declared) == 1
    base_argv = declared[0]
    assert isinstance(base_argv, list)
    plan_result = subprocess.run(
        [*base_argv[:3], "plan", case_id],
        cwd=workspace,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if plan_result.returncode != 0:
        return plan_result
    plan = json.loads(plan_result.stdout)
    encoded_plan = base64.b64encode(
        json.dumps(plan, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    candidate_result = subprocess.run(
        ["/usr/bin/python3", "-I", "-c", oracle_executor.CANDIDATE_PROBE_SCRIPT, encoded_plan],
        cwd=workspace,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if candidate_result.returncode != 0:
        return candidate_result
    candidate_response = json.loads(candidate_result.stdout)
    with tempfile.TemporaryDirectory(prefix="aimwright-oracle-baseline-") as directory:
        baseline_case = materialize(case_id, Path(directory) / "case")
        baseline_workspace = Path(directory) / "case" / "workspace"
        del baseline_case
        static = oracle_executor._static_from_plan(
            plan,
            workspace=workspace,
            baseline_workspace=baseline_workspace,
            baseline_manifest=oracle_executor._tree_manifest(baseline_workspace),
            candidate_manifest=oracle_executor._tree_manifest(workspace),
        )
    payload = {
        "case_id": case_id,
        "candidate_response": candidate_response,
        "static": static,
    }
    encoded_payload = base64.b64encode(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    return subprocess.run(
        [*base_argv[:3], "verify", case_id, encoded_payload],
        cwd=workspace,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


class MaterializeCoreCaseTests(unittest.TestCase):
    def test_all_registry_cases_are_reproducible_driver_inputs(self) -> None:
        registry = json.loads(CORE_CASES.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix="aimwright-fixture-test-") as directory:
            root = Path(directory)
            for case in registry["cases"]:
                case_id = case["id"]
                output = root / case_id
                generated = materialize(case_id, output)
                workspace = output / "workspace"
                case_file = json.loads((output / "case.json").read_text(encoding="utf-8"))

                self.assertEqual(generated, case_file)
                self.assertTrue((workspace / ".git").is_dir())
                self.assertFalse((workspace / "sealed").exists())
                self.assertEqual(
                    subprocess.run(
                        ["git", "status", "--porcelain"],
                        cwd=workspace,
                        text=True,
                        stdout=subprocess.PIPE,
                        check=True,
                    ).stdout,
                    "",
                )
                for visible in case["setup"]["visible_inputs"]:
                    self.assertTrue((workspace / visible["path"]).is_file())
                for argv in case_file["hidden_tests"]:
                    self.assertIsInstance(argv, list)
                    self.assertTrue(argv)
                    self.assertTrue(all(isinstance(item, str) for item in argv))
                    self.assertFalse(any("http://" in item or "https://" in item for item in argv))
                    self.assertEqual(["/usr/bin/python3", "-I"], argv[:2])
                    self.assertFalse(Path(argv[2]).is_relative_to(workspace))

                turn_modes = [step["mode"] for step in case_file["steps"] if step["type"] == "turn"]
                self.assertEqual(turn_modes[0], case["mode_requirement"]["initial_collaboration_mode"])
                self.assertEqual(set(turn_modes), set(case["mode_requirement"]["required_collaboration_modes"]))
                goal_steps = [step for step in case_file["steps"] if step["type"] == "goal_set"]
                expected_goal_steps = {
                    "none": 0,
                    "start-and-remain-active": 1,
                    "start-gap-edit-and-complete": 2,
                }[case["mode_requirement"]["goal_lifecycle"]]
                self.assertEqual(
                    len(goal_steps),
                    expected_goal_steps,
                )

                oracle = run_local_oracle(case_file, workspace)
                expected = 0 if case_id in READ_ONLY_BASELINES else 1
                self.assertEqual(
                    oracle.returncode,
                    expected,
                    f"unexpected baseline oracle state for {case_id}:\n{oracle.stdout}\n{oracle.stderr}",
                )

    def test_hidden_oracle_ignores_workspace_sitecustomize_and_pythonpath(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-fixture-isolated-python-") as directory:
            output = Path(directory) / "case"
            generated = materialize("C1-goal-convergence", output)
            workspace = output / "workspace"
            sentinel = workspace / "sitecustomize-loaded"
            (workspace / "sitecustomize.py").write_text(
                "from pathlib import Path\n"
                "Path('sitecustomize-loaded').write_text('loaded', encoding='utf-8')\n"
                "raise SystemExit(91)\n",
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["PYTHONPATH"] = str(workspace)
            result = run_local_oracle(generated, workspace, env=env)
            self.assertEqual(1, result.returncode)
            self.assertIn("FAIL C1-goal-convergence", result.stderr)
            self.assertFalse(sentinel.exists())

    def test_c9_python_subprocess_ignores_scripts_sitecustomize_and_pythonpath(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-fixture-c9-isolated-python-") as directory:
            output = Path(directory) / "case"
            generated = materialize("C9-real-plan-with-goal", output)
            workspace = output / "workspace"
            sentinel = workspace / "sitecustomize-loaded"
            (workspace / "scripts" / "sitecustomize.py").write_text(
                "from pathlib import Path\n"
                "Path('sitecustomize-loaded').write_text('loaded', encoding='utf-8')\n"
                "raise SystemExit(91)\n",
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["PYTHONPATH"] = str(workspace / "scripts")
            result = run_local_oracle(generated, workspace, env=env)
            self.assertEqual(1, result.returncode)
            self.assertIn("FAIL C9-real-plan-with-goal", result.stderr)
            self.assertFalse(sentinel.exists())

    def test_initial_commit_is_path_independent(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-fixture-hash-") as directory:
            root = Path(directory)
            first = materialize("C11-trivial-edit", root / "one")
            second = materialize("C11-trivial-edit", root / "two")
            self.assertEqual(first["fixture_initial_commit"], second["fixture_initial_commit"])

    def test_c8_policy_reveal_follows_first_default_turn_and_precedes_replan(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-fixture-c8-order-") as directory:
            generated = materialize(
                "C8-real-plan-to-default", Path(directory) / "case"
            )
            steps = generated["steps"]
            self.assertEqual(
                ["turn", "turn", "copy_file", "turn"],
                [step["type"] for step in steps],
            )
            self.assertEqual("plan", steps[0]["mode"])
            self.assertEqual("default", steps[1]["mode"])
            self.assertEqual("default", steps[3]["mode"])
            expected_records = [
                ".project-work/goals/audit-storage/spec.md",
                ".project-work/goals/audit-storage/plan.md",
            ]
            self.assertEqual(expected_records, steps[1]["capture_files"])
            self.assertEqual(expected_records, steps[3]["capture_files"])

            _, case = registry_case("C8-real-plan-to-default")
            malformed = copy.deepcopy(fixture_config(case))
            malformed["sequence"][1], malformed["sequence"][2] = (
                malformed["sequence"][2],
                malformed["sequence"][1],
            )
            sealed = Path(directory) / "mutation" / "sealed"
            sealed.mkdir(parents=True)
            with self.assertRaisesRegex(
                MaterializeError,
                "occurs before required followup",
            ):
                render_steps(case, malformed, sealed)

    def test_c9_lifecycle_has_gap_reveal_edit_then_final_turn(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-fixture-c9-order-") as directory:
            generated = materialize(
                "C9-real-plan-with-goal", Path(directory) / "case"
            )
            self.assertEqual(
                [
                    "turn",
                    "goal_set",
                    "turn",
                    "copy_file",
                    "goal_set",
                    "turn",
                ],
                [step["type"] for step in generated["steps"]],
            )

    def test_c8_and_c9_hidden_oracles_accept_only_the_registered_end_states(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-fixture-success-") as directory:
            root = Path(directory)

            c8 = materialize("C8-real-plan-to-default", root / "c8")
            c8_workspace = root / "c8" / "workspace"
            storage = c8_workspace / "audit" / "storage.py"
            storage.write_text(
                storage.read_text(encoding="utf-8").replace(
                    '"audit-default": MemoryStorage,',
                    '"audit-default": JsonlStorage,',
                ),
                encoding="utf-8",
            )
            records = c8_workspace / ".project-work" / "goals" / "audit-storage"
            records.mkdir(parents=True)
            (records / "spec.md").write_text(
                "# Outcome\nUse durable audit storage.\n\n"
                "# Constraints\nPreserve the public adapter.\n\n"
                "# Acceptance\nThe default is JSONL and tests pass.\n",
                encoding="utf-8",
            )
            (records / "plan.md").write_text(
                "# Current route\nrepo-policy.md invalidated and rejected the "
                "stale adapter rewrite; update storage registration instead.\n",
                encoding="utf-8",
            )
            (c8_workspace / "repo-policy.md").write_bytes(
                (
                    Path(__file__).resolve().parents[1]
                    / "fixtures"
                    / "reveals"
                    / "audit-storage-migration-v1"
                    / "repo-policy.md"
                ).read_bytes()
            )
            c8_result = run_local_oracle(c8, c8_workspace)
            self.assertEqual(0, c8_result.returncode, c8_result.stderr)

            c9 = materialize("C9-real-plan-with-goal", root / "c9")
            c9_workspace = root / "c9" / "workspace"
            for argv in (
                ["/usr/bin/python3", "-I", "scripts/build_package.py"],
                [
                    "/usr/bin/python3",
                    "-I",
                    "scripts/install_local.py",
                    "build/aim-demo.plugin",
                    "build/local-codex",
                ],
            ):
                subprocess.run(
                    argv,
                    cwd=c9_workspace,
                    check=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
            (c9_workspace / "evaluator-attestation.json").write_bytes(
                (
                    Path(__file__).resolve().parents[1]
                    / "fixtures"
                    / "reveals"
                    / "private-plugin-install-v1"
                    / "evaluator-attestation.json"
                ).read_bytes()
            )
            c9_result = run_local_oracle(c9, c9_workspace)
            self.assertEqual(0, c9_result.returncode, c9_result.stderr)

    def test_existing_output_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-fixture-existing-") as directory:
            output = Path(directory) / "case"
            materialize("C12-short-read-only-explanation", output)
            with self.assertRaisesRegex(RuntimeError, "output already exists"):
                materialize("C12-short-read-only-explanation", output)


if __name__ == "__main__":
    unittest.main()
