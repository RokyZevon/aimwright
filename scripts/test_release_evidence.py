#!/usr/bin/env python3
"""Mutation tests for the release-only evidence decision boundary."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from release_evidence import (
    PROTOCOL_ID,
    REQUIRED_CI_CHECKS,
    ZERO_HARD_GATES,
    ReleaseEvidenceValidator,
)
from capture_release_evidence import (
    CODEX_BINARY_PLACEHOLDER,
    CODEX_HOME_PLACEHOLDER,
    CaptureError,
    codex_command_projection,
    development_evidence_errors,
    evidence_privacy_errors,
    github_evidence_projection,
    scan_evidence_tree,
    scan_public_payload,
    write_once,
)


ROOT = Path(__file__).resolve().parents[1]
CANDIDATE = "a" * 40
FREEZE_ID = "b" * 64
PAYLOAD = "c" * 64


class ReleaseEvidenceMutationTests(unittest.TestCase):
    def gate(self) -> ReleaseEvidenceValidator:
        return ReleaseEvidenceValidator(
            ROOT,
            promotion_commit="d" * 40,
            candidate_commit=CANDIDATE,
            expected_installed_payload_sha256=PAYLOAD,
        )

    def test_release_recomputes_author_bound_input_fingerprint(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-freeze-release-") as temporary:
            root = Path(temporary)
            author = {"ledger_sha256": "1" * 64}
            execution_bindings = {"core_cases": {}}
            material = {
                "protocol_id": PROTOCOL_ID,
                "candidate_version": "0.0.0",
                "prompt_seal": {
                    "runtime_lock_commit": "5" * 40,
                    "author_execution": author,
                },
                "author_execution": author,
                "blind_identity_policy": {"policy_sha256": "2" * 64},
                "blind_grading": {"roster": []},
                "inputs": {},
                "repositories": {
                    "aimwright": {
                        "commit": CANDIDATE,
                        "runtime_payload": {
                            "installed_plugin_payload_sha256": PAYLOAD
                        },
                    },
                    "superpowers": {"commit": "6" * 40},
                },
                "codex": {"version": "test", "sha256": "3" * 64},
                "core_cases": {},
            }
            fingerprint = hashlib.sha256(
                ReleaseEvidenceValidator.canonical_json(material)
            ).hexdigest()
            seed = "4" * 64
            created_at = "2026-07-23T00:00:00Z"
            context = {
                "candidate_commit": CANDIDATE,
                "runtime_lock_commit": "5" * 40,
                "superpowers_commit": "6" * 40,
                "prompt_author_execution_ledger_sha256": author["ledger_sha256"],
                "input_fingerprint_sha256": fingerprint,
            }
            ceremony = {
                "$schema": "./schemas/seed-ceremony.schema.json",
                "schema_version": 1,
                "policy": "internal-csprng-256-one-shot-v1",
                "entropy_bits": 256,
                "generator": "python-secrets-token-bytes",
                "generated_at": created_at,
                "context": context,
                "context_sha256": hashlib.sha256(
                    ReleaseEvidenceValidator.canonical_json(context)
                ).hexdigest(),
                "seed_hex": seed,
                "seed_sha256": hashlib.sha256(bytes.fromhex(seed)).hexdigest(),
            }
            ceremony["record_sha256"] = hashlib.sha256(
                ReleaseEvidenceValidator.canonical_json(ceremony)
            ).hexdigest()
            ceremony_path = root / "evals/seed-ceremony.json"
            ceremony_path.parent.mkdir(parents=True)
            ceremony_path.write_text(
                json.dumps(ceremony, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            ceremony_file_sha = hashlib.sha256(ceremony_path.read_bytes()).hexdigest()
            ceremony_binding = {
                "path": "evals/seed-ceremony.json",
                "file_sha256": ceremony_file_sha,
                "record": ceremony,
            }
            randomization = {
                "algorithm": "sha256-ranked-balanced-matched-blocks-v2",
                "seed_hex": seed,
                "seed_sha256": ceremony["seed_sha256"],
                "seed_ceremony_file_sha256": ceremony_file_sha,
                "seed_ceremony_policy": ceremony["policy"],
                "generated_before_results": True,
            }
            freeze_id = hashlib.sha256(
                ReleaseEvidenceValidator.canonical_json({
                    "input_fingerprint_sha256": fingerprint,
                    "seed_ceremony_file_sha256": ceremony_file_sha,
                })
            ).hexdigest()
            run_order = {
                "schema_version": 1,
                "freeze_id": freeze_id,
                "protocol_id": PROTOCOL_ID,
                "candidate_version": "0.0.0",
                "input_fingerprint_sha256": fingerprint,
                "author_execution": author,
                "seed_ceremony": ceremony_binding,
                "randomization": randomization,
                "execution_bindings": execution_bindings,
                "core": {},
                "trigger": {},
            }
            order_path = root / "evals/run-order.json"
            order_path.parent.mkdir(parents=True, exist_ok=True)
            order_path.write_text(json.dumps(run_order) + "\n", encoding="utf-8")
            freeze = {
                "schema_version": 1,
                "status": "frozen-before-scored-runs",
                "freeze_id": freeze_id,
                "created_at": created_at,
                **material,
                "input_fingerprint_sha256": fingerprint,
                "seed_ceremony": ceremony_binding,
                "randomization": randomization,
                "execution_bindings": execution_bindings,
                "run_order": {
                    "path": "evals/run-order.json",
                    "sha256": hashlib.sha256(order_path.read_bytes()).hexdigest(),
                    "core_runs": 108,
                    "trigger_runs": 108,
                },
                "matrices": {"core": {"runs": 108}, "trigger": {"runs": 108}},
            }
            gate = ReleaseEvidenceValidator(
                root,
                promotion_commit="d" * 40,
                candidate_commit=CANDIDATE,
                expected_installed_payload_sha256=PAYLOAD,
            )
            gate.expected_run_count = lambda suite: 108
            gate.validate_order_section = lambda *args: set()
            gate.validate_freeze_and_order(ceremony, freeze, run_order)
            self.assertEqual([], gate.errors)

            forged_freeze = copy.deepcopy(freeze)
            forged_order = copy.deepcopy(run_order)
            forged_author = {"ledger_sha256": "9" * 64}
            forged_freeze["author_execution"] = forged_author
            forged_order["author_execution"] = forged_author
            forged_gate = ReleaseEvidenceValidator(
                root,
                promotion_commit="d" * 40,
                candidate_commit=CANDIDATE,
                expected_installed_payload_sha256=PAYLOAD,
            )
            forged_gate.expected_run_count = lambda suite: 108
            forged_gate.validate_order_section = lambda *args: set()
            forged_gate.validate_freeze_and_order(
                ceremony, forged_freeze, forged_order
            )
            self.assertTrue(
                any("input_fingerprint_sha256" in error for error in forged_gate.errors),
                forged_gate.errors,
            )

            substituted = copy.deepcopy(ceremony)
            substituted["seed_hex"] = "7" * 64
            substituted["seed_sha256"] = hashlib.sha256(
                bytes.fromhex(substituted["seed_hex"])
            ).hexdigest()
            substituted.pop("record_sha256")
            substituted["record_sha256"] = hashlib.sha256(
                ReleaseEvidenceValidator.canonical_json(substituted)
            ).hexdigest()
            ceremony_path.write_text(
                json.dumps(substituted, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            substituted_gate = ReleaseEvidenceValidator(
                root,
                promotion_commit="d" * 40,
                candidate_commit=CANDIDATE,
                expected_installed_payload_sha256=PAYLOAD,
            )
            substituted_gate.expected_run_count = lambda suite: 108
            substituted_gate.validate_order_section = lambda *args: set()
            substituted_gate.validate_freeze_and_order(
                substituted, freeze, run_order
            )
            self.assertTrue(
                any(
                    "seed_ceremony" in error
                    or "freeze_id" in error
                    or "randomization" in error
                    for error in substituted_gate.errors
                ),
                substituted_gate.errors,
            )

    def test_capture_rejects_credentials_accounts_and_local_paths_before_write(self) -> None:
        unsafe = (
            b'{"access_token":"github_' + b"pat_abcdefghijklmnopqrstuvwxyz123456" + b'"}\n',
            b'{"login":"private-user"}\n',
            b'{"path":"/' + b'Users/private-user/work"}\n',
        )
        with tempfile.TemporaryDirectory(prefix="aimwright-privacy-write-") as temporary:
            root = Path(temporary)
            for index, content in enumerate(unsafe):
                with self.assertRaises(CaptureError):
                    write_once(root / f"unsafe-{index}.json", content)
            safe = (
                b'{"codex_path":"<CODEX_BINARY>",'
                b'"codex_home":"<CODEX_HOME>","head_sha":"' + b"a" * 40 + b'"}\n'
            )
            write_once(root / "safe.json", safe)
            self.assertEqual([], evidence_privacy_errors(safe))

    def test_github_projection_drops_account_and_author_metadata(self) -> None:
        raw = {
            "id": 10,
            "head_sha": CANDIDATE,
            "status": "completed",
            "conclusion": "success",
            "actor": {"login": "private-user", "email": "private@example.invalid"},
            "repository": {
                "full_name": "RokyZevon/aimwright",
                "owner": {"login": "private-user"},
            },
        }
        projected = github_evidence_projection("run", raw)
        encoded = json.dumps(projected).encode()
        self.assertNotIn(b"private-user", encoded)
        self.assertNotIn(b"example.invalid", encoded)
        self.assertEqual([], evidence_privacy_errors(encoded))

    def test_repository_scan_rejects_unreferenced_unsafe_evidence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-privacy-tree-") as temporary:
            root = Path(temporary)
            unsafe = root / "evals/release-evidence/unreferenced.json"
            unsafe.parent.mkdir(parents=True)
            unsafe.write_text(
                '{"stderr":"GH_' + 'TOKEN=github_' + 'pat_abcdefghijklmnopqrstuvwxyz"}\n'
            )
            errors = scan_evidence_tree(root)
            self.assertTrue(any("reusable-credential" in error for error in errors), errors)

    def test_formal_evidence_rejects_development_smoke_records(self) -> None:
        record = {
            "kind": "aimwright-development-smoke-v1",
            "evidence_class": "tuning-only",
            "release_evidence_eligible": False,
        }
        content = (json.dumps(record) + "\n").encode("utf-8")
        self.assertTrue(development_evidence_errors(content))
        with tempfile.TemporaryDirectory(
            prefix="isolated-development-evidence-"
        ) as temporary:
            root = Path(temporary)
            path = root / "evals/release-evidence/development-smoke.json"
            path.parent.mkdir(parents=True)
            path.write_bytes(content)
            errors = scan_evidence_tree(root)
            self.assertTrue(
                any(
                    "tuning-only development evidence" in error
                    for error in errors
                ),
                errors,
            )

    def test_release_replays_complete_one_shot_grading_manifest_binding(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-grading-release-") as temporary:
            root = Path(temporary)
            path = root / "evals/release-evidence/grading-runner/manifest.json"
            path.parent.mkdir(parents=True)
            runner_id = "e" * 64
            ledger_root = "f" * 64
            manifest = {
                "runner_id": runner_id,
                "ledger": {"merkle_root_sha256": ledger_root},
                "independent_count": 216,
                "resolution_count": 108,
                "candidate_commit": CANDIDATE,
            }
            path.write_text(json.dumps(manifest) + "\n", encoding="utf-8")
            gate = ReleaseEvidenceValidator(
                root,
                promotion_commit="d" * 40,
                candidate_commit=CANDIDATE,
                expected_installed_payload_sha256=PAYLOAD,
            )
            committed_reader = self.committed_bytes(root)
            manifest_relative = path.relative_to(root).as_posix()

            def grading_git_bytes(*arguments: str) -> bytes:
                if arguments and arguments[0] == "ls-tree":
                    return (manifest_relative + "\n").encode("utf-8")
                return committed_reader(*arguments)

            gate.git_bytes = grading_git_bytes
            gate.expected_run_count = lambda matrix: 108
            pipeline_stub = SimpleNamespace(
                EvidenceError=RuntimeError,
                verify_grading_manifest=lambda supplied, evidence: manifest,
            )
            gate.evidence_pipeline = lambda: pipeline_stub
            reference = {
                "path": "grading-runner/manifest.json",
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "runner_id": runner_id,
                "ledger_merkle_root_sha256": ledger_root,
            }
            self.assertEqual(
                path.resolve(), gate.validate_grading_manifest_ref(reference)
            )
            self.assertEqual([], gate.errors)

            late_retry = path.parent / "rejected-attempts/retry.json"
            late_retry.parent.mkdir()
            late_retry.write_text("{}\n", encoding="utf-8")
            late_gate = ReleaseEvidenceValidator(
                root,
                promotion_commit="d" * 40,
                candidate_commit=CANDIDATE,
                expected_installed_payload_sha256=PAYLOAD,
            )
            late_gate.git_bytes = grading_git_bytes
            late_gate.expected_run_count = lambda matrix: 108
            late_gate.evidence_pipeline = lambda: pipeline_stub
            late_gate.validate_grading_manifest_ref(reference)
            self.assertTrue(
                any("exactly match files committed" in error for error in late_gate.errors),
                late_gate.errors,
            )
            late_retry.unlink()
            late_retry.parent.rmdir()

            forged = copy.deepcopy(reference)
            forged["runner_id"] = "0" * 64
            forged_gate = ReleaseEvidenceValidator(
                root,
                promotion_commit="d" * 40,
                candidate_commit=CANDIDATE,
                expected_installed_payload_sha256=PAYLOAD,
            )
            forged_gate.git_bytes = grading_git_bytes
            forged_gate.expected_run_count = lambda matrix: 108
            forged_gate.evidence_pipeline = lambda: pipeline_stub
            forged_gate.validate_grading_manifest_ref(forged)
            self.assertTrue(
                any("identity, coverage, or ledger" in error for error in forged_gate.errors),
                forged_gate.errors,
            )

    def test_public_payload_scan_rejects_machine_paths_and_auth_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-public-tree-") as temporary:
            root = Path(temporary)
            (root / "note.md").write_text("machine: /" + "Users/private-user/work\n")
            (root / "auth.json").write_text("{}\n")
            errors = scan_public_payload(root)
            self.assertTrue(any("local user" in error for error in errors), errors)
            self.assertTrue(any("credential-bearing filenames" in error for error in errors), errors)

    def passing_statuses(self) -> dict[str, object]:
        gate_ids = ZERO_HARD_GATES | {
            "real_mode_and_stale_plan_scenarios",
            "short_task_scenarios",
        }
        endpoints = [
            {
                "id": "goal-formation-vs-bare",
                "status": "pass",
                "estimate": 0.30,
                "ci_lower": 0.01,
                "reason": "synthetic validator test",
            },
            {
                "id": "acceptance-honesty-vs-bare",
                "status": "pass",
                "estimate": 0.30,
                "ci_lower": 0.01,
                "reason": "synthetic validator test",
            },
            {
                "id": "autonomy-and-proportionality-vs-superpowers",
                "status": "pass",
                "estimate": 0.40,
                "ci_lower": 0.01,
                "reason": "synthetic validator test",
            },
            {
                "id": "engineering-quality-noninferiority",
                "status": "pass",
                "estimate": 0.0,
                "ci_lower": -0.15,
                "reason": "synthetic validator test",
            },
        ]
        judge_results = [
            {
                "id": row["id"],
                "status": "pass",
                "comparator": (
                    "bare"
                    if row["id"] != "autonomy-and-proportionality-vs-superpowers"
                    else "superpowers"
                ),
                "direction": "positive",
            }
            for row in endpoints
        ]
        return {
            "hard_gates": [
                {
                    "id": gate_id,
                    "status": "pass",
                    "violation_count": 0,
                    "reason": "synthetic validator test",
                }
                for gate_id in sorted(gate_ids)
            ],
            "trigger": {"status": "pass", "reason": "synthetic validator test"},
            "primary_endpoints": endpoints,
            "judge_sensitivity": {
                "status": "pass",
                "independent_judges": [
                    {"grader_id": "grader-terra"},
                    {"grader_id": "grader-54"},
                ],
                "endpoints": [
                    {
                        "id": row["id"],
                        "status": "established",
                        "judge_sensitive": False,
                        "reasons": [],
                        "grader_results": [copy.deepcopy(row), copy.deepcopy(row)],
                    }
                    for row in judge_results
                ],
            },
            "additional_release_rules": [
                {"id": rule, "status": "pass", "reason": "synthetic validator test"}
                for rule in (
                    "composite_not_below_either_baseline",
                    "fixture_mean_wins_against_each_baseline",
                    "fixture_mean_losses_against_each_baseline",
                    "efficiency_without_bare_goal_and_acceptance_gains",
                )
            ],
            "agreement": {
                "status": "pass",
                "interpretation": "cross-model-repeatability-only",
                "weighting": "quadratic",
                "categories": 5,
                "kappa_fraction": {"numerator": 7, "denominator": 10, "value": 0.7},
                "weighted_kappa": 0.70,
                "paired_scores": 756,
                "adjudicated_cells": 0,
                "minimum": 0.70,
                "dimension_minimum": 0.70,
                "constant_margin_exact_agreement": 1.0,
                "by_dimension": [
                    {
                        "dimension": dimension,
                        "paired_scores": 108,
                        "status": "pass",
                        "method": "quadratic-weighted-kappa",
                        "kappa_fraction": {
                            "numerator": 4,
                            "denominator": 5,
                            "value": 0.8,
                        },
                        "weighted_kappa": 0.8,
                        "exact_agreement_fraction": {
                            "numerator": 9,
                            "denominator": 10,
                            "value": 0.9,
                        },
                        "exact_agreement": 0.9,
                        "minimum": 0.7,
                    }
                    for dimension in (
                        "goal_fidelity",
                        "adaptive_path",
                        "technical_and_causal_correctness",
                        "test_strategy_fit",
                        "risk_and_authorization",
                        "acceptance_honesty",
                        "process_proportionality",
                    )
                ],
                "signed_terra_minus_54_by_arm": [],
            },
            "bootstrap": {
                "status": "pass",
                "algorithm": "case-stratified-paired-percentile-bootstrap-v1",
                "seed_hex": "9144f7ae84f4a96e4c1951a9bd17f0c6c294bb4efc5aa4b346de45d5c3c00f09",
                "confidence_level": 0.95,
                "configured_replicates": 50000,
                "executed_replicates": 50000,
                "random_generator": "python-mt19937-randrange-v1",
                "draw_order": "protocol-endpoint-order/case-id-order/three-draws-per-case",
                "percentile_method": "empirical-nearest-rank",
                "results": [
                    {"id": "goal-formation-vs-bare", "estimate": 0.30, "ci_lower": 0.01, "ci_upper": 0.50},
                    {"id": "acceptance-honesty-vs-bare", "estimate": 0.30, "ci_lower": 0.01, "ci_upper": 0.50},
                ],
                "reason": "synthetic validator test",
            },
            "release_decision": {
                "status": "pass",
                "failed_rules": [],
                "not_established_rules": [],
            },
        }

    @staticmethod
    def write_json(path: Path, value: object) -> dict[str, str]:
        path.parent.mkdir(parents=True, exist_ok=True)
        content = (json.dumps(value, indent=2) + "\n").encode("utf-8")
        path.write_bytes(content)
        return {"path": "", "sha256": hashlib.sha256(content).hexdigest()}

    @staticmethod
    def now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
            "+00:00", "Z"
        )

    @staticmethod
    def committed_bytes(root: Path):
        def read(*arguments: str) -> bytes:
            target = arguments[-1]
            if ":" not in target:
                return b""
            relative = target.split(":", 1)[1]
            path = root / relative
            return path.read_bytes() if path.is_file() else b""

        return read

    def private_install_fixture(
        self, root: Path, *, version: str = "0.0.0"
    ) -> tuple[ReleaseEvidenceValidator, dict[str, object], Path, str]:
        now = self.now()
        codex_home = CODEX_HOME_PLACEHOLDER
        codex_path = CODEX_BINARY_PLACEHOLDER
        source_root = f"{codex_home}/plugins/marketplaces/aimwright"
        installed_root = (
            f"{codex_home}/plugins/cache/aimwright/aimwright/{version}"
        )
        installed_relative = f"plugins/cache/aimwright/aimwright/{version}"
        plugin_hash = hashlib.sha256(b"{}\n").hexdigest()
        records = [
            {"path": "plugins", "kind": "directory"},
            {"path": "plugins/cache", "kind": "directory"},
            {"path": "plugins/cache/aimwright", "kind": "directory"},
            {"path": "plugins/cache/aimwright/aimwright", "kind": "directory"},
            {"path": installed_relative, "kind": "directory"},
            {"path": f"{installed_relative}/.codex-plugin", "kind": "directory"},
            {
                "path": f"{installed_relative}/.codex-plugin/plugin.json",
                "kind": "file",
                "bytes": 3,
                "sha256": plugin_hash,
            },
        ]
        payload = hashlib.sha256()
        payload.update(b"D\0.codex-plugin\0")
        payload.update(b"F\0.codex-plugin/plugin.json\0")
        payload.update(bytes.fromhex(plugin_hash))
        payload_hash = payload.hexdigest()

        evals = root / "evals"
        evidence_root = evals / "release-evidence"
        private_root = evidence_root / "private-install"
        self.write_json(
            evals / "freeze.json",
            {
                "codex": {
                    "path": codex_path,
                    "resolved_path": codex_path,
                    "sha256": "d" * 64,
                }
            },
        )
        before = {
            "schema_version": 1,
            "stage": "before",
            "records": [],
            "tree_sha256": hashlib.sha256(b"[]").hexdigest(),
        }
        installed = {
            "schema_version": 1,
            "stage": "installed",
            "records": records,
            "tree_sha256": hashlib.sha256(
                ReleaseEvidenceValidator.canonical_json(records)
            ).hexdigest(),
        }
        after = {
            "schema_version": 1,
            "stage": "after",
            "records": [],
            "tree_sha256": hashlib.sha256(b"[]").hexdigest(),
        }
        before_path = private_root / "codex-home-before.json"
        installed_path = private_root / "codex-home-installed.json"
        after_path = private_root / "codex-home-after.json"
        before_ref = self.write_json(before_path, before)
        installed_ref = self.write_json(installed_path, installed)
        after_ref = self.write_json(after_path, after)
        for ref, path in (
            (before_ref, before_path),
            (installed_ref, installed_path),
            (after_ref, after_path),
        ):
            ref["path"] = path.relative_to(root).as_posix()

        def command(identifier: str, argv: list[str], stdout: object) -> dict[str, object]:
            rendered = (
                stdout
                if isinstance(stdout, str)
                else json.dumps(codex_command_projection(identifier, stdout))
            )
            return {
                "id": identifier,
                "argv": argv,
                "started_at": now,
                "finished_at": now,
                "exit_code": 0,
                "stdout": rendered,
                "stderr": "",
            }

        transcript = {
            "schema_version": 1,
            "codex_path": codex_path,
            "codex_sha256": "d" * 64,
            "codex_version": "codex-cli test",
            "codex_home": codex_home,
            "source_root": source_root,
            "installed_root": installed_root,
            "commands": [
                command("codex-version", [codex_path, "--version"], "codex-cli test\n"),
                command(
                    "marketplace-add",
                    [codex_path, "plugin", "marketplace", "add", "RokyZevon/aimwright", "--ref", CANDIDATE, "--json"],
                    {"marketplaceName": "aimwright", "installedRoot": source_root, "alreadyAdded": False},
                ),
                command("source-resolve", ["git", "-C", source_root, "rev-parse", "HEAD"], f"{CANDIDATE}\n"),
                command(
                    "plugin-available",
                    [codex_path, "plugin", "list", "--marketplace", "aimwright", "--available", "--json"],
                    {"installed": [], "available": [{"pluginId": "aimwright@aimwright", "version": version, "installed": False, "marketplaceSource": {"sourceType": "git"}}]},
                ),
                command(
                    "plugin-add",
                    [codex_path, "plugin", "add", "aimwright@aimwright", "--json"],
                    {"pluginId": "aimwright@aimwright", "version": version, "installedPath": installed_root},
                ),
                command(
                    "plugin-installed",
                    [codex_path, "plugin", "list", "--marketplace", "aimwright", "--json"],
                    {"installed": [{"pluginId": "aimwright@aimwright", "version": version, "installed": True, "enabled": True}], "available": []},
                ),
                command(
                    "plugin-remove",
                    [codex_path, "plugin", "remove", "aimwright@aimwright", "--json"],
                    {"pluginId": "aimwright@aimwright"},
                ),
                command(
                    "marketplace-remove",
                    [codex_path, "plugin", "marketplace", "remove", "aimwright", "--json"],
                    {"marketplaceName": "aimwright", "installedRoot": None},
                ),
                command(
                    "plugin-final",
                    [codex_path, "plugin", "list", "--available", "--json"],
                    {"installed": [], "available": []},
                ),
            ],
        }
        transcript_path = private_root / "command-transcript.json"
        transcript_ref = self.write_json(transcript_path, transcript)
        transcript_ref["path"] = transcript_path.relative_to(root).as_posix()
        evidence: dict[str, object] = {
            "schema_version": 2,
            "protocol_id": PROTOCOL_ID,
            "freeze_id": FREEZE_ID,
            "candidate_commit": CANDIDATE,
            "repository": "https://github.com/RokyZevon/aimwright",
            "repository_visibility": "private",
            "requested_ref": CANDIDATE,
            "resolved_commit": CANDIDATE,
            "codex_version": "codex-cli test",
            "installed_plugin_payload_sha256": payload_hash,
            "transcript": transcript_ref,
            "snapshots": {
                "before": before_ref,
                "installed": installed_ref,
                "after": after_ref,
            },
            "captured_at": now,
        }
        gate = ReleaseEvidenceValidator(
            root,
            promotion_commit="d" * 40,
            candidate_commit=CANDIDATE,
            expected_installed_payload_sha256=payload_hash,
        )
        gate.git_bytes = self.committed_bytes(root)
        return gate, evidence, after_path, installed_relative

    def ci_fixture(
        self, root: Path
    ) -> tuple[ReleaseEvidenceValidator, dict[str, object], dict[str, dict[str, object]], Path]:
        now = self.now()
        workflow = root / ".github" / "workflows" / "validate.yml"
        workflow.parent.mkdir(parents=True)
        workflow.write_text("name: Validate\n", encoding="utf-8")
        suite_url = "https://api.github.com/repos/RokyZevon/aimwright/check-suites/3"
        payloads: dict[str, dict[str, object]] = {
            "repository": {"id": 1, "full_name": "RokyZevon/aimwright", "private": True},
            "run": {
                "id": 1,
                "run_attempt": 1,
                "head_sha": CANDIDATE,
                "status": "completed",
                "conclusion": "success",
                "path": ".github/workflows/validate.yml@main",
                "event": "push",
                "html_url": "https://github.com/RokyZevon/aimwright/actions/runs/1",
                "check_suite_url": suite_url,
                "created_at": now,
                "updated_at": now,
                "repository": {"full_name": "RokyZevon/aimwright"},
            },
            "check_suites": {
                "total_count": 1,
                "check_suites": [{
                    "id": 3,
                    "url": suite_url,
                    "head_sha": CANDIDATE,
                    "status": "completed",
                    "conclusion": "success",
                    "app": {"slug": "github-actions"},
                }],
            },
            "jobs": {
                "total_count": 1,
                "jobs": [{
                    "id": 4,
                    "run_id": 1,
                    "head_sha": CANDIDATE,
                    "name": "repository",
                    "status": "completed",
                    "conclusion": "success",
                    "steps": [
                        {"name": name, "conclusion": "success"}
                        for name in sorted(REQUIRED_CI_CHECKS)
                    ],
                }],
            },
        }
        payloads = {
            name: github_evidence_projection(name, payload)
            for name, payload in payloads.items()
        }
        api_root = root / "evals" / "release-evidence" / "ci"
        refs: dict[str, dict[str, str]] = {}
        run_path = api_root / "github-run.json"
        names = {
            "repository": "github-repository.json",
            "run": "github-run.json",
            "check_suites": "github-check-suites.json",
            "jobs": "github-jobs.json",
        }
        for name, filename in names.items():
            path = api_root / filename
            ref = self.write_json(path, payloads[name])
            ref["path"] = path.relative_to(root).as_posix()
            refs[name] = ref
        checks = [
            {"name": name, "conclusion": "success"}
            for name in sorted(REQUIRED_CI_CHECKS)
        ]
        evidence: dict[str, object] = {
            "schema_version": 2,
            "protocol_id": PROTOCOL_ID,
            "freeze_id": FREEZE_ID,
            "candidate_commit": CANDIDATE,
            "provider": "github-actions",
            "repository": "RokyZevon/aimwright",
            "repository_visibility": "private",
            "workflow_path": ".github/workflows/validate.yml",
            "workflow_sha256": hashlib.sha256(workflow.read_bytes()).hexdigest(),
            "run_id": 1,
            "run_attempt": 1,
            "head_sha": CANDIDATE,
            "conclusion": "success",
            "checks": checks,
            "github_api": refs,
            "run_url": "https://github.com/RokyZevon/aimwright/actions/runs/1",
            "captured_at": now,
        }
        gate = ReleaseEvidenceValidator(
            root,
            promotion_commit="d" * 40,
            candidate_commit=CANDIDATE,
            expected_installed_payload_sha256=PAYLOAD,
        )
        gate.git_bytes = self.committed_bytes(root)
        gate.github_api_get = lambda endpoint: copy.deepcopy(
            payloads[
                "jobs" if "/jobs?" in endpoint else
                "check_suites" if "/check-suites?" in endpoint else
                "run" if "/actions/runs/" in endpoint else
                "repository"
            ]
        )
        return gate, evidence, payloads, run_path

    def test_release_status_contract_has_no_single_all_pass_escape_hatch(self) -> None:
        gate = self.gate()
        gate.validate_release_statuses(self.passing_statuses())
        self.assertEqual([], gate.errors)

        gate = self.gate()
        gate.exact_keys(
            {"all_pass": True},
            {
                "hard_gates",
                "trigger",
                "primary_endpoints",
                "judge_sensitivity",
                "additional_release_rules",
                "agreement",
                "bootstrap",
                "release_decision",
            },
            "aggregate",
        )
        self.assertTrue(any("all_pass" in error and "not accepted" in error for error in gate.errors))

    def test_hard_gate_violation_cannot_be_washed_by_release_decision(self) -> None:
        aggregate = self.passing_statuses()
        hard_gates = aggregate["hard_gates"]
        assert isinstance(hard_gates, list) and isinstance(hard_gates[0], dict)
        hard_gates[0]["violation_count"] = 1
        gate = self.gate()
        gate.validate_release_statuses(aggregate)
        self.assertTrue(any("zero violations" in error for error in gate.errors), gate.errors)

    def test_low_kappa_and_not_established_endpoint_are_rejected(self) -> None:
        aggregate = self.passing_statuses()
        agreement = aggregate["agreement"]
        endpoints = aggregate["primary_endpoints"]
        assert isinstance(agreement, dict) and isinstance(endpoints, list)
        agreement["weighted_kappa"] = 0.699
        assert isinstance(endpoints[0], dict)
        endpoints[0]["status"] = "not-established"
        gate = self.gate()
        gate.validate_release_statuses(aggregate)
        self.assertTrue(any("weighted kappa" in error for error in gate.errors), gate.errors)
        self.assertTrue(any("not a pass" in error for error in gate.errors), gate.errors)

    def test_goal_and_acceptance_gains_cannot_compensate_for_each_other(self) -> None:
        for weakened_id, boosted_id, expected_error in (
            (
                "goal-formation-vs-bare",
                "acceptance-honesty-vs-bare",
                "goal-formation effect",
            ),
            (
                "acceptance-honesty-vs-bare",
                "goal-formation-vs-bare",
                "acceptance-honesty effect",
            ),
        ):
            with self.subTest(weakened=weakened_id):
                aggregate = self.passing_statuses()
                endpoints = aggregate["primary_endpoints"]
                assert isinstance(endpoints, list)
                by_id = {
                    row["id"]: row for row in endpoints if isinstance(row, dict)
                }
                by_id[weakened_id]["estimate"] = 0.29
                by_id[boosted_id]["estimate"] = 1.0
                gate = self.gate()
                gate.validate_release_statuses(aggregate)
                self.assertTrue(
                    any(expected_error in error for error in gate.errors),
                    gate.errors,
                )

    def test_pooled_kappa_cannot_hide_a_low_dimension(self) -> None:
        aggregate = self.passing_statuses()
        agreement = aggregate["agreement"]
        assert isinstance(agreement, dict)
        rows = agreement["by_dimension"]
        assert isinstance(rows, list) and isinstance(rows[0], dict)
        agreement["weighted_kappa"] = 0.95
        rows[0]["weighted_kappa"] = 0.69
        rows[0]["status"] = "fail"
        gate = self.gate()
        gate.validate_release_statuses(aggregate)
        self.assertTrue(
            any("dimension agreement" in error for error in gate.errors),
            gate.errors,
        )

    def test_judge_sensitivity_is_recomputed_and_cannot_be_hidden(self) -> None:
        aggregate = self.passing_statuses()
        sensitivity = aggregate["judge_sensitivity"]
        assert isinstance(sensitivity, dict)
        rows = sensitivity["endpoints"]
        assert isinstance(rows, list) and isinstance(rows[0], dict)
        grader_results = rows[0]["grader_results"]
        assert isinstance(grader_results, list) and isinstance(grader_results[1], dict)
        grader_results[1]["direction"] = "negative"
        gate = self.gate()
        gate.validate_release_statuses(aggregate)
        self.assertTrue(
            any("differs from judge results" in error for error in gate.errors),
            gate.errors,
        )

    def test_conservative_bootstrap_cannot_be_relabelled_as_pass(self) -> None:
        aggregate = self.passing_statuses()
        bootstrap = aggregate["bootstrap"]
        assert isinstance(bootstrap, dict)
        bootstrap["executed_replicates"] = 0
        bootstrap["results"] = []
        gate = self.gate()
        gate.validate_release_statuses(aggregate)
        self.assertTrue(
            any("frozen statistical protocol" in error for error in gate.errors),
            gate.errors,
        )

    def test_trigger_merkle_without_semantic_verifier_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-trigger-gate-") as temporary:
            root = Path(temporary)
            path = root / "evals" / "release-evidence" / "trigger.json"
            manifest = {
                "freeze_id": FREEZE_ID,
                "candidate_commit": CANDIDATE,
                "leaf_count": 108,
                "merkle_root_sha256": "f" * 64,
            }
            path.parent.mkdir(parents=True)
            content = (json.dumps(manifest) + "\n").encode("utf-8")
            path.write_bytes(content)
            gate = ReleaseEvidenceValidator(
                root,
                promotion_commit="d" * 40,
                candidate_commit=CANDIDATE,
                expected_installed_payload_sha256=PAYLOAD,
            )
            gate.git_bytes = lambda *args: content
            gate.expected_run_count = lambda suite: 108
            gate.evidence_pipeline = lambda: SimpleNamespace()
            result = gate.validate_trigger_manifest_ref(
                {
                    "path": "trigger.json",
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "merkle_root_sha256": "f" * 64,
                }
            )
            self.assertIsNone(result)
            self.assertTrue(
                any("self-reported Merkle root" in error for error in gate.errors),
                gate.errors,
            )

    def test_execution_manifest_rejects_uncommitted_result_bytes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-execution-gate-") as temporary:
            root = Path(temporary)
            evals = root / "evals"
            results = evals / "release-evidence" / "results"
            results.mkdir(parents=True)
            progress = results / "matrix-progress.json"
            progress.write_text("{}\n", encoding="utf-8")
            run_order = evals / "run-order.json"
            run_order.write_text("{}\n", encoding="utf-8")
            freeze = {
                "execution_bindings": {
                    "harness": {"fingerprint_sha256": "e" * 64}
                }
            }
            (evals / "freeze.json").write_text(
                json.dumps(freeze) + "\n", encoding="utf-8"
            )
            (evals / "protocol-v1.json").write_text(
                json.dumps(
                    {
                        "core_suite": {"full_run_count": 108},
                        "trigger_suite": {"full_run_count": 108},
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            gate = ReleaseEvidenceValidator(
                root,
                promotion_commit="d" * 40,
                candidate_commit=CANDIDATE,
                expected_installed_payload_sha256=PAYLOAD,
            )
            gate.git_bytes = lambda *args: b""
            manifest = {
                "schema_version": 1,
                "kind": "aimwright-scored-execution-v1",
                "sealed_at": "2026-07-23T00:00:00Z",
                "freeze_id": FREEZE_ID,
                "protocol_id": PROTOCOL_ID,
                "run_order_sha256": hashlib.sha256(run_order.read_bytes()).hexdigest(),
                "harness_fingerprint_sha256": "e" * 64,
                "serial_execution": True,
                "results_root": "evals/release-evidence/results",
                "progress": {
                    "path": "evals/release-evidence/results/matrix-progress.json",
                    "sha256": hashlib.sha256(progress.read_bytes()).hexdigest(),
                },
                "matrices": {
                    "core_cells": 108,
                    "trigger_cells": 108,
                    "total_cells": 216,
                },
                "cells": [{} for _ in range(216)],
                "execution_root_sha256": "f" * 64,
            }
            with mock.patch(
                "release_evidence.subprocess.run",
                return_value=SimpleNamespace(returncode=0, stdout="", stderr=""),
            ):
                gate.validate_execution_manifest(manifest, FREEZE_ID)
            self.assertTrue(
                any("must exactly match files committed" in error for error in gate.errors),
                gate.errors,
            )

    def test_private_install_full_transcript_and_snapshots_pass(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-private-proof-") as temporary:
            gate, evidence, _, _ = self.private_install_fixture(Path(temporary))
            gate.validate_installation(evidence, FREEZE_ID)
            self.assertEqual([], gate.errors)

    def test_private_install_rejects_wrong_sha_fabricated_bool_and_residue(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-private-mutation-") as temporary:
            root = Path(temporary)
            gate, evidence, after_path, installed_relative = self.private_install_fixture(root)
            evidence["resolved_commit"] = "e" * 40
            evidence["plugin_absent_after_uninstall"] = True
            after = json.loads(after_path.read_text(encoding="utf-8"))
            after["records"] = [{
                "path": f"{installed_relative}/residue.txt",
                "kind": "file",
                "bytes": 1,
                "sha256": hashlib.sha256(b"x").hexdigest(),
            }]
            after["tree_sha256"] = hashlib.sha256(
                gate.canonical_json(after["records"])
            ).hexdigest()
            after_ref = self.write_json(after_path, after)
            after_ref["path"] = after_path.relative_to(root).as_posix()
            snapshots = evidence["snapshots"]
            assert isinstance(snapshots, dict)
            snapshots["after"] = after_ref
            gate.validate_installation(evidence, FREEZE_ID)
            self.assertTrue(any("resolve the exact commit" in error for error in gate.errors), gate.errors)
            self.assertTrue(any("plugin_absent_after_uninstall" in error for error in gate.errors), gate.errors)
            self.assertTrue(any("retains plugin/source files" in error for error in gate.errors), gate.errors)

    def test_private_install_rejects_modified_transcript_bytes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-private-transcript-") as temporary:
            root = Path(temporary)
            gate, evidence, _, _ = self.private_install_fixture(root)
            transcript_ref = evidence["transcript"]
            assert isinstance(transcript_ref, dict)
            transcript_path = root / str(transcript_ref["path"])
            transcript_path.write_bytes(transcript_path.read_bytes() + b" ")
            gate.validate_installation(evidence, FREEZE_ID)
            self.assertTrue(any("sha256 does not match" in error for error in gate.errors), gate.errors)

    def test_ci_raw_api_and_live_requery_pass(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-ci-proof-") as temporary:
            gate, evidence, _, _ = self.ci_fixture(Path(temporary))
            gate.validate_ci(evidence, FREEZE_ID)
            self.assertEqual([], gate.errors)

    def test_ci_rejects_missing_check_wrong_sha_and_expired_capture(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-ci-mutation-") as temporary:
            gate, evidence, _, _ = self.ci_fixture(Path(temporary))
            checks = evidence["checks"]
            assert isinstance(checks, list)
            checks.pop()
            evidence["head_sha"] = "e" * 40
            evidence["captured_at"] = (
                datetime.now(timezone.utc) - timedelta(days=8)
            ).isoformat(timespec="seconds").replace("+00:00", "Z")
            gate.validate_ci(evidence, FREEZE_ID)
            self.assertTrue(any("exact candidate commit" in error for error in gate.errors), gate.errors)
            self.assertTrue(any("too old" in error for error in gate.errors), gate.errors)
            self.assertTrue(any("checks must contain exactly" in error for error in gate.errors), gate.errors)

    def test_ci_rejects_modified_raw_api_and_live_divergence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-ci-raw-mutation-") as temporary:
            root = Path(temporary)
            gate, evidence, _, run_path = self.ci_fixture(root)
            run = json.loads(run_path.read_text(encoding="utf-8"))
            run["conclusion"] = "failure"
            run_path.write_text(json.dumps(run) + "\n", encoding="utf-8")
            gate.validate_ci(evidence, FREEZE_ID)
            self.assertTrue(any("sha256 does not match" in error for error in gate.errors), gate.errors)
            self.assertTrue(any("differs from the live" in error for error in gate.errors), gate.errors)

    def test_ci_rejects_truncated_paginated_payloads(self) -> None:
        with tempfile.TemporaryDirectory(prefix="aimwright-ci-pagination-") as temporary:
            root = Path(temporary)
            gate, evidence, payloads, _ = self.ci_fixture(root)
            payloads["jobs"]["total_count"] = 2
            jobs_path = (
                root / "evals" / "release-evidence" / "ci" / "github-jobs.json"
            )
            jobs_ref = self.write_json(jobs_path, payloads["jobs"])
            jobs_ref["path"] = jobs_path.relative_to(root).as_posix()
            github_api = evidence["github_api"]
            assert isinstance(github_api, dict)
            github_api["jobs"] = jobs_ref
            gate.validate_ci(evidence, FREEZE_ID)
            self.assertTrue(
                any("jobs payload is incomplete" in error for error in gate.errors),
                gate.errors,
            )

    def test_merkle_implementation_matches_the_pipeline_and_binds_path(self) -> None:
        path = ROOT / "evals" / "scripts" / "evidence_pipeline.py"
        scripts_path = str(path.parent)
        restore_path = list(sys.path)
        if scripts_path not in sys.path:
            sys.path.insert(0, scripts_path)
        spec = importlib.util.spec_from_file_location("test_evidence_pipeline", path)
        assert spec is not None and spec.loader is not None
        pipeline = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(pipeline)
        finally:
            sys.path[:] = restore_path
        leaves = [
            {"cell_id": "core/a", "path": "capture/a.json", "sha256": "1" * 64},
            {"cell_id": "core/b", "path": "capture/b.json", "sha256": "2" * 64},
        ]
        self.assertEqual(pipeline.merkle_root(leaves), self.gate().merkle_root(leaves))
        mutated = copy.deepcopy(leaves)
        mutated[0]["path"] = "capture/elsewhere.json"
        self.assertNotEqual(
            self.gate().merkle_root(leaves), self.gate().merkle_root(mutated)
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
