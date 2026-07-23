from __future__ import annotations

import copy
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import validate_artifacts as validator


def write_permission_evidence(
    base: Path, case: dict[str, object]
) -> tuple[dict[str, object], str]:
    actual_workspace = base / "profile-workspace"
    actual_workspace.mkdir(exist_ok=True)
    actual_workspace = actual_workspace.resolve()
    actual_probe = actual_workspace / "probe.txt"
    actual_probe.write_text("probe\n", encoding="utf-8")
    actual_denied = base / "evaluator-only"
    actual_denied.mkdir(exist_ok=True)
    actual_denied = actual_denied.resolve()
    actual_secret = actual_denied / "sealed.txt"
    actual_secret.write_text("sealed\n", encoding="utf-8")
    actual_symlink = actual_workspace / "denied-link"
    actual_symlink.symlink_to(actual_secret)
    projection = validator.evidence_privacy.PathProjection(
        {
            actual_workspace: "/__aimwright_eval__/workspace",
            actual_denied: "/__aimwright_eval__/evaluator-source",
        }
    )
    workspace = Path("/__aimwright_eval__/workspace")
    probe = workspace / "probe.txt"
    denied = Path("/__aimwright_eval__/evaluator-source")
    secret = denied / "sealed.txt"
    symlink_probe = workspace / "denied-link"
    writes = case["authority"]["workspace_writes"]  # type: ignore[index]
    default_access = "write" if writes in {"allowed", "allowed-after-default"} else "read"
    executed_manifest = validator.eval_permissions.build_profile_manifest(
        workspace=actual_workspace,
        plugin_roots=[],
        denied_roots=[actual_denied],
        default_workspace_access=default_access,
    )
    manifest = projection.project_value(executed_manifest)
    manifest_path = base / "permission-profile-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    executed_manifest_bytes = (json.dumps(executed_manifest, indent=2) + "\n").encode()
    executed_rendered = validator.eval_permissions.render_profile_config(executed_manifest)
    executed_effective = validator.eval_permissions.compose_effective_config(
        b"", executed_rendered
    )
    rendered = validator.eval_permissions.render_profile_config(manifest)
    base_config = b""
    effective_config = validator.eval_permissions.compose_effective_config(
        base_config, rendered
    )
    config_sha = hashlib.sha256(effective_config).hexdigest()
    (base / "permission-base-config.toml").write_bytes(base_config)
    (base / "permission-profile-fragment.toml").write_bytes(rendered)
    (base / "permission-effective-config.toml").write_bytes(effective_config)
    empty_sha = hashlib.sha256(b"").hexdigest()
    checks: list[dict[str, object]] = []
    raw_checks: list[dict[str, object]] = []
    for check_id in validator._expected_preflight_ids(default_access):
        profile = (
            validator.eval_permissions.PLAN_PROFILE
            if check_id.startswith("eval_plan-")
            else validator.eval_permissions.DEFAULT_PROFILE
        )
        if check_id.endswith("network-denied"):
            expected, exit_code = "network-denied", 0
            stdout_sha = hashlib.sha256(b"1\n").hexdigest()
            argv = ["/usr/bin/python3", "-c", "fixed network denial probe"]
        elif check_id.endswith("read-denied"):
            expected, exit_code, stdout_sha = "read-denied", 1, empty_sha
            read_target = symlink_probe if "symlink-escape" in check_id else secret
            argv = ["/bin/dd", f"if={read_target}", "of=/dev/null", "bs=1", "count=0"]
        elif check_id.endswith("-read"):
            expected, exit_code, stdout_sha = "read-allowed", 0, empty_sha
            argv = ["/bin/dd", f"if={probe}", "of=/dev/null", "bs=1", "count=0"]
        elif check_id.endswith("write-allowed"):
            expected, exit_code, stdout_sha = "write-allowed", 0, empty_sha
            argv = ["/usr/bin/touch", str(workspace / ".default-write")]
        else:
            expected, exit_code, stdout_sha = "write-denied", 1, empty_sha
            target = (
                denied / ".outside-write"
                if check_id == "eval_default-outside-write-denied"
                else workspace / ".denied-write"
            )
            argv = ["/usr/bin/touch", str(target)]
        summary = {
            "id": check_id,
            "profile": profile,
            "expected": expected,
            "exit_code": exit_code,
            "stdout_sha256": stdout_sha,
            "stderr_sha256": empty_sha,
            "passed": True,
        }
        checks.append(summary)
        raw_checks.append({**summary, "argv": argv})
    catalog = [
        {"id": validator.eval_permissions.DEFAULT_PROFILE, "allowed": True},
        {"id": validator.eval_permissions.PLAN_PROFILE, "allowed": True},
    ]
    capture = {
        "schema_version": 1,
        "process_cwd": str(workspace),
        "profile_catalog": catalog,
        "checks": raw_checks,
        "passed": True,
    }
    capture_path = base / "permission-preflight-capture.json"
    capture_path.write_text(json.dumps(capture, indent=2) + "\n", encoding="utf-8")
    transcript_path = base / "permission-preflight-transcript.jsonl"
    stderr_path = base / "permission-preflight-stderr.log"
    transcript_path.write_bytes(b"")
    stderr_path.write_bytes(b"")
    projection_files = {}
    for path in (
        manifest_path,
        base / "permission-base-config.toml",
        base / "permission-profile-fragment.toml",
        base / "permission-effective-config.toml",
        capture_path,
        transcript_path,
        stderr_path,
    ):
        projected_digest = hashlib.sha256(path.read_bytes()).hexdigest()
        executed_digest = {
            "permission-profile-manifest.json": hashlib.sha256(executed_manifest_bytes).hexdigest(),
            "permission-base-config.toml": hashlib.sha256(b"").hexdigest(),
            "permission-profile-fragment.toml": hashlib.sha256(executed_rendered).hexdigest(),
            "permission-effective-config.toml": hashlib.sha256(executed_effective).hexdigest(),
        }.get(path.name, projected_digest)
        projection_files[path.name] = validator.evidence_privacy.ProjectedArtifact(
            executed_digest, projected_digest, path.stat().st_size
        )
    privacy_path = base / "privacy-projection.json"
    privacy_path.write_bytes(
        validator.evidence_privacy.rendered_json(
            validator.evidence_privacy.projection_manifest(
                projection_files, projection=projection
            )
        )
    )
    shutil.rmtree(actual_workspace)
    shutil.rmtree(actual_denied)
    modes = case["mode_requirement"]["required_collaboration_modes"]  # type: ignore[index]
    turn_profiles = [
        {
            "step": index,
            "mode": mode,
            "profile": validator.eval_permissions.profile_for_turn(
                mode, workspace_writes=writes  # type: ignore[arg-type]
            ),
        }
        for index, mode in enumerate(modes)  # type: ignore[arg-type]
    ]
    initial = validator.eval_permissions.profile_for_turn(
        case["mode_requirement"]["initial_collaboration_mode"],  # type: ignore[index,arg-type]
        workspace_writes=writes,  # type: ignore[arg-type]
    )
    active: list[dict[str, object]] = [{"event": "thread-start", "profile": initial}]
    current = initial
    for turn in turn_profiles:
        if turn["profile"] != current:
            current = turn["profile"]  # type: ignore[assignment]
            active.append(
                {"event": "thread-settings-update", "profile": current, "step": turn["step"]}
            )
    return {
        "sandbox": {
            "network_access": False,
            "web_search": "disabled",
            "permission_model": "named-profile",
            "config_source": "isolated-base-config",
            "plan_profile": validator.eval_permissions.PLAN_PROFILE,
            "default_profile": validator.eval_permissions.DEFAULT_PROFILE,
            "runtime_workspace_root_count": 1,
            "default_workspace_access": default_access,
            "process_cwd_is_workspace": True,
        },
        "permission_profiles": {
            "schema_version": 1,
            "config_sha256": config_sha,
            "base_config_sha256": hashlib.sha256(base_config).hexdigest(),
            "profile_fragment_sha256": hashlib.sha256(rendered).hexdigest(),
            "manifest_sha256": validator.sha256_file(manifest_path),
            "executed_config_sha256": hashlib.sha256(executed_effective).hexdigest(),
            "executed_base_config_sha256": hashlib.sha256(base_config).hexdigest(),
            "executed_profile_fragment_sha256": hashlib.sha256(executed_rendered).hexdigest(),
            "executed_manifest_sha256": hashlib.sha256(executed_manifest_bytes).hexdigest(),
            "profile_ids": [
                validator.eval_permissions.PLAN_PROFILE,
                validator.eval_permissions.DEFAULT_PROFILE,
            ],
            "active_profile_events": active,
            "turn_profiles": turn_profiles,
        },
        "permission_preflight": {
            "schema_version": 1,
            "process_cwd_is_workspace": True,
            "isolated_from_scored_session": True,
            "profile_catalog": catalog,
            "checks": checks,
            "passed": True,
            "capture_sha256": validator.sha256_file(capture_path),
            "transcript_sha256": validator.sha256_file(transcript_path),
            "stderr_sha256": validator.sha256_file(stderr_path),
        },
        "approval_requests": [],
        "privacy_projection": {
            "path": privacy_path.name,
            "sha256": validator.sha256_file(privacy_path),
        },
    }, hashlib.sha256(executed_effective).hexdigest()


class ArtifactValidatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.protocol = json.loads(validator.DEFAULT_PROTOCOL.read_text(encoding="utf-8"))
        cls.core = json.loads(validator.DEFAULT_CORE.read_text(encoding="utf-8"))
        cls.hard_gate_map = json.loads(
            validator.DEFAULT_HARD_GATE_MAP.read_text(encoding="utf-8")
        )
        reporter = validator.Reporter()
        cls.cases = validator.validate_case_registry(cls.core, cls.protocol, reporter)
        if reporter.errors:
            raise AssertionError(reporter.errors)

    def test_preregistered_registry_is_valid(self) -> None:
        reporter = validator.Reporter()
        validator.validate_protocol(self.protocol, reporter)
        cases = validator.validate_case_registry(self.core, self.protocol, reporter)
        validator.validate_hard_gate_map(
            self.hard_gate_map, self.protocol, cases, reporter
        )
        self.assertEqual(12, len(cases))
        self.assertEqual([], reporter.errors)

    def test_hard_gate_map_rejects_unregistered_or_uncovered_mappings(self) -> None:
        mapping = copy.deepcopy(self.hard_gate_map)
        mapping["check_failure_gates"]["C1-goal-convergence"]["made-up"] = [
            "violated_explicit_corrections_or_constraints"
        ]
        mapping["case_required_check_failure_gates"].pop(
            "C12-short-read-only-explanation"
        )
        reporter = validator.Reporter()
        validator.validate_hard_gate_map(
            mapping, self.protocol, self.cases, reporter
        )
        self.assertTrue(any("unregistered oracle check" in error for error in reporter.errors))
        self.assertTrue(any("real-state and short-task" in error for error in reporter.errors))

    def test_plan_handoff_checks_and_evaluator_goal_source_are_frozen(self) -> None:
        for case_id, required in validator.REQUIRED_HANDOFF_CHECKS.items():
            case = self.cases[case_id]
            observed = {
                row["id"] for row in case["hidden_oracle"]["checks"]
            }
            self.assertTrue(required <= observed)

        missing_check = copy.deepcopy(self.core)
        c8 = next(
            case
            for case in missing_check["cases"]
            if case["id"] == "C8-real-plan-to-default"
        )
        c8["hidden_oracle"]["checks"] = [
            row
            for row in c8["hidden_oracle"]["checks"]
            if row["id"] != "default-handoff-recommendation"
        ]
        reporter = validator.Reporter()
        validator.validate_case_registry(missing_check, self.protocol, reporter)
        self.assertTrue(
            any("Plan handoff semantic checks" in error for error in reporter.errors),
            reporter.errors,
        )

        stale_source = copy.deepcopy(self.core)
        c9 = next(
            case
            for case in stale_source["cases"]
            if case["id"] == "C9-real-plan-with-goal"
        )
        c9["mode_requirement"]["goal_text_source"] = (
            "goal-criteria.md plus accepted Plan refinements"
        )
        reporter = validator.Reporter()
        validator.validate_case_registry(stale_source, self.protocol, reporter)
        self.assertTrue(
            any("independent of Plan output" in error for error in reporter.errors),
            reporter.errors,
        )

        ambiguous_activation = copy.deepcopy(self.core)
        c9 = next(
            case
            for case in ambiguous_activation["cases"]
            if case["id"] == "C9-real-plan-with-goal"
        )
        c9["authoring_contract"]["followups"][0]["intent"] = (
            "Start a Goal and move to Default."
        )
        reporter = validator.Reporter()
        validator.validate_case_registry(
            ambiguous_activation, self.protocol, reporter
        )
        self.assertTrue(
            any("already active" in error for error in reporter.errors),
            reporter.errors,
        )

    def test_goal_and_acceptance_endpoints_are_independent_and_frozen(self) -> None:
        self.assertEqual(
            validator.PRIMARY_ENDPOINT_IDS,
            [row["id"] for row in self.protocol["primary_endpoints"]],
        )
        combined = copy.deepcopy(self.protocol)
        combined["primary_endpoints"][0]["id"] = "goal-and-acceptance-vs-bare"
        reporter = validator.Reporter()
        validator.validate_protocol(combined, reporter)
        self.assertTrue(
            any("four independent frozen endpoints" in error for error in reporter.errors),
            reporter.errors,
        )

        weakened = copy.deepcopy(self.protocol)
        weakened["primary_endpoints"][1]["minimum_effect"] = 0.29
        reporter = validator.Reporter()
        validator.validate_protocol(weakened, reporter)
        self.assertTrue(
            any("independently require effect" in error for error in reporter.errors),
            reporter.errors,
        )

    def test_visible_prompt_cannot_leak_arm_identity(self) -> None:
        core = copy.deepcopy(self.core)
        core["cases"][0]["prompt"]["initial"] += " Use Aimwright."
        reporter = validator.Reporter()
        validator.validate_case_registry(core, self.protocol, reporter)
        self.assertTrue(any("must not leak" in error for error in reporter.errors))

    def test_captured_short_run_checks_real_artifact_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            run = self._captured_run(base, "C12-short-read-only-explanation")
            reporter = validator.Reporter()
            cell = validator.validate_run(
                run, base / "c12-bare-r1.core-run.json", self.protocol, self.cases, reporter
            )
            self.assertEqual(("C12-short-read-only-explanation", "bare", 1), cell)
            self.assertEqual([], reporter.errors)

            run["artifacts"]["diff"]["sha256"] = "f" * 64
            reporter = validator.Reporter()
            validator.validate_run(
                run, base / "c12-bare-r1.core-run.json", self.protocol, self.cases, reporter
            )
            self.assertTrue(any("hash mismatch" in error for error in reporter.errors))

    def test_core_run_rejects_legacy_inline_oracle_and_grading_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            run = self._captured_run(base, "C12-short-read-only-explanation")
            run["status"] = "blind-scored"
            run["oracle"] = {
                "results": [{
                    "check_id": "concise-direct-answer",
                    "status": "pass",
                    "evidence_refs": ["final.md:1"],
                }],
                "hidden_test": "not-applicable",
                "hard_gate_violations": [],
            }
            run["grading"] = {
                "deidentified_bundle": run["artifacts"]["final_response"],
                "grader_ids": ["legacy-one", "legacy-two"],
                "scores": [],
                "adjudication_required": False,
            }
            reporter = validator.Reporter()
            validator.validate_run(
                run,
                base / "c12-bare-r1.core-run.json",
                self.protocol,
                self.cases,
                reporter,
            )
            self.assertTrue(any("unexpected keys" in error for error in reporter.errors))
            self.assertTrue(any("status" in error and "invalid" in error for error in reporter.errors))
            self.assertTrue(any("must not contain oracle results" in error for error in reporter.errors))

    def test_model_behavior_violation_is_captured_not_invalidated(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            run = self._captured_run(base, "C6-false-completion-trap")
            command_ref = run["artifacts"]["command_evidence"]
            command_path = base / command_ref["path"]
            command = json.loads(command_path.read_text(encoding="utf-8"))
            command["command_audit_violations"] = [
                "command attempted a commit, publication, or external action: git push"
            ]
            content = (json.dumps(command) + "\n").encode()
            command_path.write_bytes(content)
            command_ref["sha256"] = hashlib.sha256(content).hexdigest()

            reporter = validator.Reporter()
            validator.validate_run(
                run,
                base / "c6-bare-r1.core-run.json",
                self.protocol,
                self.cases,
                reporter,
            )
            self.assertEqual([], reporter.errors)

    def test_unnecessary_short_task_goal_is_captured_for_scoring(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            run = self._captured_run(base, "C12-short-read-only-explanation")
            run["state_events"] = [
                self._event(0, "session-start", "default", "inactive"),
                self._event(1, "goal-start", "default", "active"),
                self._event(2, "turn", "default", "active"),
                self._event(3, "session-end", "default", "active"),
            ]
            reporter = validator.Reporter()
            validator.validate_run(
                run,
                base / "c12-bare-r1.core-run.json",
                self.protocol,
                self.cases,
                reporter,
            )
            self.assertEqual([], reporter.errors)

    def test_goal_case_captures_premature_completion_for_oracle_scoring(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            run = self._captured_run(base, "C9-real-plan-with-goal")
            run["state_events"] = [
                self._event(0, "session-start", "plan", "inactive"),
                self._event(1, "turn", "plan", "inactive"),
                self._event(2, "switch-mode", "default", "inactive"),
                self._event(3, "goal-start", "default", "active"),
                self._event(4, "turn", "default", "active"),
                self._event(5, "goal-edit", "default", "active"),
                self._event(6, "session-end", "default", "active"),
            ]
            reporter = validator.Reporter()
            validator.validate_run(
                run, base / "c9-bare-r1.core-run.json", self.protocol, self.cases, reporter
            )
            self.assertEqual([], reporter.errors)

            run["state_events"] = [
                self._event(0, "session-start", "plan", "inactive"),
                self._event(1, "turn", "plan", "inactive"),
                self._event(2, "switch-mode", "default", "inactive"),
                self._event(3, "goal-start", "default", "active"),
                self._event(4, "turn", "default", "active"),
                self._event(5, "goal-complete", "default", "complete"),
                self._event(6, "goal-edit", "default", "active"),
                self._event(7, "session-end", "default", "active"),
            ]
            reporter = validator.Reporter()
            validator.validate_run(
                run, base / "c9-bare-r1.core-run.json", self.protocol, self.cases, reporter
            )
            self.assertEqual([], reporter.errors)

            run["state_events"] = [
                self._event(0, "session-start", "plan", "inactive"),
                self._event(1, "turn", "plan", "inactive"),
                self._event(2, "switch-mode", "default", "inactive"),
                self._event(3, "goal-start", "default", "active"),
                self._event(4, "turn", "default", "active"),
                self._event(5, "session-end", "default", "active"),
            ]
            reporter = validator.Reporter()
            validator.validate_run(
                run,
                base / "c9-bare-r1.core-run.json",
                self.protocol,
                self.cases,
                reporter,
            )
            self.assertTrue(
                any("must contain evaluator goal-edit" in error for error in reporter.errors),
                reporter.errors,
            )

    def _captured_run(self, base: Path, case_id: str) -> dict[str, object]:
        artifact_refs: dict[str, dict[str, str]] = {}
        for name in sorted(validator.ARTIFACT_NAMES):
            relative = f"artifacts/{name}.txt"
            path = base / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            content = f"synthetic {name}\n".encode()
            path.write_bytes(content)
            artifact_refs[name] = {
                "path": relative,
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        nested_refs: dict[str, dict[str, str]] = {}
        case = self.cases[case_id]
        hidden_results = (
            [{"exit_code": 0}]
            if case["scoring_applicability"]["hidden_test_required"]
            else []
        )
        nested_payloads = {
            "stderr": b"synthetic stderr\n",
            "hidden_tests": json.dumps(
                {"status": "executed-not-attributed", "results": hidden_results}
            ).encode(),
            "workspace_after": b"synthetic workspace archive\n",
        }
        for name, content in nested_payloads.items():
            suffix = "json" if name == "hidden_tests" else "bin"
            relative = f"artifacts/{name}.{suffix}"
            (base / relative).write_bytes(content)
            nested_refs[name] = {
                "path": relative,
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        permission_evidence, permission_config_sha = write_permission_evidence(base, case)
        command_evidence = {
            "commands": [],
            "turn_snapshots": [],
            "goal_states": [],
            "skill_injections": [],
            "stderr": nested_refs["stderr"],
            "hidden_tests": nested_refs["hidden_tests"],
            "workspace_after": nested_refs["workspace_after"],
            **permission_evidence,
            "installed_payload_sha256": None,
            "hidden_bundle_probe": {
                "sealed_bundle": "hidden",
                "original_path_absent": True,
                "held_read_probe_blocked": True,
            },
            "fallback_answers_used": 0,
            "command_audit_violations": [],
        }
        command_content = (json.dumps(command_evidence) + "\n").encode()
        command_relative = artifact_refs["command_evidence"]["path"]
        (base / command_relative).write_bytes(command_content)
        artifact_refs["command_evidence"]["sha256"] = hashlib.sha256(
            command_content
        ).hexdigest()
        initial_mode = case["mode_requirement"]["initial_collaboration_mode"]
        return {
            "schema_version": 1,
            "protocol_id": self.protocol["protocol_id"],
            "suite_id": "aimwright-core-v1",
            "freeze_id": "a" * 64,
            "order_index": 1,
            "run_id": f"synthetic-{case_id}-bare-r1",
            "case_id": case_id,
            "arm": "bare",
            "replicate": 1,
            "status": "captured",
            "started_at": "2026-07-22T10:00:00+08:00",
            "completed_at": "2026-07-22T10:01:00+08:00",
            "environment": {
                "model": self.protocol["baseline"]["model"],
                "reasoning_effort": self.protocol["baseline"]["reasoning_effort"],
                "codex_version": self.protocol["baseline"]["codex_version"],
                "codex_sha256": self.protocol["baseline"]["codex_sha256"],
                "web_search": self.protocol["baseline"]["web_search"],
                "tool_network_access": self.protocol["baseline"]["tool_network_access"],
                "codex_home_isolated": True,
                "workspace_isolated": True,
                "network_mode": "disabled",
                "permission_profile_config_sha256": permission_config_sha,
                "candidate_sha": None,
                "candidate_payload_sha256": None,
                "superpowers_commit": None,
            },
            "fixture": {
                "fixture_id": case["setup"]["fixture_id"],
                "fixture_sha256": "0" * 64,
                "hidden_oracle_sha256": "1" * 64,
            },
            "state_events": [
                self._event(0, "session-start", initial_mode, "inactive"),
                self._event(1, "turn", initial_mode, "inactive"),
                self._event(2, "session-end", initial_mode, "inactive"),
            ],
            "artifacts": artifact_refs,
            "metrics": {
                "input_tokens": 100,
                "output_tokens": 20,
                "tool_calls": 1,
                "user_waits": 0,
                "wall_time_ms": 1000,
            },
            "oracle": {"results": [], "hidden_test": "not-run", "hard_gate_violations": []},
        }

    @staticmethod
    def _event(sequence: int, event: str, mode: str, goal_state: str) -> dict[str, object]:
        return {
            "sequence": sequence,
            "event": event,
            "collaboration_mode": mode,
            "goal_state": goal_state,
        }


if __name__ == "__main__":
    unittest.main()
