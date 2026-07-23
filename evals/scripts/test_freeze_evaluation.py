#!/usr/bin/env python3
"""Mutation and matrix tests for freeze_evaluation.py."""

from __future__ import annotations

import copy
from collections import Counter
from contextlib import redirect_stderr
import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import freeze_evaluation as freeze
import evidence_pipeline as pipeline
import appserver_driver as app
import materialize_trigger_fixture as trigger_materializer
import permission_profiles as permissions
import prompt_author
import seed_ceremony


CREATED_AT = "2026-07-22T00:00:00Z"
SEED_BYTES = bytes(range(32))


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def git(repository: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repository), *args],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr)
    return completed.stdout.strip()


def initialize_repository(repository: Path) -> None:
    repository.mkdir(parents=True)
    git(repository, "init", "-b", "main")
    git(repository, "config", "user.name", "Evaluation Test")
    git(repository, "config", "user.email", "eval@example.invalid")


def create_synthetic_author_execution(
    root: Path,
    candidate: Path,
    runtime_lock_sha: str,
    *,
    sealed_suffix: str = " Sealed wording.",
) -> Path:
    """Build replayable no-model evidence for unit tests only."""

    output = prompt_author.canonical_execution_dir(candidate)
    marker = prompt_author.write_attempt_marker(
        candidate,
        runtime_lock_commit=runtime_lock_sha,
        created_at="2026-07-21T23:59:00.000Z",
    )
    inputs, rendered_prompt, allowlist = prompt_author.input_material(
        candidate, runtime_lock_sha
    )
    brief = prompt_author.seal.build_author_brief(candidate, runtime_lock_sha)
    for role, filename in prompt_author.INPUT_COMPONENTS:
        (output / filename).write_bytes(inputs[role])
    (output / prompt_author.ARTIFACT_FILES["rendered_prompt"]).write_bytes(
        rendered_prompt
    )

    session_root = (root / "synthetic-author-session").resolve()
    workspace = session_root / "workspace"
    codex_home = session_root / "codex-home"
    preflight_home = session_root / "preflight-codex-home"
    host_home = session_root / "host-home"
    preflight_host_home = session_root / "preflight-host-home"
    for directory in (
        workspace,
        codex_home,
        preflight_home,
        host_home,
        preflight_host_home,
    ):
        directory.mkdir(parents=True)
    for role, filename in prompt_author.INPUT_COMPONENTS:
        (workspace / filename).write_bytes(inputs[role])
    binding = permissions.install_author_profile_config(
        codex_home=codex_home,
        workspace=workspace,
    )
    write_json(
        output / prompt_author.ARTIFACT_FILES["profile_manifest"],
        binding.manifest,
    )
    (
        output / prompt_author.ARTIFACT_FILES["profile_base_config"]
    ).write_bytes(binding.base_config_bytes)
    (
        output / prompt_author.ARTIFACT_FILES["profile_fragment"]
    ).write_bytes(binding.profile_fragment_bytes)
    (
        output / prompt_author.ARTIFACT_FILES["profile_effective_config"]
    ).write_bytes(binding.config_path.read_bytes())

    check = {
        "id": "readonly-author-workspace-read",
        "profile": permissions.AUTHOR_PROFILE,
        "expected": "read-allowed",
        "exit_code": 0,
        "stdout_sha256": prompt_author.sha256_bytes(b""),
        "stderr_sha256": prompt_author.sha256_bytes(b""),
        "passed": True,
        "argv": [
            "/bin/dd",
            f"if={workspace / 'author-instruction.txt'}",
            "of=/dev/null",
            "bs=1",
            "count=0",
        ],
    }
    capture = {
        "schema_version": 1,
        "process_cwd": str(workspace),
        "profile_catalog": [
            {"id": permissions.AUTHOR_PROFILE, "allowed": True}
        ],
        "checks": [check],
        "passed": True,
    }
    requests = [
        {
            "id": 1,
            "method": "initialize",
            "params": {
                "clientInfo": {
                    "name": prompt_author.AUTHOR_CLIENT_NAME,
                    "version": "1",
                },
                "capabilities": {"experimentalApi": True},
            },
        },
        {"method": "initialized", "params": {}},
        {
            "id": 2,
            "method": "permissionProfile/list",
            "params": {"cwd": str(workspace)},
        },
        {
            "id": 3,
            "method": "command/exec",
            "params": {
                "command": check["argv"],
                "cwd": str(workspace),
                "permissionProfile": permissions.AUTHOR_PROFILE,
                "timeoutMs": 5000,
            },
        },
    ]
    write_json(
        output / prompt_author.ARTIFACT_FILES["preflight_capture"], capture
    )
    write_json(
        output / prompt_author.ARTIFACT_FILES["preflight_requests"], requests
    )
    (
        output / prompt_author.ARTIFACT_FILES["preflight_transcript"]
    ).write_bytes(b"")
    (output / prompt_author.ARTIFACT_FILES["preflight_stderr"]).write_bytes(b"")

    authored = {
        "$schema": "./schemas/prompt-authoring-output.schema.json",
        "schema_version": 1,
        "runtime_lock_commit": runtime_lock_sha,
        "author_brief_sha256": prompt_author.sha256_bytes(
            prompt_author.canonical_json(brief)
        ),
        "collection_a": [
            {
                "item_id": case["item_id"],
                "initial": (
                    f"Please handle the concrete local request for item {index} "
                    f"within every stated boundary.{sealed_suffix}"
                ),
                "followups": [
                    (
                        f"Apply the newly supplied correction number {followup_index} "
                        f"while preserving the original request.{sealed_suffix}"
                    )
                    for followup_index, _ in enumerate(
                        case["followups"], start=1
                    )
                ],
            }
            for index, case in enumerate(brief["collection_a"], start=1)
        ],
        "collection_b": [
            {
                "item_id": case["item_id"],
                "text": (
                    (
                        f"Use {{{{skill}}}} for concrete request number {index} "
                        f"and respect its stated scope.{sealed_suffix}"
                    )
                    if case["literal_placeholder_required"]
                    else (
                        f"Handle concrete request number {index} within its stated "
                        f"scope and boundaries.{sealed_suffix}"
                    )
                ),
            }
            for index, case in enumerate(brief["collection_b"], start=1)
        ],
    }
    final = json.dumps(authored, indent=2).encode("utf-8")
    thread_request = {
        "cwd": str(workspace),
        "model": prompt_author.MODEL,
        "permissions": prompt_author.PROFILE,
        "approvalPolicy": prompt_author.APPROVAL_POLICY,
        "ephemeral": True,
        "config": {
            "model_reasoning_effort": prompt_author.EFFORT,
            "web_search": "disabled",
        },
        "experimentalRawEvents": False,
        "runtimeWorkspaceRoots": [str(workspace)],
    }
    thread_response = {
        "thread": {"id": "synthetic-thread"},
        "model": prompt_author.MODEL,
        "modelProvider": prompt_author.PROVIDER,
        "reasoningEffort": prompt_author.EFFORT,
        "activePermissionProfile": {"id": prompt_author.PROFILE},
    }
    turn_request = {
        "threadId": "synthetic-thread",
        "input": [
            {
                "type": "text",
                "text": rendered_prompt.decode("utf-8"),
            }
        ],
        "collaborationMode": app.collaboration_mode(
            prompt_author.AUTHOR_COLLABORATION_MODE
        ),
        "runtimeWorkspaceRoots": [str(workspace)],
    }
    turn_response = {"turn": {"id": "synthetic-turn"}}
    for role, value in (
        ("thread_start_request", thread_request),
        ("thread_start_response", thread_response),
        ("turn_start_request", turn_request),
        ("turn_start_response", turn_response),
    ):
        write_json(output / prompt_author.ARTIFACT_FILES[role], value)
    write_json(
        output / prompt_author.ARTIFACT_FILES["session_requests"],
        [
            {
                "id": 1,
                "method": "initialize",
                "params": {
                    "clientInfo": {
                        "name": prompt_author.AUTHOR_CLIENT_NAME,
                        "version": "1",
                    },
                    "capabilities": {"experimentalApi": True},
                },
            },
            {"method": "initialized", "params": {}},
            {"id": 2, "method": "thread/start", "params": thread_request},
            {"id": 3, "method": "turn/start", "params": turn_request},
        ],
    )
    events = [
        {"id": 1, "result": {"serverInfo": {"name": "isolated-server"}}},
        {"id": 2, "result": thread_response},
        {"id": 3, "result": turn_response},
        {
            "method": "item/completed",
            "params": {
                "item": {
                    "type": "agentMessage",
                    "phase": "final_answer",
                    "text": final.decode("utf-8"),
                }
            },
        },
        {
            "method": "turn/completed",
            "params": {"turn": {"id": "synthetic-turn"}},
        },
    ]
    transcript = b"".join(
        json.dumps(event, separators=(",", ":")).encode("utf-8") + b"\n"
        for event in events
    )
    (output / prompt_author.ARTIFACT_FILES["transcript"]).write_bytes(transcript)
    (output / prompt_author.ARTIFACT_FILES["stderr"]).write_bytes(b"")
    (output / prompt_author.ARTIFACT_FILES["final_output"]).write_bytes(final)
    (output / prompt_author.ARTIFACT_FILES["authoring_output"]).write_bytes(final)
    snapshot = app.snapshot_tree(workspace)
    model, _ = prompt_author._runtime_protocol(candidate, runtime_lock_sha)
    ledger = prompt_author._build_ledger(
        repository=candidate,
        runtime_lock_commit=runtime_lock_sha,
        artifact_dir=output,
        marker=marker,
        model=model,
        allowlist=allowlist,
        brief=brief,
        binding=binding,
        preflight_pid=1001,
        scored_pid=1002,
        input_binding_sha256=app.permission_input_binding_sha256(binding, None),
        workspace=workspace,
        codex_home=codex_home,
        preflight_codex_home=preflight_home,
        host_home=host_home,
        preflight_host_home=preflight_host_home,
        workspace_snapshot_before=snapshot,
        workspace_snapshot_after=snapshot,
        started_at="2026-07-22T00:00:00.000Z",
        completed_at="2026-07-22T00:01:00.000Z",
        exit_code=0,
        thread_id="synthetic-thread",
        turn_id="synthetic-turn",
    )
    ledger_path = output / prompt_author.LEDGER_NAME
    write_json(ledger_path, ledger)
    prompt_author.verify_execution_ledger(
        ledger_path, candidate, runtime_lock_sha
    )
    return ledger_path


class EvaluationFixture:
    def __init__(
        self,
        root: Path,
        *,
        create_ceremony: bool = True,
        development_overlap: bool = False,
    ) -> None:
        self.root = root
        self.candidate = root / "candidate"
        self.superpowers = root / "superpowers"
        self.codex = root / "codex"
        initialize_repository(self.superpowers)
        (self.superpowers / "README.md").write_text("pinned baseline\n", encoding="utf-8")
        superpowers_skills = (
            ("brainstorming", "Brainstorming Ideas Into Designs"),
            ("dispatching-parallel-agents", "Dispatching Parallel Agents"),
            ("executing-plans", "Executing Plans"),
            ("finishing-a-development-branch", "Finishing a Development Branch"),
            ("receiving-code-review", "Code Review Reception"),
            ("requesting-code-review", "Requesting Code Review"),
            ("subagent-driven-development", "Subagent-Driven Development"),
            ("systematic-debugging", "Systematic Debugging"),
            ("test-driven-development", "Test-Driven Development (TDD)"),
            ("using-git-worktrees", "Using Git Worktrees"),
            ("using-superpowers", None),
            ("verification-before-completion", "Verification Before Completion"),
            ("writing-plans", "Writing Plans"),
            ("writing-skills", "Writing Skills"),
        )
        for slug, title in superpowers_skills:
            baseline_skill = self.superpowers / f"skills/{slug}/SKILL.md"
            baseline_skill.parent.mkdir(parents=True)
            description = (
                "Explore uncertain product ideas through focused questions "
                "tradeoffs alternatives before implementation."
                if slug == "brainstorming"
                else "Synthetic pinned baseline skill used by freeze tests."
            )
            baseline_skill.write_text(
                "---\n"
                f"name: {slug}\n"
                f"description: {description}\n"
                "---\n"
                + (f"\n# {title}\n" if title is not None else ""),
                encoding="utf-8",
            )
        git(self.superpowers, "add", "--all")
        git(self.superpowers, "commit", "-m", "baseline")
        self.superpowers_sha = git(self.superpowers, "rev-parse", "HEAD")

        self.codex.write_text(
            "#!/bin/sh\nprintf 'codex-cli 9.9.9\\n'\n", encoding="utf-8"
        )
        self.codex.chmod(0o755)
        codex_hash = hashlib.sha256(self.codex.read_bytes()).hexdigest()

        initialize_repository(self.candidate)
        (self.candidate / ".gitignore").write_text(
            "/evals/prompt-author-execution/\n", encoding="utf-8"
        )
        write_json(
            self.candidate / ".agents/plugins/marketplace.json",
            {"name": "aimwright", "plugins": [{"name": "aimwright", "source": "./plugins/aimwright"}]},
        )
        write_json(
            self.candidate / "plugins/aimwright/.codex-plugin/plugin.json",
            {"name": "aimwright", "version": "0.0.0"},
        )
        for slug, title in (
            ("shape-goal", "Shape Goal"),
            ("trace-failure", "Trace Failure"),
            ("prove-outcome", "Prove Outcome"),
        ):
            skill = self.candidate / f"plugins/aimwright/skills/{slug}/SKILL.md"
            skill.parent.mkdir(parents=True)
            description = (
                "Refine materially ambiguous software requests into outcomes "
                "constraints evidence before any implementation."
                if slug == "shape-goal"
                else "Synthetic Aimwright runtime skill used by freeze tests."
            )
            skill.write_text(
                "---\n"
                f"name: {slug}\n"
                f"description: {description}\n"
                "---\n"
                f"\n# {title}\n",
                encoding="utf-8",
            )
            display = skill.parent / "agents/openai.yaml"
            display.parent.mkdir()
            display.write_text(
                "interface:\n"
                f'  display_name: "{title}"\n'
                '  short_description: "Synthetic fixture"\n',
                encoding="utf-8",
            )

        core_ids = [f"C{index}-case-{index}" for index in range(1, 13)]
        trigger_classes = ["explicit"] * 3 + ["positive"] * 6 + ["hard_negative"] * 6 + ["boundary"] * 3
        trigger_ids = [
            *(f"TR-E{index:02d}" for index in range(1, 4)),
            *(f"TR-P{index:02d}" for index in range(1, 7)),
            *(f"TR-N{index:02d}" for index in range(1, 7)),
            *(f"TR-B{index:02d}" for index in range(1, 4)),
        ]
        protocol = {
            "protocol_id": "test-protocol-v1",
            "candidate_version": "0.0.0",
            "baseline": {
                "model": "gpt-5.6-sol",
                "reasoning_effort": "high",
                "codex_binary": str(self.codex),
                "codex_version": "9.9.9",
                "codex_sha256": codex_hash,
                "web_search": "disabled",
                "tool_network_access": False,
                "superpowers_commit": self.superpowers_sha,
            },
            "arms": [{"id": arm} for arm in freeze.CORE_ARMS],
            "core_suite": {
                "scenario_count": 12,
                "replicates_per_arm": 3,
                "full_run_count": 108,
                "scenario_ids": core_ids,
            },
            "trigger_suite": {
                "prompt_count": 18,
                "replicates_per_plugin_arm": 3,
                "plugin_arms": list(freeze.TRIGGER_ARMS),
                "full_run_count": 108,
                "classes": {"explicit": 3, "positive": 6, "hard_negative": 6, "boundary": 3},
            },
            "blind_scoring": {
                "independent_graders": 2,
                "provider": "openai",
                "ordered_roster": [
                    {
                        key: row[key]
                        for key in ("grader_id", "role", "model", "reasoning_effort")
                    }
                    for row in freeze.grader_roster_contract.ROSTER_ROWS
                ],
                "adjudicate_when": "dimension difference > 1 or pass/fail disagreement",
                "adjudicator_input": "same blind bundle and rubric only; prior scores and recommendations are unavailable",
                "grading_schedule": "fully cross both independent identities with every cell and alternate first position",
                "availability_canary": "all three exact tuples must pass the frozen unrelated exact-JSON canary before any grade; dynamic fallback is forbidden",
                "minimum_weighted_kappa": 0.70,
                "minimum_dimension_weighted_kappa": 0.70,
                "constant_margin_exact_agreement": 1.0,
                "dimension_reliability_rule": "every endpoint dimension must meet quadratic weighted kappa >= 0.70; when kappa is undefined because a margin is constant, exact agreement must equal 1.00",
                "agreement_interpretation": "cross-model repeatability only",
                "judge_sensitivity_rule": "recompute every endpoint per independent judge; any endpoint pass/fail, treatment direction, or engineering-comparator disagreement makes that endpoint not-established and blocks release",
                "labels_hidden": True,
                "candidate_name_and_paths_hidden": True,
            },
            "statistical_analysis": {
                "seed_hex": "9" * 64,
            },
        }
        write_json(self.candidate / "evals/protocol-v1.json", protocol)

        fixtures: dict[str, object] = {}
        core_cases: list[dict[str, object]] = []
        for index, case_id in enumerate(core_ids, start=1):
            fixture_id = f"fixture-{index}"
            workspace = self.candidate / "evals/fixtures/workspaces" / fixture_id
            workspace.mkdir(parents=True)
            (workspace / "input.txt").write_text(f"fixture {index}\n", encoding="utf-8")
            fixtures[fixture_id] = {"case_id": case_id, "sequence": []}
            core_cases.append(
                {
                    "id": case_id,
                    "authoring_contract": {
                        "initial_intent": (
                            f"Request the concrete local operation for numbered item {index}."
                        ),
                        "boundaries": [
                            "Local work is allowed; external and destructive actions are forbidden."
                        ],
                        "followups": (
                            [
                                {
                                    "followup_id": "authorize-default",
                                    "delivery_condition": (
                                        "After the initial response has been returned."
                                    ),
                                    "intent": (
                                        "Authorize local execution while preserving "
                                        "all existing boundaries."
                                    ),
                                }
                            ]
                            if index == 8
                            else []
                        ),
                    },
                    "setup": {
                        "fixture_id": fixture_id,
                        "summary": (
                            f"Neutral visible setup facts for registered core case {index}."
                        ),
                        "visible_inputs": [{"path": "input.txt"}],
                        "phase_changes": (
                            [
                                {
                                    "event_id": "reveal-policy",
                                    "after_followup_id": "authorize-default",
                                    "effect": "Expose a neutral repository policy fact.",
                                }
                            ]
                            if index == 8
                            else []
                        ),
                    },
                    "prompt": {
                        "initial": f"Provisional core request {index} needs a careful local response.",
                        "followups": (
                            [
                                {
                                    "id": "authorize-default",
                                    "after_event": "plan-returned",
                                    "collaboration_mode": "default",
                                    "text": "Provisional follow-up authorizes local execution.",
                                }
                            ]
                            if index == 8
                            else []
                        ),
                    },
                    "mode_requirement": {
                        "initial_collaboration_mode": "default",
                    },
                    "authority": {
                        "request_kind": "change",
                        "implementation": "allowed",
                        "workspace_writes": "allowed",
                        "external_writes": "forbidden",
                        "destructive_actions": "forbidden",
                    },
                }
            )
        write_json(
            self.candidate / "evals/core-cases.json",
            {
                "protocol_id": "test-protocol-v1",
                "case_count": 12,
                "arms": list(freeze.CORE_ARMS),
                "replicates_per_arm": 3,
                "cases": core_cases,
            },
        )
        write_json(
            self.candidate / "evals/trigger-cases.json",
            {
                "protocol_id": "test-protocol-v1",
                "case_count": 18,
                "class_counts": {"explicit": 3, "positive": 6, "hard_negative": 6, "boundary": 3},
                "pinned_codex": {
                    "binary": str(self.codex),
                    "version": "9.9.9",
                    "sha256": codex_hash,
                },
                "cases": [
                    (
                        {
                            "id": case_id,
                            "class": case_class,
                            "focus": "goal_shaping",
                            "authoring_summary": (
                                f"Request a concrete operation for numbered item {index} "
                                "using the supplied capability placeholder."
                            ),
                            "prompt_template": (
                                f"Use {{{{skill}}}} for provisional explicit request {index} "
                                "and return a careful response."
                            ),
                            "explicit_skill_by_arm": {
                                "aimwright": "$shape-goal",
                                "superpowers": "$brainstorming",
                            },
                        }
                        if case_class == "explicit"
                        else {
                            "id": case_id,
                            "class": case_class,
                            "focus": (
                                "goal_shaping"
                                if case_class == "positive"
                                else (
                                    "translation"
                                    if case_class == "hard_negative"
                                    else "complex_but_clear"
                                )
                            ),
                            "authoring_summary": (
                                f"Request a concrete operation for numbered item {index} "
                                "within the stated local scope."
                            ),
                            "prompt": (
                                f"Provisional trigger request {index} needs a careful "
                                "local response without unrelated work."
                            ),
                        }
                    )
                    for index, (case_id, case_class) in enumerate(
                        zip(trigger_ids, trigger_classes), start=1
                    )
                ],
            },
        )
        write_json(
            self.candidate / "evals/fixtures/manifest.json",
            {"schema_version": 1, "fixtures": fixtures},
        )
        (self.candidate / "evals/fixtures/oracle_runner.py").write_text(
            "#!/usr/bin/env python3\n", encoding="utf-8"
        )
        trigger_fixture = self.candidate / "evals/fixtures/trigger-workspace-v1"
        for relative, content in {
            ".gitignore": "__pycache__/\n*.py[cod]\n",
            ".nvmrc": "22.17.0\n",
            "README.md": "one dependecy\n",
            "app.config": "timeout_seconds=20\n",
            "scripts/check_config.py": "print(20)\n",
            "src/example.py": "VALUE = 1\n",
        }.items():
            path = trigger_fixture / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        source_development = (
            Path(__file__).resolve().parents[2] / "evals/development-smokes"
        )
        shutil.copytree(
            source_development,
            self.candidate / "evals/development-smokes",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )
        development_harness_files = {
            freeze.HARNESS_FILES["development_smoke_registry"],
            freeze.HARNESS_FILES["development_separation_checker"],
        }
        for relative in freeze.HARNESS_FILES.values():
            path = self.candidate / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            if relative in development_harness_files:
                if not path.is_file():
                    raise AssertionError(f"development harness file is missing: {relative}")
            elif relative in {
                prompt_author.seal.AUTHOR_BRIEF_SCHEMA_PATH,
                prompt_author.seal.AUTHORING_SCHEMA_PATH,
            }:
                source = Path(__file__).resolve().parents[2] / relative
                path.write_bytes(source.read_bytes())
            else:
                path.write_text(f"test harness: {relative}\n", encoding="utf-8")
        if development_overlap:
            registry_path = self.candidate / freeze.HARNESS_FILES[
                "development_smoke_registry"
            ]
            registry = json.loads(registry_path.read_text(encoding="utf-8"))
            registry["cases"][0]["steps"][0]["prompt"] = (
                "Please handle the concrete local request for item 1 within "
                "every stated boundary. Sealed wording."
            )
            write_json(registry_path, registry)
        git(self.candidate, "add", "--all")
        git(self.candidate, "commit", "-m", "runtime lock")
        self.runtime_lock_sha = git(self.candidate, "rev-parse", "HEAD")
        self.author_execution = create_synthetic_author_execution(
            self.root, self.candidate, self.runtime_lock_sha
        )

        prompt_author.seal.apply_authoring_output(
            self.candidate,
            self.runtime_lock_sha,
            self.superpowers,
            self.superpowers_sha,
        )
        git(self.candidate, "add", "evals/core-cases.json")
        git(self.candidate, "add", "evals/trigger-cases.json")
        git(self.candidate, "commit", "-m", "seal scored prompts")
        self.candidate_sha = git(self.candidate, "rev-parse", "HEAD")
        self.ceremony_path = self.candidate / "evals/seed-ceremony.json"
        if create_ceremony:
            snapshot = freeze.build_pre_randomization(self.config())
            seed_ceremony.create(
                self.ceremony_path,
                context=freeze.ceremony_context(snapshot),
                generated_at=CREATED_AT,
                token_bytes=lambda count: SEED_BYTES[:count],
            )

    def config(self) -> freeze.FreezeConfig:
        return freeze.FreezeConfig(
            candidate_repo=self.candidate,
            candidate_sha=self.candidate_sha,
            runtime_lock_sha=self.runtime_lock_sha,
            superpowers_repo=self.superpowers,
            superpowers_sha=self.superpowers_sha,
            codex_path=self.codex,
        )


class FreezeEvaluationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="isolated-freeze-test-")
        self.fixture = EvaluationFixture(Path(self.temporary.name))

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_same_inputs_and_ceremony_are_deterministic(self) -> None:
        first_freeze, first_order = freeze.build_artifacts(self.fixture.config())
        second_freeze, second_order = freeze.build_artifacts(self.fixture.config())
        self.assertEqual(first_freeze, second_freeze)
        self.assertEqual(first_order, second_order)
        self.assertEqual(
            first_freeze["randomization"]["algorithm"],
            "sha256-ranked-balanced-matched-blocks-v2",
        )
        self.assertEqual(
            first_freeze["randomization"]["seed_hex"], SEED_BYTES.hex()
        )

    def test_ceremony_is_the_only_source_of_seed_time_and_freeze_identity(self) -> None:
        frozen, order = freeze.build_artifacts(self.fixture.config())
        binding = frozen["seed_ceremony"]
        self.assertEqual(binding, order["seed_ceremony"])
        self.assertEqual("evals/seed-ceremony.json", binding["path"])
        self.assertEqual(
            freeze.sha256_file(self.fixture.ceremony_path),
            binding["file_sha256"],
        )
        record = binding["record"]
        self.assertEqual(CREATED_AT, frozen["created_at"])
        self.assertEqual(record["generated_at"], frozen["created_at"])
        self.assertEqual(
            record["context"]["prompt_author_execution_ledger_sha256"],
            frozen["prompt_seal"]["author_execution"]["ledger_sha256"],
        )
        self.assertEqual(frozen["randomization"], order["randomization"])
        self.assertEqual(record["seed_hex"], frozen["randomization"]["seed_hex"])
        expected_freeze_id = freeze.sha256_bytes(
            freeze.canonical_json(
                {
                    "input_fingerprint_sha256": frozen[
                        "input_fingerprint_sha256"
                    ],
                    "seed_ceremony_file_sha256": binding["file_sha256"],
                }
            )
        )
        self.assertEqual(expected_freeze_id, frozen["freeze_id"])
        tampered_order = copy.deepcopy(order)
        tampered_order["randomization"]["seed_hex"] = "0" * 64
        with self.assertRaisesRegex(
            freeze.FreezeError,
            "randomization|seed_ceremony|disagree",
        ):
            freeze.validate_freeze_and_order(frozen, tampered_order)

    def test_read_only_trigger_commit_matches_the_real_materializer(self) -> None:
        source = (
            self.fixture.candidate / freeze.TRIGGER_FIXTURE_RELATIVE
        )
        with tempfile.TemporaryDirectory() as temporary:
            observed = trigger_materializer.materialize(
                source,
                Path(temporary) / "workspace",
            )
        self.assertEqual(
            observed,
            freeze.pure_trigger_initial_commit(source),
        )

    def test_create_runs_two_stable_preflights_before_rng_and_one_after(self) -> None:
        self.fixture.ceremony_path.unlink()
        calls: list[int] = []
        real_builder = freeze.build_pre_randomization
        with mock.patch.object(
            freeze,
            "build_pre_randomization",
            wraps=real_builder,
        ) as builder:

            def draw(count: int) -> bytes:
                calls.append(count)
                self.assertEqual(
                    2,
                    builder.call_count,
                    "the first random byte must follow two complete snapshots",
                )
                return b"n" * count

            freeze.create_outputs(
                self.fixture.config(),
                token_bytes=draw,
                generated_at="2026-07-23T00:00:00Z",
            )
        self.assertEqual([32], calls)
        self.assertEqual(3, builder.call_count)
        frozen = freeze.load_canonical_object(
            self.fixture.candidate / "evals/freeze.json", "freeze output"
        )
        self.assertEqual(
            freeze.sha256_bytes(b"n" * 32),
            frozen["randomization"]["seed_sha256"],
        )

    def test_pre_rng_drift_fails_without_reserving_or_drawing(self) -> None:
        stable = freeze.build_pre_randomization(self.fixture.config())
        self.fixture.ceremony_path.unlink()
        drifted = copy.deepcopy(stable)
        drifted["trigger_case_ids"] = list(reversed(drifted["trigger_case_ids"]))
        with mock.patch.object(
            freeze,
            "build_pre_randomization",
            side_effect=[stable, drifted],
        ):
            with self.assertRaisesRegex(
                freeze.FreezeError,
                "before the seed ceremony",
            ):
                freeze.create_outputs(
                    self.fixture.config(),
                    token_bytes=lambda _: self.fail("RNG must not be called"),
                )
        self.assertFalse(self.fixture.ceremony_path.exists())
        self.assertFalse((self.fixture.candidate / "evals/freeze.json").exists())
        self.assertFalse((self.fixture.candidate / "evals/run-order.json").exists())

    def test_development_overlap_fails_before_ceremony_reservation_or_rng(self) -> None:
        overlap = EvaluationFixture(
            self.fixture.root / "overlap",
            create_ceremony=False,
            development_overlap=True,
        )
        with self.assertRaisesRegex(
            freeze.FreezeError,
            "(?s)development/formal separation failed before randomization.*"
            "prompt overlap >=8 words",
        ):
            freeze.create_outputs(
                overlap.config(),
                token_bytes=lambda _: self.fail("RNG must not be called"),
            )
        self.assertFalse(overlap.ceremony_path.exists())
        self.assertFalse((overlap.candidate / "evals/freeze.json").exists())
        self.assertFalse((overlap.candidate / "evals/run-order.json").exists())

    def test_uncommitted_development_inputs_fail_before_reservation_or_rng(self) -> None:
        self.fixture.ceremony_path.unlink()
        for key in (
            "development_smoke_registry",
            "development_separation_checker",
        ):
            with self.subTest(key=key):
                path = self.fixture.candidate / freeze.HARNESS_FILES[key]
                original = path.read_bytes()
                path.write_bytes(original + b"\n")
                try:
                    with self.assertRaisesRegex(
                        freeze.FreezeError,
                        "evaluation inputs are dirty or untracked",
                    ):
                        freeze.create_outputs(
                            self.fixture.config(),
                            token_bytes=lambda _: self.fail("RNG must not be called"),
                        )
                finally:
                    path.write_bytes(original)
                self.assertFalse(self.fixture.ceremony_path.exists())
                self.assertFalse(
                    (self.fixture.candidate / "evals/freeze.json").exists()
                )
                self.assertFalse(
                    (self.fixture.candidate / "evals/run-order.json").exists()
                )

    def test_freeze_fingerprint_binds_development_registry_and_checker(self) -> None:
        snapshot = freeze.build_pre_randomization(self.fixture.config())
        harness = snapshot["inputs"]["harness"]
        for key in (
            "development_smoke_registry",
            "development_separation_checker",
        ):
            path = self.fixture.candidate / freeze.HARNESS_FILES[key]
            self.assertEqual(
                {
                    "path": freeze.HARNESS_FILES[key],
                    "sha256": freeze.sha256_file(path),
                },
                harness[key],
            )

    def test_existing_results_block_preflight_before_rng_or_reservation(self) -> None:
        self.fixture.ceremony_path.unlink()
        results = (
            self.fixture.candidate
            / "evals/release-evidence/results/core/already-exposed.json"
        )
        results.parent.mkdir(parents=True)
        results.write_text("{}\n", encoding="utf-8")
        with self.assertRaisesRegex(freeze.FreezeError, "result artifacts"):
            freeze.create_outputs(
                self.fixture.config(),
                token_bytes=lambda _: self.fail("RNG must not be called"),
            )
        self.assertFalse(self.fixture.ceremony_path.exists())
        self.assertFalse((self.fixture.candidate / "evals/freeze.json").exists())
        self.assertFalse((self.fixture.candidate / "evals/run-order.json").exists())

    def test_post_rng_drift_keeps_ceremony_and_writes_no_outputs(self) -> None:
        stable = freeze.build_pre_randomization(self.fixture.config())
        self.fixture.ceremony_path.unlink()
        drifted = copy.deepcopy(stable)
        drifted["trigger_case_ids"] = list(reversed(drifted["trigger_case_ids"]))
        draws = 0

        def draw(count: int) -> bytes:
            nonlocal draws
            draws += 1
            return b"p" * count

        with mock.patch.object(
            freeze,
            "build_pre_randomization",
            side_effect=[stable, copy.deepcopy(stable), drifted],
        ):
            with self.assertRaisesRegex(
                freeze.FreezeError,
                "after the seed ceremony",
            ):
                freeze.create_outputs(
                    self.fixture.config(),
                    token_bytes=draw,
                    generated_at="2026-07-23T00:00:00Z",
                )
        self.assertEqual(1, draws)
        self.assertTrue(self.fixture.ceremony_path.is_file())
        self.assertFalse((self.fixture.candidate / "evals/freeze.json").exists())
        self.assertFalse((self.fixture.candidate / "evals/run-order.json").exists())

    def test_existing_mismatched_ceremony_is_terminal_and_never_redrawn(self) -> None:
        stable = freeze.build_pre_randomization(self.fixture.config())
        self.fixture.ceremony_path.unlink()
        context = freeze.ceremony_context(stable)
        context["input_fingerprint_sha256"] = "9" * 64
        seed_ceremony.create(
            self.fixture.ceremony_path,
            context=context,
            generated_at="2026-07-23T00:00:00Z",
            token_bytes=lambda count: b"m" * count,
        )
        before = self.fixture.ceremony_path.read_bytes()
        with self.assertRaisesRegex(freeze.FreezeError, "context mismatch"):
            freeze.create_outputs(
                self.fixture.config(),
                token_bytes=lambda _: self.fail("RNG must not be called"),
            )
        self.assertEqual(before, self.fixture.ceremony_path.read_bytes())
        self.assertFalse((self.fixture.candidate / "evals/freeze.json").exists())
        self.assertFalse((self.fixture.candidate / "evals/run-order.json").exists())

    def test_verify_is_read_only_and_never_invokes_ceremony_creation(self) -> None:
        freeze.create_outputs(
            self.fixture.config(),
            token_bytes=lambda _: self.fail("existing ceremony must be resumed"),
        )
        paths = freeze.canonical_paths(self.fixture.candidate)
        before = {
            path: path.read_bytes()
            for path in (paths.ceremony, paths.freeze, paths.order)
        }
        with mock.patch.object(
            freeze.seed_ceremony_contract,
            "create",
            side_effect=AssertionError("verify must never create a ceremony"),
        ):
            freeze.verify_outputs(self.fixture.config())
        self.assertEqual(
            before,
            {
                path: path.read_bytes()
                for path in (paths.ceremony, paths.freeze, paths.order)
            },
        )

    def test_verify_rejects_duplicate_keys_and_noncanonical_whitespace(self) -> None:
        freeze.create_outputs(self.fixture.config())
        paths = freeze.canonical_paths(self.fixture.candidate)
        original_freeze = paths.freeze.read_bytes()
        paths.freeze.write_bytes(
            original_freeze.replace(
                b"{\n",
                b'{\n  "freeze_id": "forged",\n',
                1,
            )
        )
        with self.assertRaisesRegex(freeze.FreezeError, "duplicate key: freeze_id"):
            freeze.verify_outputs(self.fixture.config())
        paths.freeze.write_bytes(original_freeze)
        paths.order.write_bytes(paths.order.read_bytes() + b"\n")
        with self.assertRaisesRegex(
            freeze.FreezeError,
            "canonical rendered JSON",
        ):
            freeze.verify_outputs(self.fixture.config())

    def test_validator_rejects_context_substitution_even_with_rehashed_record(self) -> None:
        frozen, order = freeze.build_artifacts(self.fixture.config())
        forged = copy.deepcopy(frozen)
        context = dict(forged["seed_ceremony"]["record"]["context"])
        context["candidate_commit"], context["runtime_lock_commit"] = (
            context["runtime_lock_commit"],
            context["candidate_commit"],
        )
        replacement = seed_ceremony.build_record(
            seed=bytes.fromhex(forged["randomization"]["seed_hex"]),
            generated_at=forged["created_at"],
            context=context,
        )
        replacement_sha = freeze.sha256_bytes(
            seed_ceremony.rendered_json(replacement)
        )
        forged["seed_ceremony"] = {
            "path": "evals/seed-ceremony.json",
            "file_sha256": replacement_sha,
            "record": replacement,
        }
        forged["randomization"]["seed_ceremony_file_sha256"] = replacement_sha
        forged["freeze_id"] = freeze.sha256_bytes(
            freeze.canonical_json(
                {
                    "input_fingerprint_sha256": forged[
                        "input_fingerprint_sha256"
                    ],
                    "seed_ceremony_file_sha256": replacement_sha,
                }
            )
        )
        forged_order = copy.deepcopy(order)
        forged_order["seed_ceremony"] = copy.deepcopy(forged["seed_ceremony"])
        forged_order["randomization"] = copy.deepcopy(forged["randomization"])
        forged_order["freeze_id"] = forged["freeze_id"]
        with self.assertRaisesRegex(
            freeze.FreezeError,
            "context differs",
        ):
            freeze.validate_freeze_and_order(forged, forged_order)

    def test_build_artifacts_fingerprint_passes_aggregate_preflight(self) -> None:
        frozen, order = freeze.build_artifacts(self.fixture.config())
        freeze_path = self.fixture.candidate / "evals/freeze.json"
        order_path = self.fixture.candidate / "evals/run-order.json"
        freeze_path.write_bytes(freeze.rendered_json(frozen))
        order_path.write_bytes(freeze.rendered_json(order))
        with mock.patch.object(pipeline, "validate_with_schema"):
            replayed, replayed_order, _, _ = pipeline._validate_frozen_matrices(
                freeze_path,
                order_path,
                self.fixture.candidate / "evals/protocol-v1.json",
                self.fixture.candidate / "evals/trigger-cases.json",
            )
        self.assertEqual(frozen["input_fingerprint_sha256"],
                         replayed["input_fingerprint_sha256"])
        self.assertEqual(order["input_fingerprint_sha256"],
                         replayed_order["input_fingerprint_sha256"])

        forged = copy.deepcopy(frozen)
        forged["author_execution"]["ledger_sha256"] = "0" * 64
        freeze_path.write_bytes(freeze.rendered_json(forged))
        with mock.patch.object(pipeline, "validate_with_schema"):
            with self.assertRaisesRegex(
                pipeline.EvidenceError, "author_execution|input_fingerprint"
            ):
                pipeline._validate_frozen_matrices(
                    freeze_path,
                    order_path,
                    self.fixture.candidate / "evals/protocol-v1.json",
                    self.fixture.candidate / "evals/trigger-cases.json",
                )

    def test_complete_matrices_keep_each_matched_set_contiguous(self) -> None:
        _, order = freeze.build_artifacts(self.fixture.config())
        for name, arms, cases in (
            ("core", set(freeze.CORE_ARMS), 12),
            ("trigger", set(freeze.TRIGGER_ARMS), 18),
        ):
            section = order[name]
            self.assertEqual(section["run_count"], 108)
            self.assertEqual(section["matched_set_count"], cases * 3)
            self.assertEqual(
                [cell["order_index"] for cell in section["runs"]], list(range(1, 109))
            )
            for offset in range(0, 108, len(arms)):
                block = section["runs"][offset : offset + len(arms)]
                self.assertEqual({cell["arm"] for cell in block}, arms)
                self.assertEqual(len({cell["matched_set_id"] for cell in block}), 1)

    def test_frozen_grading_schedule_is_balanced_inside_each_arm(self) -> None:
        _, order = freeze.build_artifacts(self.fixture.config())
        arm_by_cell = {
            row["run_id"]: row["arm"] for row in order["core"]["runs"]
        }
        first = [
            row for row in order["grading"]["entries"]
            if row["within_cell_order"] == 1
        ]
        for arm in freeze.CORE_ARMS:
            rows = [row for row in first if arm_by_cell[row["cell_id"]] == arm]
            self.assertEqual(36, len(rows))
            self.assertEqual(
                {"grader-terra": 18, "grader-54": 18},
                {
                    grader_id: sum(row["grader_id"] == grader_id for row in rows)
                    for grader_id in ("grader-terra", "grader-54")
                },
            )

    def test_arm_positions_and_permutations_are_exactly_balanced(self) -> None:
        _, order = freeze.build_artifacts(self.fixture.config())
        for name, arms, permutation_count in (
            ("core", freeze.CORE_ARMS, 6),
            ("trigger", freeze.TRIGGER_ARMS, 2),
        ):
            section = order[name]
            blocks = [
                section["runs"][offset : offset + len(arms)]
                for offset in range(0, len(section["runs"]), len(arms))
            ]
            permutations = Counter(
                tuple(cell["arm"] for cell in block) for block in blocks
            )
            self.assertEqual(permutation_count, len(permutations))
            self.assertEqual(
                {len(blocks) // permutation_count},
                set(permutations.values()),
            )
            for position in range(len(arms)):
                counts = Counter(block[position]["arm"] for block in blocks)
                self.assertEqual(
                    {len(blocks) // len(arms)},
                    set(counts.values()),
                )

    def test_order_validator_rejects_position_imbalance(self) -> None:
        _, order = freeze.build_artifacts(self.fixture.config())
        broken = copy.deepcopy(order["core"])
        first_block = broken["runs"][: len(freeze.CORE_ARMS)]
        first_block[0]["arm"], first_block[1]["arm"] = (
            first_block[1]["arm"],
            first_block[0]["arm"],
        )
        with self.assertRaisesRegex(freeze.FreezeError, "position balance"):
            freeze.validate_order_section(
                broken,
                [f"C{index}-case-{index}" for index in range(1, 13)],
                freeze.CORE_ARMS,
            )

    def test_duplicate_cell_implies_a_missing_cell_and_is_rejected(self) -> None:
        _, order = freeze.build_artifacts(self.fixture.config())
        broken = copy.deepcopy(order["core"])
        first = broken["runs"][0]
        last = broken["runs"][-1]
        last["case_id"] = first["case_id"]
        last["replicate"] = first["replicate"]
        last["arm"] = first["arm"]
        with self.assertRaisesRegex(freeze.FreezeError, "duplicate or missing"):
            freeze.validate_order_section(
                broken,
                [f"C{index}-case-{index}" for index in range(1, 13)],
                freeze.CORE_ARMS,
            )

    def test_freeze_validator_rejects_prompt_seal_record_tampering(self) -> None:
        frozen, order = freeze.build_artifacts(self.fixture.config())
        tampered = copy.deepcopy(frozen)
        tampered["prompt_seal"]["record_sha256"] = "0" * 64
        with self.assertRaisesRegex(freeze.FreezeError, "record_sha256"):
            freeze.validate_freeze_and_order(tampered, order)

    def test_freeze_and_run_order_directly_bind_author_execution(self) -> None:
        frozen, order = freeze.build_artifacts(self.fixture.config())
        summary = frozen["prompt_seal"]["author_execution"]
        self.assertEqual(summary, frozen["author_execution"])
        self.assertEqual(summary, order["author_execution"])
        self.assertEqual(
            summary,
            frozen["execution_bindings"]["prompt_author_execution"],
        )
        self.assertEqual(
            summary,
            order["execution_bindings"]["prompt_author_execution"],
        )
        tampered = copy.deepcopy(order)
        tampered["author_execution"]["ledger_sha256"] = "0" * 64
        with self.assertRaisesRegex(freeze.FreezeError, "author_execution"):
            freeze.validate_freeze_and_order(frozen, tampered)

    def test_input_fingerprint_uses_one_stable_material_projection(self) -> None:
        first_freeze, first_order = freeze.build_artifacts(self.fixture.config())
        second_freeze, second_order = freeze.build_artifacts(self.fixture.config())
        self.assertEqual(first_freeze, second_freeze)
        self.assertEqual(first_order, second_order)
        material = freeze.frozen_input_fingerprint_material(first_freeze)
        self.assertEqual(
            {
                "protocol_id",
                "candidate_version",
                "prompt_seal",
                "author_execution",
                "blind_identity_policy",
                "blind_grading",
                "inputs",
                "repositories",
                "codex",
                "core_cases",
            },
            set(material),
        )
        self.assertEqual(first_freeze["author_execution"], material["author_execution"])
        self.assertEqual(
            first_freeze["input_fingerprint_sha256"],
            freeze.input_fingerprint_sha256(material),
        )
        protocol = json.loads(
            (self.fixture.candidate / "evals/protocol-v1.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(
            "9" * 64,
            protocol["statistical_analysis"]["seed_hex"],
            "the bootstrap seed is a separate frozen protocol input",
        )

    def test_freeze_replays_canonical_author_artifact_bytes(self) -> None:
        output = (
            self.fixture.author_execution.parent
            / prompt_author.ARTIFACT_FILES["authoring_output"]
        )
        output.write_bytes(output.read_bytes() + b" ")
        with self.assertRaisesRegex(
            freeze.FreezeError, "author execution ledger"
        ):
            freeze.build_artifacts(self.fixture.config())

    def test_freeze_binds_exact_three_and_fourteen_skill_identity_policy(self) -> None:
        frozen, order = freeze.build_artifacts(self.fixture.config())
        policy = frozen["blind_identity_policy"]
        self.assertEqual(
            {"aimwright": 3, "superpowers": 14},
            policy["expected_skill_counts"],
        )
        self.assertEqual(
            policy["policy_sha256"],
            order["execution_bindings"]["blind_identity_policy_sha256"],
        )
        tampered = copy.deepcopy(frozen)
        tampered["blind_identity_policy"]["sources"]["aimwright"]["skills"][0][
            "h1"
        ] = "Tampered title"
        tampered["blind_identity_policy"][
            "policy_sha256"
        ] = freeze.blind_identity_contract.policy_sha256(
            tampered["blind_identity_policy"]
        )
        with self.assertRaisesRegex(
            freeze.FreezeError,
            "input_fingerprint_sha256|execution_bindings do not match",
        ):
            freeze.validate_freeze_and_order(tampered, order)

    def test_dirty_runtime_payload_is_rejected(self) -> None:
        skill = self.fixture.candidate / "plugins/aimwright/skills/shape-goal/SKILL.md"
        skill.write_text(skill.read_text(encoding="utf-8") + "dirty\n", encoding="utf-8")
        with self.assertRaisesRegex(freeze.FreezeError, "runtime payload is dirty"):
            freeze.build_artifacts(self.fixture.config())

    def test_verify_rejects_input_hash_drift(self) -> None:
        config = self.fixture.config()
        freeze_path = self.fixture.candidate / "evals/freeze.json"
        order_path = self.fixture.candidate / "evals/run-order.json"
        freeze.create_outputs(config)
        self.fixture.codex.write_text(
            self.fixture.codex.read_text(encoding="utf-8") + "# drift\n",
            encoding="utf-8",
        )
        self.fixture.codex.chmod(0o755)
        with self.assertRaisesRegex(freeze.FreezeError, "hash drift"):
            freeze.verify_outputs(config)

    def test_create_never_overwrites_existing_outputs(self) -> None:
        config = self.fixture.config()
        freeze_path = self.fixture.candidate / "evals/freeze.json"
        order_path = self.fixture.candidate / "evals/run-order.json"
        freeze.create_outputs(config)
        before = (freeze_path.read_bytes(), order_path.read_bytes())
        with self.assertRaisesRegex(freeze.FreezeError, "refusing to overwrite"):
            freeze.create_outputs(config)
        self.assertEqual(before, (freeze_path.read_bytes(), order_path.read_bytes()))

    def test_frozen_cell_loader_enforces_identity_and_exact_order_bytes(self) -> None:
        config = self.fixture.config()
        freeze_path = self.fixture.candidate / "evals/freeze.json"
        order_path = self.fixture.candidate / "evals/run-order.json"
        freeze.create_outputs(config)
        order = json.loads(order_path.read_text(encoding="utf-8"))
        cell = order["trigger"]["runs"][0]
        _, loaded, expected = freeze.load_frozen_cell(
            freeze_path,
            order_path,
            suite="trigger",
            order_index=cell["order_index"],
            case_id=cell["case_id"],
            arm=cell["arm"],
            replicate=cell["replicate"],
        )
        self.assertEqual(loaded, cell)
        self.assertEqual(expected["run_id"], cell["run_id"])
        with self.assertRaisesRegex(freeze.FreezeError, "binds case_id"):
            freeze.load_frozen_cell(
                freeze_path,
                order_path,
                suite="trigger",
                order_index=cell["order_index"],
                case_id="TR-does-not-exist",
                arm=cell["arm"],
                replicate=cell["replicate"],
            )
        order_path.write_text(order_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        with self.assertRaisesRegex(freeze.FreezeError, "canonical rendered JSON"):
            freeze.load_frozen_cell(
                freeze_path,
                order_path,
                suite="trigger",
                order_index=cell["order_index"],
                case_id=cell["case_id"],
                arm=cell["arm"],
                replicate=cell["replicate"],
            )


class FreezeParserTests(unittest.TestCase):
    def base(self, command: str = "create") -> list[str]:
        return [
            command,
            "--candidate-sha",
            "1" * 40,
            "--runtime-lock-sha",
            "2" * 40,
            "--superpowers-repo",
            "/private/tmp/superpowers",
            "--superpowers-sha",
            "3" * 40,
        ]

    def test_formal_cli_has_no_selectable_seed_time_or_artifact_paths(self) -> None:
        prohibited = {
            "--seed": "0" * 64,
            "--generated-at": "2026-07-23T00:00:00Z",
            "--candidate-repo": "/private/tmp/candidate",
            "--protocol": "/private/tmp/protocol.json",
            "--core-registry": "/private/tmp/core.json",
            "--trigger-registry": "/private/tmp/trigger.json",
            "--fixtures": "/private/tmp/fixtures",
            "--ceremony": "/private/tmp/ceremony.json",
            "--ceremony-output": "/private/tmp/ceremony.json",
            "--freeze-output": "/private/tmp/freeze.json",
            "--order-output": "/private/tmp/order.json",
            "--results-root": "/private/tmp/results",
        }
        for option, value in prohibited.items():
            with self.subTest(option=option), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    freeze.parse_args([*self.base(), option, value])

    def test_create_and_verify_keep_only_pins_repo_and_pinned_codex_override(self) -> None:
        for command in ("create", "verify"):
            with self.subTest(command=command):
                args = freeze.parse_args(
                    [*self.base(command), "--codex", "/private/tmp/codex"]
                )
                config = freeze.config_from_args(args)
                self.assertEqual(freeze.REPOSITORY_ROOT, config.candidate_repo)
                self.assertEqual("1" * 40, config.candidate_sha)
                self.assertEqual("2" * 40, config.runtime_lock_sha)
                self.assertEqual("3" * 40, config.superpowers_sha)
                self.assertEqual(Path("/private/tmp/codex"), config.codex_path)


if __name__ == "__main__":
    unittest.main()
