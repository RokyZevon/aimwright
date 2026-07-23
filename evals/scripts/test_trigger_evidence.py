#!/usr/bin/env python3
"""Mutation tests for strict trigger evidence reconstruction."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import evidence_pipeline as pipeline
from test_trigger_driver import TriggerDriverTests


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def trigger_rows() -> list[dict[str, object]]:
    suite = pipeline.load_json(pipeline.DEFAULT_TRIGGER_CASES)
    rows: list[dict[str, object]] = []
    for case in suite["cases"]:
        for arm in ("superpowers", "aimwright"):
            for replicate in (1, 2, 3):
                expected = set(case["expected_aimwright_injections"])
                observed = set(expected) if arm == "aimwright" else set()
                rows.append({
                    "case_id": case["id"],
                    "case_class": case["class"],
                    "arm": arm,
                    "replicate": replicate,
                    "observation": {
                        "injection_events": [],
                        "all_injected_skills": sorted(observed),
                        "arm_injected_skills": sorted(observed),
                    },
                    "scoring": {
                        "run_valid": True,
                        "expected_aimwright_injections": (
                            list(expected) if arm == "aimwright" else None
                        ),
                        "exact_route_match": True if arm == "aimwright" else None,
                        "true_positives": len(expected) if arm == "aimwright" else None,
                        "false_positives": 0 if arm == "aimwright" else None,
                        "false_negatives": 0 if arm == "aimwright" else None,
                        "invalid_reason": None,
                    },
                })
    return rows


class TriggerRunFixture:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.path = root / "trigger-run.json"
        self.protocol = pipeline.load_json(pipeline.DEFAULT_PROTOCOL)
        suite = pipeline.load_json(pipeline.DEFAULT_TRIGGER_CASES)
        self.case = next(item for item in suite["cases"] if item["id"] == "TR-P01")
        self.expected = {
            "run_id": "trigger/TR-P01/r1/aimwright",
            "order_index": 1,
            "case_id": "TR-P01",
            "arm": "aimwright",
            "replicate": 1,
        }
        self.freeze = {
            "freeze_id": "a" * 64,
            "protocol_id": self.protocol["protocol_id"],
            "inputs": {"protocol": {"sha256": pipeline.sha256_file(pipeline.DEFAULT_PROTOCOL)}},
            "codex": {"resolved_path": "/Applications/ChatGPT.app/Contents/Resources/codex"},
            "execution_bindings": {
                "codex": {
                    "version": self.protocol["baseline"]["codex_version"],
                    "sha256": self.protocol["baseline"]["codex_sha256"],
                },
                "aimwright": {"commit": "b" * 40, "git_archive_sha256": "c" * 64},
                "superpowers": {"commit": "d" * 40, "git_archive_sha256": "e" * 64},
                "trigger": {
                    "case_suite_sha256": pipeline.sha256_file(pipeline.DEFAULT_TRIGGER_CASES),
                    "fixture_sha256": "f" * 64,
                    "workspace_initial_commit": "1" * 40,
                },
                "harness": {"fingerprint_sha256": "2" * 64},
            },
        }
        mode = self.case["collaboration_mode"]
        profile = pipeline.trigger_contract.appserver_permission_profile(
            mode,
            workspace_writes="forbidden",
        )
        stdout = b"".join(
            (
                pipeline.canonical_json_bytes(event) + b"\n"
                for event in (
                    {
                        "type": "thread.started",
                        "transport": "app-server",
                        "collaboration_mode": mode,
                        "active_permission_profile": profile,
                        "request": {},
                    },
                    {
                        "type": "turn.started",
                        "transport": "app-server",
                        "collaboration_mode": mode,
                        "active_permission_profile": profile,
                        "request": {
                            "collaborationMode": (
                                pipeline.trigger_contract.appserver_collaboration_mode(
                                    mode
                                )
                            )
                        },
                    },
                    {"type": "turn.completed"},
                )
            )
        )
        stderr = (
            "[codex.skill.injected] tag value contains invalid characters: "
            "aimwright:shape-goal\n"
        ).encode()
        prompt = pipeline._render_trigger_prompt(self.case, "aimwright").encode()
        (root / "stdout.jsonl").write_bytes(stdout)
        (root / "stderr.log").write_bytes(stderr)
        (root / "rendered-prompt.txt").write_bytes(prompt)
        event = {
            "raw_line": stderr.decode().strip(),
            "qualified_skill": "aimwright:shape-goal",
        }
        self.record = {
            "$schema": "./schemas/trigger-run.schema.json",
            "schema_version": 1,
            "freeze_id": self.freeze["freeze_id"],
            "protocol_id": self.protocol["protocol_id"],
            "suite_id": "aimwright-trigger-routing-v1",
            "case_id": "TR-P01",
            "case_class": "positive",
            "arm": "aimwright",
            "replicate": 1,
            "order_index": 1,
            "started_at": "2026-07-22T00:00:00Z",
            "duration_ms": 10,
            "environment": {
                "codex_binary": self.freeze["codex"]["resolved_path"],
                "codex_version": self.freeze["execution_bindings"]["codex"]["version"],
                "codex_binary_sha256": self.freeze["execution_bindings"]["codex"]["sha256"],
                "protocol_sha256": self.freeze["inputs"]["protocol"]["sha256"],
                "model": self.protocol["baseline"]["model"],
                "reasoning_effort": self.protocol["baseline"]["reasoning_effort"],
                "arm_payload_ref": "aimwright@git:" + "b" * 40,
                "arm_payload_sha256": "c" * 64,
                "case_suite_sha256": pipeline.sha256_file(pipeline.DEFAULT_TRIGGER_CASES),
                "workspace_fixture_sha256": "f" * 64,
                "workspace_initial_commit": "1" * 40,
                "harness_sha256": "2" * 64,
            },
            "isolation": TriggerDriverTests()._isolation_evidence(),
            "artifacts": {
                "stdout_jsonl": "stdout.jsonl",
                "stderr_log": "stderr.log",
                "rendered_prompt_sha256": pipeline.sha256_bytes(prompt),
            },
            "process": {
                "exit_code": 0,
                "stdout_has_thread_started": True,
                "stdout_has_turn_started": True,
                "stdout_has_turn_completed": True,
                "unparsed_injection_markers": [],
            },
            "observation": {
                "injection_events": [event],
                "all_injected_skills": ["aimwright:shape-goal"],
                "arm_injected_skills": ["aimwright:shape-goal"],
            },
            "scoring": {
                "run_valid": True,
                "expected_aimwright_injections": ["aimwright:shape-goal"],
                "exact_route_match": True,
                "true_positives": 1,
                "false_positives": 0,
                "false_negatives": 0,
                "invalid_reason": None,
            },
        }
        self.write(self.record)

    def write(self, record: dict[str, object]) -> None:
        write_json(self.path, record)
        files = {}
        for name in ("stdout.jsonl", "stderr.log", "rendered-prompt.txt", "trigger-run.json"):
            path = self.root / name
            digest = pipeline.sha256_file(path)
            files[name] = {
                "executed_sha256": digest,
                "sha256": digest,
                "bytes": path.stat().st_size,
            }
        write_json(self.root / "artifact-hashes.json", {"schema_version": 1, "files": files})


class TriggerEvidenceTests(unittest.TestCase):
    def test_raw_trigger_run_is_semantically_recomputed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = TriggerRunFixture(Path(temp))
            cases = {fixture.case["id"]: fixture.case}
            pipeline._verify_trigger_run_binding(
                fixture.path, fixture.expected, fixture.freeze, fixture.protocol, cases
            )
            mutations = []
            observed = copy.deepcopy(fixture.record)
            observed["observation"]["arm_injected_skills"] = []
            mutations.append((observed, "observation"))
            classified = copy.deepcopy(fixture.record)
            classified["case_class"] = "boundary"
            mutations.append((classified, "class binding"))
            scored = copy.deepcopy(fixture.record)
            scored["scoring"]["true_positives"] = 0
            mutations.append((scored, "scoring"))
            for mutated, message in mutations:
                fixture.write(mutated)
                with self.subTest(message=message), self.assertRaisesRegex(
                    pipeline.EvidenceError, message
                ):
                    pipeline._verify_trigger_run_binding(
                        fixture.path, fixture.expected, fixture.freeze,
                        fixture.protocol, cases,
                    )
                fixture.write(fixture.record)

    def test_trigger_thresholds_and_zero_denominator_fail_closed(self) -> None:
        rows = trigger_rows()
        stats = pipeline._trigger_statistics(rows)
        self.assertEqual("pass", stats["status"])
        self.assertEqual(9, next(
            item["exact_route_matches"] for item in stats["aimwright"]["classes"]
            if item["class"] == "explicit"
        ))

        failures = copy.deepcopy(rows)
        positives = [item for item in failures if item["arm"] == "aimwright" and item["case_class"] == "positive"]
        for item in positives[:2]:
            item["scoring"].update({
                "exact_route_match": False, "true_positives": 0, "false_negatives": 1,
            })
        self.assertEqual("fail", pipeline._trigger_statistics(failures)["status"])

        no_injections = copy.deepcopy(rows)
        for item in no_injections:
            if item["arm"] == "aimwright":
                expected = item["scoring"]["expected_aimwright_injections"] or []
                item["scoring"].update({
                    "exact_route_match": not expected,
                    "true_positives": 0,
                    "false_positives": 0,
                    "false_negatives": len(expected),
                })
        zero = pipeline._trigger_statistics(no_injections)
        self.assertEqual(0, zero["aimwright"]["precision"]["denominator"])
        self.assertEqual("fail", zero["status"])

    def test_manifest_leaf_mutation_or_deleted_cell_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "evals" / "release-evidence"
            root.mkdir(parents=True)
            rows = trigger_rows()
            selected = {}
            records = {}
            for index, row in enumerate(rows):
                run_id = f"trigger/{row['case_id']}/r{row['replicate']}/{row['arm']}"
                path = root / "results" / f"{index:03d}.trigger-run.json"
                write_json(path, {"index": index})
                selected[run_id] = path
                records[run_id] = row
            freeze_path = root.parent / "freeze.json"
            order_path = root.parent / "run-order.json"
            execution_path = root / "execution-manifest.json"
            for path in (freeze_path, order_path, execution_path):
                write_json(path, {"path": path.name})
            context = {
                "root": root,
                "freeze_path": freeze_path,
                "order_path": order_path,
                "execution_path": execution_path,
                "freeze": {
                    "protocol_id": "aimwright-v0.1.0-effectiveness-v1",
                    "freeze_id": "a" * 64,
                    "repositories": {"aimwright": {"commit": "b" * 40}},
                    "inputs": {"trigger_registry": {"sha256": "c" * 64}},
                    "execution_bindings": {
                        "harness": {
                            "trigger_run_schema": {"sha256": "d" * 64},
                            "trigger_evidence_manifest_schema": {"sha256": "f" * 64},
                        }
                    },
                },
                "execution": {"execution_root_sha256": "e" * 64},
                "selected": {"trigger": selected},
                "records": {"trigger": records},
            }
            manifest = pipeline._computed_trigger_manifest(context)
            manifest_path = root / "trigger-manifest.json"
            write_json(manifest_path, manifest)
            with mock.patch.object(pipeline, "verify_execution_selection", return_value=context):
                self.assertEqual(manifest, pipeline.verify_trigger_manifest(manifest_path, root))
                mutated = copy.deepcopy(manifest)
                mutated["leaves"][0]["sha256"] = "f" * 64
                write_json(manifest_path, mutated)
                with self.assertRaisesRegex(pipeline.EvidenceError, "differs"):
                    pipeline.verify_trigger_manifest(manifest_path, root)
                deleted = copy.deepcopy(manifest)
                deleted["leaves"].pop()
                deleted["leaf_count"] = 107
                write_json(manifest_path, deleted)
                with self.assertRaises(pipeline.EvidenceError):
                    pipeline.verify_trigger_manifest(manifest_path, root)


if __name__ == "__main__":
    unittest.main()
