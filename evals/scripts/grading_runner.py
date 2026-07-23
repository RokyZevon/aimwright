#!/usr/bin/env python3
"""Run and verify the complete one-shot blind-grading phase.

This is the only formal grading entrypoint.  It consumes the mechanically
verified 108-cell blind stage manifest as its mapping index, executes the
frozen 216 independent schedule serially, derives conditional adjudications in
core order, and writes all 108 resolutions.  Output paths are canonical and
cannot be selected by the caller.

Any failure terminates the evaluation.  The control root, attempt ledger, and
model-exposure markers are never removed or reused.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Sequence

import evidence_pipeline as pipeline
import grader_driver
import grader_roster
import grading_control as control


ALGORITHM = control.ALGORITHM
ENTRY_SCHEMA = pipeline.EVALS_ROOT / "schemas/grading-runner-entry.schema.json"
LEDGER_SCHEMA = pipeline.EVALS_ROOT / "schemas/grading-ledger-entry.schema.json"
MARKER_SCHEMA = pipeline.EVALS_ROOT / "schemas/grading-exposure-marker.schema.json"
MANIFEST_SCHEMA = pipeline.EVALS_ROOT / "schemas/grading-run-manifest.schema.json"
CANONICAL_EVIDENCE_ROOT = pipeline.DEFAULT_RELEASE_ROOT
CANONICAL_MAPPING_INDEX = CANONICAL_EVIDENCE_ROOT / "stages/blind.json"
CANONICAL_CANARY_MANIFEST = CANONICAL_EVIDENCE_ROOT / "canaries/manifest.json"
CANONICAL_MANIFEST = CANONICAL_EVIDENCE_ROOT / "grading-runner/manifest.json"


class GradingRunnerError(RuntimeError):
    """Raised when the canonical one-shot grading phase cannot be trusted."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise GradingRunnerError(message)


def _require_canonical_path(observed: Path, expected: Path, label: str) -> Path:
    resolved = observed.resolve()
    canonical = expected.resolve()
    _require(
        resolved == canonical,
        f"formal {label} must be the module-canonical path {canonical}, not {resolved}",
    )
    return canonical


def require_canonical_grading_paths(
    *,
    evidence_root: Path,
    mapping_index: Path | None = None,
    canary_manifest: Path | None = None,
    manifest: Path | None = None,
) -> None:
    """Reject alternate roots that could host a second selectable grading run."""

    _require_canonical_path(
        evidence_root, CANONICAL_EVIDENCE_ROOT, "grading evidence root"
    )
    if mapping_index is not None:
        _require_canonical_path(
            mapping_index, CANONICAL_MAPPING_INDEX, "blind-stage mapping index"
        )
    if canary_manifest is not None:
        _require_canonical_path(
            canary_manifest, CANONICAL_CANARY_MANIFEST, "grader canary manifest"
        )
    if manifest is not None:
        _require_canonical_path(
            manifest, CANONICAL_MANIFEST, "grading manifest"
        )


def _source_ref(path: Path, repository: Path) -> dict[str, str]:
    resolved = path.resolve()
    _require(resolved.is_relative_to(repository), "runner source binding escapes repository")
    return {
        "path": resolved.relative_to(repository).as_posix(),
        "sha256": pipeline.sha256_file(resolved),
    }


def _runner_id(
    *,
    freeze_ref: dict[str, str],
    order_ref: dict[str, str],
    mapping_ref: dict[str, str],
    canary_ref: dict[str, str],
    runner_ref: dict[str, str],
    driver_ref: dict[str, str],
    control_ref: dict[str, str] | None = None,
) -> str:
    material: dict[str, Any] = {
        "algorithm": ALGORITHM,
        "freeze": freeze_ref,
        "run_order": order_ref,
        "mapping_index": mapping_ref,
        "canary_manifest": canary_ref,
        "runner": runner_ref,
        "driver": driver_ref,
    }
    if control_ref is not None:
        material["control"] = control_ref
    return pipeline.sha256_bytes(pipeline.canonical_json_bytes(material))


def _require_frozen_runner_sources(
    freeze: dict[str, Any],
    *,
    runner_ref: dict[str, str],
    driver_ref: dict[str, str],
) -> None:
    harness = freeze.get("execution_bindings", {}).get("harness")
    _require(isinstance(harness, dict), "freeze omits harness source bindings")
    expected = {
        "grading_runner": runner_ref,
        "grader_driver": driver_ref,
        "grading_control": _source_ref(
            Path(control.__file__), pipeline.REPOSITORY_ROOT
        ),
        "grading_runner_entry_schema": _source_ref(
            ENTRY_SCHEMA, pipeline.REPOSITORY_ROOT
        ),
        "grading_exposure_marker_schema": _source_ref(
            MARKER_SCHEMA, pipeline.REPOSITORY_ROOT
        ),
        "grading_ledger_entry_schema": _source_ref(
            LEDGER_SCHEMA, pipeline.REPOSITORY_ROOT
        ),
        "grading_run_manifest_schema": _source_ref(
            MANIFEST_SCHEMA, pipeline.REPOSITORY_ROOT
        ),
    }
    for name, reference in expected.items():
        _require(
            harness.get(name) == reference,
            f"current {name} bytes differ from the frozen harness",
        )


def _directory_layout(root: Path) -> dict[str, Path]:
    base = root.resolve() / "grading-runner"
    return {
        "base": base,
        "entries": base / "entries",
        "entries_independent": base / "entries/independent",
        "entries_adjudication": base / "entries/adjudication",
        "markers": base / "markers",
        "markers_independent": base / "markers/independent",
        "markers_adjudication": base / "markers/adjudication",
        "ledger": base / "ledger",
        "executions": base / "executions",
        "executions_independent": base / "executions/independent",
        "executions_adjudication": base / "executions/adjudication",
        "records": base / "records",
        "resolutions": base / "resolutions",
        "started": base / "started.json",
        "failed": base / "terminal-failure.json",
        "manifest": base / "manifest.json",
    }


def _create_control_tree(layout: dict[str, Path]) -> None:
    _require(not layout["base"].exists(), "canonical grading control root already exists")
    for name in (
        "base",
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
    ):
        control.durable_mkdir(layout[name])


def _source_binding_path(
    reference: dict[str, str], repository: Path, label: str
) -> Path:
    relative = pipeline.safe_relative_path(reference.get("path"), f"{label}.path")
    path = (repository / Path(*relative.parts)).resolve()
    _require(path.is_relative_to(repository) and path.is_file() and not path.is_symlink(),
             f"{label} does not name a regular repository file")
    _require(pipeline.sha256_file(path) == reference.get("sha256"),
             f"{label} source hash differs")
    return path


def _validate_mapping_index(
    path: Path,
    root: Path,
    order: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Path]]:
    index = pipeline.verify_stage_manifest(path, root)
    _require(index["stage"] == "blind", "grading mapping index must be the blind stage manifest")
    expected = [item["run_id"] for item in order["core"]["runs"]]
    by_cell = {
        item["cell_id"]: pipeline.verify_artifact_ref(
            {"path": item["path"], "sha256": item["sha256"]},
            root,
            f"grading mapping index {item['cell_id']}",
        )
        for item in index["leaves"]
    }
    _require(set(by_cell) == set(expected) and len(by_cell) == 108,
             "grading mapping index must bind exactly the frozen 108 cells")
    return index, by_cell


def _validate_canary(
    path: Path,
    root: Path,
    freeze: dict[str, Any],
) -> dict[str, Any]:
    manifest = pipeline.load_json(path, "grader canary manifest")
    try:
        grader_roster.validate_canary_manifest(
            manifest,
            contract=freeze["execution_bindings"]["blind_grading"],
            freeze_id=freeze["freeze_id"],
            codex={
                "version": freeze["codex"]["version"],
                "sha256": freeze["codex"]["sha256"],
            },
            evidence_root=root,
        )
    except grader_roster.RosterError as exc:
        raise GradingRunnerError(f"grader canary manifest is invalid: {exc}") from exc
    return manifest


def _entry_ref(path: Path, root: Path) -> dict[str, str]:
    return pipeline.artifact_ref(path, root)


class _Ledger:
    def __init__(self, layout: dict[str, Path], root: Path, runner_id: str) -> None:
        self.layout = layout
        self.root = root
        self.runner_id = runner_id
        self.previous: str | None = None
        self.refs: list[dict[str, str]] = []

    def append(
        self,
        *,
        event: str,
        entry_path: Path,
        exposure_path: Path | None = None,
        execution_path: Path | None = None,
        record_path: Path | None = None,
        failure: BaseException | None = None,
    ) -> tuple[Path, dict[str, Any]]:
        index = len(self.refs) + 1
        value = {
            "schema_version": 1,
            "kind": "aimwright-one-shot-grading-ledger-event-v1",
            "algorithm": ALGORITHM,
            "runner_id": self.runner_id,
            "event_index": index,
            "previous_event_sha256": self.previous,
            "event": event,
            "entry": _entry_ref(entry_path, self.root),
            "entry_sha256": pipeline.sha256_file(entry_path),
            "exposure_marker": (
                _entry_ref(exposure_path, self.root) if exposure_path is not None else None
            ),
            "execution": (
                _entry_ref(execution_path, self.root) if execution_path is not None else None
            ),
            "record": (
                _entry_ref(record_path, self.root) if record_path is not None else None
            ),
            "failure": (
                {
                    "type": type(failure).__name__,
                    "message_sha256": pipeline.sha256_bytes(
                        str(failure).encode("utf-8", errors="replace")
                    ),
                }
                if failure is not None
                else None
            ),
        }
        pipeline.validate_with_schema(value, LEDGER_SCHEMA)
        path = self.layout["ledger"] / f"{index:04d}.json"
        control.durable_write_json_once(path, value)
        reference = _entry_ref(path, self.root)
        self.refs.append(reference)
        self.previous = reference["sha256"]
        return path, value


def _write_entry(
    value: dict[str, Any],
    path: Path,
) -> None:
    control.validate_runner_entry(value)
    pipeline.validate_with_schema(value, ENTRY_SCHEMA)
    control.durable_write_json_once(path, value)


def _failure_marker(
    layout: dict[str, Path],
    runner_id: str,
    exc: BaseException,
    *,
    entry_path: Path | None,
) -> None:
    if layout["failed"].exists():
        return
    value = {
        "schema_version": 1,
        "kind": "aimwright-grading-terminal-failure-v1",
        "algorithm": ALGORITHM,
        "runner_id": runner_id,
        "entry": (
            pipeline.artifact_ref(entry_path, layout["base"].parent)
            if entry_path is not None and entry_path.is_file()
            else None
        ),
        "failure_type": type(exc).__name__,
        "message_sha256": pipeline.sha256_bytes(
            str(exc).encode("utf-8", errors="replace")
        ),
        "retry_permitted": False,
    }
    try:
        control.durable_write_json_once(layout["failed"], value)
    except (OSError, control.GradingControlError):
        pass


def _driver_args(
    args: argparse.Namespace,
    *,
    mapping: Path,
    bundle: Path,
    output: Path,
    grader_id: str,
    role: str,
    entry: Path,
    independent_records: Sequence[Path] = (),
) -> argparse.Namespace:
    return argparse.Namespace(
        bundle=bundle,
        mapping=mapping,
        evidence_root=args.evidence_root.resolve(),
        output_dir=output,
        grader_id=grader_id,
        role=role,
        canary_manifest=args.canary_manifest.resolve(),
        independent_record=list(independent_records),
        codex=args.codex.resolve(),
        auth_file=args.auth_file.resolve(),
        temp_root=args.temp_root.resolve(),
        timeout=args.timeout,
        runner_control_dir=args.evidence_root.resolve() / "grading-runner",
        runner_entry=entry,
        _output_created_by_driver=False,
    )


def _execute_one(
    *,
    args: argparse.Namespace,
    layout: dict[str, Path],
    ledger: _Ledger,
    root: Path,
    runner_id: str,
    entry: dict[str, Any],
    mapping_path: Path,
    bundle_path: Path,
    driver_call: Callable[[argparse.Namespace], Path],
    independent_paths: Sequence[Path] = (),
) -> dict[str, Any]:
    phase = entry["phase"]
    index = entry["schedule_index"]
    entry_path = layout[f"entries_{phase}"] / f"{index:03d}.json"
    output_dir = layout[f"executions_{phase}"] / f"{index:03d}"
    _write_entry(entry, entry_path)
    attempt_path, _ = ledger.append(event="attempt", entry_path=entry_path)
    marker_path = layout[f"markers_{phase}"] / f"{index:03d}.json"
    try:
        execution_path = driver_call(
            _driver_args(
                args,
                mapping=mapping_path,
                bundle=bundle_path,
                output=output_dir,
                grader_id=entry["grader_id"],
                role=entry["role"],
                entry=entry_path,
                independent_records=independent_paths,
            )
        )
        _require(execution_path.resolve() == output_dir / "grader-execution.json",
                 "grader driver returned a non-canonical execution path")
        _require(marker_path.is_file(), "grader returned without its durable exposure marker")
        observed_marker = pipeline.load_json(marker_path, "grader exposure marker")
        expected_marker = control.expected_exposure_marker(entry_path)
        _require(observed_marker == expected_marker,
                 "grader exposure marker differs from its canonical entry")
        pipeline.validate_with_schema(observed_marker, MARKER_SCHEMA)
        record_path, _ = pipeline.create_grader_record(
            bundle_path, execution_path, root, layout["records"]
        )
        success_path, _ = ledger.append(
            event="success",
            entry_path=entry_path,
            exposure_path=marker_path,
            execution_path=execution_path,
            record_path=record_path,
        )
    except BaseException as exc:
        exposure = marker_path if marker_path.is_file() else None
        execution = (
            output_dir / "grader-execution.json"
            if (output_dir / "grader-execution.json").is_file()
            else None
        )
        try:
            ledger.append(
                event="failure",
                entry_path=entry_path,
                exposure_path=exposure,
                execution_path=execution,
                failure=exc,
            )
        finally:
            _failure_marker(layout, runner_id, exc, entry_path=entry_path)
        raise
    return {
        "schedule_index": index,
        "core_order_index": entry["core_order_index"],
        "cell_id": entry["cell_id"],
        "grader_id": entry["grader_id"],
        "entry": _entry_ref(entry_path, root),
        "attempt_ledger": _entry_ref(attempt_path, root),
        "exposure_marker": _entry_ref(marker_path, root),
        "execution": _entry_ref(execution_path, root),
        "record": _entry_ref(record_path, root),
        "success_ledger": _entry_ref(success_path, root),
    }


def _entry_value(
    *,
    runner_id: str,
    freeze: dict[str, Any],
    phase: str,
    schedule_index: int,
    core_order_index: int,
    cell_id: str,
    grader_id: str,
    role: str,
    schedule_entry: dict[str, Any] | None,
    mapping_ref: dict[str, str],
    bundle_ref: dict[str, str],
    canary_ref: dict[str, str],
    independent_refs: Sequence[dict[str, str]] = (),
    triggers: Sequence[str] = (),
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "kind": "aimwright-one-shot-grading-entry-v1",
        "algorithm": ALGORITHM,
        "runner_id": runner_id,
        "protocol_id": freeze["protocol_id"],
        "freeze_id": freeze["freeze_id"],
        "phase": phase,
        "schedule_index": schedule_index,
        "core_order_index": core_order_index,
        "cell_id": cell_id,
        "grader_id": grader_id,
        "role": role,
        "grading_schedule_entry": schedule_entry,
        "mapping": mapping_ref,
        "bundle": bundle_ref,
        "canary_manifest": canary_ref,
        "independent_records": list(independent_refs),
        "adjudication_triggers": list(triggers),
    }


def run(
    args: argparse.Namespace,
    *,
    driver_call: Callable[[argparse.Namespace], Path] = grader_driver.run,
) -> Path:
    require_canonical_grading_paths(
        evidence_root=args.evidence_root,
        mapping_index=args.mapping_index,
        canary_manifest=args.canary_manifest,
    )
    root = args.evidence_root.resolve()
    repository, freeze_path, order_path, _ = pipeline.canonical_evidence_layout(root)
    freeze = pipeline.load_json(freeze_path, "grading freeze")
    order = pipeline.load_json(order_path, "grading run order")
    _require(isinstance(freeze, dict) and isinstance(order, dict),
             "grading freeze and run order must be objects")
    try:
        grader_roster.validate_schedule(
            order["grading"], order["core"]["runs"], order["randomization"]["seed_hex"]
        )
    except grader_roster.RosterError as exc:
        raise GradingRunnerError(f"frozen grading schedule is invalid: {exc}") from exc
    mapping_index_path = args.mapping_index.resolve()
    _validate_mapping_index(mapping_index_path, root, order)
    _validate_canary(args.canary_manifest.resolve(), root, freeze)
    freeze_ref = _source_ref(freeze_path, repository)
    order_ref = _source_ref(order_path, repository)
    mapping_ref = pipeline.artifact_ref(mapping_index_path, root)
    canary_ref = pipeline.artifact_ref(args.canary_manifest.resolve(), root)
    runner_ref = _source_ref(Path(__file__), repository)
    driver_ref = _source_ref(Path(grader_driver.__file__), repository)
    _require_frozen_runner_sources(
        freeze, runner_ref=runner_ref, driver_ref=driver_ref
    )
    runner_id = _runner_id(
        freeze_ref=freeze_ref,
        order_ref=order_ref,
        mapping_ref=mapping_ref,
        canary_ref=canary_ref,
        runner_ref=runner_ref,
        driver_ref=driver_ref,
    )
    layout = _directory_layout(root)
    _create_control_tree(layout)
    started = {
        "schema_version": 1,
        "kind": "aimwright-grading-runner-start-v1",
        "algorithm": ALGORITHM,
        "runner_id": runner_id,
        "freeze": freeze_ref,
        "run_order": order_ref,
        "mapping_index": mapping_ref,
        "canary_manifest": canary_ref,
        "runner": runner_ref,
        "driver": driver_ref,
        "retry_policy": "any-failure-terminates-no-retry",
    }
    control.durable_write_json_once(layout["started"], started)
    ledger = _Ledger(layout, root, runner_id)
    current_entry: Path | None = None
    try:
        _, mapping_by_cell = _validate_mapping_index(mapping_index_path, root, order)
        core_by_cell = {
            item["run_id"]: item for item in order["core"]["runs"]
        }
        independent_rows: list[dict[str, Any]] = []
        records_by_cell: dict[str, dict[str, Path]] = {}
        bundles_by_cell: dict[str, Path] = {}
        for expected_index, schedule_entry in enumerate(order["grading"]["entries"], 1):
            _require(schedule_entry["schedule_index"] == expected_index,
                     "independent grading schedule is not globally serial")
            cell_id = schedule_entry["cell_id"]
            mapping_path = mapping_by_cell[cell_id]
            mapping, _, _ = pipeline.verify_blind_mapping(mapping_path, root)
            bundle_path = pipeline.verify_artifact_ref(
                {"path": mapping["bundle"]["path"], "sha256": mapping["bundle"]["sha256"]},
                root,
                "canonical grader bundle",
            )
            bundles_by_cell[cell_id] = bundle_path
            core_order_index = core_by_cell[cell_id]["order_index"]
            entry = _entry_value(
                runner_id=runner_id,
                freeze=freeze,
                phase="independent",
                schedule_index=expected_index,
                core_order_index=core_order_index,
                cell_id=cell_id,
                grader_id=schedule_entry["grader_id"],
                role="independent",
                schedule_entry=schedule_entry,
                mapping_ref=pipeline.artifact_ref(mapping_path, root),
                bundle_ref=pipeline.artifact_ref(bundle_path, root),
                canary_ref=canary_ref,
            )
            current_entry = (
                layout["entries_independent"] / f"{expected_index:03d}.json"
            )
            row = _execute_one(
                args=args,
                layout=layout,
                ledger=ledger,
                root=root,
                runner_id=runner_id,
                entry=entry,
                mapping_path=mapping_path,
                bundle_path=bundle_path,
                driver_call=driver_call,
            )
            independent_rows.append(row)
            record_path = pipeline.verify_artifact_ref(
                row["record"], root, "canonical independent record"
            )
            records_by_cell.setdefault(cell_id, {})[schedule_entry["grader_id"]] = record_path

        _require(len(independent_rows) == 216 and len(records_by_cell) == 108,
                 "canonical independent phase is incomplete")
        adjudication_rows: list[dict[str, Any]] = []
        adjudicator_by_cell: dict[str, Path] = {}
        for core_run in sorted(order["core"]["runs"], key=lambda row: row["order_index"]):
            cell_id = core_run["run_id"]
            records = records_by_cell[cell_id]
            _require(set(records) == set(grader_roster.INDEPENDENT_IDS),
                     f"cell {cell_id!r} lacks its exact independent pair")
            bundle_path = bundles_by_cell[cell_id]
            first = pipeline.load_grader_record(
                records["grader-terra"], bundle_path, root
            )
            second = pipeline.load_grader_record(
                records["grader-54"], bundle_path, root
            )
            triggers = pipeline.adjudication_triggers(first, second)
            if not triggers:
                continue
            mapping_path = mapping_by_cell[cell_id]
            independent_paths = [records["grader-terra"], records["grader-54"]]
            independent_refs = [
                pipeline.artifact_ref(path, root) for path in independent_paths
            ]
            derived_index = 216 + core_run["order_index"]
            entry = _entry_value(
                runner_id=runner_id,
                freeze=freeze,
                phase="adjudication",
                schedule_index=derived_index,
                core_order_index=core_run["order_index"],
                cell_id=cell_id,
                grader_id=grader_roster.ADJUDICATOR_ID,
                role="adjudicator",
                schedule_entry=None,
                mapping_ref=pipeline.artifact_ref(mapping_path, root),
                bundle_ref=pipeline.artifact_ref(bundle_path, root),
                canary_ref=canary_ref,
                independent_refs=independent_refs,
                triggers=triggers,
            )
            current_entry = layout["entries_adjudication"] / f"{derived_index:03d}.json"
            row = _execute_one(
                args=args,
                layout=layout,
                ledger=ledger,
                root=root,
                runner_id=runner_id,
                entry=entry,
                mapping_path=mapping_path,
                bundle_path=bundle_path,
                driver_call=driver_call,
                independent_paths=independent_paths,
            )
            row["triggers"] = triggers
            row["independent_records"] = independent_refs
            adjudication_rows.append(row)
            adjudicator_by_cell[cell_id] = pipeline.verify_artifact_ref(
                row["record"], root, "canonical adjudicator record"
            )

        resolution_rows: list[dict[str, Any]] = []
        for core_run in sorted(order["core"]["runs"], key=lambda row: row["order_index"]):
            cell_id = core_run["run_id"]
            records = records_by_cell[cell_id]
            mapping_path = mapping_by_cell[cell_id]
            adjudicator_path = adjudicator_by_cell.get(cell_id)
            resolution_path, _ = pipeline.resolve_grading(
                mapping_path,
                records["grader-terra"],
                records["grader-54"],
                root,
                layout["resolutions"],
                adjudicator_path=adjudicator_path,
            )
            resolution_rows.append({
                "core_order_index": core_run["order_index"],
                "cell_id": cell_id,
                "mapping": pipeline.artifact_ref(mapping_path, root),
                "independent_records": [
                    pipeline.artifact_ref(records["grader-terra"], root),
                    pipeline.artifact_ref(records["grader-54"], root),
                ],
                "adjudicator_record": (
                    pipeline.artifact_ref(adjudicator_path, root)
                    if adjudicator_path is not None else None
                ),
                "resolution": pipeline.artifact_ref(resolution_path, root),
            })

        bindings = {
            "freeze": freeze_ref,
            "run_order": order_ref,
            "mapping_index": mapping_ref,
            "canary_manifest": canary_ref,
            "runner": runner_ref,
            "control": pipeline.artifact_ref(layout["started"], root),
            "driver": driver_ref,
        }
        manifest = {
            "schema_version": 1,
            "kind": "aimwright-complete-one-shot-grading-manifest-v1",
            "algorithm": ALGORITHM,
            "runner_id": runner_id,
            "protocol_id": freeze["protocol_id"],
            "freeze_id": freeze["freeze_id"],
            "candidate_commit": freeze["repositories"]["aimwright"]["commit"],
            "status": "complete",
            "bindings": bindings,
            "independent_count": len(independent_rows),
            "independent_executions": independent_rows,
            "adjudication_count": len(adjudication_rows),
            "adjudications": adjudication_rows,
            "resolution_count": len(resolution_rows),
            "resolutions": resolution_rows,
            "ledger": {
                "event_count": len(ledger.refs),
                "merkle_root_sha256": pipeline.merkle_root(ledger.refs),
                "events": ledger.refs,
            },
        }
        pipeline.validate_with_schema(manifest, MANIFEST_SCHEMA)
        control.durable_write_json_once(layout["manifest"], manifest)
        verify_manifest(layout["manifest"], root)
        return layout["manifest"]
    except BaseException as exc:
        _failure_marker(layout, runner_id, exc, entry_path=current_entry)
        raise


def _regular_json_files(path: Path) -> list[Path]:
    _require(path.is_dir() and not path.is_symlink(), f"missing canonical directory {path}")
    values: list[Path] = []
    for item in sorted(path.iterdir()):
        _require(item.is_file() and not item.is_symlink(),
                 f"canonical control directory contains a special/nested entry: {item}")
        _require(item.suffix == ".json", f"canonical control entry is not JSON: {item}")
        values.append(item.resolve())
    return values


def validate_closed_control_tree(
    base: Path,
    *,
    expected_files: set[Path],
    expected_directories: set[Path],
) -> None:
    observed_files: set[Path] = set()
    observed_directories: set[Path] = set()
    for item in base.rglob("*"):
        _require(not item.is_symlink(), f"grading control tree contains a symlink: {item}")
        if item.is_file():
            observed_files.add(item.resolve())
        elif item.is_dir():
            observed_directories.add(item.resolve())
        else:
            raise GradingRunnerError(
                f"grading control tree contains a special file: {item}"
            )
    _require(
        observed_files == {item.resolve() for item in expected_files}
        and observed_directories
        == {item.resolve() for item in expected_directories},
        "grading control tree contains an unmanifested file, directory, or execution",
    )


def _verify_ledger_event(
    path: Path,
    root: Path,
    *,
    expected_index: int,
    previous: str | None,
    runner_id: str,
) -> dict[str, Any]:
    event = pipeline.load_json(path, "grading ledger event")
    pipeline.validate_with_schema(event, LEDGER_SCHEMA)
    _require(
        event["event_index"] == expected_index
        and event["previous_event_sha256"] == previous
        and event["runner_id"] == runner_id,
        "grading ledger chain is out of order or bound to another run",
    )
    entry_path = pipeline.verify_artifact_ref(event["entry"], root, "ledger runner entry")
    _require(event["entry_sha256"] == pipeline.sha256_file(entry_path),
             "grading ledger entry hash drifted")
    return event


def validate_ledger_pair(
    attempt: dict[str, Any] | None,
    success: dict[str, Any] | None,
    *,
    ordinal: int,
    row: dict[str, Any],
    label: str,
) -> None:
    """Require the exact clean attempt/success pair for one model exposure."""

    _require(
        attempt is not None
        and attempt["event"] == "attempt"
        and attempt["event_index"] == ordinal * 2 - 1
        and attempt["entry"] == row["entry"]
        and attempt["exposure_marker"] is None
        and attempt["execution"] is None
        and attempt["record"] is None
        and attempt["failure"] is None
        and success is not None
        and success["event"] == "success"
        and success["event_index"] == ordinal * 2
        and success["entry"] == row["entry"]
        and success["exposure_marker"] == row["exposure_marker"]
        and success["execution"] == row["execution"]
        and success["record"] == row["record"]
        and success["failure"] is None,
        f"{label} attempt/success ledger pair is incomplete or substituted",
    )


def validate_manifest_plan(
    manifest: dict[str, Any], order: dict[str, Any]
) -> None:
    """Validate the closed execution inventory before replaying artifact bytes."""

    independent = manifest.get("independent_executions")
    adjudications = manifest.get("adjudications")
    resolutions = manifest.get("resolutions")
    ledger = manifest.get("ledger")
    _require(
        isinstance(independent, list)
        and len(independent) == 216
        and manifest.get("independent_count") == 216,
        "grading manifest must contain exactly 216 independent executions",
    )
    schedule = order.get("grading", {}).get("entries")
    _require(
        isinstance(schedule, list) and len(schedule) == 216,
        "frozen grading schedule must contain exactly 216 entries",
    )
    core_runs = order.get("core", {}).get("runs")
    _require(
        isinstance(core_runs, list) and len(core_runs) == 108,
        "frozen core order must contain exactly 108 entries",
    )
    core_by_cell = {item.get("run_id"): item for item in core_runs}
    for expected_index, (expected, observed) in enumerate(
        zip(schedule, independent), 1
    ):
        _require(
            isinstance(observed, dict)
            and expected.get("schedule_index") == expected_index
            and observed.get("schedule_index") == expected_index
            and observed.get("cell_id") == expected.get("cell_id")
            and observed.get("grader_id") == expected.get("grader_id")
            and observed.get("core_order_index")
            == core_by_cell.get(expected.get("cell_id"), {}).get("order_index"),
            "grading manifest independent inventory skips or reorders the frozen schedule",
        )
    _require(
        isinstance(adjudications, list)
        and manifest.get("adjudication_count") == len(adjudications)
        and len(adjudications) <= 108,
        "grading manifest adjudication count is inconsistent",
    )
    adjudication_order = [item.get("core_order_index") for item in adjudications]
    _require(
        adjudication_order == sorted(set(adjudication_order))
        and all(
            isinstance(index, int)
            and not isinstance(index, bool)
            and 1 <= index <= 108
            for index in adjudication_order
        ),
        "grading adjudications must be unique and follow frozen core order",
    )
    for item in adjudications:
        _require(
            item.get("schedule_index") == 216 + item["core_order_index"]
            and item.get("cell_id")
            == next(
                row["run_id"]
                for row in core_runs
                if row["order_index"] == item["core_order_index"]
            ),
            "grading adjudication has a caller-selected cell or derived index",
        )
    expected_cells = [
        item["run_id"] for item in sorted(core_runs, key=lambda row: row["order_index"])
    ]
    _require(
        isinstance(resolutions, list)
        and manifest.get("resolution_count") == 108
        and len(resolutions) == 108
        and [item.get("cell_id") for item in resolutions] == expected_cells,
        "grading manifest resolutions skip, duplicate, or reorder a frozen cell",
    )
    artifact_fields = (
        "entry",
        "attempt_ledger",
        "exposure_marker",
        "execution",
        "record",
        "success_ledger",
    )
    for field in artifact_fields:
        refs = [
            item.get(field)
            for item in [*independent, *adjudications]
        ]
        keys = [
            (ref.get("path"), ref.get("sha256"))
            for ref in refs if isinstance(ref, dict)
        ]
        _require(
            len(keys) == len(refs) == len(set(keys)),
            f"grading manifest reuses or omits a {field} artifact",
        )
    expected_events = 2 * (216 + len(adjudications))
    expected_ledger_refs = [
        reference
        for item in [*independent, *adjudications]
        for reference in (item.get("attempt_ledger"), item.get("success_ledger"))
    ]
    _require(
        isinstance(ledger, dict)
        and ledger.get("event_count") == expected_events
        and isinstance(ledger.get("events"), list)
        and len(ledger["events"]) == expected_events
        and ledger["events"] == expected_ledger_refs
        and len({
            (item.get("path"), item.get("sha256"))
            for item in ledger["events"]
            if isinstance(item, dict)
        }) == expected_events,
        "grading ledger must contain one unique attempt/success pair per model exposure",
    )


def validate_adjudication_selection(
    adjudications: Sequence[dict[str, Any]],
    expected_cells: Sequence[str],
) -> None:
    _require(
        [row.get("cell_id") for row in adjudications] == list(expected_cells),
        "adjudications are not all-and-only preregistered triggers in core order",
    )


def validate_global_execution_order(start_times: Sequence[datetime]) -> None:
    _require(
        all(
            earlier < later
            for earlier, later in zip(start_times, start_times[1:])
        ),
        "grader executions are not globally fresh and serial; adjudication must follow all independents",
    )


def verify_manifest(path: Path, evidence_root: Path) -> dict[str, Any]:
    """Replay exact coverage, one-shot markers, records, adjudications, and resolutions."""

    require_canonical_grading_paths(
        evidence_root=evidence_root,
        manifest=path,
    )
    root = evidence_root.resolve()
    layout = _directory_layout(root)
    _require(path.resolve() == layout["manifest"],
             "grading manifest is not at the canonical path")
    _require(not layout["failed"].exists(),
             "a terminal grading failure marker forbids a complete manifest")
    manifest = pipeline.load_json(path, "canonical grading manifest")
    pipeline.validate_with_schema(manifest, MANIFEST_SCHEMA)
    repository, freeze_path, order_path, _ = pipeline.canonical_evidence_layout(root)
    bindings = manifest["bindings"]
    _require(_source_binding_path(bindings["freeze"], repository, "grading freeze")
             == freeze_path.resolve(), "grading manifest binds another freeze")
    _require(_source_binding_path(bindings["run_order"], repository, "grading order")
             == order_path.resolve(), "grading manifest binds another run order")
    _require(_source_binding_path(bindings["runner"], repository, "grading runner")
             == Path(__file__).resolve(), "grading manifest binds another runner")
    _require(_source_binding_path(bindings["driver"], repository, "grading driver")
             == Path(grader_driver.__file__).resolve(), "grading manifest binds another driver")
    freeze = pipeline.load_json(freeze_path, "grading manifest freeze")
    order = pipeline.load_json(order_path, "grading manifest order")
    validate_manifest_plan(manifest, order)
    mapping_index_path = pipeline.verify_artifact_ref(
        bindings["mapping_index"], root, "grading mapping index"
    )
    _, mapping_by_cell = _validate_mapping_index(mapping_index_path, root, order)
    canary_path = pipeline.verify_artifact_ref(
        bindings["canary_manifest"], root, "grading canary manifest"
    )
    _validate_canary(canary_path, root, freeze)
    started_path = pipeline.verify_artifact_ref(
        bindings["control"], root, "grading start control"
    )
    _require(started_path == layout["started"], "grading start control path is not canonical")
    runner_id = _runner_id(
        freeze_ref=bindings["freeze"],
        order_ref=bindings["run_order"],
        mapping_ref=bindings["mapping_index"],
        canary_ref=bindings["canary_manifest"],
        runner_ref=bindings["runner"],
        driver_ref=bindings["driver"],
    )
    _require_frozen_runner_sources(
        freeze,
        runner_ref=bindings["runner"],
        driver_ref=bindings["driver"],
    )
    _require(
        runner_id == manifest["runner_id"]
        and manifest["freeze_id"] == freeze["freeze_id"]
        and manifest["protocol_id"] == freeze["protocol_id"]
        and manifest["candidate_commit"] == freeze["repositories"]["aimwright"]["commit"],
        "grading manifest identity differs from frozen inputs",
    )
    started = pipeline.load_json(started_path, "grading runner start")
    _require(started == {
        "schema_version": 1,
        "kind": "aimwright-grading-runner-start-v1",
        "algorithm": ALGORITHM,
        "runner_id": runner_id,
        "freeze": bindings["freeze"],
        "run_order": bindings["run_order"],
        "mapping_index": bindings["mapping_index"],
        "canary_manifest": bindings["canary_manifest"],
        "runner": bindings["runner"],
        "driver": bindings["driver"],
        "retry_policy": "any-failure-terminates-no-retry",
    }, "grading runner start record drifted")

    ledger_paths = [
        pipeline.verify_artifact_ref(ref, root, "grading ledger manifest event")
        for ref in manifest["ledger"]["events"]
    ]
    _require(ledger_paths == _regular_json_files(layout["ledger"]),
             "grading ledger has a missing, extra, reordered, or unmanifested event")
    previous: str | None = None
    ledger_events: list[dict[str, Any]] = []
    for index, ledger_path in enumerate(ledger_paths, 1):
        event = _verify_ledger_event(
            ledger_path, root, expected_index=index, previous=previous,
            runner_id=runner_id,
        )
        _require(event["event"] != "failure",
                 "complete grading manifest contains a failed attempt")
        ledger_events.append(event)
        previous = pipeline.sha256_file(ledger_path)
    _require(
        manifest["ledger"]["event_count"] == len(ledger_paths)
        and manifest["ledger"]["merkle_root_sha256"]
        == pipeline.merkle_root(manifest["ledger"]["events"]),
        "grading ledger count or Merkle root differs",
    )
    ledger_by_path = {path: event for path, event in zip(ledger_paths, ledger_events)}

    core_by_cell = {row["run_id"]: row for row in order["core"]["runs"]}
    independent_records: dict[str, dict[str, Path]] = {}
    independent_record_refs: dict[str, dict[str, dict[str, str]]] = {}
    expected_entry_paths: set[Path] = set()
    expected_marker_paths: set[Path] = set()
    expected_execution_dirs: set[Path] = set()
    expected_record_paths: set[Path] = set()
    expected_ledger_paths: set[Path] = set()
    all_records: list[dict[str, Any]] = []
    execution_start_times: list[datetime] = []
    for expected_index, (schedule, row) in enumerate(
        zip(order["grading"]["entries"], manifest["independent_executions"]), 1
    ):
        _require(
            schedule["schedule_index"] == expected_index
            and row["schedule_index"] == expected_index
            and row["cell_id"] == schedule["cell_id"]
            and row["grader_id"] == schedule["grader_id"]
            and row["core_order_index"]
            == core_by_cell[schedule["cell_id"]]["order_index"],
            "independent manifest row differs from global frozen schedule",
        )
        cell_id = row["cell_id"]
        mapping_path = mapping_by_cell[cell_id]
        mapping, _, _ = pipeline.verify_blind_mapping(mapping_path, root)
        bundle_path = pipeline.verify_artifact_ref(
            {"path": mapping["bundle"]["path"], "sha256": mapping["bundle"]["sha256"]},
            root,
            "manifest independent bundle",
        )
        entry_path = pipeline.verify_artifact_ref(row["entry"], root, "independent entry")
        canonical_entry_path = layout["entries_independent"] / f"{expected_index:03d}.json"
        _require(entry_path == canonical_entry_path, "independent entry path is non-canonical")
        expected_entry = _entry_value(
            runner_id=runner_id,
            freeze=freeze,
            phase="independent",
            schedule_index=expected_index,
            core_order_index=row["core_order_index"],
            cell_id=cell_id,
            grader_id=row["grader_id"],
            role="independent",
            schedule_entry=schedule,
            mapping_ref=pipeline.artifact_ref(mapping_path, root),
            bundle_ref=pipeline.artifact_ref(bundle_path, root),
            canary_ref=bindings["canary_manifest"],
        )
        _require(pipeline.load_json(entry_path, "independent runner entry") == expected_entry,
                 "independent runner entry drifted")
        marker_path = pipeline.verify_artifact_ref(
            row["exposure_marker"], root, "independent exposure marker"
        )
        _require(marker_path == layout["markers_independent"] / f"{expected_index:03d}.json",
                 "independent exposure marker path is non-canonical")
        marker = pipeline.load_json(marker_path, "independent exposure marker")
        _require(marker == control.expected_exposure_marker(entry_path),
                 "independent exposure marker drifted")
        pipeline.validate_with_schema(marker, MARKER_SCHEMA)
        execution_path = pipeline.verify_artifact_ref(
            row["execution"], root, "independent execution"
        )
        canonical_execution = (
            layout["executions_independent"]
            / f"{expected_index:03d}/grader-execution.json"
        )
        _require(execution_path == canonical_execution,
                 "independent execution path is non-canonical")
        record_path = pipeline.verify_artifact_ref(
            row["record"], root, "independent record"
        )
        record = pipeline.load_grader_record(record_path, bundle_path, root)
        _require(
            record["grader_id"] == row["grader_id"]
            and record["role"] == "independent"
            and record["_execution_path"] == execution_path
            and record["_verified_execution"]["cell_id"] == cell_id,
            "independent record differs from its scheduled execution",
        )
        attempt_path = pipeline.verify_artifact_ref(
            row["attempt_ledger"], root, "independent attempt ledger"
        )
        success_path = pipeline.verify_artifact_ref(
            row["success_ledger"], root, "independent success ledger"
        )
        attempt = ledger_by_path.get(attempt_path)
        success = ledger_by_path.get(success_path)
        validate_ledger_pair(
            attempt,
            success,
            ordinal=expected_index,
            row=row,
            label="independent",
        )
        independent_records.setdefault(cell_id, {})[row["grader_id"]] = record_path
        independent_record_refs.setdefault(cell_id, {})[row["grader_id"]] = row["record"]
        expected_entry_paths.add(entry_path)
        expected_marker_paths.add(marker_path)
        expected_execution_dirs.add(execution_path.parent)
        expected_record_paths.add(record_path)
        expected_ledger_paths.update((attempt_path, success_path))
        all_records.append(record)
        execution_start_times.append(
            datetime.fromisoformat(
                record["_verified_execution"]["started_at"].replace("Z", "+00:00")
            )
        )

    _require(len(independent_records) == 108,
             "independent manifest does not cover exactly 108 cells")
    adjudication_by_cell: dict[str, Path] = {}
    expected_adjudication_cells: list[str] = []
    for core_run in sorted(order["core"]["runs"], key=lambda item: item["order_index"]):
        cell_id = core_run["run_id"]
        pair = independent_records[cell_id]
        bundle_mapping, _, _ = pipeline.verify_blind_mapping(mapping_by_cell[cell_id], root)
        bundle_path = pipeline.verify_artifact_ref(
            {
                "path": bundle_mapping["bundle"]["path"],
                "sha256": bundle_mapping["bundle"]["sha256"],
            },
            root,
            "adjudication trigger bundle",
        )
        first = pipeline.load_grader_record(pair["grader-terra"], bundle_path, root)
        second = pipeline.load_grader_record(pair["grader-54"], bundle_path, root)
        if pipeline.adjudication_triggers(first, second):
            expected_adjudication_cells.append(cell_id)
    validate_adjudication_selection(
        manifest["adjudications"], expected_adjudication_cells
    )
    _require(
        manifest["adjudication_count"] == len(expected_adjudication_cells),
        "adjudication count differs from the preregistered trigger set",
    )

    for adjudication_position, row in enumerate(manifest["adjudications"], 1):
        cell_id = row["cell_id"]
        core_order_index = core_by_cell[cell_id]["order_index"]
        derived_index = 216 + core_order_index
        _require(
            row["schedule_index"] == derived_index
            and row["core_order_index"] == core_order_index,
            "adjudication derived schedule index is wrong",
        )
        mapping_path = mapping_by_cell[cell_id]
        mapping, _, _ = pipeline.verify_blind_mapping(mapping_path, root)
        bundle_path = pipeline.verify_artifact_ref(
            {"path": mapping["bundle"]["path"], "sha256": mapping["bundle"]["sha256"]},
            root,
            "manifest adjudication bundle",
        )
        pair = independent_records[cell_id]
        pair_refs = [
            independent_record_refs[cell_id]["grader-terra"],
            independent_record_refs[cell_id]["grader-54"],
        ]
        first = pipeline.load_grader_record(pair["grader-terra"], bundle_path, root)
        second = pipeline.load_grader_record(pair["grader-54"], bundle_path, root)
        triggers = pipeline.adjudication_triggers(first, second)
        _require(row["triggers"] == triggers and row["independent_records"] == pair_refs,
                 "adjudication trigger/basis was selected by the caller")
        entry_path = pipeline.verify_artifact_ref(row["entry"], root, "adjudication entry")
        _require(entry_path == layout["entries_adjudication"] / f"{derived_index:03d}.json",
                 "adjudication entry path is non-canonical")
        expected_entry = _entry_value(
            runner_id=runner_id,
            freeze=freeze,
            phase="adjudication",
            schedule_index=derived_index,
            core_order_index=core_order_index,
            cell_id=cell_id,
            grader_id=grader_roster.ADJUDICATOR_ID,
            role="adjudicator",
            schedule_entry=None,
            mapping_ref=pipeline.artifact_ref(mapping_path, root),
            bundle_ref=pipeline.artifact_ref(bundle_path, root),
            canary_ref=bindings["canary_manifest"],
            independent_refs=pair_refs,
            triggers=triggers,
        )
        _require(pipeline.load_json(entry_path, "adjudication runner entry") == expected_entry,
                 "adjudication runner entry drifted")
        marker_path = pipeline.verify_artifact_ref(
            row["exposure_marker"], root, "adjudication exposure marker"
        )
        _require(marker_path == layout["markers_adjudication"] / f"{derived_index:03d}.json",
                 "adjudication exposure marker path is non-canonical")
        _require(
            pipeline.load_json(marker_path, "adjudication exposure marker")
            == control.expected_exposure_marker(entry_path),
            "adjudication exposure marker drifted",
        )
        execution_path = pipeline.verify_artifact_ref(
            row["execution"], root, "adjudication execution"
        )
        _require(
            execution_path
            == layout["executions_adjudication"]
            / f"{derived_index:03d}/grader-execution.json",
            "adjudication execution path is non-canonical",
        )
        record_path = pipeline.verify_artifact_ref(
            row["record"], root, "adjudication record"
        )
        record = pipeline.load_grader_record(record_path, bundle_path, root)
        _require(
            record["grader_id"] == grader_roster.ADJUDICATOR_ID
            and record["role"] == "adjudicator"
            and record["_execution_path"] == execution_path
            and record["_verified_execution"]["cell_id"] == cell_id,
            "adjudicator record differs from its derived execution",
        )
        attempt_path = pipeline.verify_artifact_ref(
            row["attempt_ledger"], root, "adjudication attempt ledger"
        )
        success_path = pipeline.verify_artifact_ref(
            row["success_ledger"], root, "adjudication success ledger"
        )
        attempt = ledger_by_path.get(attempt_path)
        success = ledger_by_path.get(success_path)
        validate_ledger_pair(
            attempt,
            success,
            ordinal=216 + adjudication_position,
            row=row,
            label="adjudication",
        )
        adjudication_by_cell[cell_id] = record_path
        expected_entry_paths.add(entry_path)
        expected_marker_paths.add(marker_path)
        expected_execution_dirs.add(execution_path.parent)
        expected_record_paths.add(record_path)
        expected_ledger_paths.update((attempt_path, success_path))
        all_records.append(record)
        execution_start_times.append(
            datetime.fromisoformat(
                record["_verified_execution"]["started_at"].replace("Z", "+00:00")
            )
        )

    _require(expected_ledger_paths == set(ledger_paths),
             "grading ledger contains an unbound attempt or omits a canonical attempt")
    pipeline._require_fresh_grader_sessions(
        all_records, distinct_grader_ids=False
    )
    validate_global_execution_order(execution_start_times)
    _require(
        set(_regular_json_files(layout["entries_independent"]))
        | set(_regular_json_files(layout["entries_adjudication"]))
        == expected_entry_paths,
        "grading entry inventory has a missing or extra entry",
    )
    _require(
        set(_regular_json_files(layout["markers_independent"]))
        | set(_regular_json_files(layout["markers_adjudication"]))
        == expected_marker_paths,
        "grading exposure inventory has a missing or extra marker",
    )
    actual_execution_dirs: set[Path] = set()
    for phase_dir in (
        layout["executions_independent"],
        layout["executions_adjudication"],
    ):
        for item in phase_dir.iterdir():
            _require(item.is_dir() and not item.is_symlink(),
                     "grading executions contain a special/non-directory entry")
            actual_execution_dirs.add(item.resolve())
    _require(actual_execution_dirs == expected_execution_dirs,
             "grading executions contain a missing or extra execution")
    _require(set(_regular_json_files(layout["records"])) == expected_record_paths,
             "grading record inventory has a missing or extra record")

    expected_core_order = [
        row["run_id"]
        for row in sorted(order["core"]["runs"], key=lambda item: item["order_index"])
    ]
    _require(
        [row["cell_id"] for row in manifest["resolutions"]] == expected_core_order
        and manifest["resolution_count"] == 108,
        "grading resolutions do not cover exact core order",
    )
    expected_resolution_paths: set[Path] = set()
    for row in manifest["resolutions"]:
        cell_id = row["cell_id"]
        pair_refs = [
            independent_record_refs[cell_id]["grader-terra"],
            independent_record_refs[cell_id]["grader-54"],
        ]
        adjudicator_path = adjudication_by_cell.get(cell_id)
        _require(
            row["core_order_index"] == core_by_cell[cell_id]["order_index"]
            and row["mapping"] == pipeline.artifact_ref(mapping_by_cell[cell_id], root)
            and row["independent_records"] == pair_refs
            and row["adjudicator_record"]
            == (
                pipeline.artifact_ref(adjudicator_path, root)
                if adjudicator_path is not None else None
            ),
            "grading resolution manifest row selects non-canonical inputs",
        )
        resolution_path = pipeline.verify_artifact_ref(
            row["resolution"], root, "canonical grading resolution"
        )
        resolution = pipeline.verify_grading_resolution(resolution_path, root)
        _require(
            resolution["cell_id"] == cell_id
            and resolution["mapping"] == row["mapping"]
            and resolution["independent_records"] == row["independent_records"]
            and resolution["adjudicator_record"] == row["adjudicator_record"],
            "grading resolution differs from manifest-selected canonical inputs",
        )
        expected_resolution_paths.add(resolution_path)
    _require(set(_regular_json_files(layout["resolutions"])) == expected_resolution_paths,
             "grading resolution inventory has a missing or extra record")
    expected_files = {
        layout["started"],
        layout["manifest"],
        *expected_entry_paths,
        *expected_marker_paths,
        *expected_ledger_paths,
        *expected_record_paths,
        *expected_resolution_paths,
    }
    for execution_dir in expected_execution_dirs:
        expected_files.update(
            item.resolve()
            for item in execution_dir.iterdir()
            if item.is_file() and not item.is_symlink()
        )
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
    } | expected_execution_dirs
    validate_closed_control_tree(
        layout["base"],
        expected_files=expected_files,
        expected_directories=expected_directories,
    )
    return manifest


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    run_parser = subparsers.add_parser("run", help="execute the complete one-shot grading phase")
    run_parser.add_argument("--evidence-root", type=Path, required=True)
    run_parser.add_argument(
        "--mapping-index",
        type=Path,
        required=True,
        help="complete verified blind-stage manifest for the frozen 108 cells",
    )
    run_parser.add_argument("--canary-manifest", type=Path, required=True)
    run_parser.add_argument("--temp-root", type=Path, required=True)
    run_parser.add_argument("--codex", type=Path, default=grader_driver.DEFAULT_CODEX)
    run_parser.add_argument("--auth-file", type=Path, default=grader_driver.DEFAULT_AUTH)
    run_parser.add_argument("--timeout", type=float, default=240.0)
    verify_parser = subparsers.add_parser("verify", help="replay a complete grading manifest")
    verify_parser.add_argument("--evidence-root", type=Path, required=True)
    verify_parser.add_argument("--manifest", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.command == "run":
            result = run(args)
        else:
            verify_manifest(args.manifest.resolve(), args.evidence_root.resolve())
            result = args.manifest.resolve()
    except (
        GradingRunnerError,
        control.GradingControlError,
        pipeline.EvidenceError,
        grader_driver.GraderDriverError,
        OSError,
        UnicodeError,
    ) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
