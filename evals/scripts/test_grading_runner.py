#!/usr/bin/env python3
"""Mutation tests for the canonical one-shot blind-grading runner."""

from __future__ import annotations

import argparse
import copy
import hashlib
import inspect
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import evidence_pipeline as pipeline
import grader_driver
import grading_control as control
import grading_runner as runner


def ref(name: str) -> dict[str, str]:
    return {
        "path": name,
        "sha256": hashlib.sha256(name.encode("utf-8")).hexdigest(),
    }


def frozen_order() -> dict[str, object]:
    core = [
        {
            "run_id": f"cell-{index:03d}",
            "order_index": index,
            "arm": ("bare", "superpowers", "aimwright")[(index - 1) % 3],
        }
        for index in range(1, 109)
    ]
    grading = []
    for index, cell in enumerate(core):
        for within, grader in enumerate(("grader-terra", "grader-54"), 1):
            grading.append({
                "schedule_index": len(grading) + 1,
                "cell_id": cell["run_id"],
                "grader_id": grader,
                "role": "independent",
                "within_cell_order": within,
            })
    return {"core": {"runs": core}, "grading": {"entries": grading}}


def manifest_plan(adjudication_cells: tuple[int, ...] = ()) -> dict[str, object]:
    order = frozen_order()
    independent = []
    for schedule in order["grading"]["entries"]:
        index = schedule["schedule_index"]
        core_index = (index + 1) // 2
        independent.append({
            "schedule_index": index,
            "core_order_index": core_index,
            "cell_id": schedule["cell_id"],
            "grader_id": schedule["grader_id"],
            **{
                field: ref(f"{field}/independent/{index:03d}.json")
                for field in (
                    "entry",
                    "attempt_ledger",
                    "exposure_marker",
                    "execution",
                    "record",
                    "success_ledger",
                )
            },
        })
    adjudications = []
    for core_index in adjudication_cells:
        index = 216 + core_index
        adjudications.append({
            "schedule_index": index,
            "core_order_index": core_index,
            "cell_id": f"cell-{core_index:03d}",
            "triggers": ["recommendation-disagreement"],
            "independent_records": [
                independent[(core_index - 1) * 2]["record"],
                independent[(core_index - 1) * 2 + 1]["record"],
            ],
            **{
                field: ref(f"{field}/adjudication/{index:03d}.json")
                for field in (
                    "entry",
                    "attempt_ledger",
                    "exposure_marker",
                    "execution",
                    "record",
                    "success_ledger",
                )
            },
        })
    event_count = 2 * (216 + len(adjudications))
    ledger_events = [
        reference
        for item in [*independent, *adjudications]
        for reference in (item["attempt_ledger"], item["success_ledger"])
    ]
    return {
        "independent_count": 216,
        "independent_executions": independent,
        "adjudication_count": len(adjudications),
        "adjudications": adjudications,
        "resolution_count": 108,
        "resolutions": [
            {
                "core_order_index": index,
                "cell_id": f"cell-{index:03d}",
                "mapping": ref(f"mappings/{index:03d}.json"),
                "independent_records": [
                    independent[(index - 1) * 2]["record"],
                    independent[(index - 1) * 2 + 1]["record"],
                ],
                "adjudicator_record": (
                    next(
                        item["record"]
                        for item in adjudications
                        if item["core_order_index"] == index
                    )
                    if index in adjudication_cells
                    else None
                ),
                "resolution": ref(f"resolutions/{index:03d}.json"),
            }
            for index in range(1, 109)
        ],
        "ledger": {
            "event_count": event_count,
            "events": ledger_events,
        },
    }


def independent_entry(root: Path, *, schedule_index: int = 1) -> dict[str, object]:
    mapping = root / "mapping.json"
    bundle = root / "bundle.json"
    canary = root / "canary.json"
    for path in (mapping, bundle, canary):
        path.write_text("{}\n", encoding="utf-8")
    schedule = {
        "schedule_index": schedule_index,
        "cell_id": "cell-001",
        "grader_id": "grader-terra",
        "role": "independent",
        "within_cell_order": 1,
    }
    return {
        "schema_version": 1,
        "kind": "aimwright-one-shot-grading-entry-v1",
        "algorithm": control.ALGORITHM,
        "runner_id": "1" * 64,
        "protocol_id": "protocol",
        "freeze_id": "2" * 64,
        "phase": "independent",
        "schedule_index": schedule_index,
        "core_order_index": 1,
        "cell_id": "cell-001",
        "grader_id": "grader-terra",
        "role": "independent",
        "grading_schedule_entry": schedule,
        "mapping": pipeline.artifact_ref(mapping, root),
        "bundle": pipeline.artifact_ref(bundle, root),
        "canary_manifest": pipeline.artifact_ref(canary, root),
        "independent_records": [],
        "adjudication_triggers": [],
    }


class GradingRunnerTests(unittest.TestCase):
    @staticmethod
    def equivalent_path(path: Path) -> Path:
        return path.parent / ".." / path.parent.name / path.name

    def test_formal_grading_rejects_every_alternate_root(self) -> None:
        canonical = {
            "evidence_root": runner.CANONICAL_EVIDENCE_ROOT,
            "mapping_index": runner.CANONICAL_MAPPING_INDEX,
            "canary_manifest": runner.CANONICAL_CANARY_MANIFEST,
            "manifest": runner.CANONICAL_MANIFEST,
        }
        for field in canonical:
            mutated = dict(canonical)
            mutated[field] = Path("/private/tmp") / "alternate" / field
            with self.subTest(field=field), self.assertRaisesRegex(
                runner.GradingRunnerError, "module-canonical"
            ):
                runner.require_canonical_grading_paths(**mutated)

        status = runner.main([
            "verify",
            "--evidence-root", "/private/tmp/alternate/release-evidence",
            "--manifest", "/private/tmp/alternate/manifest.json",
        ])
        self.assertEqual(2, status)

    def test_equivalent_default_paths_bind_control_and_failure_to_canonical_tree(
        self,
    ) -> None:
        equivalent_root = self.equivalent_path(runner.CANONICAL_EVIDENCE_ROOT)
        runner.require_canonical_grading_paths(
            evidence_root=equivalent_root,
            mapping_index=self.equivalent_path(runner.CANONICAL_MAPPING_INDEX),
            canary_manifest=self.equivalent_path(
                runner.CANONICAL_CANARY_MANIFEST
            ),
            manifest=self.equivalent_path(runner.CANONICAL_MANIFEST),
        )
        layout = runner._directory_layout(equivalent_root.resolve())
        self.assertEqual(
            runner.CANONICAL_EVIDENCE_ROOT.resolve() / "grading-runner",
            layout["base"],
        )
        self.assertEqual(
            runner.CANONICAL_EVIDENCE_ROOT.resolve()
            / "grading-runner/terminal-failure.json",
            layout["failed"],
        )
        self.assertEqual(
            runner.CANONICAL_EVIDENCE_ROOT.resolve()
            / "grading-runner/markers/independent",
            layout["markers_independent"],
        )

    def test_cli_has_no_output_session_cell_or_grader_selection(self) -> None:
        args = runner.parse_args([
            "run",
            "--evidence-root", "release-evidence",
            "--mapping-index", "blind.json",
            "--canary-manifest", "canary.json",
            "--temp-root", "model-temp",
        ])
        for forbidden in (
            "output",
            "output_dir",
            "session",
            "cell",
            "grader_id",
            "role",
        ):
            self.assertFalse(hasattr(args, forbidden), forbidden)

    def test_static_plan_accepts_exact_schedule_and_inventory(self) -> None:
        runner.validate_manifest_plan(manifest_plan((2, 107)), frozen_order())

    def test_static_plan_rejects_skip_reorder_extra_and_favorable_copy(self) -> None:
        order = frozen_order()
        attacks: list[dict[str, object]] = []
        missing = manifest_plan()
        missing["independent_executions"].pop()
        attacks.append(missing)
        reordered = manifest_plan()
        rows = reordered["independent_executions"]
        rows[0], rows[1] = rows[1], rows[0]
        attacks.append(reordered)
        extra = manifest_plan()
        extra["independent_executions"].append(copy.deepcopy(
            extra["independent_executions"][-1]
        ))
        attacks.append(extra)
        copied = manifest_plan()
        copied["independent_executions"][10]["execution"] = copy.deepcopy(
            copied["independent_executions"][0]["execution"]
        )
        attacks.append(copied)
        ledger_reordered = manifest_plan()
        ledger_events = ledger_reordered["ledger"]["events"]
        ledger_events[0], ledger_events[2] = ledger_events[2], ledger_events[0]
        attacks.append(ledger_reordered)
        for attack in attacks:
            with self.subTest(attack=attacks.index(attack)):
                with self.assertRaises(runner.GradingRunnerError):
                    runner.validate_manifest_plan(attack, order)

    def test_static_plan_rejects_missing_extra_resolution_and_adjudicator_selection(self) -> None:
        order = frozen_order()
        missing = manifest_plan((2,))
        missing["resolutions"].pop()
        extra = manifest_plan((2,))
        extra["resolutions"].append(copy.deepcopy(extra["resolutions"][-1]))
        selected = manifest_plan((2, 5))
        selected["adjudications"][1]["core_order_index"] = 2
        for attack in (missing, extra, selected):
            with self.assertRaises(runner.GradingRunnerError):
                runner.validate_manifest_plan(attack, order)

    def test_adjudicator_is_forbidden_without_trigger_and_required_with_trigger(self) -> None:
        observed = manifest_plan((2,))["adjudications"]
        with self.assertRaisesRegex(
            runner.GradingRunnerError, "all-and-only"
        ):
            runner.validate_adjudication_selection(observed, [])
        with self.assertRaisesRegex(
            runner.GradingRunnerError, "all-and-only"
        ):
            runner.validate_adjudication_selection([], ["cell-002"])
        runner.validate_adjudication_selection(observed, ["cell-002"])

    def test_global_execution_order_rejects_cross_cell_reuse_or_early_adjudication(self) -> None:
        first = datetime(2026, 7, 23, tzinfo=timezone.utc)
        runner.validate_global_execution_order([
            first,
            first + timedelta(seconds=1),
            first + timedelta(seconds=2),
        ])
        for attack in (
            [first, first],
            [first + timedelta(seconds=1), first],
        ):
            with self.assertRaisesRegex(
                runner.GradingRunnerError, "globally fresh and serial"
            ):
                runner.validate_global_execution_order(attack)

    def test_ledger_pair_rejects_failure_payloads_and_attempt_artifacts(self) -> None:
        row = {
            "entry": ref("entry.json"),
            "exposure_marker": ref("marker.json"),
            "execution": ref("execution.json"),
            "record": ref("record.json"),
        }
        attempt = {
            "event": "attempt",
            "event_index": 13,
            "entry": row["entry"],
            "exposure_marker": None,
            "execution": None,
            "record": None,
            "failure": None,
        }
        success = {
            "event": "success",
            "event_index": 14,
            "entry": row["entry"],
            "exposure_marker": row["exposure_marker"],
            "execution": row["execution"],
            "record": row["record"],
            "failure": None,
        }
        runner.validate_ledger_pair(
            attempt, success, ordinal=7, row=row, label="independent"
        )
        attempt_failure = copy.deepcopy(attempt)
        attempt_failure["failure"] = {"type": "TimeoutError"}
        success_failure = copy.deepcopy(success)
        success_failure["failure"] = {"type": "ValueError"}
        attempt_artifact = copy.deepcopy(attempt)
        attempt_artifact["exposure_marker"] = row["exposure_marker"]
        for mutated_attempt, mutated_success in (
            (attempt_failure, success),
            (attempt, success_failure),
            (attempt_artifact, success),
        ):
            with self.subTest(
                attempt_failure=mutated_attempt["failure"],
                success_failure=mutated_success["failure"],
                attempt_marker=mutated_attempt["exposure_marker"],
            ):
                with self.assertRaisesRegex(
                    runner.GradingRunnerError, "incomplete or substituted"
                ):
                    runner.validate_ledger_pair(
                        mutated_attempt,
                        mutated_success,
                        ordinal=7,
                        row=row,
                        label="adjudication",
                    )

    def test_exposure_marker_is_durable_one_shot_and_binds_full_entry(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            layout = runner._directory_layout(root)
            runner._create_control_tree(layout)
            entry = independent_entry(root)
            entry_path = layout["entries_independent"] / "001.json"
            runner._write_entry(entry, entry_path)
            with mock.patch.object(control.os, "fsync", wraps=control.os.fsync) as fsync:
                marker = control.seal_exposure_marker(
                    control_root=layout["base"],
                    entry_path=entry_path,
                    evidence_root=root,
                    freeze_id=entry["freeze_id"],
                    cell_id=entry["cell_id"],
                    grader_id=entry["grader_id"],
                    role=entry["role"],
                    schedule_entry=entry["grading_schedule_entry"],
                )
            self.assertGreaterEqual(fsync.call_count, 2)
            self.assertEqual(
                control.expected_exposure_marker(entry_path),
                pipeline.load_json(marker),
            )
            with self.assertRaises(FileExistsError):
                control.seal_exposure_marker(
                    control_root=layout["base"],
                    entry_path=entry_path,
                    evidence_root=root,
                    freeze_id=entry["freeze_id"],
                    cell_id=entry["cell_id"],
                    grader_id=entry["grader_id"],
                    role=entry["role"],
                    schedule_entry=entry["grading_schedule_entry"],
                )

    def test_unmanifested_extra_execution_or_file_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            layout = runner._directory_layout(root)
            runner._create_control_tree(layout)
            expected_directories = {
                layout[name]
                for name in (
                    "entries",
                    "entries_independent",
                    "entries_adjudication",
                    "markers",
                    "markers_independent",
                    "markers_adjudication",
                    "ledger",
                    "executions",
                    "executions_independent",
                    "executions_adjudication",
                    "records",
                    "resolutions",
                )
            }
            runner.validate_closed_control_tree(
                layout["base"],
                expected_files=set(),
                expected_directories=expected_directories,
            )
            extra = layout["executions"] / "copied-favorable-execution.json"
            extra.write_text("{}\n", encoding="utf-8")
            with self.assertRaisesRegex(
                runner.GradingRunnerError, "unmanifested"
            ):
                runner.validate_closed_control_tree(
                    layout["base"],
                    expected_files=set(),
                    expected_directories=expected_directories,
                )

    def test_low_score_success_has_one_attempt_and_cannot_be_rerun(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            layout = runner._directory_layout(root)
            runner._create_control_tree(layout)
            entry = independent_entry(root)
            ledger = runner._Ledger(layout, root, entry["runner_id"])
            args = argparse.Namespace(
                evidence_root=root,
                canary_manifest=root / "canary.json",
                codex=root / "codex",
                auth_file=root / "auth.json",
                temp_root=root / "temp",
                timeout=1.0,
            )

            def fake_driver(driver_args: argparse.Namespace) -> Path:
                control.seal_exposure_marker(
                    control_root=driver_args.runner_control_dir,
                    entry_path=driver_args.runner_entry,
                    evidence_root=root,
                    freeze_id=entry["freeze_id"],
                    cell_id=entry["cell_id"],
                    grader_id=entry["grader_id"],
                    role=entry["role"],
                    schedule_entry=entry["grading_schedule_entry"],
                )
                driver_args.output_dir.mkdir()
                path = driver_args.output_dir / "grader-execution.json"
                path.write_text("{}\n", encoding="utf-8")
                return path

            def fake_record(
                bundle: Path, execution: Path, evidence_root: Path, output: Path
            ) -> tuple[Path, dict[str, object]]:
                path = output / "record.grader.json"
                path.write_text('{"recommendation":"fail"}\n', encoding="utf-8")
                return path, {}

            with mock.patch.object(
                runner.pipeline, "create_grader_record", side_effect=fake_record
            ):
                row = runner._execute_one(
                    args=args,
                    layout=layout,
                    ledger=ledger,
                    root=root,
                    runner_id=entry["runner_id"],
                    entry=entry,
                    mapping_path=root / "mapping.json",
                    bundle_path=root / "bundle.json",
                    driver_call=fake_driver,
                )
            self.assertEqual(2, len(ledger.refs))
            self.assertTrue((layout["markers_independent"] / "001.json").is_file())
            self.assertEqual("attempt", pipeline.load_json(
                pipeline.verify_artifact_ref(row["attempt_ledger"], root, "attempt")
            )["event"])
            self.assertEqual("success", pipeline.load_json(
                pipeline.verify_artifact_ref(row["success_ledger"], root, "success")
            )["event"])
            with self.assertRaises(FileExistsError):
                with mock.patch.object(
                    runner.pipeline, "create_grader_record", side_effect=fake_record
                ):
                    runner._execute_one(
                        args=args,
                        layout=layout,
                        ledger=ledger,
                        root=root,
                        runner_id=entry["runner_id"],
                        entry=entry,
                        mapping_path=root / "mapping.json",
                        bundle_path=root / "bundle.json",
                        driver_call=fake_driver,
                    )

    def test_invalid_json_and_timeout_after_exposure_are_terminal(self) -> None:
        for failure in (
            ValueError("invalid grader JSON"),
            TimeoutError("grader timeout"),
        ):
            with self.subTest(failure=type(failure).__name__):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary).resolve()
                    layout = runner._directory_layout(root)
                    runner._create_control_tree(layout)
                    entry = independent_entry(root)
                    ledger = runner._Ledger(layout, root, entry["runner_id"])
                    args = argparse.Namespace(
                        evidence_root=root,
                        canary_manifest=root / "canary.json",
                        codex=root / "codex",
                        auth_file=root / "auth.json",
                        temp_root=root / "temp",
                        timeout=1.0,
                    )

                    def failing_driver(driver_args: argparse.Namespace) -> Path:
                        control.seal_exposure_marker(
                            control_root=driver_args.runner_control_dir,
                            entry_path=driver_args.runner_entry,
                            evidence_root=root,
                            freeze_id=entry["freeze_id"],
                            cell_id=entry["cell_id"],
                            grader_id=entry["grader_id"],
                            role=entry["role"],
                            schedule_entry=entry["grading_schedule_entry"],
                        )
                        raise failure

                    with self.assertRaises(type(failure)):
                        runner._execute_one(
                            args=args,
                            layout=layout,
                            ledger=ledger,
                            root=root,
                            runner_id=entry["runner_id"],
                            entry=entry,
                            mapping_path=root / "mapping.json",
                            bundle_path=root / "bundle.json",
                            driver_call=failing_driver,
                        )
                    events = [
                        pipeline.load_json(
                            pipeline.verify_artifact_ref(item, root, "ledger")
                        )
                        for item in ledger.refs
                    ]
                    self.assertEqual(["attempt", "failure"], [
                        item["event"] for item in events
                    ])
                    self.assertEqual(type(failure).__name__, events[-1]["failure"]["type"])
                    self.assertTrue(layout["failed"].is_file())

    def test_post_exposure_interrupt_retains_marker_failure_ledger_and_forbids_retry(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            layout = runner._directory_layout(root)
            runner._create_control_tree(layout)
            entry = independent_entry(root)
            ledger = runner._Ledger(layout, root, entry["runner_id"])
            args = argparse.Namespace(
                evidence_root=root,
                canary_manifest=root / "canary.json",
                codex=root / "codex",
                auth_file=root / "auth.json",
                temp_root=root / "temp",
                timeout=1.0,
            )

            def interrupted(driver_args: argparse.Namespace) -> Path:
                control.seal_exposure_marker(
                    control_root=driver_args.runner_control_dir,
                    entry_path=driver_args.runner_entry,
                    evidence_root=root,
                    freeze_id=entry["freeze_id"],
                    cell_id=entry["cell_id"],
                    grader_id=entry["grader_id"],
                    role=entry["role"],
                    schedule_entry=entry["grading_schedule_entry"],
                )
                raise KeyboardInterrupt("simulated post-exposure interruption")

            with self.assertRaises(KeyboardInterrupt):
                runner._execute_one(
                    args=args,
                    layout=layout,
                    ledger=ledger,
                    root=root,
                    runner_id=entry["runner_id"],
                    entry=entry,
                    mapping_path=root / "mapping.json",
                    bundle_path=root / "bundle.json",
                    driver_call=interrupted,
                )
            self.assertTrue((layout["markers_independent"] / "001.json").is_file())
            self.assertTrue(layout["failed"].is_file())
            self.assertEqual(
                ["attempt", "failure"],
                [
                    pipeline.load_json(
                        pipeline.verify_artifact_ref(item, root, "ledger")
                    )["event"]
                    for item in ledger.refs
                ],
            )
            with self.assertRaises(FileExistsError):
                runner._execute_one(
                    args=args,
                    layout=layout,
                    ledger=ledger,
                    root=root,
                    runner_id=entry["runner_id"],
                    entry=entry,
                    mapping_path=root / "mapping.json",
                    bundle_path=root / "bundle.json",
                    driver_call=interrupted,
                )

    def test_driver_source_seals_marker_immediately_before_turn_start(self) -> None:
        source = inspect.getsource(grader_driver.run)
        marker = source.index("grading_one_shot.seal_exposure_marker(")
        turn = source.index('server.request(\n            "turn/start"', marker)
        self.assertLess(marker, turn)
        between = source[marker:turn]
        self.assertNotIn("server.request(", between)


if __name__ == "__main__":
    unittest.main()
