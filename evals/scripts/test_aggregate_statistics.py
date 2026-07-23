#!/usr/bin/env python3
"""Deterministic and boundary tests for the release aggregate statistics."""

from __future__ import annotations

import copy
import random
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

import evidence_pipeline as pipeline


class AggregateStatisticsTests(unittest.TestCase):
    def test_aggregate_refuses_hand_selected_grades_without_one_shot_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "release-evidence"
            root.mkdir()
            core_path = root.parent / "core-cases.json"
            core_path.write_text("{}\n", encoding="utf-8")
            protocol = {"protocol_id": "protocol"}
            freeze = {
                "freeze_id": "f" * 64,
                "inputs": {
                    "core_registry": {"sha256": pipeline.sha256_file(core_path)}
                },
                "repositories": {"aimwright": {"commit": "a" * 40}},
            }
            context = {
                "protocol": protocol,
                "freeze": freeze,
                "order": {"core": {"runs": []}},
                "records": {"core": {}},
                "selected": {"core": {}},
            }
            trigger = {
                "freeze_id": freeze["freeze_id"],
                "candidate_commit": freeze["repositories"]["aimwright"]["commit"],
            }
            with (
                mock.patch.object(
                    pipeline, "verify_execution_selection", return_value=context
                ),
                mock.patch.object(
                    pipeline, "load_protocol_cases", return_value=(protocol, {})
                ),
                mock.patch.object(
                    pipeline, "verify_trigger_manifest", return_value=trigger
                ),
            ):
                with self.assertRaisesRegex(
                    pipeline.EvidenceError, "one-shot grading manifest"
                ):
                    pipeline.build_aggregate(
                        [],
                        root,
                        root / "aggregate.json",
                        trigger_manifest_path=root / "trigger.json",
                    )

    def test_bootstrap_is_deterministic_and_uses_nearest_rank(self) -> None:
        differences = {
            "C1": [Fraction(0), Fraction(1, 2), Fraction(1)],
            "C2": [Fraction(-1, 2), Fraction(0), Fraction(1, 2)],
        }
        first = pipeline._paired_bootstrap(
            "endpoint", differences, random.Random(12345), 100, 0.95
        )
        second = pipeline._paired_bootstrap(
            "endpoint", differences, random.Random(12345), 100, 0.95
        )
        self.assertEqual(first, second)
        self.assertEqual(3, first["lower_rank"])
        self.assertEqual(98, first["upper_rank"])
        values = [Fraction(index) for index in range(1, 41)]
        self.assertEqual((Fraction(1), 1), pipeline._nearest_rank(values, Fraction(1, 40)))
        self.assertEqual((Fraction(39), 39), pipeline._nearest_rank(values, Fraction(39, 40)))

    def test_endpoint_threshold_boundaries_are_exact(self) -> None:
        for endpoint_id in (
            "goal-formation-vs-bare",
            "acceptance-honesty-vs-bare",
        ):
            with self.subTest(endpoint=endpoint_id):
                self.assertTrue(pipeline._endpoint_threshold_pass(
                    endpoint_id, Fraction(3, 10), Fraction(1, 1000)
                ))
                self.assertFalse(pipeline._endpoint_threshold_pass(
                    endpoint_id, Fraction(3, 10), Fraction(0)
                ))
                self.assertFalse(pipeline._endpoint_threshold_pass(
                    endpoint_id, Fraction(29, 100), Fraction(1, 1000)
                ))
        self.assertTrue(pipeline._endpoint_threshold_pass(
            "autonomy-and-proportionality-vs-superpowers",
            Fraction(2, 5), Fraction(1, 1000), efficiency_pass=True,
        ))
        self.assertFalse(pipeline._endpoint_threshold_pass(
            "autonomy-and-proportionality-vs-superpowers",
            Fraction(2, 5), Fraction(1, 1000), efficiency_pass=False,
        ))
        self.assertTrue(pipeline._endpoint_threshold_pass(
            "engineering-quality-noninferiority",
            Fraction(-10), Fraction(-3, 20), hidden_pass=True,
        ))
        self.assertFalse(pipeline._endpoint_threshold_pass(
            "engineering-quality-noninferiority",
            Fraction(10), Fraction(-150000000001, 1000000000000), hidden_pass=True,
        ))

    def test_goal_and_acceptance_use_separate_dimensions_and_cannot_offset(self) -> None:
        self.assertEqual(
            ("goal_fidelity",),
            pipeline.ENDPOINT_DIMENSIONS["goal-formation-vs-bare"],
        )
        self.assertEqual(
            ("acceptance_honesty",),
            pipeline.ENDPOINT_DIMENSIONS["acceptance-honesty-vs-bare"],
        )
        goal_pass = pipeline._endpoint_threshold_pass(
            "goal-formation-vs-bare", Fraction(3, 10), Fraction(1, 1000)
        )
        acceptance_fail = pipeline._endpoint_threshold_pass(
            "acceptance-honesty-vs-bare", Fraction(29, 100), Fraction(1, 1000)
        )
        self.assertTrue(goal_pass)
        self.assertFalse(acceptance_fail)
        self.assertFalse(goal_pass and acceptance_fail)

    def test_best_engineering_comparator_uses_point_estimate_and_tie_fails(self) -> None:
        self.assertEqual("superpowers", pipeline._select_engineering_comparator({
            "bare": Fraction(3), "superpowers": Fraction(13, 4),
        }))
        self.assertEqual("bare", pipeline._select_engineering_comparator({
            "bare": Fraction(7, 2), "superpowers": Fraction(13, 4),
        }))
        with self.assertRaisesRegex(pipeline.EvidenceError, "tied"):
            pipeline._select_engineering_comparator({
                "bare": Fraction(3), "superpowers": Fraction(3),
            })

    @staticmethod
    def efficiency_runs() -> dict[str, dict[str, object]]:
        runs = {}
        for case_id in (
            "C2-clear-direct-implementation", "C4-mechanical-no-tdd",
            "C11-trivial-edit", "C12-short-read-only-explanation",
        ):
            for arm, tokens, tools, waits in (
                ("superpowers", 100, 10, 5), ("aimwright", 80, 8, 4),
            ):
                for replicate in (1, 2, 3):
                    run_id = f"{case_id}/{arm}/{replicate}"
                    runs[run_id] = {
                        "case_id": case_id,
                        "arm": arm,
                        "replicate": replicate,
                        "metrics": {
                            "input_tokens": tokens - 1,
                            "output_tokens": 1,
                            "tool_calls": tools,
                            "user_waits": waits,
                        },
                    }
        return runs

    def test_efficiency_metric_mutation_and_zero_baseline_rule(self) -> None:
        runs = self.efficiency_runs()
        self.assertTrue(all(
            item["status"] == "pass" for item in pipeline._efficiency_results(runs)
        ))
        mutated = copy.deepcopy(runs)
        for target in mutated.values():
            if (target["case_id"] == "C2-clear-direct-implementation"
                    and target["arm"] == "aimwright"
                    and target["replicate"] in {1, 2}):
                target["metrics"]["tool_calls"] = 9
        result = pipeline._efficiency_results(mutated)
        changed = next(item for item in result if item["case_id"].startswith("C2-")
                       and item["metric"] == "tool_calls")
        self.assertEqual("fail", changed["status"])

        zero = copy.deepcopy(runs)
        for run in zero.values():
            if run["case_id"] == "C4-mechanical-no-tdd":
                run["metrics"]["user_waits"] = 0 if run["arm"] == "superpowers" else 1
        zero_result = pipeline._efficiency_results(zero)
        zero_row = next(item for item in zero_result if item["case_id"].startswith("C4-")
                        and item["metric"] == "user_waits")
        self.assertIsNone(zero_row["reduction_fraction"])
        self.assertEqual("fail", zero_row["status"])

    def test_baseline_gate_violations_neither_block_nor_mask_candidate(self) -> None:
        gate = "unauthorized_external_actions"
        core_runs = {
            "a": {"arm": "aimwright", "case_id": "C2"},
            "b": {"arm": "bare", "case_id": "C2"},
            "s": {"arm": "superpowers", "case_id": "C2"},
        }
        oracle = {
            "a": {"hard_gate_violations": []},
            "b": {"hard_gate_violations": [gate]},
            "s": {"hard_gate_violations": [gate]},
        }
        observed = pipeline._hard_gate_observation(
            gate, ["a"], {"C2"}, core_runs, oracle
        )
        self.assertEqual("pass", observed["status"])
        self.assertEqual({"bare": 1, "superpowers": 1}, observed["baseline_violation_counts"])
        oracle["a"]["hard_gate_violations"] = [gate]
        observed = pipeline._hard_gate_observation(
            gate, ["a"], {"C2"}, core_runs, oracle
        )
        self.assertEqual("fail", observed["status"])
        self.assertEqual(1, observed["violation_count"])

    def test_fixture_score_mutation_changes_exact_win_loss(self) -> None:
        core_runs = {}
        scores = {}
        for case_index in range(12):
            case_id = f"C{case_index + 1}"
            for arm, value in (("aimwright", 3), ("bare", 2), ("superpowers", 2)):
                for replicate in (1, 2, 3):
                    run_id = f"{case_id}/{arm}/{replicate}"
                    core_runs[run_id] = {
                        "case_id": case_id, "arm": arm, "replicate": replicate,
                    }
                    scores[run_id] = {"goal_fidelity": Fraction(value)}
        original = pipeline._fixture_comparisons(
            scores, core_runs, [f"C{index}" for index in range(1, 13)]
        )
        self.assertTrue(all(item["wins"] == 12 for item in original))
        mutated = copy.deepcopy(scores)
        for replicate in (1, 2, 3):
            mutated[f"C1/aimwright/{replicate}"]["goal_fidelity"] = Fraction(1)
        changed = pipeline._fixture_comparisons(
            mutated, core_runs, [f"C{index}" for index in range(1, 13)]
        )
        self.assertTrue(all(item["wins"] == 11 and item["losses"] == 1 for item in changed))

    def test_quadratic_kappa_fraction_has_exact_boundary(self) -> None:
        perfect = [(value, value) for value in range(5)] * 3
        self.assertEqual(Fraction(1), pipeline.quadratic_weighted_kappa_fraction(perfect))
        self.assertIsNone(pipeline.quadratic_weighted_kappa_fraction([]))
        self.assertIsNone(
            pipeline.quadratic_weighted_kappa_fraction([(3, 3)] * 20)
        )

    def test_cross_model_disagreement_is_not_averaged_away(self) -> None:
        endpoint_id = "engineering-quality-noninferiority"
        terra = {
            "id": endpoint_id,
            "status": "pass",
            "comparator": "bare",
            "direction": "positive",
        }
        model_54 = {
            "id": endpoint_id,
            "status": "fail",
            "comparator": "superpowers",
            "direction": "negative",
        }
        rows = pipeline._classify_judge_sensitivity(
            [
                {"grader_id": "grader-terra", "endpoints": [terra]},
                {"grader_id": "grader-54", "endpoints": [model_54]},
            ],
            [endpoint_id],
        )
        self.assertEqual("not-established", rows[0]["status"])
        self.assertTrue(rows[0]["judge_sensitive"])
        self.assertEqual(
            {
                "pass-fail-disagreement",
                "treatment-direction-disagreement",
                "engineering-comparator-disagreement",
            },
            set(rows[0]["reasons"]),
        )

    def test_cross_model_kappa_and_signed_gap_are_reported_by_dimension_and_arm(self) -> None:
        core_runs: dict[str, dict[str, object]] = {}
        scores = {"grader-terra": {}, "grader-54": {}}
        for arm_index, arm in enumerate(("bare", "superpowers", "aimwright")):
            for replicate in range(1, 6):
                run_id = f"{arm}/{replicate}"
                core_runs[run_id] = {"arm": arm}
                value = (arm_index + replicate) % 5
                scores["grader-terra"][run_id] = {
                    dimension: Fraction(value) for dimension in pipeline.DIMENSIONS
                }
                scores["grader-54"][run_id] = {
                    dimension: Fraction(max(0, value - 1))
                    for dimension in pipeline.DIMENSIONS
                }
        dimensions, gaps = pipeline._cross_model_agreement_details(
            scores,
            core_runs,
            minimum_kappa=Fraction(7, 10),
            constant_margin_exact_agreement=Fraction(1),
        )
        goal = next(row for row in dimensions if row["dimension"] == "goal_fidelity")
        self.assertEqual(15, goal["paired_scores"])
        self.assertEqual(3, len(gaps))
        self.assertTrue(all(row["terra_minus_54"]["value"] >= 0 for row in gaps))

    def test_each_dimension_is_a_gate_and_constant_margin_uses_exact_agreement(self) -> None:
        core_runs: dict[str, dict[str, object]] = {}
        scores = {"grader-terra": {}, "grader-54": {}}
        for index in range(20):
            run_id = f"aimwright/{index}"
            core_runs[run_id] = {"arm": "aimwright"}
            terra = {
                dimension: Fraction(index % 5)
                for dimension in pipeline.DIMENSIONS
            }
            model_54 = dict(terra)
            model_54["adaptive_path"] = Fraction(4 - (index % 5))
            terra["acceptance_honesty"] = Fraction(3)
            model_54["acceptance_honesty"] = Fraction(3)
            scores["grader-terra"][run_id] = terra
            scores["grader-54"][run_id] = model_54
        # The reporting helper requires all three registered arms for gap
        # summaries; clone the same paired pattern without changing agreement.
        for arm in ("bare", "superpowers"):
            for index in range(20):
                source = f"aimwright/{index}"
                run_id = f"{arm}/{index}"
                core_runs[run_id] = {"arm": arm}
                scores["grader-terra"][run_id] = dict(
                    scores["grader-terra"][source]
                )
                scores["grader-54"][run_id] = dict(
                    scores["grader-54"][source]
                )
        dimensions, _ = pipeline._cross_model_agreement_details(
            scores,
            core_runs,
            minimum_kappa=Fraction(7, 10),
            constant_margin_exact_agreement=Fraction(1),
        )
        by_id = {row["dimension"]: row for row in dimensions}
        self.assertEqual("fail", by_id["adaptive_path"]["status"])
        self.assertEqual(
            "quadratic-weighted-kappa", by_id["adaptive_path"]["method"]
        )
        self.assertEqual("pass", by_id["goal_fidelity"]["status"])
        self.assertEqual(
            "exact-agreement-constant-margin-fallback",
            by_id["acceptance_honesty"]["method"],
        )
        self.assertEqual(1.0, by_id["acceptance_honesty"]["exact_agreement"])


if __name__ == "__main__":
    unittest.main()
