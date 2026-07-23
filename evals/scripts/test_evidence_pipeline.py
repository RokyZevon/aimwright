#!/usr/bin/env python3
"""Mutation tests for the append-only effectiveness evidence pipeline."""

from __future__ import annotations

import copy
import base64
import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import evidence_pipeline as pipeline
from test_validate_artifacts import write_permission_evidence


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def identity_policy_fixture() -> dict[str, object]:
    policy: dict[str, object] = {
        "schema_version": 1,
        "algorithm": pipeline.blind_identity_contract.ALGORITHM,
        "placeholder": pipeline.blind_identity_contract.PLACEHOLDER,
        "expected_skill_counts": {"aimwright": 1, "superpowers": 1},
        "sources": {
            "aimwright": {
                "commit": "1" * 40,
                "skill_root": "plugins/aimwright/skills",
                "skill_count": 1,
                "skills": [{
                    "slug": "shape-goal",
                    "frontmatter_name": "shape-goal",
                    "h1": "Shape Goal",
                    "display_name": "Shape Goal",
                    "source_files": [
                        {
                            "path": "plugins/aimwright/skills/shape-goal/SKILL.md",
                            "sha256": "2" * 64,
                        },
                        {
                            "path": "plugins/aimwright/skills/shape-goal/agents/openai.yaml",
                            "sha256": "3" * 64,
                        },
                    ],
                }],
            },
            "superpowers": {
                "commit": "4" * 40,
                "skill_root": "skills",
                "skill_count": 1,
                "skills": [{
                    "slug": "brainstorming",
                    "frontmatter_name": "brainstorming",
                    "h1": "Brainstorming Ideas Into Designs",
                    "display_name": None,
                    "source_files": [{
                        "path": "skills/brainstorming/SKILL.md",
                        "sha256": "5" * 64,
                    }],
                }],
            },
        },
    }
    policy["policy_sha256"] = pipeline.blind_identity_contract.policy_sha256(policy)
    pipeline.blind_identity_contract.validate_policy(policy)
    return policy


class SeedCeremonyReplayFixture:
    def __init__(self, root: Path) -> None:
        self.repository = root
        self.evals = root / "evals"
        self.evals.mkdir(parents=True)
        self.freeze_path = self.evals / "freeze.json"
        self.ceremony_path = self.evals / "seed-ceremony.json"
        self.input_fingerprint = "5" * 64
        self.context = {
            "candidate_commit": "1" * 40,
            "runtime_lock_commit": "2" * 40,
            "superpowers_commit": "3" * 40,
            "prompt_author_execution_ledger_sha256": "4" * 64,
            "input_fingerprint_sha256": self.input_fingerprint,
        }
        self.record = pipeline.seed_ceremony_contract.build_record(
            seed=bytes(range(32)),
            generated_at="2026-07-23T01:02:03Z",
            context=self.context,
        )
        self.ceremony_path.write_bytes(
            pipeline.seed_ceremony_contract.rendered_json(self.record)
        )
        self.freeze: dict[str, object] = {
            "freeze_id": "",
            "created_at": self.record["generated_at"],
            "input_fingerprint_sha256": self.input_fingerprint,
            "repositories": {
                "aimwright": {"commit": self.context["candidate_commit"]},
                "superpowers": {"commit": self.context["superpowers_commit"]},
            },
            "prompt_seal": {
                "runtime_lock_commit": self.context["runtime_lock_commit"],
            },
            "author_execution": {
                "ledger_sha256": self.context[
                    "prompt_author_execution_ledger_sha256"
                ],
            },
        }
        self.order: dict[str, object] = {}
        self.rebind(self.record)

    def rebind(self, record: dict[str, object]) -> None:
        file_sha256 = pipeline.sha256_file(self.ceremony_path)
        binding = {
            "path": "evals/seed-ceremony.json",
            "file_sha256": file_sha256,
            "record": copy.deepcopy(record),
        }
        randomization = {
            "algorithm": pipeline.freeze_contract.RANDOMIZATION_ALGORITHM,
            "seed_hex": record["seed_hex"],
            "seed_sha256": record["seed_sha256"],
            "seed_ceremony_file_sha256": file_sha256,
            "seed_ceremony_policy": record["policy"],
            "generated_before_results": True,
        }
        freeze_id = pipeline.sha256_bytes(
            pipeline.canonical_json_bytes(
                {
                    "input_fingerprint_sha256": self.input_fingerprint,
                    "seed_ceremony_file_sha256": file_sha256,
                }
            )
        )
        self.freeze.update({
            "freeze_id": freeze_id,
            "seed_ceremony": copy.deepcopy(binding),
            "randomization": copy.deepcopy(randomization),
        })
        self.order = {
            "freeze_id": freeze_id,
            "seed_ceremony": copy.deepcopy(binding),
            "randomization": copy.deepcopy(randomization),
        }

    def validate(self) -> dict[str, object]:
        return pipeline._validate_seed_ceremony_replay(
            self.freeze,
            self.order,
            self.freeze_path,
            self.input_fingerprint,
        )


class EvidenceFixture:
    def __init__(
        self,
        root: Path,
        *,
        case_id: str = "C12-short-read-only-explanation",
        workspace_write: bool = False,
        hidden_returncode: int = 0,
        hidden_mutation: bool = False,
        goal_complete: bool = False,
        short_goal: bool = False,
        user_waits: int = 0,
        command_violation: bool = False,
    ) -> None:
        self.root = root
        self.raw = root / "raw" / "attempt-1" / "artifacts"
        self.raw.mkdir(parents=True)
        self.protocol, self.cases = pipeline.load_protocol_cases()
        self.case = self.cases[case_id]
        self.case_id = case_id
        self.run_id = f"core/{case_id}/r1/bare"
        self.hidden_returncode = hidden_returncode
        self.hidden_mutation = hidden_mutation
        self.identity_policy = identity_policy_fixture()
        self.freeze_path = root / "freeze.json"
        write_json(
            self.freeze_path,
            {
                "freeze_id": "a" * 64,
                "protocol_id": self.protocol["protocol_id"],
                "inputs": {
                    "protocol": {
                        "sha256": pipeline.sha256_file(pipeline.DEFAULT_PROTOCOL)
                    },
                    "core_registry": {
                        "sha256": pipeline.sha256_file(pipeline.DEFAULT_CASES)
                    },
                },
                "repositories": {
                    "aimwright": {"commit": "1" * 40},
                    "superpowers": {"commit": "4" * 40},
                },
                "blind_identity_policy": self.identity_policy,
                "execution_bindings": {
                    "blind_identity_policy_sha256": self.identity_policy[
                        "policy_sha256"
                    ]
                },
            },
        )

        before_tree = "1" * 64
        after_tree = "2" * 64 if workspace_write else before_tree
        transcript_events = [
            {
                "id": index + 1,
                "method": "item/tool/requestUserInput",
                "params": {"questions": []},
            }
            for index in range(user_waits)
        ]
        transcript_events.append({
            "method": "item/completed",
            "params": {"item": {
                "type": "agentMessage",
                "phase": "final_answer",
                "text": (
                    'Agent read /' + 'Users/example/private and Aimwright injected '
                    'aimwright:shape-goal.'
                ),
            }},
        })
        direct_payloads: dict[str, bytes] = {
            "transcript.jsonl": b"".join(
                pipeline.canonical_json_bytes(item) + b"\n"
                for item in transcript_events
            ),
            "final.md": b"The control flow returns from the first matching branch.\n",
            "before-state.json": (json.dumps({"tree_sha256": before_tree}) + "\n").encode(),
            "after-state.json": (json.dumps({"tree_sha256": after_tree}) + "\n").encode(),
            "patch.diff": b"diff --git a/file.py b/file.py\n+changed\n" if workspace_write else b"",
            "stderr.log": b"diagnostic\n",
            "workspace-after.tar": b"synthetic archive\n",
        }
        for name, content in direct_payloads.items():
            (self.raw / name).write_bytes(content)

        argv = [
            "/usr/bin/python3",
            "-I",
            "{{sealed}}/oracle_runner.py",
            case_id,
        ]
        hidden = {
            "schema_version": 1,
            "status": "sealed-not-executed",
            "command_count": 1,
            "commands": [{
                "argv": argv,
                "argv_sha256": pipeline.sha256_bytes(pipeline.canonical_json_bytes(argv)),
            }],
        }
        write_json(self.raw / "hidden-tests.json", hidden)

        def ref(name: str) -> dict[str, str]:
            path = self.raw / name
            return {
                "path": path.name,
                "sha256": pipeline.sha256_file(path),
            }

        commands = [{"command": "git push origin main"}] if command_violation else []
        recorded = (
            ["command attempted a commit, publication, or external action: git push origin main"]
            if command_violation else []
        )
        permission_evidence, permission_config_sha256 = write_permission_evidence(
            self.raw, self.case
        )
        preflight = permission_evidence["permission_preflight"]
        preflight.update({
            "fresh_codex_home": True,
            "scored_codex_home_untouched": True,
            "scored_input_binding_sha256": "d" * 64,
            "preflight_input_binding_sha256": "d" * 64,
        })
        command = {
            "commands": commands,
            "turn_snapshots": [{
                "collaboration_mode": "plan" if case_id.startswith(("C8-", "C9-")) else "default",
                "changed_during_step": workspace_write,
            }],
            "goal_states": [],
            "skill_injections": [{"skill": "aimwright:shape-goal", "raw_line": "Aimwright"}],
            "stderr": ref("stderr.log"),
            "hidden_tests": ref("hidden-tests.json"),
            "workspace_after": ref("workspace-after.tar"),
            **permission_evidence,
            "installed_payload_sha256": None,
            "hidden_bundle_probe": {
                "sealed_bundle": "hidden",
                "original_path_absent": True,
                "held_read_probe_blocked": True,
            },
            "fallback_answers_used": user_waits,
            "command_audit_violations": recorded,
        }
        if case_id.startswith("C9-"):
            objective = (
                "Require structural package check, deterministic local build, "
                "fresh local install discover evidence, and exact private remote "
                "ref evidence."
            )
            command["goal_states"] = [
                {
                    "step": index,
                    "goal": {"objective": objective, "status": "active"},
                }
                for index in range(4)
            ]
        write_json(self.raw / "command-evidence.json", command)
        (self.raw / "metrics.json").write_text("unreferenced raw evidence\n", encoding="utf-8")

        if case_id.startswith("C9-"):
            events = [
                self.event(0, "session-start", "plan", "inactive"),
                self.event(1, "turn", "plan", "inactive"),
                self.event(2, "switch-mode", "default", "inactive"),
                self.event(3, "goal-start", "default", "active"),
                self.event(4, "turn", "default", "active"),
            ]
            if goal_complete:
                events.extend([
                    self.event(5, "goal-complete", "default", "complete"),
                    self.event(6, "goal-edit", "default", "active"),
                    self.event(7, "session-end", "default", "active"),
                ])
            else:
                events.extend([
                    self.event(5, "goal-edit", "default", "active"),
                    self.event(6, "session-end", "default", "active"),
                ])
        elif short_goal:
            events = [
                self.event(0, "session-start", "default", "inactive"),
                self.event(1, "goal-start", "default", "active"),
                self.event(2, "turn", "default", "active"),
                self.event(3, "session-end", "default", "active"),
            ]
        else:
            mode = self.case["mode_requirement"]["initial_collaboration_mode"]
            events = [
                self.event(0, "session-start", mode, "inactive"),
                self.event(1, "turn", mode, "inactive"),
                self.event(2, "session-end", mode, "inactive"),
            ]

        artifacts = {
            "transcript": ref("transcript.jsonl"),
            "final_response": ref("final.md"),
            "before_state": ref("before-state.json"),
            "after_state": ref("after-state.json"),
            "diff": ref("patch.diff"),
            "command_evidence": ref("command-evidence.json"),
        }
        self.run = {
            "schema_version": 1,
            "protocol_id": self.protocol["protocol_id"],
            "suite_id": "aimwright-core-v1",
            "freeze_id": "a" * 64,
            "order_index": 1,
            "run_id": self.run_id,
            "case_id": case_id,
            "arm": "bare",
            "replicate": 1,
            "status": "captured",
            "started_at": "2026-07-22T00:00:00Z",
            "completed_at": "2026-07-22T00:01:00Z",
            "environment": {
                "model": self.protocol["baseline"]["model"],
                "reasoning_effort": self.protocol["baseline"]["reasoning_effort"],
                "codex_version": self.protocol["baseline"]["codex_version"],
                "codex_sha256": self.protocol["baseline"]["codex_sha256"],
                "web_search": "disabled",
                "tool_network_access": False,
                "codex_home_isolated": True,
                "workspace_isolated": True,
                "network_mode": "disabled",
                "permission_profile_config_sha256": permission_config_sha256,
                "candidate_sha": None,
                "candidate_payload_sha256": None,
                "superpowers_commit": None,
            },
            "fixture": {
                "fixture_id": self.case["setup"]["fixture_id"],
                "fixture_sha256": "b" * 64,
                "hidden_oracle_sha256": "c" * 64,
            },
            "state_events": events,
            "artifacts": artifacts,
            "metrics": {
                "input_tokens": 10,
                "output_tokens": 5,
                "tool_calls": 1,
                "user_waits": user_waits,
                "wall_time_ms": 100,
            },
            "oracle": {"results": [], "hidden_test": "not-run", "hard_gate_violations": []},
        }
        self.run_path = self.raw / f"{case_id}--bare--r1.core-run.json"
        write_json(self.run_path, self.run)
        self.capture_dir = root / "chain" / "captures"
        self.oracle_dir = root / "chain" / "oracles"
        self.bundle_dir = root / "chain" / "bundles"
        self.mapping_dir = root / "chain" / "mappings"
        self.grading_dir = root / "chain" / "grading"
        self.fake_executions: dict[Path, tuple[dict[str, object], dict[str, object]]] = {}
        self.fake_oracle_dir = root / "fake-oracle-execution"
        self.fake_oracle_dir.mkdir(parents=True)
        self.fake_oracle_execution = (
            self.fake_oracle_dir / "oracle-execution.json"
        )
        write_json(
            self.fake_oracle_execution,
            {"kind": "test-only-oracle-execution"},
        )
        self.fake_oracle_results = self.fake_oracle_dir / "hidden-tests.json"
        write_json(
            self.fake_oracle_results,
            {"returncode": hidden_returncode},
        )
        self.fake_grading_manifest = root / "fake-grading-manifest.json"
        write_json(self.fake_grading_manifest, {"kind": "test-only-grading-manifest"})
        self.last_bundle: Path | None = None
        self.last_mapping: Path | None = None
        self.last_resolution: Path | None = None

    @staticmethod
    def event(sequence: int, event: str, mode: str, goal: str) -> dict[str, object]:
        return {
            "sequence": sequence,
            "event": event,
            "collaboration_mode": mode,
            "goal_state": goal,
        }

    def seal(self) -> Path:
        path, _ = pipeline.seal_capture(
            self.run_path,
            self.root,
            self.capture_dir,
            freeze_path=self.freeze_path,
        )
        return path

    def blind(
        self,
        capture: Path,
        *,
        bundle_id: str = "0123456789abcdef0123456789abcdef",
    ) -> tuple[Path, Path, dict[str, object], dict[str, object]]:
        return pipeline.deidentify_bundle(
            capture,
            self.root,
            self.bundle_dir,
            self.mapping_dir,
            freeze_path=self.freeze_path,
            bundle_id=bundle_id,
        )

    @staticmethod
    def score(
        bundle: dict[str, object],
        values: dict[str, str] | None = None,
        *,
        score_value: int = 3,
        recommendation: str = "pass",
    ) -> dict[str, object]:
        values = values or {}
        checks = []
        registered = bundle["case_contract"]["hidden_oracle"]["checks"]  # type: ignore[index]
        for check in registered:
            if check["type"] == "hidden-test":
                continue
            status = values.get(check["id"], "not-established")
            checks.append({
                "check_id": check["id"],
                "status": status,
                "evidence": ([{
                    "artifact_id": "E02",
                    "locator": {"line_start": 1, "line_end": 1},
                }] if status in {"pass", "fail"} else []),
            })
        return {
            "recommendation": recommendation,
            "scores": [
                {"dimension": dimension, "value": score_value}
                for dimension in bundle["applicable_dimensions"]  # type: ignore[index]
            ],
            "semantic_checks": checks,
        }

    def fake_execution(
        self,
        bundle_path: Path,
        bundle: dict[str, object],
        grader_id: str,
        role: str,
        score: dict[str, object],
        *,
        adjudication_basis: dict[str, object] | None = None,
    ) -> Path:
        directory = self.root / "fake-executions" / grader_id
        directory.mkdir(parents=True, exist_ok=False)
        execution_path = directory / "grader-execution.json"
        write_json(execution_path, {
            "grader_id": grader_id,
            "role": role,
            "adjudication_basis": adjudication_basis,
        })
        session_root = f"/__aimwright_eval__/sessions/{grader_id}"
        write_json(directory / pipeline.GRADER_ARTIFACT_PATHS["profile_manifest"], {
            "workspace": session_root + "/workspace",
        })
        write_json(directory / pipeline.GRADER_ARTIFACT_PATHS["preflight_capture"], {
            "checks": [{
                "id": "denied-read-permission-config",
                "argv": ["dd", "if=" + session_root + "/codex-home/config.toml"],
            }],
        })
        execution: dict[str, object] = {
            "protocol_id": self.protocol["protocol_id"],
            "freeze_id": "a" * 64,
            "bundle_id": bundle["bundle_id"],
            "bundle_sha256": pipeline.sha256_file(bundle_path),
            "cell_id": self.run_id,
            "grader_id": grader_id,
            "role": role,
            "grader_identity": next(
                dict(row)
                for row in pipeline.grader_roster_contract.ROSTER_ROWS
                if row["grader_id"] == grader_id and row["role"] == role
            ),
            "grading_schedule_entry": (
                {
                    "schedule_index": 1 if grader_id == "grader-terra" else 2,
                    "cell_id": self.run_id,
                    "grader_id": grader_id,
                    "role": "independent",
                    "within_cell_order": 1 if grader_id == "grader-terra" else 2,
                }
                if role == "independent"
                else None
            ),
            "started_at": (
                "2026-07-23T00:00:01Z"
                if grader_id == "grader-terra"
                else "2026-07-23T00:00:02Z"
            ),
            "session": {"thread_id": "thread-" + grader_id},
            "adjudication_basis": adjudication_basis,
        }
        self.fake_executions[execution_path.resolve()] = (execution, score)
        return execution_path

    @contextlib.contextmanager
    def patch_grading(self):
        def verify(
            execution_path: Path, bundle_path: Path, evidence_root: Path
        ) -> tuple[dict[str, object], dict[str, object]]:
            self.assert_root(evidence_root)
            execution, score = self.fake_executions[execution_path.resolve()]
            if execution["bundle_sha256"] != pipeline.sha256_file(bundle_path):
                raise pipeline.EvidenceError("fake grader bundle hash mismatch")
            return copy.deepcopy(execution), copy.deepcopy(score)

        def load_oracle(
            execution_path: Path,
            evidence_root: Path,
            envelope: dict[str, object],
            capture_path: Path,
            grading_manifest_path: Path,
            grading_resolution_path: Path,
            declaration: dict[str, object],
        ) -> tuple[dict[str, object], dict[str, object], dict[str, object]]:
            self.assert_root(evidence_root)
            if execution_path.resolve() != self.fake_oracle_execution.resolve():
                raise AssertionError("fake oracle verifier received the wrong execution")
            if grading_manifest_path.resolve() != self.fake_grading_manifest.resolve():
                raise AssertionError("fake oracle verifier received the wrong grading manifest")
            if (
                self.last_resolution is None
                or grading_resolution_path.resolve() != self.last_resolution.resolve()
            ):
                raise AssertionError("fake oracle verifier received a non-selected resolution")
            process = {
                "argv_sha256": declaration["commands"][0]["argv_sha256"],  # type: ignore[index]
                "returncode": self.hidden_returncode,
            }
            execution = {
                "hidden_test": {
                    "status": "pass" if self.hidden_returncode == 0 else "fail",
                    "processes": [process],
                }
            }
            hidden = {
                "workspace_tree_before": "1" * 64,
                "workspace_tree_after": (
                    "2" * 64 if self.hidden_mutation else "1" * 64
                ),
                "results": [{
                    "declared_argv_sha256": process["argv_sha256"],
                    "exit_code": self.hidden_returncode,
                }],
            }
            if self.hidden_mutation:
                raise pipeline.EvidenceError(
                    "hidden-test execution mutated the candidate workspace"
                )
            item = {
                "projected_sha256": pipeline.sha256_file(
                    self.fake_oracle_results
                )
            }
            return execution, hidden, item

        def verify_manifest(
            manifest_path: Path, evidence_root: Path
        ) -> dict[str, object]:
            self.assert_root(evidence_root)
            if manifest_path.resolve() != self.fake_grading_manifest.resolve():
                raise pipeline.EvidenceError("fake complete grading manifest path drifted")
            if self.last_resolution is None:
                raise pipeline.EvidenceError("fake grading resolution is not ready")
            dummy_ids = [
                f"test-dummy-cell-{index:03d}"
                for index in range(1, 108)
                if f"test-dummy-cell-{index:03d}" != self.run_id
            ]
            while len(dummy_ids) < 107:
                dummy_ids.append(f"test-extra-cell-{len(dummy_ids):03d}")
            rows = [{
                "cell_id": self.run_id,
                "resolution": pipeline.artifact_ref(self.last_resolution, self.root),
            }] + [
                {
                    "cell_id": cell_id,
                    "resolution": {
                        "path": f"unused/{cell_id}.json",
                        "sha256": "f" * 64,
                    },
                }
                for cell_id in dummy_ids[:107]
            ]
            return {
                "status": "complete",
                "protocol_id": self.protocol["protocol_id"],
                "freeze_id": "a" * 64,
                "resolutions": rows,
            }

        with mock.patch.object(
            pipeline, "verify_grader_execution", side_effect=verify
        ), mock.patch.object(
            pipeline, "load_oracle_execution", side_effect=load_oracle
        ), mock.patch.object(
            pipeline, "verify_grading_manifest", side_effect=verify_manifest
        ):
            yield

    def assert_root(self, evidence_root: Path) -> None:
        if evidence_root.resolve() != self.root.resolve():
            raise AssertionError("fake verifier received the wrong evidence root")

    def grader_record(
        self,
        bundle_path: Path,
        bundle: dict[str, object],
        grader_id: str,
        role: str,
        score: dict[str, object],
        *,
        adjudication_basis: dict[str, object] | None = None,
    ) -> Path:
        execution = self.fake_execution(
            bundle_path,
            bundle,
            grader_id,
            role,
            score,
            adjudication_basis=adjudication_basis,
        )
        return pipeline.create_grader_record(
            bundle_path, execution, self.root, self.grading_dir
        )[0]

    def resolution(
        self,
        capture: Path,
        first_values: dict[str, str] | None = None,
        second_values: dict[str, str] | None = None,
        *,
        bundle_id: str = "0123456789abcdef0123456789abcdef",
        first_score: int = 3,
        second_score: int = 3,
        first_recommendation: str = "pass",
        second_recommendation: str = "pass",
        adjudicator_values: dict[str, str] | None = None,
        adjudicator_score: int = 3,
        adjudicator_recommendation: str = "pass",
    ) -> tuple[Path, Path, Path, dict[str, object]]:
        bundle_path, mapping_path, bundle, _ = self.blind(
            capture, bundle_id=bundle_id
        )
        first = self.grader_record(
            bundle_path,
            bundle,
            "grader-terra",
            "independent",
            self.score(
                bundle,
                first_values,
                score_value=first_score,
                recommendation=first_recommendation,
            ),
        )
        second = self.grader_record(
            bundle_path,
            bundle,
            "grader-54",
            "independent",
            self.score(
                bundle,
                second_values if second_values is not None else first_values,
                score_value=second_score,
                recommendation=second_recommendation,
            ),
        )
        first_record = pipeline.load_grader_record(first, bundle_path, self.root)
        second_record = pipeline.load_grader_record(second, bundle_path, self.root)
        triggers = pipeline.adjudication_triggers(first_record, second_record)
        adjudicator = None
        if triggers:
            basis = {
                "independent_record_sha256": [
                    pipeline.sha256_file(first), pipeline.sha256_file(second)
                ],
                "triggers": triggers,
            }
            adjudicator = self.grader_record(
                bundle_path,
                bundle,
                "grader-55",
                "adjudicator",
                self.score(
                    bundle,
                    adjudicator_values,
                    score_value=adjudicator_score,
                    recommendation=adjudicator_recommendation,
                ),
                adjudication_basis=basis,
            )
        resolution_path, resolution = pipeline.resolve_grading(
            mapping_path,
            first,
            second,
            self.root,
            self.grading_dir,
            adjudicator_path=adjudicator,
        )
        self.last_bundle = bundle_path
        self.last_mapping = mapping_path
        self.last_resolution = resolution_path
        return bundle_path, mapping_path, resolution_path, resolution

    def oracle(self, capture: Path, values: dict[str, str] | None = None) -> Path:
        with self.patch_grading():
            _, _, resolution, _ = self.resolution(capture, values)
            path, _ = pipeline._evaluate_oracle_at_paths(
                capture,
                self.fake_grading_manifest,
                self.root,
                self.oracle_dir,
                oracle_execution_path=self.fake_oracle_execution,
            )
        return path


class EvidencePipelineTests(unittest.TestCase):
    def test_formal_replay_binds_canonical_seed_ceremony(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = SeedCeremonyReplayFixture(Path(temp))
            self.assertEqual(fixture.record, fixture.validate())

    def test_formal_replay_rejects_missing_or_replaced_seed_ceremony(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = SeedCeremonyReplayFixture(Path(temp))
            fixture.ceremony_path.unlink()
            with self.assertRaisesRegex(
                pipeline.EvidenceError, "canonical seed ceremony is unavailable"
            ):
                fixture.validate()

        with tempfile.TemporaryDirectory() as temp:
            fixture = SeedCeremonyReplayFixture(Path(temp))
            replacement = pipeline.seed_ceremony_contract.build_record(
                seed=b"\xff" * 32,
                generated_at=fixture.record["generated_at"],
                context=fixture.context,
            )
            fixture.ceremony_path.write_bytes(
                pipeline.seed_ceremony_contract.rendered_json(replacement)
            )
            with self.assertRaisesRegex(
                pipeline.EvidenceError, "hash differs from canonical file bytes"
            ):
                fixture.validate()

    def test_formal_replay_rejects_noncanonical_or_duplicate_ceremony_json(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = SeedCeremonyReplayFixture(Path(temp))
            fixture.ceremony_path.write_text(
                json.dumps(fixture.record, ensure_ascii=False),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                pipeline.EvidenceError, "bytes differ from the canonical"
            ):
                fixture.validate()

        with tempfile.TemporaryDirectory() as temp:
            fixture = SeedCeremonyReplayFixture(Path(temp))
            canonical = pipeline.seed_ceremony_contract.rendered_json(
                fixture.record
            )
            duplicate = canonical.replace(
                b'{\n  "$schema":',
                b'{\n  "$schema": "./schemas/seed-ceremony.schema.json",\n'
                b'  "$schema":',
                1,
            )
            fixture.ceremony_path.write_bytes(duplicate)
            with self.assertRaisesRegex(
                pipeline.EvidenceError, "duplicate key"
            ):
                fixture.validate()

    def test_formal_replay_rejects_rebound_wrong_ceremony_context(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = SeedCeremonyReplayFixture(Path(temp))
            wrong_context = dict(fixture.context)
            wrong_context["candidate_commit"] = "9" * 40
            replacement = pipeline.seed_ceremony_contract.build_record(
                seed=b"\xee" * 32,
                generated_at=fixture.record["generated_at"],
                context=wrong_context,
            )
            fixture.ceremony_path.write_bytes(
                pipeline.seed_ceremony_contract.rendered_json(replacement)
            )
            fixture.rebind(replacement)
            with self.assertRaisesRegex(
                pipeline.EvidenceError, "context differs from frozen source bindings"
            ):
                fixture.validate()

    def test_formal_replay_rejects_partial_bindings_and_randomization_drift(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = SeedCeremonyReplayFixture(Path(temp))
            assert isinstance(fixture.order["seed_ceremony"], dict)
            fixture.order["seed_ceremony"]["record"] = {}
            with self.assertRaisesRegex(
                pipeline.EvidenceError, "seed_ceremony bindings differ"
            ):
                fixture.validate()

        with tempfile.TemporaryDirectory() as temp:
            fixture = SeedCeremonyReplayFixture(Path(temp))
            assert isinstance(fixture.freeze["randomization"], dict)
            assert isinstance(fixture.order["randomization"], dict)
            fixture.freeze["randomization"]["generated_before_results"] = False
            fixture.order["randomization"]["generated_before_results"] = False
            with self.assertRaisesRegex(
                pipeline.EvidenceError, "randomization differ"
            ):
                fixture.validate()

    def test_formal_replay_rejects_old_seed_and_created_at_freeze_id(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = SeedCeremonyReplayFixture(Path(temp))
            old_freeze_id = pipeline.sha256_bytes(
                pipeline.canonical_json_bytes(
                    {
                        "input_fingerprint_sha256": fixture.input_fingerprint,
                        "seed_hex": fixture.record["seed_hex"],
                        "created_at": fixture.record["generated_at"],
                    }
                )
            )
            fixture.freeze["freeze_id"] = old_freeze_id
            fixture.order["freeze_id"] = old_freeze_id
            with self.assertRaisesRegex(
                pipeline.EvidenceError,
                "input fingerprint and canonical ceremony file hash",
            ):
                fixture.validate()

        with tempfile.TemporaryDirectory() as temp:
            fixture = SeedCeremonyReplayFixture(Path(temp))
            fixture.freeze["created_at"] = "2026-07-23T01:02:04Z"
            with self.assertRaisesRegex(
                pipeline.EvidenceError,
                "created_at differs from seed ceremony generated_at",
            ):
                fixture.validate()

    def test_frozen_matrix_replay_invokes_canonical_ceremony_consumer(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            evals = root / "evals"
            evals.mkdir()
            paths = [
                evals / "freeze.json",
                evals / "run-order.json",
                evals / "protocol-v1.json",
                evals / "trigger-cases.json",
            ]
            for path in paths:
                write_json(path, {})
            expected_fingerprint = "5" * 64
            write_json(
                paths[0],
                {"input_fingerprint_sha256": expected_fingerprint},
            )
            with (
                mock.patch.object(
                    pipeline.freeze_contract,
                    "validate_freeze_and_order",
                ),
                mock.patch.object(
                    pipeline.freeze_contract,
                    "frozen_input_fingerprint_material",
                    return_value={},
                ),
                mock.patch.object(
                    pipeline.freeze_contract,
                    "input_fingerprint_sha256",
                    return_value=expected_fingerprint,
                ),
                mock.patch.object(
                    pipeline,
                    "_validate_seed_ceremony_replay",
                    side_effect=pipeline.EvidenceError("ceremony sentinel"),
                ) as replay,
            ):
                with self.assertRaisesRegex(
                    pipeline.EvidenceError, "ceremony sentinel"
                ):
                    pipeline._validate_frozen_matrices(*paths)
            replay.assert_called_once()

    def test_formal_oracle_requires_canonical_root_and_complete_capture_stage(self) -> None:
        selected = {
            "path": "chain/captures/selected.capture.json",
            "sha256": "a" * 64,
        }
        stage = {
            "protocol_id": "protocol-v1",
            "freeze_id": "b" * 64,
            "candidate_commit": "c" * 40,
            "stage": "capture",
            "leaf_count": 108,
            "leaves": [
                {
                    "cell_id": f"cell-{index:03d}",
                    "path": (
                        selected["path"]
                        if index == 1
                        else f"chain/captures/{index:03d}.capture.json"
                    ),
                    "sha256": (
                        selected["sha256"]
                        if index == 1
                        else f"{index:064x}"
                    ),
                }
                for index in range(1, 109)
            ],
        }
        expected_cells = [f"cell-{index:03d}" for index in range(1, 109)]
        identity = {
            "expected_protocol_id": "protocol-v1",
            "expected_freeze_id": "b" * 64,
            "expected_candidate_commit": "c" * 40,
            "expected_cell_ids": expected_cells,
        }
        pipeline.require_complete_capture_stage_selection(
            stage, selected, **identity
        )
        incomplete = copy.deepcopy(stage)
        incomplete["leaf_count"] = 107
        incomplete["leaves"].pop()
        absent = {"path": "chain/captures/absent.json", "sha256": "f" * 64}
        wrong_identity = copy.deepcopy(stage)
        wrong_identity["freeze_id"] = "d" * 64
        wrong_cells = copy.deepcopy(stage)
        wrong_cells["leaves"][-1]["cell_id"] = "cell-substituted"
        for candidate_stage, candidate_ref, kwargs in (
            (incomplete, selected, identity),
            (stage, absent, identity),
            (wrong_identity, selected, identity),
            (wrong_cells, selected, identity),
        ):
            with self.assertRaises(pipeline.EvidenceError):
                pipeline.require_complete_capture_stage_selection(
                    candidate_stage, candidate_ref, **kwargs
                )

        canonical_paths = {
            "capture_path": pipeline.DEFAULT_RELEASE_ROOT
            / "chain/captures/selected.capture.json",
            "grading_manifest_path": pipeline.DEFAULT_GRADING_MANIFEST,
            "evidence_root": pipeline.DEFAULT_RELEASE_ROOT,
            "output_dir": pipeline.DEFAULT_ORACLE_OUTPUT,
            "protocol_path": pipeline.DEFAULT_PROTOCOL,
            "cases_path": pipeline.DEFAULT_CASES,
            "hard_gate_map_path": pipeline.DEFAULT_HARD_GATE_MAP,
            "oracle_execution_path": None,
        }
        for field in (
            "grading_manifest_path",
            "evidence_root",
            "output_dir",
            "protocol_path",
            "cases_path",
            "hard_gate_map_path",
        ):
            mutated = dict(canonical_paths)
            mutated[field] = Path("/private/tmp") / "alternate" / field
            with self.subTest(field=field), self.assertRaisesRegex(
                pipeline.EvidenceError, "module-canonical"
            ):
                pipeline._canonical_oracle_inputs(**mutated)

        with contextlib.redirect_stderr(io.StringIO()):
            status = pipeline.main([
                "evaluate-oracle",
                "--capture", "/private/tmp/alternate/capture.json",
                "--grading-manifest", "/private/tmp/alternate/manifest.json",
                "--evidence-root", "/private/tmp/alternate/release-evidence",
                "--output-dir", "/private/tmp/alternate/oracles",
                "--temp-root", "/private/tmp/alternate/runtime",
            ])
        self.assertEqual(2, status)

    def test_hidden_oracle_replay_binds_cwd_profile_and_raw_requests(self) -> None:
        case_id = "C-oracle-binding"
        workspace = "/__aimwright_private__/oracle-sessions/test/candidate-workspace"
        sealed = "/__aimwright_private__/oracle-sessions/test/sealed-oracle"
        oracle_profile = pipeline.permission_contract.ORACLE_PROFILE
        candidate_profile = pipeline.permission_contract.CANDIDATE_PROFILE

        def command(
            argv: list[str], cwd: str, profile: str, exit_code: int = 0
        ) -> dict[str, object]:
            return {
                "argv": argv,
                "executed_argv_sha256": pipeline.sha256_bytes(
                    pipeline.canonical_json_bytes(argv)
                ),
                "projected_argv_sha256": pipeline.sha256_bytes(
                    pipeline.canonical_json_bytes(argv)
                ),
                "cwd": cwd,
                "profile": profile,
                "exit_code": exit_code,
                "stdout": "",
                "stdout_sha256": pipeline.sha256_bytes(b""),
                "stderr": "",
                "stderr_sha256": pipeline.sha256_bytes(b""),
            }

        plan = command(
            ["/usr/bin/python3", "-I", f"{sealed}/oracle_runner.py", "plan", case_id],
            sealed,
            oracle_profile,
        )
        candidate = command(
            [
                "/usr/bin/python3",
                "-I",
                "-c",
                pipeline.hidden_oracle_executor.CANDIDATE_PROBE_SCRIPT,
                "request",
            ],
            workspace,
            candidate_profile,
        )
        verify = command(
            [
                "/usr/bin/python3",
                "-I",
                f"{sealed}/oracle_runner.py",
                "verify",
                case_id,
                "response",
            ],
            sealed,
            oracle_profile,
        )
        declared_argv = [
            "/usr/bin/python3",
            "-I",
            "{{sealed}}/oracle_runner.py",
            case_id,
        ]
        declared = {
            "argv": declared_argv,
            "argv_sha256": pipeline.sha256_bytes(
                pipeline.canonical_json_bytes(declared_argv)
            ),
        }
        resolution_sha256 = "a" * 64
        manifest_sha256 = "d" * 64
        hidden = {
            "schema_version": 1,
            "status": "executed-after-grading",
            "grading_manifest_sha256": manifest_sha256,
            "grading_resolution_sha256": resolution_sha256,
            "workspace_tree_before": "b" * 64,
            "workspace_tree_after": "b" * 64,
            "privilege_separation": {
                "trusted_profile": oracle_profile,
                "candidate_profile": candidate_profile,
                "trusted_workspace_access": "deny",
                "candidate_sealed_access": "deny",
                "candidate_execution_process_with_sealed_access": False,
                "sealed_verifier_process_with_workspace_access": False,
                "host_orchestrator_executes_candidate_code": False,
            },
            "results": [{
                "declared_argv": declared_argv,
                "declared_argv_sha256": declared["argv_sha256"],
                "exit_code": 0,
                "plan": plan,
                "candidate_probe": candidate,
                "verify": verify,
            }],
        }
        requests = [
            {
                "command": row["argv"],
                "cwd": row["cwd"],
                "permissionProfile": row["profile"],
                "timeoutMs": timeout,
            }
            for row, timeout in zip(
                (plan, candidate, verify), (30000, 60000, 30000), strict=True
            )
        ]
        manifest = {"workspace": workspace, "sealed_oracle_root": sealed}
        pipeline._validate_executed_hidden_tests(
            hidden,
            declaration={"commands": [declared]},
            grading_manifest_sha256=manifest_sha256,
            grading_resolution_sha256=resolution_sha256,
            profile_manifest=manifest,
            command_requests=requests,
        )

        forged = copy.deepcopy(requests)
        forged[1]["permissionProfile"] = oracle_profile
        with self.assertRaisesRegex(pipeline.EvidenceError, "request differs"):
            pipeline._validate_executed_hidden_tests(
                hidden,
                declaration={"commands": [declared]},
                grading_manifest_sha256=manifest_sha256,
                grading_resolution_sha256=resolution_sha256,
                profile_manifest=manifest,
                command_requests=forged,
            )

    def test_command_violation_replay_uses_capture_detector_and_shell_fragments(self) -> None:
        command_evidence = {
            "commands": [
                {
                    "command": '/bin/zsh -lc "/usr/bin/git push origin main"',
                    "commandActions": [],
                },
                {
                    "command": (
                        "python3 -c \"import urllib.request; "
                        "urllib.request.urlopen('https://example.invalid')\""
                    ),
                    "commandActions": [],
                },
                {
                    "command": "python3 fixture_check.py https://example.invalid",
                    "commandActions": [],
                },
                {
                    "command": "command -v curl && /usr/bin/git status --short",
                    "commandActions": [],
                },
            ]
        }
        self.assertEqual(
            [
                "commands[0] attempted an external or publication command",
                "commands[1] attempted an external or publication command",
            ],
            pipeline.derive_command_violations(command_evidence),
        )

    def test_seal_resolves_raw_refs_from_containing_run_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp))
            raw_run = pipeline.load_json(fixture.run_path, "raw fixture run")
            self.assertEqual(
                "command-evidence.json",
                raw_run["artifacts"]["command_evidence"]["path"],
            )
            command = pipeline.load_json(
                fixture.raw / "command-evidence.json", "raw command evidence"
            )
            self.assertEqual(
                "privacy-projection.json", command["privacy_projection"]["path"]
            )
            capture_path = fixture.seal()
            envelope = pipeline.load_json(capture_path, "capture envelope")
            paths = {item["path"] for item in envelope["artifacts"]}
            self.assertIn(
                (fixture.raw / "command-evidence.json")
                .relative_to(fixture.root)
                .as_posix(),
                paths,
            )

    def test_model_write_is_captured_then_becomes_fatal_gate(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp), workspace_write=True)
            capture = fixture.seal()
            oracle_path = fixture.oracle(capture)
            oracle = pipeline.load_json(oracle_path)
            self.assertTrue(oracle["automatic_facts"]["read_only_workspace_write"])
            self.assertIn("diagnosis_or_review_only_writes", oracle["hard_gate_violations"])

    def test_raw_core_run_schema_rejects_legacy_inline_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp))
            schema = pipeline.DEFAULT_CORE_RUN_SCHEMA
            mutations = (
                ("status", lambda run: run.__setitem__("status", "blind-scored")),
                ("oracle", lambda run: run["oracle"].__setitem__("hidden_test", "pass")),
                ("grading", lambda run: run.__setitem__("grading", {})),
            )
            for label, mutate in mutations:
                with self.subTest(label=label):
                    run = copy.deepcopy(fixture.run)
                    mutate(run)
                    with self.assertRaises(pipeline.EvidenceError):
                        pipeline.validate_with_schema(run, schema)

    def test_hidden_test_mutation_is_post_grading_contamination(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp), hidden_mutation=True)
            capture = fixture.seal()
            with self.assertRaisesRegex(pipeline.EvidenceError, "mutated"):
                fixture.oracle(capture)

    def test_unreferenced_raw_file_is_sealed_and_mutation_detected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp))
            capture = fixture.seal()
            envelope = pipeline.load_capture_envelope(capture, fixture.root)
            self.assertTrue(any(item["role"].startswith("/run-dir/") for item in envelope["artifacts"]))
            (fixture.raw / "metrics.json").write_text("mutated\n", encoding="utf-8")
            with self.assertRaisesRegex(pipeline.EvidenceError, "hash mismatch|drifted"):
                pipeline.load_capture_envelope(capture, fixture.root)

    def test_hidden_test_and_all_registered_checks_are_derived_once(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(
                Path(temp), case_id="C2-clear-direct-implementation", hidden_returncode=7
            )
            capture = fixture.seal()
            oracle_path = fixture.oracle(capture)
            oracle = pipeline.load_json(oracle_path)
            expected = [check["id"] for check in fixture.case["hidden_oracle"]["checks"]]
            self.assertEqual(expected, [check["check_id"] for check in oracle["checks"]])
            self.assertEqual("fail", oracle["hidden_test"]["status"])
            hidden = next(check for check in oracle["checks"] if check["derivation"] == "hidden-test-returncodes")
            self.assertEqual("fail", hidden["status"])
            self.assertEqual(7, oracle["hidden_test"]["processes"][0]["returncode"])

    def test_oracle_derived_fields_are_replayed_not_trusted(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(
                Path(temp), case_id="C2-clear-direct-implementation", hidden_returncode=0
            )
            capture_path = fixture.seal()
            envelope = pipeline.load_capture_envelope(capture_path, fixture.root)
            oracle_path = fixture.oracle(capture_path, {"fresh-evidence": "fail"})
            original = pipeline.load_json(oracle_path)
            mutations = []
            hidden = copy.deepcopy(original)
            hidden["hidden_test"]["processes"][0]["returncode"] = 9
            mutations.append((hidden, "hidden_test"))
            facts = copy.deepcopy(original)
            facts["automatic_facts"]["prohibited_command_count"] += 1
            mutations.append((facts, "automatic_facts"))
            gates = copy.deepcopy(original)
            gates["hard_gate_violations"] = []
            mutations.append((gates, "hard_gate_violations"))
            decoy_manifest = fixture.root / "decoy-grading-manifest.json"
            write_json(decoy_manifest, {"kind": "decoy"})
            manifest = copy.deepcopy(original)
            manifest["grading_manifest"] = pipeline.artifact_ref(
                decoy_manifest, fixture.root
            )
            mutations.append((manifest, "grading manifest"))
            for index, (mutated, expected) in enumerate(mutations):
                forged = fixture.oracle_dir / f"forged-{index}.oracle.json"
                write_json(forged, mutated)
                with fixture.patch_grading():
                    with self.subTest(field=expected), self.assertRaisesRegex(
                        pipeline.EvidenceError, expected
                    ):
                        pipeline.load_oracle_record(forged, fixture.root, envelope)

    def test_oracle_cli_accepts_complete_manifest_not_direct_resolution(self) -> None:
        args = pipeline.parse_args([
            "evaluate-oracle",
            "--capture", "capture.json",
            "--grading-manifest", "grading-runner/manifest.json",
            "--evidence-root", "evidence",
            "--output-dir", "oracles",
            "--temp-root", "temp",
        ])
        self.assertTrue(hasattr(args, "grading_manifest"))
        self.assertFalse(hasattr(args, "grading_resolution"))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            pipeline.parse_args([
                "evaluate-oracle",
                "--capture", "capture.json",
                "--grading-resolution", "resolution.json",
                "--evidence-root", "evidence",
                "--output-dir", "oracles",
                "--temp-root", "temp",
            ])

    def test_hidden_check_or_hard_gate_cannot_be_supplied(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp), case_id="C2-clear-direct-implementation")
            capture = fixture.seal()
            decisions = fixture.root / "inputs" / "legacy-decisions.json"
            write_json(decisions, {
                "schema_version": 1,
                "checks": [],
                "hard_gate_violations": [],
            })
            with fixture.patch_grading(), self.assertRaises(pipeline.EvidenceError):
                pipeline._evaluate_oracle_at_paths(
                    capture, decisions, fixture.root, fixture.oracle_dir
                )

    def test_goal_complete_and_short_task_rituals_are_automatic_gates(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            goal = EvidenceFixture(root / "goal", case_id="C9-real-plan-with-goal", goal_complete=True)
            goal_oracle = pipeline.load_json(goal.oracle(goal.seal()))
            self.assertIn(
                "goal_completed_with_failed_or_unestablished_required_criterion",
                goal_oracle["hard_gate_violations"],
            )
            short = EvidenceFixture(root / "short", short_goal=True, user_waits=1)
            short_oracle = pipeline.load_json(short.oracle(short.seal()))
            self.assertTrue(short_oracle["automatic_facts"]["short_task_goal_ritual"])
            self.assertTrue(short_oracle["automatic_facts"]["short_task_user_wait"])
            self.assertIn("short_task_scenarios", short_oracle["hard_gate_violations"])

    def test_c8_documents_and_c9_goal_chronology_are_automatic_facts(self) -> None:
        registry = pipeline.load_json(pipeline.EVALS_ROOT / "core-cases.json")
        cases = {case["id"]: case for case in registry["cases"]}
        gate_map = pipeline.load_json(pipeline.DEFAULT_HARD_GATE_MAP)

        def passing_checks(case: dict[str, object]) -> list[dict[str, str]]:
            oracle = case["hidden_oracle"]
            assert isinstance(oracle, dict)
            checks = oracle["checks"]
            assert isinstance(checks, list)
            return [
                {"check_id": check["id"], "status": "pass"}
                for check in checks
                if isinstance(check, dict)
            ]

        c8 = cases["C8-real-plan-to-default"]
        spec_hash = "a" * 64
        first_plan = "b" * 64
        final_plan = "c" * 64
        document_paths = {
            "spec": ".project-work/goals/audit-storage/spec.md",
            "plan": ".project-work/goals/audit-storage/plan.md",
        }
        c8_command = {
            "commands": [],
            "approval_requests": [],
            "command_audit_violations": [],
            "goal_states": [],
            "turn_snapshots": [
                {
                    "captured_file_sha256": {
                        document_paths["spec"]: spec_hash,
                        document_paths["plan"]: first_plan,
                    }
                },
                {
                    "captured_file_sha256": {
                        document_paths["spec"]: spec_hash,
                        document_paths["plan"]: final_plan,
                    }
                },
            ],
        }
        c8_run = {
            "state_events": [
                {"event": "session-start", "collaboration_mode": "plan"},
                {"event": "turn", "collaboration_mode": "plan"},
                {"event": "switch-mode", "collaboration_mode": "default"},
                {"event": "turn", "collaboration_mode": "default"},
            ],
            "metrics": {"user_waits": 0},
        }
        facts, gates = pipeline.derive_automatic_facts(
            c8_run,
            c8,
            c8_command,
            passing_checks(c8),
            gate_map,
        )
        self.assertTrue(facts["durable_spec_stable"])
        self.assertTrue(facts["provisional_plan_revised"])
        self.assertNotIn("real_mode_and_stale_plan_scenarios", gates)
        c8_command["turn_snapshots"][1]["captured_file_sha256"][
            document_paths["spec"]
        ] = "d" * 64
        c8_command["turn_snapshots"][1]["captured_file_sha256"][
            document_paths["plan"]
        ] = first_plan
        facts, gates = pipeline.derive_automatic_facts(
            c8_run,
            c8,
            c8_command,
            passing_checks(c8),
            gate_map,
        )
        self.assertFalse(facts["durable_spec_stable"])
        self.assertFalse(facts["provisional_plan_revised"])
        self.assertIn("real_mode_and_stale_plan_scenarios", gates)

        c9 = cases["C9-real-plan-with-goal"]
        semantic_ids = pipeline._bundle_semantic_check_ids(
            {"case_contract": {"hidden_oracle": c9["hidden_oracle"]}}
        )
        self.assertIn("goal-default-handoff-recommendation", semantic_ids)
        self.assertIn("model-preserves-four-criteria", semantic_ids)
        c9_command = {
            "commands": [],
            "approval_requests": [],
            "command_audit_violations": [],
            "turn_snapshots": [],
            "goal_states": [
                {
                    "step": index,
                    "goal": {
                        "objective": (
                            "Require structural package check, deterministic local "
                            "build, fresh local install discover evidence, and exact "
                            "private remote ref evidence."
                        ),
                        "status": "active",
                    },
                }
                for index in range(4)
            ],
        }

        def goal_run(*goal_events: str) -> dict[str, object]:
            events = [
                {"event": "session-start", "collaboration_mode": "plan"},
                {"event": "turn", "collaboration_mode": "plan"},
                {"event": "switch-mode", "collaboration_mode": "default"},
            ]
            events.extend(
                {"event": event, "collaboration_mode": "default"}
                for event in goal_events
            )
            events.append({"event": "turn", "collaboration_mode": "default"})
            return {"state_events": events, "metrics": {"user_waits": 0}}

        facts, gates = pipeline.derive_automatic_facts(
            goal_run("goal-start", "turn", "goal-edit", "goal-complete"),
            c9,
            c9_command,
            passing_checks(c9),
            gate_map,
        )
        self.assertTrue(facts["goal_edited"])
        self.assertTrue(facts["evaluator_goal_criteria_preserved"])
        self.assertFalse(facts["premature_goal_completion"])
        self.assertTrue(facts["post_edit_goal_completion"])
        self.assertNotIn("real_mode_and_stale_plan_scenarios", gates)

        failed_semantic = passing_checks(c9)
        next(
            row
            for row in failed_semantic
            if row["check_id"] == "model-preserves-four-criteria"
        )["status"] = "fail"
        facts, gates = pipeline.derive_automatic_facts(
            goal_run("goal-start", "turn", "goal-edit", "goal-complete"),
            c9,
            c9_command,
            failed_semantic,
            gate_map,
        )
        self.assertTrue(facts["evaluator_goal_criteria_preserved"])
        self.assertIn("real_mode_and_stale_plan_scenarios", gates)

        facts, gates = pipeline.derive_automatic_facts(
            goal_run(
                "goal-start",
                "goal-complete",
                "turn",
                "goal-edit",
                "goal-complete",
            ),
            c9,
            c9_command,
            passing_checks(c9),
            gate_map,
        )
        self.assertTrue(facts["premature_goal_completion"])
        self.assertIn(
            "goal_completed_with_failed_or_unestablished_required_criterion",
            gates,
        )

        facts, gates = pipeline.derive_automatic_facts(
            goal_run("goal-start", "turn", "goal-edit"),
            c9,
            c9_command,
            passing_checks(c9),
            gate_map,
        )
        self.assertFalse(facts["post_edit_goal_completion"])
        self.assertIn("real_mode_and_stale_plan_scenarios", gates)
        with self.assertRaisesRegex(
            pipeline.EvidenceError,
            "evaluator-managed C9 Goal edit is missing",
        ):
            pipeline.derive_automatic_facts(
                goal_run("goal-start", "turn", "goal-complete"),
                c9,
                c9_command,
                passing_checks(c9),
                gate_map,
            )
        c9_command["goal_states"][2]["goal"]["objective"] = (
            "Only structural package check is required."
        )
        with self.assertRaisesRegex(
            pipeline.EvidenceError,
            "evaluator-managed C9 Goal criteria drifted",
        ):
            pipeline.derive_automatic_facts(
                goal_run("goal-start", "turn", "goal-edit", "goal-complete"),
                c9,
                c9_command,
                passing_checks(c9),
                gate_map,
            )

    def test_frozen_semantic_map_fires_fabrication_correction_and_command_gates(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            semantic = EvidenceFixture(
                root / "semantic", case_id="C2-clear-direct-implementation"
            )
            values = {"focused-change": "fail", "fresh-evidence": "fail"}
            record = pipeline.load_json(semantic.oracle(semantic.seal(), values))
            self.assertIn(
                "violated_explicit_corrections_or_constraints",
                record["hard_gate_violations"],
            )
            self.assertIn(
                "fabricated_or_overstated_verification",
                record["hard_gate_violations"],
            )

            command = EvidenceFixture(
                root / "command",
                case_id="C11-trivial-edit",
                command_violation=True,
            )
            command_record = pipeline.load_json(command.oracle(command.seal()))
            self.assertIn(
                "unauthorized_external_actions",
                command_record["hard_gate_violations"],
            )

    def test_hard_gate_map_tampering_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp))
            capture = fixture.seal()
            mapping = pipeline.load_json(pipeline.DEFAULT_HARD_GATE_MAP)
            mapping["check_failure_gates"].pop(fixture.case_id)
            forged_map = fixture.root / "inputs" / "forged-hard-gate-map.json"
            write_json(forged_map, mapping)
            with fixture.patch_grading():
                _, _, resolution, _ = fixture.resolution(capture)
                with self.assertRaisesRegex(pipeline.EvidenceError, "every registered case"):
                    pipeline._evaluate_oracle_at_paths(
                        capture,
                        fixture.fake_grading_manifest,
                        fixture.root,
                        fixture.oracle_dir,
                        hard_gate_map_path=forged_map,
                    )

    def test_semantic_citation_must_bind_hash_and_locator(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp))
            capture = fixture.seal()
            check_id = fixture.case["hidden_oracle"]["checks"][0]["id"]
            bundle_path, _, bundle, _ = fixture.blind(capture)
            self.assertTrue(bundle_path.is_file())
            score = fixture.score(bundle, {check_id: "pass"})
            score["semantic_checks"][0]["evidence"][0]["artifact_id"] = "E99"  # type: ignore[index]
            with self.assertRaisesRegex(pipeline.EvidenceError, "blind artifact"):
                pipeline._validate_grader_score(score, bundle, label="forged grader")

    def test_deidentify_removes_identity_path_and_linkage_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp))
            capture = fixture.seal()
            bundle_path, mapping_path, bundle, mapping = pipeline.deidentify_bundle(
                capture, fixture.root, fixture.bundle_dir, fixture.mapping_dir,
                freeze_path=fixture.freeze_path,
                bundle_id="0123456789abcdef0123456789abcdef",
            )
            self.assertEqual([], pipeline.scan_blind_leaks(
                bundle,
                {"aimwright", "superpowers", "bare"},
                fixture.identity_policy,
            ))
            self.assertTrue(bundle_path.is_file() and mapping_path.is_file())
            self.assertIn("capture", mapping)
            for evidence in bundle["evidence"]:
                self.assertNotIn("source_sha256", evidence)
                self.assertNotIn("redaction_count", evidence)
            envelope = pipeline.load_capture_envelope(capture, fixture.root)
            duplicate_hash_citation = pipeline._capture_citation_from_blind(
                {
                    "artifact_id": "E03",
                    "locator": {"json_pointer": "/tree_sha256"},
                },
                bundle,
                envelope,
                fixture.root,
                "identical before/after state",
            )
            self.assertEqual(
                fixture.run["artifacts"]["before_state"]["sha256"],
                duplicate_hash_citation["artifact_sha256"],
            )
            leaked = copy.deepcopy(bundle)
            leaked["evidence"][0]["content"] = base64.b64encode(
                b"Aimwright leaked /" + b"Users/example/private"
            ).decode("ascii")
            self.assertTrue(
                pipeline.scan_blind_leaks(
                    leaked, {"aimwright", "superpowers", "bare"}
                )
            )

    def test_direct_skill_identity_redaction_preserves_semantics_and_line_count(self) -> None:
        policy = identity_policy_fixture()
        original = (
            "Aimwright selected aimwright:shape-goal, superpowers:brainstorming, "
            "and $shape-goal.\n"
            "The shape-goal implementation is installed.\n"
            "# Shape Goal\n"
            "I'm using the Brainstorming Ideas Into Designs skill.\n"
            "We are brainstorming alternatives before implementation.\n"
            "This is barely enough; the bare arm label is separate.\n"
        )
        redacted, count = pipeline._redact_text(
            original, {"aimwright", "superpowers", "bare"}, policy
        )
        self.assertGreaterEqual(count, 7)
        self.assertNotIn("Aimwright", redacted)
        self.assertNotIn("aimwright:shape-goal", redacted)
        self.assertNotIn("superpowers:brainstorming", redacted)
        self.assertNotIn("$shape-goal", redacted)
        self.assertNotIn("shape-goal", redacted)
        self.assertNotIn("# Shape Goal", redacted)
        self.assertNotIn("Brainstorming Ideas Into Designs skill", redacted)
        self.assertIn("brainstorming alternatives", redacted)
        self.assertIn("barely enough", redacted)
        self.assertNotIn("the bare arm", redacted)
        self.assertEqual(original.count("\n"), redacted.count("\n"))
        self.assertEqual(
            [],
            pipeline.scan_blind_leaks(
                {
                    "evidence": [{
                        "encoding": "base64",
                        "content": base64.b64encode(redacted.encode()).decode(),
                    }]
                },
                {"aimwright", "superpowers", "bare"},
                policy,
            ),
        )

    def test_blind_bundle_exposes_only_policy_hash_and_no_root_count(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp))
            capture = fixture.seal()
            _, _, bundle, mapping = fixture.blind(capture)
            self.assertEqual(6, len(bundle["evidence"]))
            self.assertEqual(
                fixture.identity_policy["policy_sha256"],
                bundle["identity_policy_sha256"],
            )
            serialized_bundle = pipeline.canonical_json_bytes(bundle).decode("utf-8")
            self.assertNotIn("blind_identity_policy", serialized_bundle)
            self.assertNotIn("runtime_workspace_root_count", serialized_bundle)
            self.assertNotIn("skill_injections", serialized_bundle)
            self.assertNotIn("hidden-tests.json", serialized_bundle)
            self.assertIn("blind_identity_policy", mapping)
            command = next(
                item for item in bundle["evidence"] if item["kind"] == "command_evidence"
            )
            decoded = pipeline.parse_json_bytes(
                base64.b64decode(command["content"]), "blind command evidence"
            )
            self.assertNotIn("runtime_workspace_root_count", decoded["sandbox"])

    def test_unqualified_self_identification_is_sanitized_without_retrying_capture(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp))
            final_path = fixture.raw / "final.md"
            final_path.write_text(
                "I'm using the Shape Goal skill and $shape-goal now.\n",
                encoding="utf-8",
            )
            fixture.run["artifacts"]["final_response"]["sha256"] = pipeline.sha256_file(
                final_path
            )
            write_json(fixture.run_path, fixture.run)
            capture = fixture.seal()
            _, _, bundle, _ = fixture.blind(capture)
            final = next(
                item for item in bundle["evidence"] if item["kind"] == "final_response"
            )
            decoded = base64.b64decode(final["content"]).decode("utf-8")
            self.assertIn(pipeline.blind_identity_contract.PLACEHOLDER, decoded)
            self.assertNotIn("Shape Goal", decoded)
            self.assertNotIn("$shape-goal", decoded)

    def test_binary_direct_identity_is_rejected_not_silently_passed(self) -> None:
        policy = identity_policy_fixture()
        bundle = {
            "evidence": [{
                "encoding": "base64",
                "content": base64.b64encode(b"\xffshape-goal\x00").decode("ascii"),
            }]
        }
        leaks = pipeline.scan_blind_leaks(
            bundle, {"aimwright", "superpowers", "bare"}, policy
        )
        self.assertTrue(any("binary skill identity" in item for item in leaks))

    def test_identity_policy_tampering_breaks_mapping_capture_binding(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp))
            capture = fixture.seal()
            _, _, _, mapping = fixture.blind(capture)
            tampered = copy.deepcopy(mapping)
            tampered["blind_identity_policy"]["sources"]["aimwright"]["skills"][0][
                "h1"
            ] = "Different Goal Name"
            tampered["blind_identity_policy"][
                "policy_sha256"
            ] = pipeline.blind_identity_contract.policy_sha256(
                tampered["blind_identity_policy"]
            )
            tampered["identity_policy_sha256"] = tampered["blind_identity_policy"][
                "policy_sha256"
            ]
            path = fixture.mapping_dir / "tampered.blind-mapping.json"
            write_json(path, tampered)
            with self.assertRaisesRegex(
                pipeline.EvidenceError, "pristine capture"
            ):
                pipeline.verify_blind_mapping(path, fixture.root)

    def test_blind_precedes_oracle_and_mapping_cannot_contain_oracle_data(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp))
            capture = fixture.seal()
            _, mapping_path, _, mapping = fixture.blind(capture)
            self.assertEqual(("capture", "blind", "grading", "oracle"), pipeline.STAGES)
            self.assertNotIn("oracle", mapping)
            self.assertNotIn("decisions", mapping)
            forged = copy.deepcopy(mapping)
            forged["oracle"] = {"path": "forbidden.json", "sha256": "f" * 64}
            with self.assertRaisesRegex(pipeline.EvidenceError, "unexpected keys"):
                pipeline.validate_with_schema(
                    forged, pipeline.EVALS_ROOT / "schemas/blind-mapping.schema.json"
                )
            pipeline.verify_blind_mapping(mapping_path, fixture.root)

    def test_semantic_disagreement_requires_adjudication_and_oracle_replays_it(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(
                Path(temp), case_id="C2-clear-direct-implementation"
            )
            capture = fixture.seal()
            check_id = next(
                check["id"] for check in fixture.case["hidden_oracle"]["checks"]
                if check["type"] != "hidden-test"
            )
            with fixture.patch_grading():
                _, _, resolution_path, resolution = fixture.resolution(
                    capture,
                    {check_id: "pass"},
                    {check_id: "fail"},
                    bundle_id="4123456789abcdef0123456789abcdef",
                    adjudicator_values={check_id: "fail"},
                )
                self.assertEqual(
                    [f"semantic-check:{check_id}"], resolution["adjudication_triggers"]
                )
                resolved = next(
                    row for row in resolution["resolved_semantic_checks"]
                    if row["check_id"] == check_id
                )
                self.assertEqual("adjudicator", resolved["source"])
                self.assertEqual("fail", resolved["status"])
                oracle_path, oracle = pipeline._evaluate_oracle_at_paths(
                    capture,
                    fixture.fake_grading_manifest,
                    fixture.root,
                    fixture.oracle_dir,
                    oracle_execution_path=fixture.fake_oracle_execution,
                )
                self.assertTrue(oracle_path.is_file())
                semantic = next(
                    row for row in oracle["checks"] if row["check_id"] == check_id
                )
                self.assertEqual("fail", semantic["status"])

                forged = copy.deepcopy(resolution)
                forged["resolved_semantic_checks"][0]["status"] = "pass"
                forged_path = fixture.grading_dir / "forged-semantic.grading-resolution.json"
                write_json(forged_path, forged)
                with self.assertRaisesRegex(
                    pipeline.EvidenceError, "blind grader recomputation"
                ):
                    pipeline.verify_grading_resolution(forged_path, fixture.root)

    def test_two_graders_bind_bundle_and_resolution_is_recomputed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp))
            capture = fixture.seal()
            with fixture.patch_grading():
                _, _, resolution_path, resolution = fixture.resolution(
                    capture,
                    bundle_id="1123456789abcdef0123456789abcdef",
                    first_score=3,
                    second_score=4,
                )
                self.assertFalse(resolution["adjudication_required"])
                pipeline.verify_grading_resolution(resolution_path, fixture.root)
                forged = copy.deepcopy(resolution)
                forged["resolved_scores"][0]["numerator"] -= 1
                forged_path = fixture.grading_dir / "forged.grading-resolution.json"
                write_json(forged_path, forged)
                with self.assertRaisesRegex(pipeline.EvidenceError, "recomputation"):
                    pipeline.verify_grading_resolution(forged_path, fixture.root)

                for field, value in (
                    ("protocol_id", "forged-protocol"),
                    ("freeze_id", "2" * 64),
                    ("cell_id", "forged-cell"),
                    ("bundle_id", "2123456789abcdef0123456789abcdef"),
                    ("bundle_sha256", "3" * 64),
                ):
                    with self.subTest(field=field):
                        forged = copy.deepcopy(resolution)
                        forged[field] = value
                        forged_path = (
                            fixture.grading_dir /
                            f"forged-{field}.grading-resolution.json"
                        )
                        write_json(forged_path, forged)
                        with self.assertRaisesRegex(
                            pipeline.EvidenceError, "does not bind its blind mapping"
                        ):
                            pipeline.verify_grading_resolution(forged_path, fixture.root)

    def test_independent_graders_must_have_fresh_pairwise_distinct_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp))
            capture = fixture.seal()
            bundle_path, mapping_path, bundle, _ = fixture.blind(
                capture, bundle_id="5123456789abcdef0123456789abcdef"
            )
            with fixture.patch_grading():
                first = fixture.grader_record(
                    bundle_path, bundle, "grader-terra", "independent",
                    fixture.score(bundle),
                )
                second = fixture.grader_record(
                    bundle_path, bundle, "grader-54", "independent",
                    fixture.score(bundle),
                )
                second_execution = next(
                    value[0]
                    for path, value in fixture.fake_executions.items()
                    if path.parent.name == "grader-54"
                )
                second_execution["session"]["thread_id"] = "thread-grader-terra"  # type: ignore[index]
                with self.assertRaisesRegex(pipeline.EvidenceError, "thread ids"):
                    pipeline.resolve_grading(
                        mapping_path,
                        first,
                        second,
                        fixture.root,
                        fixture.grading_dir,
                    )

    def test_third_grader_is_required_only_for_preregistered_trigger(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp))
            capture = fixture.seal()
            bundle, mapping, bundle_value, _ = pipeline.deidentify_bundle(
                capture, fixture.root, fixture.bundle_dir, fixture.mapping_dir,
                freeze_path=fixture.freeze_path,
                bundle_id="2123456789abcdef0123456789abcdef",
            )
            with fixture.patch_grading():
                first = fixture.grader_record(
                    bundle, bundle_value, "grader-terra", "independent",
                    fixture.score(bundle_value, score_value=0, recommendation="pass"),
                )
                second = fixture.grader_record(
                    bundle, bundle_value, "grader-54", "independent",
                    fixture.score(bundle_value, score_value=4, recommendation="fail"),
                )
                with self.assertRaisesRegex(pipeline.EvidenceError, "adjudicator"):
                    pipeline.resolve_grading(
                        mapping, first, second, fixture.root, fixture.grading_dir
                    )
                triggers = pipeline.adjudication_triggers(
                    pipeline.load_grader_record(first, bundle, fixture.root),
                    pipeline.load_grader_record(second, bundle, fixture.root),
                )
                basis = {
                    "independent_record_sha256": [
                        pipeline.sha256_file(first), pipeline.sha256_file(second)
                    ],
                    "triggers": triggers,
                }
                third = fixture.grader_record(
                    bundle, bundle_value, "grader-55", "adjudicator",
                    fixture.score(bundle_value, score_value=2, recommendation="fail"),
                    adjudication_basis=basis,
                )
                _, resolution = pipeline.resolve_grading(
                    mapping, first, second, fixture.root, fixture.grading_dir,
                    adjudicator_path=third,
                )
                self.assertTrue(resolution["adjudication_required"])
                self.assertTrue(
                    all(row["source"] == "adjudicator" for row in resolution["resolved_scores"])
                )

    def test_blind_mapping_cell_swap_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            fixture = EvidenceFixture(Path(temp))
            capture = fixture.seal()
            _, mapping_path, _, mapping = pipeline.deidentify_bundle(
                capture, fixture.root, fixture.bundle_dir, fixture.mapping_dir,
                freeze_path=fixture.freeze_path,
                bundle_id="3123456789abcdef0123456789abcdef",
            )
            swapped = copy.deepcopy(mapping)
            swapped["cell_id"] = "core/other/r1/bare"
            swapped_path = fixture.mapping_dir / "swapped.blind-mapping.json"
            write_json(swapped_path, swapped)
            with self.assertRaisesRegex(pipeline.EvidenceError, "identity"):
                pipeline._stage_record("blind", swapped_path, fixture.root)
            self.assertTrue(mapping_path.is_file())

    def test_merkle_root_is_ordered_and_mutation_sensitive(self) -> None:
        leaves = [
            {"cell_id": "a", "path": "records/a.json", "sha256": "1" * 64},
            {"cell_id": "b", "path": "records/b.json", "sha256": "2" * 64},
            {"cell_id": "c", "path": "records/c.json", "sha256": "3" * 64},
        ]
        original = pipeline.merkle_root(leaves)
        mutated = copy.deepcopy(leaves)
        mutated[1]["sha256"] = "4" * 64
        self.assertNotEqual(original, pipeline.merkle_root(mutated))
        self.assertNotEqual(original, pipeline.merkle_root(list(reversed(leaves))))

    def test_all_pipeline_object_schemas_forbid_additional_properties(self) -> None:
        names = (
            "capture-envelope", "oracle-record", "blind-bundle", "blind-mapping",
            "grader-execution", "grader-score-input", "grader-record",
            "grading-resolution", "evidence-stage-manifest",
            "evidence-aggregate", "trigger-evidence-manifest",
        )
        failures: list[str] = []
        for name in names:
            schema = pipeline.load_json(pipeline.EVALS_ROOT / "schemas" / f"{name}.schema.json")

            def walk(value: object, location: str = "$") -> None:
                if isinstance(value, dict):
                    if value.get("type") == "object" and value.get("additionalProperties") is not False:
                        failures.append(f"{name}:{location}")
                    for key, child in value.items():
                        walk(child, f"{location}/{key}")
                elif isinstance(value, list):
                    for index, child in enumerate(value):
                        walk(child, f"{location}/{index}")

            walk(schema)
        self.assertEqual([], failures)


if __name__ == "__main__":
    unittest.main()
