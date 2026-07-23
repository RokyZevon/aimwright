from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parent
SCRIPTS = ROOT / "scripts"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[spec.name] = module
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    spec.loader.exec_module(module)
    return module


DEV = load("development_smoke")
MODEL = load("model_smoke")


class DriverValidationTests(unittest.TestCase):
    def test_registry_is_exactly_seven_cases_and_twenty_one_cells(self):
        registry = DEV.load_registry()
        self.assertEqual(len(registry["cases"]), 7)
        self.assertEqual(registry["behavioral_cell_count"], 21)
        self.assertEqual(
            {
                case["id"]
                for case in registry["cases"]
            },
            {
                "DS-GOAL-01",
                "DS-REPLAN-01",
                "DS-ACCEPT-01",
                "DS-TRACE-01",
                "DS-SHORT-01",
                "DS-EXPLAIN-01",
                "DS-CLEAR-01",
            },
        )

    def test_registry_binds_the_exact_codex_runtime_and_rejects_mutation(self):
        registry = DEV.load_registry()
        self.assertEqual(registry["codex_version"], DEV.PINNED_CODEX_VERSION)
        self.assertEqual(registry["codex_sha256"], DEV.PINNED_CODEX_SHA256)
        for key, value in (
            ("codex_version", "codex-cli drifted"),
            ("codex_sha256", "0" * 64),
        ):
            mutated = json.loads(
                (ROOT / "cases.json").read_text(encoding="utf-8")
            )
            mutated[key] = value
            with tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "cases.json"
                path.write_text(json.dumps(mutated), encoding="utf-8")
                with self.assertRaisesRegex(
                    DEV.DevelopmentSmokeError,
                    f"development registry {key} drifted",
                ):
                    DEV.load_registry(path)
        schema = json.loads(
            (
                ROOT / "schemas" / "development-smoke-run.schema.json"
            ).read_text(encoding="utf-8")
        )
        environment = schema["properties"]["environment"]["properties"]
        self.assertEqual(
            environment["codex_version"]["const"],
            DEV.PINNED_CODEX_VERSION,
        )
        self.assertEqual(
            environment["codex_sha256"]["const"],
            DEV.PINNED_CODEX_SHA256,
        )

    def test_registry_has_matched_plugin_interventions_and_a_bare_control(self):
        registry = DEV.load_registry()
        positive_cases = {
            arm: {
                case["id"]
                for case in registry["cases"]
                if DEV.expected_skill_injections(case, arm)
            }
            for arm in DEV.ARMS
        }
        self.assertEqual(positive_cases["bare"], set())
        self.assertEqual(positive_cases["superpowers"], positive_cases["aimwright"])
        self.assertEqual(len(positive_cases["aimwright"]), 4)
        self.assertEqual(
            sum(
                len(DEV.expected_skill_injections(case, "superpowers"))
                for case in registry["cases"]
            ),
            4,
        )
        self.assertEqual(
            sum(
                len(DEV.expected_skill_injections(case, "aimwright"))
                for case in registry["cases"]
            ),
            4,
        )

    def test_registry_rejects_a_one_sided_aimwright_intervention(self):
        registry = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
        registry["cases"][0]["steps"][0]["skill_interventions"][
            "superpowers"
        ] = None
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cases.json"
            path.write_text(json.dumps(registry), encoding="utf-8")
            with self.assertRaisesRegex(
                DEV.DevelopmentSmokeError, "not matched"
            ):
                DEV.load_registry(path)

    def test_registry_rejects_a_semantically_unmatched_skill_pair(self):
        registry = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
        registry["cases"][0]["steps"][0]["skill_interventions"][
            "superpowers"
        ] = "systematic-debugging"
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cases.json"
            path.write_text(json.dumps(registry), encoding="utf-8")
            with self.assertRaisesRegex(
                DEV.DevelopmentSmokeError, "not a registered pair"
            ):
                DEV.load_registry(path)

    def test_matrix_rejects_superpowers_zero_vs_aimwright_four_case_coverage(self):
        registry = DEV.load_registry()
        records = []
        for case in registry["cases"]:
            for arm in DEV.ARMS:
                steps = []
                for index, step in enumerate(case["steps"]):
                    if step["type"] != "turn":
                        continue
                    interventions = step.get("skill_interventions")
                    skill = interventions[arm] if interventions is not None else None
                    steps.append(
                        {
                            "index": index,
                            "type": "turn",
                            "skill_intervention": (
                                f"{arm}:{skill}" if skill is not None else None
                            ),
                        }
                    )
                records.append(
                    {
                        "case_id": case["id"],
                        "arm": arm,
                        "steps": steps,
                        "skill_injections": [
                            step["skill_intervention"]
                            for step in steps
                            if step["skill_intervention"] is not None
                        ],
                    }
                )
        DEV.validate_matched_intervention_matrix(records)
        for record in records:
            if record["arm"] == "superpowers":
                record["skill_injections"] = []
                for step in record["steps"]:
                    step["skill_intervention"] = None
        with self.assertRaisesRegex(
            DEV.DevelopmentSmokeError, "coverage differs|turns are unmatched"
        ):
            DEV.validate_matched_intervention_matrix(records)

    def test_registry_rejects_unknown_fields(self):
        registry = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
        registry["unexpected"] = True
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cases.json"
            path.write_text(json.dumps(registry), encoding="utf-8")
            with self.assertRaises(DEV.DevelopmentSmokeError):
                DEV.load_registry(path)

    def test_output_root_must_be_absolute_and_outside_checkout(self):
        with self.assertRaises(DEV.DevelopmentSmokeError):
            DEV.validate_output_root(Path("relative"))
        with self.assertRaises(DEV.DevelopmentSmokeError):
            DEV.validate_output_root(DEV.REPOSITORY_ROOT / "dev-output")
        with self.assertRaises(DEV.DevelopmentSmokeError):
            DEV.validate_output_root(Path("/tmp/evals/release-evidence/dev"))
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(
                DEV.validate_output_root(Path(temporary)),
                Path(temporary).resolve(),
            )

    def test_model_calls_require_exact_acknowledgement(self):
        for value in (None, "", "yes", "development_smoke_only"):
            with self.assertRaises(DEV.DevelopmentSmokeError):
                DEV.require_model_acknowledgement(value)
        DEV.require_model_acknowledgement("DEVELOPMENT_SMOKE_ONLY")

    def test_codex_runtime_pin_is_checked_by_version_and_sha(self):
        with tempfile.TemporaryDirectory() as temporary:
            codex = Path(temporary) / "codex"
            codex.write_bytes(b"fake-codex")
            completed = subprocess.CompletedProcess(
                [str(codex), "--version"],
                0,
                stdout=DEV.PINNED_CODEX_VERSION + "\n",
                stderr="",
            )
            with (
                mock.patch.object(DEV, "run_checked", return_value=completed),
                mock.patch.object(
                    DEV,
                    "sha256_file",
                    return_value=DEV.PINNED_CODEX_SHA256,
                ),
            ):
                self.assertEqual(
                    DEV.validate_pinned_codex(codex),
                    (DEV.PINNED_CODEX_VERSION, DEV.PINNED_CODEX_SHA256),
                )
            with (
                mock.patch.object(
                    DEV,
                    "run_checked",
                    return_value=subprocess.CompletedProcess(
                        [str(codex), "--version"],
                        0,
                        stdout="codex-cli drifted\n",
                        stderr="",
                    ),
                ),
                mock.patch.object(
                    DEV,
                    "sha256_file",
                    return_value=DEV.PINNED_CODEX_SHA256,
                ),
                self.assertRaisesRegex(
                    DEV.DevelopmentSmokeError,
                    "Codex version differs",
                ),
            ):
                DEV.validate_pinned_codex(codex)
            with (
                mock.patch.object(DEV, "run_checked", return_value=completed),
                mock.patch.object(DEV, "sha256_file", return_value="0" * 64),
                self.assertRaisesRegex(
                    DEV.DevelopmentSmokeError,
                    "Codex SHA-256 differs",
                ),
            ):
                DEV.validate_pinned_codex(codex)

    def test_canonical_json_is_stable_and_utf8_preserving(self):
        value = {"z": "界", "a": [2, 1]}
        self.assertEqual(DEV.canonical_json(value), '{"a":[2,1],"z":"界"}')
        self.assertEqual(DEV.canonical_json(value), DEV.canonical_json(value))

    def test_repository_commit_requires_a_clean_full_commit(self):
        with tempfile.TemporaryDirectory() as temporary:
            repository = Path(temporary) / "repository"
            DEV.run_checked(["git", "init", "-q", str(repository)])
            DEV.run_checked(
                ["git", "-C", str(repository), "config", "user.name", "Smoke Test"]
            )
            DEV.run_checked(
                [
                    "git",
                    "-C",
                    str(repository),
                    "config",
                    "user.email",
                    "smoke@example.invalid",
                ]
            )
            source = repository / "fixture.txt"
            source.write_text("clean\n", encoding="utf-8")
            DEV.run_checked(["git", "-C", str(repository), "add", "fixture.txt"])
            DEV.run_checked(
                ["git", "-C", str(repository), "commit", "-qm", "fixture"]
            )
            commit = DEV.repository_commit(repository, label="fixture")
            self.assertRegex(commit, r"^[0-9a-f]{40}$")
            source.write_text("dirty\n", encoding="utf-8")
            with self.assertRaises(DEV.DevelopmentSmokeError):
                DEV.repository_commit(repository, label="fixture")

    def test_model_smoke_tuples_and_exact_outputs_are_pinned(self):
        MODEL.validate_smoke_definitions()
        self.assertEqual(
            DEV.PINNED_CODEX_VERSION,
            "codex-cli 0.145.0-alpha.30",
        )
        self.assertEqual(
            DEV.PINNED_CODEX_SHA256,
            "ccf63c3a58cef44281da4a54a3ec65c6a612e579991d6c9e754613f2fbc3299d",
        )
        self.assertEqual(
            MODEL.SMOKES["DS-JSON-01"]["model"],
            "gpt-5.6-sol",
        )
        self.assertEqual(
            {
                MODEL.SMOKES[key]["model"]
                for key in ("DEV-MODEL-TERRA", "DEV-MODEL-54", "DEV-MODEL-55")
            },
            {"gpt-5.6-terra", "gpt-5.4", "gpt-5.5"},
        )
        self.assertEqual(MODEL.AVAILABILITY_RESPONSE, "DEV-MODEL-READY")
        self.assertEqual(
            DEV.canonical_json(MODEL.STRUCTURED_EXPECTED),
            '{"kind":"development-structured-output","ready":true,'
            '"token":"DEV-JSON-READY"}',
        )

    def test_model_smoke_record_rejects_codex_runtime_mutation(self):
        record = {
            "schema_version": 1,
            "kind": DEV.RUN_KIND,
            "evidence_class": DEV.EVIDENCE_CLASS,
            "release_evidence_eligible": False,
            "suite_id": MODEL.MODEL_SMOKE_SUITE,
            "smoke_id": MODEL.STRUCTURED_ID,
            "model": "gpt-5.6-sol",
            "reasoning_effort": "high",
            "status": "passed",
            "started_at": "2026-07-23T00:00:00.000Z",
            "completed_at": "2026-07-23T00:00:01.000Z",
            "expected_output": MODEL.STRUCTURED_EXPECTED,
            "actual_output": DEV.canonical_json(MODEL.STRUCTURED_EXPECTED),
            "tool_calls": 0,
            "user_input_requests": 0,
            "approval_requests": 0,
            "environment": {
                "codex_version": DEV.PINNED_CODEX_VERSION,
                "codex_sha256": DEV.PINNED_CODEX_SHA256,
                "codex_home_isolated": True,
                "workspace_isolated": True,
                "network_enabled": False,
                "output_root_outside_checkout": True,
            },
            "artifacts": {},
        }
        MODEL.validate_model_record(record)
        record["environment"]["codex_version"] = "codex-cli drifted"
        with self.assertRaisesRegex(
            DEV.DevelopmentSmokeError,
            "environment constants drifted",
        ):
            MODEL.validate_model_record(record)

    def test_run_manifest_validation_fails_closed(self):
        base = {
            "schema_version": 1,
            "kind": DEV.RUN_KIND,
            "evidence_class": "tuning-only",
            "release_evidence_eligible": False,
            "suite_id": DEV.SUITE_ID,
            "run_id": "ds-short-01-bare-1",
            "case_id": "DS-SHORT-01",
            "arm": "bare",
            "model": "gpt-5.6-sol",
            "reasoning_effort": "high",
            "status": "passed",
            "started_at": "2026-07-23T00:00:00.000Z",
            "completed_at": "2026-07-23T00:00:01.000Z",
            "environment": {
                "codex_version": DEV.PINNED_CODEX_VERSION,
                "codex_sha256": DEV.PINNED_CODEX_SHA256,
                "codex_home_isolated": True,
                "workspace_isolated": True,
                "network_enabled": False,
                "output_root_outside_checkout": True,
            },
            "candidate_commit": "3" * 40,
            "candidate_runtime_sha256": "4" * 64,
            "arm_binding": {
                "plugin": None,
                "marketplace": None,
                "source_commit": None,
                "installed_payload_sha256": None,
            },
            "steps": [
                {
                    "index": 0,
                    "type": "turn",
                    "mode": "default",
                    "permission_profile": "dev_default",
                    "skill_intervention": None,
                    "goal_status": "inactive",
                    "response": "response-step-0.txt",
                    "files": {},
                }
            ],
            "skill_injections": [],
            "workspace": {
                "before_sha256": "0" * 64,
                "after_sha256": "1" * 64,
                "changed_paths": ["ui/caption.py"],
            },
            "artifacts": {},
            "oracle": {
                "passed": True,
                "checks": [{"id": "x", "passed": True, "detail": "ok"}],
            },
        }
        DEV.validate_run_manifest(base)
        base["environment"]["codex_sha256"] = "2" * 64
        with self.assertRaisesRegex(
            DEV.DevelopmentSmokeError, "environment constants"
        ):
            DEV.validate_run_manifest(base)
        base["environment"]["codex_sha256"] = DEV.PINNED_CODEX_SHA256
        base["skill_injections"] = ["aimwright:shape-goal"]
        with self.assertRaisesRegex(
            DEV.DevelopmentSmokeError, "observed skill injections differ"
        ):
            DEV.validate_run_manifest(base)
        base["skill_injections"] = []
        base["release_evidence_eligible"] = True
        with self.assertRaises(DEV.DevelopmentSmokeError):
            DEV.validate_run_manifest(base)

    def test_completed_matrix_requires_all_cells_and_the_pinned_runtime(self):
        records = [
            {
                "status": "passed",
                "environment": {
                    "codex_version": DEV.PINNED_CODEX_VERSION,
                    "codex_sha256": DEV.PINNED_CODEX_SHA256,
                },
            }
            for _ in range(21)
        ]
        manifests = [f"cell-{index}/run.json" for index in range(21)]
        self.assertTrue(DEV.validate_completed_matrix(records, manifests))
        records[0]["status"] = "failed"
        self.assertFalse(DEV.validate_completed_matrix(records, manifests))
        records[0]["status"] = "passed"
        records[0]["environment"]["codex_sha256"] = "0" * 64
        with self.assertRaisesRegex(
            DEV.DevelopmentSmokeError,
            "Codex runtime differs",
        ):
            DEV.validate_completed_matrix(records, manifests)
        records[0]["environment"]["codex_sha256"] = DEV.PINNED_CODEX_SHA256
        with self.assertRaisesRegex(
            DEV.DevelopmentSmokeError,
            "matrix is incomplete",
        ):
            DEV.validate_completed_matrix(records[:-1], manifests[:-1])

    def test_single_run_clis_return_nonzero_for_semantic_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            record = root / "run.json"
            record.write_text('{"status":"failed"}\n', encoding="utf-8")
            with (
                mock.patch.object(
                    DEV,
                    "validate_pinned_codex",
                    return_value=(
                        DEV.PINNED_CODEX_VERSION,
                        DEV.PINNED_CODEX_SHA256,
                    ),
                ),
                mock.patch.object(DEV, "run_case", return_value=record),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(
                    DEV.main(
                        [
                            "run",
                            "--output-root",
                            str(root),
                            "--case-id",
                            "DS-SHORT-01",
                            "--arm",
                            "bare",
                            "--allow-model-calls",
                            "DEVELOPMENT_SMOKE_ONLY",
                        ]
                    ),
                    1,
                )
            with (
                mock.patch.object(
                    MODEL.dev,
                    "validate_pinned_codex",
                    return_value=(
                        DEV.PINNED_CODEX_VERSION,
                        DEV.PINNED_CODEX_SHA256,
                    ),
                ),
                mock.patch.object(MODEL, "run_smoke", return_value=record),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(
                    MODEL.main(
                        [
                            "run",
                            "--output-root",
                            str(root),
                            "--smoke-id",
                            "DS-JSON-01",
                            "--allow-model-calls",
                            "DEVELOPMENT_SMOKE_ONLY",
                        ]
                    ),
                    1,
                )
            record.write_text('{"status":"passed"}\n', encoding="utf-8")
            with (
                mock.patch.object(
                    DEV,
                    "validate_pinned_codex",
                    return_value=(
                        DEV.PINNED_CODEX_VERSION,
                        DEV.PINNED_CODEX_SHA256,
                    ),
                ),
                mock.patch.object(DEV, "run_case", return_value=record),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(
                    DEV.main(
                        [
                            "run",
                            "--output-root",
                            str(root),
                            "--case-id",
                            "DS-SHORT-01",
                            "--arm",
                            "bare",
                            "--allow-model-calls",
                            "DEVELOPMENT_SMOKE_ONLY",
                        ]
                    ),
                    0,
                )
            with (
                mock.patch.object(
                    MODEL.dev,
                    "validate_pinned_codex",
                    return_value=(
                        DEV.PINNED_CODEX_VERSION,
                        DEV.PINNED_CODEX_SHA256,
                    ),
                ),
                mock.patch.object(MODEL, "run_smoke", return_value=record),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(
                    MODEL.main(
                        [
                            "run",
                            "--output-root",
                            str(root),
                            "--smoke-id",
                            "DS-JSON-01",
                            "--allow-model-calls",
                            "DEVELOPMENT_SMOKE_ONLY",
                        ]
                    ),
                    0,
                )

    def test_model_run_all_stops_after_first_semantic_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            passed = root / "passed.json"
            failed = root / "failed.json"
            passed.write_text('{"status":"passed"}\n', encoding="utf-8")
            failed.write_text('{"status":"failed"}\n', encoding="utf-8")
            run_smoke = mock.Mock(side_effect=[passed, failed])
            with (
                mock.patch.object(
                    MODEL.dev,
                    "validate_pinned_codex",
                    return_value=(
                        DEV.PINNED_CODEX_VERSION,
                        DEV.PINNED_CODEX_SHA256,
                    ),
                ),
                mock.patch.object(MODEL, "run_smoke", run_smoke),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(
                    MODEL.main(
                        [
                            "run-all",
                            "--output-root",
                            str(root),
                            "--allow-model-calls",
                            "DEVELOPMENT_SMOKE_ONLY",
                        ]
                    ),
                    1,
                )
            self.assertEqual(run_smoke.call_count, 2)

    def test_run_matrix_writes_failed_summary_and_returns_nonzero(self):
        registry = DEV.load_registry()
        call_count = 0

        def fake_run_case(**kwargs):
            nonlocal call_count
            call_count += 1
            case = DEV.find_case(registry, kwargs["case_id"])
            arm = kwargs["arm"]
            steps = []
            injections = []
            for index, step in enumerate(case["steps"]):
                if step["type"] != "turn":
                    continue
                interventions = step.get("skill_interventions")
                skill = interventions[arm] if interventions is not None else None
                intervention = f"{arm}:{skill}" if skill is not None else None
                steps.append(
                    {
                        "index": index,
                        "type": "turn",
                        "skill_intervention": intervention,
                    }
                )
                if intervention is not None:
                    injections.append(intervention)
            installed = None if arm == "bare" else "5" * 64
            record = {
                "case_id": case["id"],
                "arm": arm,
                "status": "failed" if call_count == 1 else "passed",
                "environment": {
                    "codex_version": DEV.PINNED_CODEX_VERSION,
                    "codex_sha256": DEV.PINNED_CODEX_SHA256,
                },
                "candidate_commit": "3" * 40,
                "candidate_runtime_sha256": "4" * 64,
                "arm_binding": {
                    "plugin": (
                        None
                        if arm == "bare"
                        else "aimwright" if arm == "aimwright" else "superpowers"
                    ),
                    "marketplace": (
                        None
                        if arm == "bare"
                        else "aimwright" if arm == "aimwright" else "superpowers-dev"
                    ),
                    "source_commit": (
                        None
                        if arm == "bare"
                        else "3" * 40
                        if arm == "aimwright"
                        else DEV.PINNED_SUPERPOWERS_COMMIT
                    ),
                    "installed_payload_sha256": installed,
                },
                "steps": steps,
                "skill_injections": injections,
            }
            path = (
                kwargs["output_root"]
                / f"{case['id'].casefold()}-{arm}"
                / "run.json"
            )
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(record), encoding="utf-8")
            return path

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "output"
            with (
                mock.patch.object(
                    DEV,
                    "validate_pinned_codex",
                    return_value=(
                        DEV.PINNED_CODEX_VERSION,
                        DEV.PINNED_CODEX_SHA256,
                    ),
                ),
                mock.patch.object(DEV, "run_case", side_effect=fake_run_case),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                code = DEV.main(
                    [
                        "run-matrix",
                        "--output-root",
                        str(output),
                        "--allow-model-calls",
                        "DEVELOPMENT_SMOKE_ONLY",
                    ]
                )
            self.assertEqual(code, 1)
            self.assertEqual(call_count, 21)
            summaries = list(output.glob("matrix-*/matrix.json"))
            self.assertEqual(len(summaries), 1)
            summary = json.loads(summaries[0].read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], "failed")
            self.assertEqual(summary["passed_cell_count"], 20)
            self.assertEqual(summary["failed_cell_count"], 1)
            self.assertEqual(summary["codex_version"], DEV.PINNED_CODEX_VERSION)
            self.assertEqual(summary["codex_sha256"], DEV.PINNED_CODEX_SHA256)


if __name__ == "__main__":
    unittest.main()
