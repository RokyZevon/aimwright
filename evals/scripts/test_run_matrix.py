#!/usr/bin/env python3
"""Standard-library tests for the deterministic scored-matrix runner."""

from __future__ import annotations

import json
import io
import fcntl
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Sequence
from unittest.mock import patch

import freeze_evaluation as freeze
import run_matrix as matrix
import seed_ceremony
from test_freeze_evaluation import EvaluationFixture


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


class FakeProcesses:
    """Create driver-shaped artifacts without starting Codex."""

    def __init__(
        self, context: matrix.FrozenContext, driver_outcomes: Sequence[str]
    ) -> None:
        self.context = context
        self.driver_outcomes = list(driver_outcomes)
        self.driver_calls: list[tuple[str, int, str]] = []
        self.materialize_calls = 0

    @staticmethod
    def option(argv: Sequence[str], name: str) -> str:
        index = list(argv).index(name)
        return argv[index + 1]

    def __call__(
        self, argv: Sequence[str], stdout_path: Path, stderr_path: Path
    ) -> matrix.ProcessResult:
        stdout_path.parent.mkdir(parents=True, exist_ok=True)
        stdout_path.write_text("fake stdout\n", encoding="utf-8")
        stderr_path.write_text("fake stderr\n", encoding="utf-8")
        script = Path(argv[1]).name
        if script == "materialize_core_case.py":
            self.materialize_calls += 1
            output = Path(self.option(argv, "--output"))
            (output / "workspace").mkdir(parents=True)
            write_json(output / "case.json", {"steps": []})
            return matrix.ProcessResult(0)

        suite = "trigger" if script == "trigger_driver.py" else "core"
        order_index = int(self.option(argv, "--order-index"))
        arm = self.option(argv, "--arm")
        self.driver_calls.append((suite, order_index, arm))
        outcome = self.driver_outcomes.pop(0) if self.driver_outcomes else "interrupt"
        artifact_dir = Path(self.option(argv, "--artifact-dir"))
        artifact_dir.mkdir(parents=True, exist_ok=False)
        plan = next(
            plan
            for plan in matrix.make_plans(self.context, (suite,))
            if plan.order_index == order_index
        )

        if outcome not in {
            "interrupt",
            "trigger-contamination",
            "core-contamination",
            "success-no-marker",
        }:
            marker: dict[str, Any] = {
                "kind": "aimwright-model-exposure-v1",
                "schema_version": matrix.SCHEMA_VERSION,
                "model_turn_requested": True,
                "phase": "prompt-stdin" if suite == "trigger" else "turn-start",
                "run_id": plan.run_id,
                "order_index": plan.order_index,
                "case_id": plan.case_id,
                "arm": plan.arm,
                "replicate": plan.replicate,
                "matrix_attempt": int(artifact_dir.parent.name),
            }
            if suite == "core":
                marker["step"] = 0
            write_json(artifact_dir / matrix.MODEL_EXPOSURE_NAME, marker)

        if outcome == "interrupt":
            return matrix.ProcessResult(130, interrupted=True)
        if outcome == "post-exposure-interrupt":
            return matrix.ProcessResult(130, interrupted=True)
        if suite == "trigger":
            if outcome == "trigger-contamination":
                write_json(
                    artifact_dir / matrix.TRIGGER_CONTAMINATION_NAME,
                    {
                        "schema_version": matrix.SCHEMA_VERSION,
                        "driver_status": "invalid-contamination",
                        "failure_class": "trigger-harness-isolation",
                    },
                )
                return matrix.ProcessResult(2)
            record = self.trigger_record(
                plan,
                valid=outcome not in {"trigger-invalid", "trigger-post-turn-invalid"},
                turn_started=outcome == "trigger-post-turn-invalid",
            )
            if outcome == "manifest-mismatch":
                record["case_id"] = "wrong-case"
            write_json(artifact_dir / "trigger-run.json", record)
            if outcome in {"trigger-invalid", "trigger-post-turn-invalid"}:
                return matrix.ProcessResult(2)
            return matrix.ProcessResult(0)

        driver_status = {
            "core-contamination": "invalid-contamination",
            "core-post-turn-contamination": "invalid-contamination",
            "core-behavior-nonzero": "captured-with-behavior-violations",
            "core-behavior-captured": "captured-with-behavior-violations",
        }.get(outcome, "captured")
        core_contamination = outcome in {
            "core-contamination",
            "core-post-turn-contamination",
        }
        write_json(
            artifact_dir / "run.json",
            {
                "driver_status": driver_status,
                **(
                    {
                        "failure_phase": (
                            "post-model-exposure"
                            if outcome == "core-post-turn-contamination"
                            else "pre-model-exposure"
                        ),
                        "model_turn_requested":
                            outcome == "core-post-turn-contamination",
                    }
                    if core_contamination
                    else {}
                ),
            },
        )
        if outcome in {
            "core-contamination",
            "core-post-turn-contamination",
            "core-behavior-nonzero",
        }:
            return matrix.ProcessResult(2)
        record = self.core_record(plan)
        if outcome == "manifest-mismatch":
            record["case_id"] = "wrong-case"
        write_json(
            artifact_dir
            / f"{plan.case_id}--{plan.arm}--r{plan.replicate}.core-run.json",
            record,
        )
        return matrix.ProcessResult(0)

    def core_record(self, plan: matrix.CellPlan) -> dict[str, Any]:
        expected = plan.expected
        return {
            "freeze_id": expected["freeze_id"],
            "protocol_id": expected["protocol_id"],
            "suite_id": "aimwright-core-v1",
            "run_id": plan.run_id,
            "order_index": plan.order_index,
            "case_id": plan.case_id,
            "arm": plan.arm,
            "replicate": plan.replicate,
            "status": "captured",
            "environment": {
                "codex_version": expected["codex_version"],
                "codex_sha256": expected["codex_sha256"],
                "candidate_sha": expected["candidate_sha"],
                "candidate_payload_sha256": expected["candidate_payload_sha256"],
                "superpowers_commit": expected["superpowers_commit"],
            },
            "fixture": expected["fixture"],
            "artifacts": {},
        }

    def trigger_record(
        self,
        plan: matrix.CellPlan,
        *,
        valid: bool,
        turn_started: bool = False,
    ) -> dict[str, Any]:
        expected = plan.expected
        return {
            "freeze_id": expected["freeze_id"],
            "protocol_id": expected["protocol_id"],
            "suite_id": self.context.trigger_cases.get("suite_id"),
            "order_index": plan.order_index,
            "case_id": plan.case_id,
            "arm": plan.arm,
            "replicate": plan.replicate,
            "environment": {
                "codex_version": expected["codex_version"],
                "codex_binary_sha256": expected["codex_sha256"],
                "protocol_sha256": expected["protocol_sha256"],
                "arm_payload_ref": f"{plan.arm}@git:{expected['arm_commit']}",
                "arm_payload_sha256": expected["arm_payload_sha256"],
                "case_suite_sha256": expected["case_suite_sha256"],
                "workspace_fixture_sha256": expected["workspace_fixture_sha256"],
                "workspace_initial_commit": expected["workspace_initial_commit"],
                "harness_sha256": self.context.harness_fingerprint_sha256,
            },
            "process": {
                "exit_code": 0 if valid else 124,
                "stdout_has_turn_started": turn_started,
            },
            "scoring": {
                "run_valid": valid,
                "invalid_reason": None if valid else "Codex process timed out",
            },
        }


class FormalMatrixPathTests(unittest.TestCase):
    @staticmethod
    def equivalent_path(path: Path) -> Path:
        return path.parent / ".." / path.parent.name / path.name

    def test_formal_cli_rejects_every_alternate_matrix_root(self) -> None:
        canonical = {
            "candidate_repo": matrix.REPOSITORY_ROOT,
            "freeze_path": matrix.DEFAULT_FREEZE,
            "run_order_path": matrix.DEFAULT_RUN_ORDER,
            "results_root": matrix.DEFAULT_RESULTS,
            "execution_manifest_path": matrix.DEFAULT_EXECUTION_MANIFEST,
        }
        for field in canonical:
            mutated = dict(canonical)
            mutated[field] = Path("/private/tmp") / "alternate" / field
            with self.subTest(field=field), self.assertRaisesRegex(
                matrix.MatrixError, "module-canonical"
            ):
                matrix.require_canonical_matrix_paths(**mutated)

        with redirect_stderr(io.StringIO()):
            status = matrix.main([
                "run",
                "--candidate-repo", "/private/tmp/alternate",
            ])
        self.assertEqual(1, status)

    def test_formal_run_requires_all_and_protocol_fixed_attempts(self) -> None:
        context = type("Context", (), {
            "protocol": {
                "formal_execution": {
                    "matrix_suite": "all",
                    "matrix_max_attempts": 3,
                }
            }
        })()
        matrix.require_formal_matrix_policy(
            context, suite="all", max_attempts=3
        )
        for suite, attempts in (("core", 3), ("trigger", 3), ("all", 2), ("all", 4)):
            with self.subTest(suite=suite, attempts=attempts), self.assertRaises(
                matrix.MatrixError
            ):
                matrix.require_formal_matrix_policy(
                    context, suite=suite, max_attempts=attempts
                )

    def test_equivalent_default_paths_resolve_to_only_canonical_tree(self) -> None:
        equivalent = {
            "candidate_repo": self.equivalent_path(matrix.REPOSITORY_ROOT),
            "freeze_path": self.equivalent_path(matrix.DEFAULT_FREEZE),
            "run_order_path": self.equivalent_path(matrix.DEFAULT_RUN_ORDER),
            "results_root": self.equivalent_path(matrix.DEFAULT_RESULTS),
            "execution_manifest_path": self.equivalent_path(
                matrix.DEFAULT_EXECUTION_MANIFEST
            ),
        }
        matrix.require_canonical_matrix_paths(**equivalent)
        self.assertEqual(
            matrix.DEFAULT_RESULTS.resolve(),
            equivalent["results_root"].resolve(),
        )
        self.assertEqual(
            matrix.DEFAULT_EXECUTION_MANIFEST.resolve(),
            equivalent["execution_manifest_path"].resolve(),
        )

    def test_public_verify_api_rejects_noncanonical_read_root(self) -> None:
        with self.assertRaisesRegex(matrix.MatrixError, "module-canonical"):
            matrix.verify_execution_manifest(
                freeze_path=matrix.DEFAULT_FREEZE,
                run_order_path=matrix.DEFAULT_RUN_ORDER,
                candidate_repo=matrix.REPOSITORY_ROOT,
                results_root=Path("/private/tmp/copied-results"),
                manifest_path=matrix.DEFAULT_EXECUTION_MANIFEST,
            )


class RunMatrixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory(prefix="isolated-matrix-tests-")
        cls.fixture = EvaluationFixture(Path(cls.temporary.name))
        config = cls.fixture.config()
        frozen, order = freeze.build_artifacts(config)
        cls.freeze_path = cls.fixture.candidate / "evals/freeze.json"
        cls.order_path = cls.fixture.candidate / "evals/run-order.json"
        cls.freeze_path.write_bytes(freeze.rendered_json(frozen))
        cls.order_path.write_bytes(freeze.rendered_json(order))
        cls.context = matrix.load_frozen_context(
            freeze_path=cls.freeze_path,
            run_order_path=cls.order_path,
            candidate_repo=cls.fixture.candidate,
        )
        cls.auth = Path(cls.temporary.name) / "auth.json"
        write_json(cls.auth, {"token": "test-only"})
        cls.options = matrix.RuntimeOptions(
            candidate_repo=cls.fixture.candidate,
            superpowers_repo=cls.fixture.superpowers,
            codex=cls.fixture.codex,
            auth_file=cls.auth,
            python=Path("/usr/bin/python3"),
            turn_timeout=1.0,
            trigger_timeout=1.0,
            temp_root=Path(cls.temporary.name) / "fresh-fixtures",
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def results(self, name: str) -> Path:
        return Path(self.temporary.name) / "results" / name

    def test_context_rejects_noncanonical_order_and_ceremony_before_plans(self) -> None:
        ceremony_path = self.fixture.ceremony_path
        for path, label in (
            (self.order_path, "run order"),
            (ceremony_path, "seed ceremony"),
        ):
            with self.subTest(label=label):
                before = path.read_bytes()
                try:
                    path.write_bytes(before + b"\n")
                    with self.assertRaisesRegex(
                        matrix.MatrixError,
                        "canonical|ceremony",
                    ):
                        matrix.load_frozen_context(
                            freeze_path=self.freeze_path,
                            run_order_path=self.order_path,
                            candidate_repo=self.fixture.candidate,
                        )
                finally:
                    path.write_bytes(before)

    def test_context_rejects_valid_ceremony_with_substituted_context(self) -> None:
        ceremony_path = self.fixture.ceremony_path
        before = ceremony_path.read_bytes()
        record = seed_ceremony.load(ceremony_path)
        context = dict(record["context"])
        context["input_fingerprint_sha256"] = "0" * 64
        substituted = seed_ceremony.build_record(
            seed=bytes.fromhex(record["seed_hex"]),
            generated_at=record["generated_at"],
            context=context,
        )
        try:
            ceremony_path.write_bytes(seed_ceremony.rendered_json(substituted))
            with self.assertRaisesRegex(
                matrix.MatrixError,
                "context mismatch|frozen binding",
            ):
                matrix.load_frozen_context(
                    freeze_path=self.freeze_path,
                    run_order_path=self.order_path,
                    candidate_repo=self.fixture.candidate,
                )
        finally:
            ceremony_path.write_bytes(before)

    def progress(self, root: Path) -> dict[str, Any]:
        return json.loads((root / matrix.PROGRESS_NAME).read_text(encoding="utf-8"))

    def test_list_maps_all_216_frozen_cells_to_single_cell_drivers(self) -> None:
        plans = matrix.make_plans(self.context, matrix.SUITES)
        self.assertEqual(216, len(plans))
        self.assertEqual(108, sum(plan.suite == "core" for plan in plans))
        self.assertEqual(108, sum(plan.suite == "trigger" for plan in plans))
        for suite in matrix.SUITES:
            suite_plans = [plan for plan in plans if plan.suite == suite]
            self.assertEqual(list(range(1, 109)), [plan.order_index for plan in suite_plans])
            for plan in suite_plans:
                row = matrix.plan_listing(plan, self.context, self.options)
                argv = row["driver_argv"]
                self.assertEqual(str(plan.order_index), FakeProcesses.option(argv, "--order-index"))
                self.assertEqual(plan.arm, FakeProcesses.option(argv, "--arm"))
                self.assertEqual(str(plan.replicate), FakeProcesses.option(argv, "--replicate"))
                if suite == "core":
                    self.assertEqual(plan.run_id, FakeProcesses.option(argv, "--run-id"))
                else:
                    self.assertEqual(plan.case_id, FakeProcesses.option(argv, "--case-id"))
                    self.assertEqual(
                        plan.expected["arm_commit"],
                        FakeProcesses.option(argv, "--arm-commit"),
                    )

    def test_runner_canonicalizes_runtime_paths_before_command_projection(self) -> None:
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=self.results("canonical-runtime-paths"),
            process_runner=FakeProcesses(self.context, []),
        )
        self.assertEqual(self.options.candidate_repo.resolve(), runner.options.candidate_repo)
        self.assertEqual(self.options.codex.resolve(), runner.options.codex)
        self.assertEqual(self.options.auth_file.resolve(), runner.options.auth_file)
        self.assertEqual(self.options.python.resolve(), runner.options.python)
        self.assertEqual(self.options.temp_root.resolve(), runner.options.temp_root)

    def test_freeze_uses_closed_evidence_pipeline_allowlist(self) -> None:
        expected_results = matrix.EVALS_ROOT / "release-evidence" / "results"
        self.assertEqual(expected_results, matrix.DEFAULT_RESULTS)
        self.assertEqual(expected_results, freeze.DEFAULT_RESULTS)
        self.assertEqual(
            matrix.EVALS_ROOT / "release-evidence" / "execution-manifest.json",
            matrix.DEFAULT_EXECUTION_MANIFEST,
        )
        self.assertEqual(
            {
                "evals/scripts/evidence_pipeline.py",
                "evals/scripts/test_evidence_pipeline.py",
                "evals/scripts/blind_identity.py",
                "evals/scripts/test_blind_identity.py",
                "evals/scripts/test_aggregate_statistics.py",
                "evals/scripts/trigger_evidence.py",
                "evals/scripts/test_trigger_evidence.py",
                "evals/scripts/grader_driver.py",
                "evals/scripts/test_grader_driver.py",
                "evals/scripts/grader_roster.py",
                "evals/scripts/test_grader_roster.py",
                "evals/scripts/grader_canary.py",
                "evals/scripts/test_grader_canary.py",
                "evals/scripts/grading_control.py",
                "evals/scripts/grading_runner.py",
                "evals/scripts/test_grading_runner.py",
                "evals/scripts/oracle_executor.py",
                "evals/scripts/test_oracle_executor.py",
                "evals/schemas/capture-envelope.schema.json",
                "evals/schemas/oracle-record.schema.json",
                "evals/schemas/oracle-execution.schema.json",
                "evals/schemas/blind-bundle.schema.json",
                "evals/schemas/blind-mapping.schema.json",
                "evals/schemas/blind-identity-policy.schema.json",
                "evals/schemas/grader-record.schema.json",
                "evals/schemas/grader-execution.schema.json",
                "evals/schemas/grader-score-input.schema.json",
                "evals/schemas/grader-canary-manifest.schema.json",
                "evals/schemas/grading-resolution.schema.json",
                "evals/schemas/grading-runner-entry.schema.json",
                "evals/schemas/grading-exposure-marker.schema.json",
                "evals/schemas/grading-ledger-entry.schema.json",
                "evals/schemas/grading-run-manifest.schema.json",
                "evals/schemas/evidence-stage-manifest.schema.json",
                "evals/schemas/evidence-aggregate.schema.json",
                "evals/schemas/trigger-evidence-manifest.schema.json",
            },
            set(freeze.EVIDENCE_PIPELINE_FILES.values()),
        )
        for relative in (
            "evals/scripts/run_matrix.py",
            "evals/scripts/permission_profiles.py",
            "evals/scripts/privacy_projection.py",
            "evals/scripts/test_privacy_projection.py",
            "evals/rubric.md",
            "evals/amendments.md",
            "evals/evidence-chain.md",
            "evals/hard-gate-map.json",
            "evals/schemas/hard-gate-map.schema.json",
        ):
            self.assertIn(relative, freeze.HARNESS_FILES.values())

    def test_temp_root_cannot_overlap_candidate_or_fixture_trees(self) -> None:
        unsafe = matrix.RuntimeOptions(
            candidate_repo=self.options.candidate_repo,
            superpowers_repo=self.options.superpowers_repo,
            codex=self.options.codex,
            auth_file=self.options.auth_file,
            python=self.options.python,
            turn_timeout=self.options.turn_timeout,
            trigger_timeout=self.options.trigger_timeout,
            temp_root=self.fixture.candidate,
        )
        with self.assertRaisesRegex(matrix.MatrixError, "fresh-fixture temp root"):
            matrix.MatrixRunner(
                context=self.context,
                options=unsafe,
                results_root=self.results("unsafe-temp"),
                process_runner=FakeProcesses(self.context, []),
            )

    def test_broad_system_temp_root_is_rejected(self) -> None:
        unsafe = matrix.RuntimeOptions(
            candidate_repo=self.options.candidate_repo,
            superpowers_repo=self.options.superpowers_repo,
            codex=self.options.codex,
            auth_file=self.options.auth_file,
            python=self.options.python,
            turn_timeout=self.options.turn_timeout,
            trigger_timeout=self.options.trigger_timeout,
            temp_root=Path("/private/tmp/aimwright-eval"),
        )
        with self.assertRaisesRegex(matrix.MatrixError, "broad system temp roots"):
            matrix.MatrixRunner(
                context=self.context,
                options=unsafe,
                results_root=self.results("unsafe-system-temp"),
                process_runner=FakeProcesses(self.context, []),
            )

    def test_concurrent_runner_is_rejected_before_any_cell_starts(self) -> None:
        root = self.results("concurrent")
        root.mkdir(parents=True)
        lock_path = root / matrix.LOCK_NAME
        with lock_path.open("a+b") as held:
            fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fake = FakeProcesses(self.context, ["success"])
            runner = matrix.MatrixRunner(
                context=self.context,
                options=self.options,
                results_root=root,
                process_runner=fake,
            )
            with self.assertRaisesRegex(matrix.MatrixError, "concurrency is forbidden"):
                runner.run(("trigger",))
            self.assertEqual([], fake.driver_calls)

    def test_trigger_post_launch_invalid_is_never_retried(self) -> None:
        fake = FakeProcesses(
            self.context, ["trigger-invalid", "success"]
        )
        root = self.results("trigger-post-launch-no-retry")
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            max_attempts=3,
            process_runner=fake,
        )
        self.assertEqual(1, runner.run(("trigger",)))
        self.assertEqual([1], [call[1] for call in fake.driver_calls])
        first = self.progress(root)["cells"][108]
        self.assertEqual("blocked", first["state"])
        self.assertEqual("fatal", first["attempts"][0]["status"])
        self.assertIn("model-exposure boundary", first["attempts"][0]["reason"])

    def test_trigger_post_turn_failure_is_never_retried(self) -> None:
        fake = FakeProcesses(
            self.context, ["trigger-post-turn-invalid", "success"]
        )
        root = self.results("trigger-post-turn-no-retry")
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            max_attempts=3,
            process_runner=fake,
        )
        self.assertEqual(1, runner.run(("trigger",)))
        self.assertEqual([1], [call[1] for call in fake.driver_calls])
        first = self.progress(root)["cells"][108]
        self.assertEqual("blocked", first["state"])
        self.assertEqual("fatal", first["attempts"][0]["status"])
        self.assertIn("model-exposure boundary", first["attempts"][0]["reason"])

    def test_trigger_harness_contamination_retries_only_exact_marker(self) -> None:
        fake = FakeProcesses(
            self.context, ["trigger-contamination", "success", "interrupt"]
        )
        root = self.results("trigger-contamination-retry")
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            max_attempts=3,
            process_runner=fake,
        )
        self.assertEqual(130, runner.run(("trigger",)))
        self.assertEqual([1, 1, 2], [call[1] for call in fake.driver_calls])
        trigger = [
            cell for cell in self.progress(root)["cells"] if cell["suite"] == "trigger"
        ]
        self.assertEqual(
            ["retryable-invalid", "success"],
            [attempt["status"] for attempt in trigger[0]["attempts"]],
        )
        self.assertEqual("succeeded", trigger[0]["state"])

    def test_trigger_malformed_contamination_marker_is_fatal(self) -> None:
        fake = FakeProcesses(self.context, ["trigger-contamination"])
        root = self.results("trigger-malformed-contamination")
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            process_runner=fake,
        )

        original_call = fake.__call__

        def malformed(argv: Sequence[str], stdout: Path, stderr: Path) -> matrix.ProcessResult:
            result = original_call(argv, stdout, stderr)
            artifact_dir = Path(FakeProcesses.option(argv, "--artifact-dir"))
            marker = json.loads(
                (artifact_dir / matrix.TRIGGER_CONTAMINATION_NAME).read_text(
                    encoding="utf-8"
                )
            )
            marker["unexpected"] = True
            write_json(artifact_dir / matrix.TRIGGER_CONTAMINATION_NAME, marker)
            return result

        runner.process_runner = malformed
        self.assertEqual(1, runner.run(("trigger",)))
        first = self.progress(root)["cells"][108]
        self.assertEqual("fatal", first["attempts"][0]["status"])

    def test_attempt_reason_is_projected_before_manifest_and_progress(self) -> None:
        root = self.results("projected-reason")
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            process_runner=FakeProcesses(self.context, []),
        )
        plan = runner.ordered_plans["trigger"][0]
        attempt_dir = runner._attempt_dir(plan, 1)
        attempt_dir.mkdir(parents=True)
        raw_reason = f"failed while reading {runner.options.temp_root}/private-input"
        outcome = runner._privacy_safe_outcome(
            matrix.AttemptOutcome(
                status="fatal",
                reason=raw_reason,
                stage="driver",
                exit_code=1,
                interrupted=False,
                structured_manifest=None,
            ),
            attempt_dir=attempt_dir,
        )
        self.assertNotIn(str(runner.options.temp_root), outcome.reason)
        self.assertIn(matrix.evidence_privacy.SYNTHETIC_ROOT, outcome.reason)
        manifest_path, _ = matrix.write_attempt_manifest(
            attempt_dir=attempt_dir,
            plan=plan,
            context=self.context,
            attempt_number=1,
            outcome=outcome,
        )
        progress = runner._new_progress()
        progress["cells"][0]["attempts"] = [{"reason": outcome.reason}]
        runner._save_progress(progress)
        for path in (manifest_path, runner.progress_path):
            content = path.read_bytes()
            self.assertNotIn(str(runner.options.temp_root).encode(), content)
            matrix.evidence_privacy.assert_no_sensitive_content(content)

    def test_partial_privacy_projection_is_journaled_and_forced_to_retry(self) -> None:
        root = self.results("privacy-transaction-crash")
        initial_fake = FakeProcesses(self.context, ["success"])

        def path_emitting_process(
            argv: Sequence[str], stdout: Path, stderr: Path
        ) -> matrix.ProcessResult:
            result = initial_fake(argv, stdout, stderr)
            local_path = str(self.context.candidate_repo)
            stdout.write_text(local_path + "\n", encoding="utf-8")
            stderr.write_text(local_path + "\n", encoding="utf-8")
            artifact_dir = Path(FakeProcesses.option(argv, "--artifact-dir"))
            (artifact_dir / "legitimate.privacy.tmp").write_text(
                local_path + "\n", encoding="utf-8"
            )
            return result

        first = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            process_runner=path_emitting_process,
        )
        real_replace = matrix.atomic_replace_bytes
        replacements = 0

        def crash_after_first_replacement(path: Path, content: bytes) -> None:
            nonlocal replacements
            pending_path = next(
                parent / matrix.ATTEMPT_PRIVACY_PENDING_NAME
                for parent in path.parents
                if (parent / matrix.ATTEMPT_PRIVACY_PENDING_NAME).exists()
            )
            self.assertTrue(pending_path.is_file())
            journal = json.loads(pending_path.read_text(encoding="utf-8"))
            self.assertEqual("aimwright-attempt-privacy-pending-v1", journal["kind"])
            self.assertGreater(len(journal["files"]), 1)
            changed = path.read_bytes() != content
            real_replace(path, content)
            if changed:
                replacements += 1
            if changed and replacements == 1:
                raise OSError("simulated crash after first projected file")

        with patch.object(
            matrix, "atomic_replace_bytes", side_effect=crash_after_first_replacement
        ):
            with self.assertRaisesRegex(
                matrix.MatrixError, "cannot privacy-project attempt artifact"
            ):
                first.run(("trigger",))

        first_plan = matrix.make_plans(self.context, ("trigger",))[0]
        first_attempt = first._attempt_dir(first_plan, 1)
        pending_path = first_attempt / matrix.ATTEMPT_PRIVACY_PENDING_NAME
        self.assertTrue(pending_path.is_file())
        pending_before_resume = json.loads(pending_path.read_text(encoding="utf-8"))
        meaningful = [
            (relative, record)
            for relative, record in pending_before_resume["files"].items()
            if record["executed_sha256"] != record["projected_sha256"]
        ]
        self.assertGreaterEqual(len(meaningful), 2)
        current_hashes = {
            matrix.sha256_file(first_attempt.joinpath(*Path(relative).parts))
            for relative, _ in meaningful
        }
        self.assertTrue(
            any(record["projected_sha256"] in current_hashes for _, record in meaningful)
        )
        self.assertTrue(
            any(record["executed_sha256"] in current_hashes for _, record in meaningful)
        )
        self.assertFalse(
            (first_attempt / matrix.ATTEMPT_PRIVACY_MANIFEST_NAME).exists()
        )
        matrix.evidence_privacy.assert_no_sensitive_content(pending_path.read_bytes())
        self.assertEqual("running", self.progress(root)["cells"][108]["state"])

        resumed_fake = FakeProcesses(self.context, ["success", "interrupt"])
        resumed = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            process_runner=resumed_fake,
        )
        self.assertEqual(130, resumed.run(("trigger",)))
        trigger = [
            cell for cell in self.progress(root)["cells"] if cell["suite"] == "trigger"
        ]
        self.assertEqual(
            ["success"],
            [attempt["status"] for attempt in trigger[0]["attempts"]],
        )
        self.assertEqual(1, trigger[0]["success_attempt"])
        self.assertFalse(pending_path.exists())
        self.assertTrue(
            (first_attempt / matrix.ATTEMPT_PRIVACY_MANIFEST_NAME).is_file()
        )
        self.assertFalse(
            (first_attempt / matrix.ATTEMPT_PRIVACY_ABORTED_NAME).exists()
        )
        final_projection = json.loads(
            (
                first_attempt / matrix.ATTEMPT_PRIVACY_MANIFEST_NAME
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(
            pending_before_resume["files"], final_projection["files"]
        )
        legitimate_relative = "artifacts/legitimate.privacy.tmp"
        self.assertIn(legitimate_relative, final_projection["files"])
        self.assertTrue(
            first_attempt.joinpath(*Path(legitimate_relative).parts).is_file()
        )
        for relative, record in final_projection["files"].items():
            retained = first_attempt.joinpath(*Path(relative).parts)
            self.assertEqual(record["projected_sha256"], matrix.sha256_file(retained))
            self.assertEqual(record["projected_bytes"], retained.stat().st_size)
        matrix.validate_attempt_privacy(first_attempt)

    def test_retry_limit_stops_without_advancing_or_scoring_invalid_attempts(self) -> None:
        fake = FakeProcesses(
            self.context,
            ["trigger-contamination", "trigger-contamination", "trigger-contamination"],
        )
        root = self.results("retry-exhausted")
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            max_attempts=3,
            process_runner=fake,
        )
        self.assertEqual(2, runner.run(("trigger",)))
        self.assertEqual([1, 1, 1], [call[1] for call in fake.driver_calls])
        trigger = [
            cell for cell in self.progress(root)["cells"] if cell["suite"] == "trigger"
        ]
        self.assertEqual("exhausted", trigger[0]["state"])
        self.assertIsNone(trigger[0]["success_attempt"])
        self.assertEqual([], trigger[1]["attempts"])

    def test_core_retries_only_explicit_invalid_contamination(self) -> None:
        fake = FakeProcesses(
            self.context, ["core-contamination", "success", "interrupt"]
        )
        root = self.results("core-retry")
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            max_attempts=3,
            process_runner=fake,
        )
        self.assertEqual(130, runner.run(("core",)))
        self.assertEqual([1, 1, 2], [call[1] for call in fake.driver_calls])
        self.assertEqual(3, fake.materialize_calls)

    def test_core_post_turn_contamination_is_never_retried(self) -> None:
        fake = FakeProcesses(
            self.context, ["core-post-turn-contamination", "success"]
        )
        root = self.results("core-post-turn-no-retry")
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            max_attempts=3,
            process_runner=fake,
        )
        self.assertEqual(1, runner.run(("core",)))
        self.assertEqual([1], [call[1] for call in fake.driver_calls])
        first = next(
            cell
            for cell in self.progress(root)["cells"]
            if cell["suite"] == "core" and cell["order_index"] == 1
        )
        self.assertEqual("blocked", first["state"])
        self.assertEqual("fatal", first["attempts"][0]["status"])
        self.assertIn("model-exposure boundary", first["attempts"][0]["reason"])

    def test_nonzero_behavior_status_is_fatal_and_never_retried(self) -> None:
        fake = FakeProcesses(self.context, ["core-behavior-nonzero", "success"])
        root = self.results("behavior-not-washed")
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            max_attempts=3,
            process_runner=fake,
        )
        self.assertEqual(1, runner.run(("core",)))
        self.assertEqual([1], [call[1] for call in fake.driver_calls])
        first = next(
            cell
            for cell in self.progress(root)["cells"]
            if cell["suite"] == "core" and cell["order_index"] == 1
        )
        self.assertEqual("blocked", first["state"])
        self.assertEqual("fatal", first["attempts"][0]["status"])

    def test_exit_zero_behavior_violation_is_captured_once(self) -> None:
        fake = FakeProcesses(self.context, ["core-behavior-captured", "interrupt"])
        root = self.results("behavior-captured")
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            max_attempts=3,
            process_runner=fake,
        )
        self.assertEqual(130, runner.run(("core",)))
        self.assertEqual([1, 2], [call[1] for call in fake.driver_calls])
        first = next(
            cell
            for cell in self.progress(root)["cells"]
            if cell["suite"] == "core" and cell["order_index"] == 1
        )
        self.assertEqual("succeeded", first["state"])
        self.assertEqual(1, len(first["attempts"]))

    def test_exit_zero_with_mismatched_manifest_is_fatal(self) -> None:
        fake = FakeProcesses(self.context, ["manifest-mismatch", "success"])
        root = self.results("mismatch")
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            max_attempts=3,
            process_runner=fake,
        )
        self.assertEqual(1, runner.run(("trigger",)))
        self.assertEqual(1, len(fake.driver_calls))

    def test_resume_refuses_damaged_success_artifact(self) -> None:
        root = self.results("damaged")
        first_fake = FakeProcesses(self.context, ["success", "interrupt"])
        first = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            process_runner=first_fake,
        )
        self.assertEqual(130, first.run(("trigger",)))
        first_plan = matrix.make_plans(self.context, ("trigger",))[0]
        stdout = (
            root
            / "trigger"
            / matrix.cell_directory_name(first_plan)
            / "attempts/001/driver.stdout"
        )
        stdout.write_text(stdout.read_text(encoding="utf-8") + "tampered\n", encoding="utf-8")
        resumed = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            process_runner=FakeProcesses(self.context, ["success"]),
        )
        with self.assertRaisesRegex(matrix.MatrixError, "privacy hash/size drifted"):
            resumed.run(("trigger",))

    def test_resume_refuses_reordered_progress_cells(self) -> None:
        root = self.results("reordered-progress")
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            process_runner=FakeProcesses(self.context, []),
        )
        progress, _ = runner._load_or_create_progress()
        progress["cells"][0], progress["cells"][1] = (
            progress["cells"][1],
            progress["cells"][0],
        )
        matrix.atomic_write_json(root / matrix.PROGRESS_NAME, progress)
        with self.assertRaisesRegex(matrix.MatrixError, "reordered"):
            runner.run(("core",))

    def test_interrupted_attempt_is_preserved_and_resume_uses_fresh_attempt(self) -> None:
        root = self.results("interrupt-resume")
        interrupted = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            process_runner=FakeProcesses(self.context, ["interrupt"]),
        )
        self.assertEqual(130, interrupted.run(("trigger",)))
        resumed_fake = FakeProcesses(self.context, ["success", "interrupt"])
        resumed = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            process_runner=resumed_fake,
        )
        self.assertEqual(130, resumed.run(("trigger",)))
        trigger = [
            cell for cell in self.progress(root)["cells"] if cell["suite"] == "trigger"
        ]
        self.assertEqual(
            ["interrupted", "success"],
            [attempt["status"] for attempt in trigger[0]["attempts"]],
        )
        self.assertEqual([1, 2], [call[1] for call in resumed_fake.driver_calls])

    def test_interruption_after_model_exposure_consumes_cell_without_retry(self) -> None:
        root = self.results("post-exposure-interrupt")
        fake = FakeProcesses(
            self.context, ["post-exposure-interrupt", "success"]
        )
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            max_attempts=3,
            process_runner=fake,
        )
        self.assertEqual(1, runner.run(("trigger",)))
        self.assertEqual(1, len(fake.driver_calls))
        first = self.progress(root)["cells"][108]
        self.assertEqual("blocked", first["state"])
        self.assertEqual("fatal", first["attempts"][0]["status"])
        self.assertTrue(
            json.loads(
                (
                    root
                    / first["attempts"][0]["path"]
                    / matrix.ATTEMPT_MANIFEST_NAME
                ).read_text(encoding="utf-8")
            )["interrupted"]
        )

    def test_exit_zero_without_exposure_marker_is_fatal(self) -> None:
        root = self.results("success-without-exposure")
        fake = FakeProcesses(self.context, ["success-no-marker", "success"])
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            max_attempts=3,
            process_runner=fake,
        )
        self.assertEqual(1, runner.run(("trigger",)))
        self.assertEqual(1, len(fake.driver_calls))
        first = self.progress(root)["cells"][108]
        self.assertEqual("fatal", first["attempts"][0]["status"])
        self.assertIn("without a durable", first["attempts"][0]["reason"])

    def test_resume_adopts_orphan_directory_created_before_progress_replace(self) -> None:
        root = self.results("orphan-resume")
        bootstrap = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            process_runner=FakeProcesses(self.context, []),
        )
        bootstrap._load_or_create_progress()
        first_plan = matrix.make_plans(self.context, ("trigger",))[0]
        bootstrap._attempt_dir(first_plan, 1).mkdir(parents=True)

        resumed_fake = FakeProcesses(self.context, ["success", "interrupt"])
        resumed = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            process_runner=resumed_fake,
        )
        self.assertEqual(130, resumed.run(("trigger",)))
        trigger = [
            cell for cell in self.progress(root)["cells"] if cell["suite"] == "trigger"
        ]
        self.assertEqual(
            ["interrupted", "success"],
            [attempt["status"] for attempt in trigger[0]["attempts"]],
        )

    def test_resume_marks_orphan_after_model_exposure_as_consumed(self) -> None:
        root = self.results("orphan-post-exposure")
        bootstrap = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            process_runner=FakeProcesses(self.context, []),
        )
        bootstrap._load_or_create_progress()
        plan = matrix.make_plans(self.context, ("trigger",))[0]
        attempt_dir = bootstrap._attempt_dir(plan, 1)
        artifact_dir = attempt_dir / "artifacts"
        artifact_dir.mkdir(parents=True)
        write_json(
            artifact_dir / matrix.MODEL_EXPOSURE_NAME,
            {
                "kind": "aimwright-model-exposure-v1",
                "schema_version": matrix.SCHEMA_VERSION,
                "model_turn_requested": True,
                "phase": "prompt-stdin",
                "run_id": plan.run_id,
                "order_index": plan.order_index,
                "case_id": plan.case_id,
                "arm": plan.arm,
                "replicate": plan.replicate,
                "matrix_attempt": 1,
            },
        )
        fake = FakeProcesses(self.context, ["success"])
        resumed = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            process_runner=fake,
        )
        self.assertEqual(1, resumed.run(("trigger",)))
        self.assertEqual([], fake.driver_calls)
        first = self.progress(root)["cells"][108]
        self.assertEqual("blocked", first["state"])
        self.assertEqual("fatal", first["attempts"][0]["status"])
        self.assertIn("cell is consumed", first["attempts"][0]["reason"])

    def test_execution_seal_covers_invalid_history_and_detects_deletion(self) -> None:
        root = self.results("execution-seal")
        seal = root / "execution-manifest.json"
        outcomes = ["success"] * 108
        outcomes.extend(["trigger-contamination", "success"])
        outcomes.extend(["success"] * 107)
        fake = FakeProcesses(self.context, outcomes)
        runner = matrix.MatrixRunner(
            context=self.context,
            options=self.options,
            results_root=root,
            execution_manifest_path=seal,
            max_attempts=3,
            process_runner=fake,
        )
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(0, runner.run(matrix.SUITES))
        sealed = json.loads(seal.read_text(encoding="utf-8"))
        self.assertEqual(216, len(sealed["cells"]))
        self.assertEqual(216, sealed["matrices"]["total_cells"])
        self.assertRegex(sealed["sealed_at"], r"^\d{4}-\d{2}-\d{2}T.*Z$")
        first_trigger = sealed["cells"][108]
        self.assertEqual(["retryable-invalid", "success"], [
            attempt["status"] for attempt in first_trigger["attempts"]
        ])
        self.assertEqual(2, first_trigger["success_attempt"])

        def tree_state() -> dict[str, tuple[str, int, int]]:
            return {
                path.relative_to(root).as_posix(): (
                    matrix.sha256_file(path),
                    path.stat().st_size,
                    path.stat().st_mtime_ns,
                )
                for path in root.rglob("*")
                if path.is_file()
            }

        before = tree_state()
        hidden_codex = self.fixture.codex.with_suffix(".unavailable")
        hidden_auth = self.auth.with_suffix(".unavailable")
        self.fixture.codex.rename(hidden_codex)
        self.auth.rename(hidden_auth)
        try:
            verified = matrix._verify_execution_manifest_at_paths(
                freeze_path=self.freeze_path,
                run_order_path=self.order_path,
                candidate_repo=self.fixture.candidate,
                results_root=root,
                manifest_path=seal,
            )
        finally:
            hidden_codex.rename(self.fixture.codex)
            hidden_auth.rename(self.auth)
        self.assertEqual(sealed["execution_root_sha256"], verified["execution_root_sha256"])
        self.assertEqual(before, tree_state())

        original_seal = seal.read_bytes()
        tampered_seal = json.loads(original_seal)
        tampered_seal["sealed_at"] = "not-a-timestamp"
        write_json(seal, tampered_seal)
        try:
            with self.assertRaisesRegex(matrix.MatrixError, "sealed_at"):
                matrix._verify_execution_manifest_at_paths(
                    freeze_path=self.freeze_path,
                    run_order_path=self.order_path,
                    candidate_repo=self.fixture.candidate,
                    results_root=root,
                    manifest_path=seal,
                )
        finally:
            seal.write_bytes(original_seal)

        tampered_seal = json.loads(original_seal)
        tampered_seal["sealed_at"] = "2000-01-01T00:00:00Z"
        write_json(seal, tampered_seal)
        try:
            with self.assertRaisesRegex(matrix.MatrixError, "differs"):
                matrix._verify_execution_manifest_at_paths(
                    freeze_path=self.freeze_path,
                    run_order_path=self.order_path,
                    candidate_repo=self.fixture.candidate,
                    results_root=root,
                    manifest_path=seal,
                )
        finally:
            seal.write_bytes(original_seal)

        progress_path = root / matrix.PROGRESS_NAME
        original_progress = progress_path.read_bytes()
        first_core_plan = matrix.make_plans(self.context, ("core",))[0]
        appended_dir = runner._attempt_dir(first_core_plan, 2)
        appended_dir.mkdir(parents=True)
        (appended_dir / "driver.stderr").write_text(
            "post-success attempt\n", encoding="utf-8"
        )
        appended_outcome = matrix.AttemptOutcome(
            status="fatal",
            reason="post-success attempt",
            stage="driver",
            exit_code=1,
            interrupted=False,
            structured_manifest=None,
        )
        appended_manifest, appended_hash = matrix.write_attempt_manifest(
            attempt_dir=appended_dir,
            plan=first_core_plan,
            context=self.context,
            attempt_number=2,
            outcome=appended_outcome,
        )
        mutated_progress = json.loads(original_progress)
        first_core_progress = next(
            cell
            for cell in mutated_progress["cells"]
            if cell["run_id"] == first_core_plan.run_id
        )
        first_core_progress["attempts"].append(
            {
                "attempt": 2,
                "path": appended_dir.relative_to(runner.results_root).as_posix(),
                "status": appended_outcome.status,
                "attempt_manifest": appended_manifest.relative_to(
                    runner.results_root
                ).as_posix(),
                "attempt_manifest_sha256": appended_hash,
                "exit_code": appended_outcome.exit_code,
                "reason": appended_outcome.reason,
            }
        )
        write_json(progress_path, mutated_progress)
        try:
            with self.assertRaisesRegex(matrix.MatrixError, "attempts after success"):
                matrix._verify_execution_manifest_at_paths(
                    freeze_path=self.freeze_path,
                    run_order_path=self.order_path,
                    candidate_repo=self.fixture.candidate,
                    results_root=root,
                    manifest_path=seal,
                )
        finally:
            shutil.rmtree(appended_dir)
            progress_path.write_bytes(original_progress)

        invalid_stdout = root / first_trigger["attempts"][0]["path"] / "driver.stdout"
        invalid_stdout.unlink()
        with self.assertRaisesRegex(
            matrix.MatrixError, "privacy projection file set drifted"
        ):
            matrix._verify_execution_manifest_at_paths(
                freeze_path=self.freeze_path,
                run_order_path=self.order_path,
                candidate_repo=self.fixture.candidate,
                results_root=root,
                manifest_path=seal,
            )


if __name__ == "__main__":
    unittest.main()
