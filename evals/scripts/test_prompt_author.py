#!/usr/bin/env python3
"""One-shot, isolation, replay, and mutation tests for prompt_author.py."""

from __future__ import annotations

import copy
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

import prompt_author
import prompt_seal
from test_freeze_evaluation import (
    EvaluationFixture,
    git,
    initialize_repository,
    write_json,
)


class PromptAuthorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(
            prefix="isolated-prompt-test-"
        )
        self.root = Path(self.temporary.name)
        self.fixture = EvaluationFixture(self.root)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _relocated_execution(self, name: str) -> tuple[Path, dict[str, object]]:
        del name
        ledger_path = self.fixture.author_execution
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        return ledger_path, ledger

    def _reseal(self, ledger_path: Path, ledger: dict[str, object]) -> None:
        root = ledger_path.parent
        artifacts = {
            role: prompt_author._artifact_ref(root, role)
            for role in prompt_author.ARTIFACT_FILES
        }
        ledger["artifacts"] = artifacts
        ledger["attempt"]["marker_sha256"] = artifacts["attempt_marker"]["sha256"]
        ledger["merkle"] = {
            "algorithm": prompt_author.MERKLE_ALGORITHM,
            "leaf_count": len(artifacts),
            "root_sha256": prompt_author._merkle_root(root, artifacts),
        }
        ledger.pop("ledger_sha256", None)
        ledger["ledger_sha256"] = prompt_author.sha256_bytes(
            prompt_author.canonical_json(ledger)
        )
        write_json(ledger_path, ledger)

    def _verify(self, ledger_path: Path | None = None) -> dict[str, object]:
        return prompt_author.verify_execution_ledger(
            ledger_path or self.fixture.author_execution,
            self.fixture.candidate,
            self.fixture.runtime_lock_sha,
        )

    def test_valid_execution_binds_exact_five_inputs_and_one_clean_turn(self) -> None:
        ledger = self._verify()
        self.assertEqual(ledger["attempt"]["number"], 1)
        self.assertEqual(ledger["attempt"]["retry_count"], 0)
        self.assertEqual(
            [row["id"] for row in ledger["input_allowlist"]["components"]],
            [row[0] for row in prompt_author.INPUT_COMPONENTS],
        )
        self.assertEqual(ledger["model"]["model"], "gpt-5.6-sol")
        self.assertEqual(ledger["model"]["reasoning_effort"], "high")
        self.assertEqual(ledger["session"]["thread_count"], 1)
        self.assertEqual(ledger["session"]["turn_count"], 1)
        self.assertEqual(ledger["session"]["tool_calls"], 0)
        self.assertEqual(
            ledger["session"]["collaboration_mode"],
            prompt_author.AUTHOR_COLLABORATION_MODE,
        )
        requests = json.loads(
            (
                self.fixture.author_execution.parent
                / prompt_author.ARTIFACT_FILES["session_requests"]
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(
            requests[0]["params"]["clientInfo"]["name"],
            prompt_author.AUTHOR_CLIENT_NAME,
        )

    def test_all_five_inputs_expose_only_opaque_semantic_facts(self) -> None:
        inputs, rendered, _ = prompt_author.input_material(
            self.fixture.candidate, self.fixture.runtime_lock_sha
        )
        self.assertEqual(set(inputs), {row[0] for row in prompt_author.INPUT_COMPONENTS})
        for component_id, _ in prompt_author.INPUT_COMPONENTS:
            visible_text = inputs[component_id].decode("utf-8")
            self.assertEqual(
                [],
                prompt_author.seal.identity_neutrality_violations(
                    visible_text
                ),
            )
            for routing_label in (
                '"core"',
                '"trigger"',
                "core-",
                "trigger-",
                "prompt_kind",
                "prompt_template",
                "requires_skill_token",
                "explicit trigger",
            ):
                self.assertNotIn(routing_label, visible_text.lower())
        self.assertEqual(
            [],
            prompt_author.seal.identity_neutrality_violations(
                rendered.decode("utf-8")
            ),
        )
        brief = json.loads(inputs["author_brief"])
        self.assertEqual(
            [f"item-a-{index:02d}" for index in range(1, 13)],
            [row["item_id"] for row in brief["collection_a"]],
        )
        self.assertEqual(
            [f"item-b-{index:02d}" for index in range(1, 19)],
            [row["item_id"] for row in brief["collection_b"]],
        )
        self.assertTrue(
            all(
                "class" not in row
                and "focus" not in row
                and row["authoring_summary"].strip()
                and "prompt_kind" not in row
                and "requires_skill_token" not in row
                for row in brief["collection_b"]
            )
        )
        forbidden = (
            "positive",
            "hard_negative",
            "boundary",
            "goal_shaping",
            "failure_tracing",
            "outcome_proof",
            "hidden_oracle",
            "scoring_applicability",
            "expected_aimwright_injections",
        )
        encoded = inputs["author_brief"].decode("utf-8")
        for token in forbidden:
            self.assertNotIn(token, encoded)
        for role in ("brief_schema", "output_schema"):
            schema = json.loads(inputs[role])
            self.assertTrue(schema["$id"].startswith("urn:software-agent-evaluation:"))
            self.assertNotIn("Aimwright", schema["title"])

    def test_production_author_inputs_pass_without_a_model_or_attempt_marker(self) -> None:
        source = Path(__file__).resolve().parents[2]
        candidate = self.root / "production-input-contract"
        initialize_repository(candidate)
        for relative in (
            prompt_author.seal.CORE_PATH,
            prompt_author.seal.TRIGGER_PATH,
            prompt_author.seal.AUTHOR_CONTRACT_PATH,
            prompt_author.seal.AUTHOR_BRIEF_SCHEMA_PATH,
            prompt_author.seal.AUTHORING_SCHEMA_PATH,
        ):
            destination = candidate / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / relative, destination)
        git(candidate, "add", "--all")
        git(candidate, "commit", "-m", "production author inputs")
        commit = git(candidate, "rev-parse", "HEAD")
        values, rendered, binding = prompt_author.input_material(
            candidate, commit
        )
        self.assertEqual(5, len(values))
        self.assertGreater(len(rendered), 0)
        self.assertEqual(5, len(binding["components"]))
        self.assertFalse(prompt_author.canonical_execution_dir(candidate).exists())

    def test_normalized_scanner_rejects_separator_order_and_stem_variants(self) -> None:
        samples = (
            "AIM_WRIGHT",
            "super powers",
            "Roky-Zevon",
            "shape_goal",
            "goal shaping",
            "shapegoal",
            "failure tracing",
            "trace the observed failure",
            "outcome-proof",
            "proof of the outcome",
            "systematic_debugging",
            "debugging systematic",
            "verification-before-completion",
            "completion verification",
            "$shape_goal",
            "some-arm:trace_failure",
        )
        for sample in samples:
            with self.subTest(sample=sample):
                self.assertTrue(
                    prompt_author.seal.identity_neutrality_violations(sample)
                )
                with self.assertRaises(prompt_author.seal.PromptSealError):
                    prompt_author.seal.assert_identity_neutral_text(
                        sample, "mutation"
                    )

    def test_each_input_component_rejects_identity_contamination(self) -> None:
        repository = self.fixture.candidate
        commit = self.fixture.runtime_lock_sha
        with self.subTest(component="instruction"):
            with mock.patch.object(
                prompt_author,
                "INSTRUCTION",
                prompt_author.INSTRUCTION + "\nUse systematic_debugging.",
            ):
                with self.assertRaises(prompt_author.seal.PromptSealError):
                    prompt_author.input_material(repository, commit)

        original_committed = prompt_author.seal.committed_bytes
        for component, path, contamination in (
            (
                "author_contract",
                prompt_author.seal.AUTHOR_CONTRACT_PATH,
                b"\nAIM_WRIGHT\n",
            ),
            (
                "brief_schema",
                prompt_author.seal.AUTHOR_BRIEF_SCHEMA_PATH,
                b"\nRoky_Zevon\n",
            ),
            (
                "output_schema",
                prompt_author.seal.AUTHORING_SCHEMA_PATH,
                b"\nsuper powers\n",
            ),
        ):
            with self.subTest(component=component):
                def committed(
                    candidate: Path,
                    candidate_commit: str,
                    candidate_path: str,
                    *,
                    _target: str = path,
                    _contamination: bytes = contamination,
                ) -> bytes:
                    raw = original_committed(
                        candidate, candidate_commit, candidate_path
                    )
                    return raw + _contamination if candidate_path == _target else raw

                with mock.patch.object(
                    prompt_author.seal, "committed_bytes", side_effect=committed
                ):
                    with self.assertRaises(prompt_author.seal.PromptSealError):
                        prompt_author.input_material(repository, commit)

    def test_each_input_component_rejects_unicode_homoglyphs(self) -> None:
        repository = self.fixture.candidate
        commit = self.fixture.runtime_lock_sha
        with mock.patch.object(
            prompt_author,
            "INSTRUCTION",
            prompt_author.INSTRUCTION + "\n\u0430imwright",
        ):
            with self.assertRaises(prompt_author.PromptAuthorError):
                prompt_author.input_material(repository, commit)

        original_committed = prompt_author.seal.committed_bytes
        for component, path in (
            ("author_contract", prompt_author.seal.AUTHOR_CONTRACT_PATH),
            ("brief_schema", prompt_author.seal.AUTHOR_BRIEF_SCHEMA_PATH),
            ("output_schema", prompt_author.seal.AUTHORING_SCHEMA_PATH),
        ):
            with self.subTest(component=component):
                def committed(
                    candidate: Path,
                    candidate_commit: str,
                    candidate_path: str,
                    *,
                    _target: str = path,
                ) -> bytes:
                    raw = original_committed(
                        candidate, candidate_commit, candidate_path
                    )
                    return (
                        raw + "\n\u0430imwright\n".encode("utf-8")
                        if candidate_path == _target
                        else raw
                    )

                with mock.patch.object(
                    prompt_author.seal,
                    "committed_bytes",
                    side_effect=committed,
                ):
                    with self.assertRaises(prompt_author.PromptAuthorError):
                        prompt_author.input_material(repository, commit)

        brief = prompt_author.seal.build_author_brief(repository, commit)
        contaminated = copy.deepcopy(brief)
        contaminated["collection_b"][0]["authoring_summary"] += " \u0430imwright"
        with mock.patch.object(
            prompt_author.seal,
            "build_author_brief",
            return_value=contaminated,
        ):
            with self.assertRaises(prompt_author.PromptAuthorError):
                prompt_author.input_material(repository, commit)

        with self.subTest(component="author_brief"):
            brief = prompt_author.seal.build_author_brief(repository, commit)
            contaminated = copy.deepcopy(brief)
            contaminated["collection_b"][0]["authoring_summary"] += " goal_shaping"
            with mock.patch.object(
                prompt_author.seal,
                "build_author_brief",
                return_value=contaminated,
            ):
                with self.assertRaises(prompt_author.seal.PromptSealError):
                    prompt_author.input_material(repository, commit)

    def test_author_output_rejects_normalized_skill_identity(self) -> None:
        output = json.loads(
            (
                self.fixture.author_execution.parent
                / prompt_author.ARTIFACT_FILES["authoring_output"]
            ).read_text(encoding="utf-8")
        )
        output["collection_a"][0]["initial"] += " Use proof of the outcome."
        with self.assertRaises(prompt_author.seal.PromptSealError):
            prompt_author._validate_authoring_output(
                json.dumps(output).encode("utf-8"),
                runtime_lock_commit=self.fixture.runtime_lock_sha,
                brief=prompt_author.seal.build_author_brief(
                    self.fixture.candidate, self.fixture.runtime_lock_sha
                ),
            )

    def test_author_output_bounds_strip_and_core_placeholder_are_closed(self) -> None:
        source = json.loads(
            (
                self.fixture.author_execution.parent
                / prompt_author.ARTIFACT_FILES["authoring_output"]
            ).read_text(encoding="utf-8")
        )
        brief = prompt_author.seal.build_author_brief(
            self.fixture.candidate, self.fixture.runtime_lock_sha
        )
        mutations = (
            ("short item", ("collection_a", 0, "initial"), "short"),
            ("long item", ("collection_a", 0, "initial"), "x" * 4001),
            (
                "core placeholder",
                ("collection_a", 0, "initial"),
                "A concrete local request containing {{skill}} is not valid here.",
            ),
            ("blank item", ("collection_b", 3, "text"), " " * 20),
            ("long item", ("collection_b", 3, "text"), "x" * 1001),
        )
        for label, (section, index, field), replacement in mutations:
            with self.subTest(label=label):
                output = copy.deepcopy(source)
                output[section][index][field] = replacement
                with self.assertRaises(prompt_author.PromptAuthorError):
                    prompt_author._validate_authoring_output(
                        json.dumps(output).encode("utf-8"),
                        runtime_lock_commit=self.fixture.runtime_lock_sha,
                        brief=brief,
                    )

    def test_author_output_core_followup_bounds_and_placeholder_are_closed(self) -> None:
        source = json.loads(
            (
                self.fixture.author_execution.parent
                / prompt_author.ARTIFACT_FILES["authoring_output"]
            ).read_text(encoding="utf-8")
        )
        brief = prompt_author.seal.build_author_brief(
            self.fixture.candidate, self.fixture.runtime_lock_sha
        )
        self.assertEqual(1, len(source["collection_a"][7]["followups"]))
        for replacement in (
            "tiny",
            "x" * 4001,
            "This concrete correction wrongly contains {{skill}} in core wording.",
        ):
            with self.subTest(replacement_length=len(replacement)):
                output = copy.deepcopy(source)
                output["collection_a"][7]["followups"][0] = replacement
                with self.assertRaises(prompt_author.PromptAuthorError):
                    prompt_author._validate_authoring_output(
                        json.dumps(output).encode("utf-8"),
                        runtime_lock_commit=self.fixture.runtime_lock_sha,
                        brief=brief,
                    )

    def test_author_output_rejects_split_identity_and_unicode_homoglyphs(self) -> None:
        source = json.loads(
            (
                self.fixture.author_execution.parent
                / prompt_author.ARTIFACT_FILES["authoring_output"]
            ).read_text(encoding="utf-8")
        )
        brief = prompt_author.seal.build_author_brief(
            self.fixture.candidate, self.fixture.runtime_lock_sha
        )
        for mutation in (" a i m w r i g h t", " \u0410imwright"):
            with self.subTest(mutation=mutation):
                output = copy.deepcopy(source)
                output["collection_a"][0]["initial"] += mutation
                with self.assertRaises(
                    (
                        prompt_author.PromptAuthorError,
                        prompt_author.seal.PromptSealError,
                    )
                ):
                    prompt_author._validate_authoring_output(
                        json.dumps(output).encode("utf-8"),
                        runtime_lock_commit=self.fixture.runtime_lock_sha,
                        brief=brief,
                    )

    def test_model_visible_paths_and_thread_request_are_scanned(self) -> None:
        ledger = self._verify()
        root = self.fixture.author_execution.parent
        artifacts = {
            role: (root / filename).read_bytes()
            for role, filename in prompt_author.ARTIFACT_FILES.items()
        }
        binding = prompt_author._exact_profile(artifacts, ledger)
        thread_request = json.loads(artifacts["thread_start_request"])
        thread_request["cwd"] = (
            "/private/" + "var/folders/zz/opaque/AIM_WRIGHT/workspace"
        )
        fresh = ledger["isolation"]["fresh"]
        with self.assertRaises(prompt_author.seal.PromptSealError):
            prompt_author._assert_model_exposure_neutral(
                repository=self.fixture.candidate,
                binding=binding,
                thread_request=thread_request,
                workspace=Path(fresh["workspace"]),
                codex_home=Path(fresh["codex_home"]),
                preflight_codex_home=Path(fresh["preflight_codex_home"]),
                host_home=Path(fresh["host_home"]),
                preflight_host_home=Path(fresh["preflight_host_home"]),
            )

    def test_neutral_readonly_profile_exposes_no_plan_or_default_label(self) -> None:
        root = self.fixture.author_execution.parent
        for role in (
            "profile_manifest",
            "profile_fragment",
            "profile_effective_config",
            "thread_start_request",
        ):
            raw = (
                root / prompt_author.ARTIFACT_FILES[role]
            ).read_bytes().lower()
            self.assertNotIn(b"eval_plan", raw)
            self.assertNotIn(b"eval_default", raw)
        ledger = self._verify()
        self.assertEqual(
            prompt_author.permissions.AUTHOR_PROFILE,
            ledger["session"]["permission_profile"],
        )

    def test_formal_temp_root_rejects_identity_and_nonopaque_parent(self) -> None:
        for path, message in (
            (
                Path("/private/" + "var/folders/zz/opaque/AIM_WRIGHT"),
                "identity",
            ),
            (
                Path("/" + "Users/Shared/opaque-evaluation"),
                "private/" + "var/folders",
            ),
        ):
            with self.subTest(path=path):
                with mock.patch.object(
                    prompt_author.permissions,
                    "validate_model_temp_root",
                    return_value=path,
                ):
                    with self.assertRaisesRegex(
                        prompt_author.PromptAuthorError, message
                    ):
                        prompt_author.validate_formal_temp_root(
                            self.fixture.candidate, path
                        )

    def test_fake_appserver_reaches_exact_initialize_thread_turn_sequence(self) -> None:
        class FakeServer:
            def __init__(self) -> None:
                self.sent_messages: list[dict[str, object]] = []
                self.events: list[dict[str, object]] = []

            def initialize(self) -> None:
                self.sent_messages.extend(
                    copy.deepcopy(prompt_author._expected_initialize_messages())
                )
                self.events.append(
                    {
                        "id": 1,
                        "result": {
                            "serverInfo": {"name": "codex", "version": "1"}
                        },
                    }
                )

            def request(
                self,
                method: str,
                params: dict[str, object],
                timeout: float | None = None,
            ) -> dict[str, object]:
                del timeout
                request_id = (
                    sum(1 for row in self.sent_messages if "id" in row) + 1
                )
                self.sent_messages.append(
                    {"id": request_id, "method": method, "params": params}
                )
                if method == "thread/start":
                    result: dict[str, object] = {
                        "thread": {"id": "fake-thread"},
                        "model": prompt_author.MODEL,
                        "modelProvider": prompt_author.PROVIDER,
                        "reasoningEffort": prompt_author.EFFORT,
                        "activePermissionProfile": {
                            "id": prompt_author.PROFILE
                        },
                    }
                elif method == "turn/start":
                    result = {"turn": {"id": "fake-turn"}}
                else:
                    raise AssertionError(method)
                self.events.append({"id": request_id, "result": result})
                return result

            def wait_for(
                self, predicate: object, *, timeout: float
            ) -> dict[str, object]:
                del timeout
                event: dict[str, object] = {
                    "method": "turn/completed",
                    "params": {"turn": {"id": "fake-turn"}},
                }
                self.events.append(event)
                assert callable(predicate) and predicate(event)
                return event

        _, prompt, _ = prompt_author.input_material(
            self.fixture.candidate, self.fixture.runtime_lock_sha
        )
        workspace = self.root / "fake-workspace"
        workspace.mkdir()
        output = self.root / "fake-sequence"
        output.mkdir()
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
        server = FakeServer()
        self.assertEqual(
            ("fake-thread", "fake-turn"),
            prompt_author._execute_single_author_turn(
                server=server,
                repository=self.fixture.candidate,
                output_dir=output,
                workspace=workspace,
                prompt=prompt,
                thread_request=thread_request,
                timeout=1,
            ),
        )
        self.assertEqual(
            ["initialize", "initialized", "thread/start", "turn/start"],
            [row["method"] for row in server.sent_messages],
        )

    def test_fake_appserver_rejects_unsolicited_prethread_notification(self) -> None:
        class FakeServer:
            def __init__(self) -> None:
                self.sent_messages = copy.deepcopy(
                    prompt_author._expected_initialize_messages()
                )
                self.events = [
                    {"id": 1, "result": {"serverInfo": {"name": "codex"}}},
                    {"method": "account/updated", "params": {}},
                ]

        with self.assertRaisesRegex(
            prompt_author.PromptAuthorError, "unsolicited"
        ):
            prompt_author._validate_initialize_boundary(
                FakeServer(), self.fixture.candidate
            )

    def test_attempt_marker_is_exclusive_and_second_attempt_is_forbidden(self) -> None:
        with self.assertRaises(FileExistsError):
            prompt_author.write_attempt_marker(
                self.fixture.candidate,
                runtime_lock_commit=self.fixture.runtime_lock_sha,
                created_at="2026-07-22T00:00:01.000Z",
            )
        self.assertTrue(
            (
                prompt_author.canonical_execution_dir(self.fixture.candidate)
                / prompt_author.ARTIFACT_FILES["attempt_marker"]
            ).is_file()
        )

    def test_attempt_directory_parent_is_fsynced_before_marker_directory(self) -> None:
        candidate = self.root / "marker-fsync-candidate"
        shutil.copytree(
            self.fixture.candidate,
            candidate,
            ignore=shutil.ignore_patterns(
                "prompt-author-execution",
                "seed-ceremony.json",
            ),
        )
        with mock.patch.object(
            prompt_author,
            "_fsync_directory",
            wraps=prompt_author._fsync_directory,
        ) as fsync_directory:
            prompt_author.write_attempt_marker(
                candidate,
                runtime_lock_commit=self.fixture.runtime_lock_sha,
                created_at="2026-07-22T00:00:01.000Z",
            )
        output = prompt_author.canonical_execution_dir(candidate)
        self.assertEqual(
            [output.parent.resolve(), output.resolve()],
            [call.args[0].resolve() for call in fsync_directory.call_args_list],
        )

    def test_run_entrypoint_rejects_second_attempt_before_model_setup(self) -> None:
        with self.assertRaisesRegex(
            prompt_author.PromptAuthorError, "retry is forbidden"
        ):
            prompt_author.run_author(
                Namespace(
                    repository=self.fixture.candidate,
                    runtime_lock_sha=self.fixture.runtime_lock_sha,
                )
            )

    def test_invalid_production_inputs_fail_before_attempt_directory(self) -> None:
        candidate = self.root / "pre-marker-candidate"
        shutil.copytree(
            self.fixture.candidate,
            candidate,
            ignore=shutil.ignore_patterns(
                "prompt-author-execution",
                "seed-ceremony.json",
            ),
        )
        git(candidate, "checkout", "--detach", self.fixture.runtime_lock_sha)
        with (
            mock.patch.object(
                prompt_author,
                "_verify_live_codex",
                return_value=self.fixture.codex,
            ),
            mock.patch.object(
                prompt_author,
                "input_material",
                side_effect=prompt_author.seal.PromptSealError(
                    "production input contamination"
                ),
            ),
            mock.patch.object(
                prompt_author, "write_attempt_marker"
            ) as marker,
        ):
            with self.assertRaisesRegex(
                prompt_author.seal.PromptSealError,
                "production input contamination",
            ):
                prompt_author.run_author(
                    Namespace(
                        repository=candidate,
                        runtime_lock_sha=self.fixture.runtime_lock_sha,
                        codex=self.fixture.codex,
                        auth_file=self.root / "unused-auth.json",
                        temp_root=self.root,
                        timeout=1,
                    )
                )
        marker.assert_not_called()
        self.assertFalse(prompt_author.canonical_execution_dir(candidate).exists())

    def test_cli_cannot_select_execution_or_ledger_path(self) -> None:
        for command, option in (
            (
                [
                    "run",
                    "--runtime-lock-sha",
                    self.fixture.runtime_lock_sha,
                    "--temp-root",
                    str(self.root),
                ],
                "--output-dir",
            ),
            (["verify"], "--ledger"),
            (["verify"], "--repository"),
        ):
            with self.subTest(option=option):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit):
                        prompt_author.parse_args([*command, option, str(self.root)])

    def test_alternate_execution_directory_is_rejected(self) -> None:
        alternate = self.root / "alternate-author-execution"
        shutil.copytree(self.fixture.author_execution.parent, alternate)
        ledger_path = alternate / prompt_author.LEDGER_NAME
        with self.assertRaisesRegex(
            prompt_author.PromptAuthorError, "non-canonical"
        ):
            self._verify(ledger_path)

    def test_output_byte_tamper_is_rejected(self) -> None:
        ledger_path, _ = self._relocated_execution("output-tamper")
        output = ledger_path.parent / prompt_author.ARTIFACT_FILES["authoring_output"]
        output.write_bytes(output.read_bytes() + b" ")
        with self.assertRaisesRegex(
            prompt_author.PromptAuthorError, "artifact hash drifted"
        ):
            self._verify(ledger_path)

    def test_fully_resealed_non_allowlisted_instruction_is_rejected(self) -> None:
        ledger_path, ledger = self._relocated_execution("input-tamper")
        instruction = ledger_path.parent / prompt_author.ARTIFACT_FILES["instruction"]
        instruction.write_bytes(instruction.read_bytes() + b"\nextra methodology")
        component = ledger["input_allowlist"]["components"][0]
        component["sha256"] = prompt_author.sha256_bytes(instruction.read_bytes())
        component["bytes"] = len(instruction.read_bytes())
        material = {
            "policy": ledger["input_allowlist"]["policy"],
            "renderer": ledger["input_allowlist"]["renderer"],
            "components": ledger["input_allowlist"]["components"],
        }
        ledger["input_allowlist"]["allowlist_sha256"] = prompt_author.sha256_bytes(
            prompt_author.canonical_json(material)
        )
        self._reseal(ledger_path, ledger)
        with self.assertRaisesRegex(
            prompt_author.PromptAuthorError, "input component drifted"
        ):
            self._verify(ledger_path)

    def test_tuple_fallback_is_rejected_even_when_ledger_is_rehashed(self) -> None:
        ledger_path, ledger = self._relocated_execution("tuple-fallback")
        ledger["model"]["model"] = "gpt-5.6-terra"
        self._reseal(ledger_path, ledger)
        with self.assertRaisesRegex(
            prompt_author.PromptAuthorError, "tuple drifted"
        ):
            self._verify(ledger_path)

    def test_retry_claim_is_rejected_with_rehashed_marker_and_ledger(self) -> None:
        ledger_path, ledger = self._relocated_execution("retry-tamper")
        marker_path = (
            ledger_path.parent / prompt_author.ARTIFACT_FILES["attempt_marker"]
        )
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        marker["retry_count"] = 1
        write_json(marker_path, marker)
        ledger["attempt"]["retry_count"] = 1
        ledger["attempt"]["marker_sha256"] = prompt_author.sha256_file(marker_path)
        self._reseal(ledger_path, ledger)
        with self.assertRaisesRegex(
            prompt_author.PromptAuthorError, "attempt marker"
        ):
            self._verify(ledger_path)

    def test_failed_preflight_is_rejected_after_full_rehash(self) -> None:
        ledger_path, ledger = self._relocated_execution("preflight-fail")
        capture_path = (
            ledger_path.parent / prompt_author.ARTIFACT_FILES["preflight_capture"]
        )
        capture = json.loads(capture_path.read_text(encoding="utf-8"))
        capture["passed"] = False
        write_json(capture_path, capture)
        ledger["isolation"]["preflight"][
            "capture_sha256"
        ] = prompt_author.sha256_file(capture_path)
        self._reseal(ledger_path, ledger)
        with self.assertRaisesRegex(
            prompt_author.PromptAuthorError, "preflight did not pass"
        ):
            self._verify(ledger_path)

    def test_tool_event_is_rejected_after_transcript_rehash(self) -> None:
        ledger_path, ledger = self._relocated_execution("tool-event")
        transcript_path = (
            ledger_path.parent / prompt_author.ARTIFACT_FILES["transcript"]
        )
        with transcript_path.open("ab") as stream:
            stream.write(
                json.dumps(
                    {
                        "method": "item/completed",
                        "params": {"item": {"type": "commandExecution"}},
                    },
                    separators=(",", ":"),
                ).encode("utf-8")
                + b"\n"
            )
        ledger["session"]["transcript_sha256"] = prompt_author.sha256_file(
            transcript_path
        )
        self._reseal(ledger_path, ledger)
        with self.assertRaisesRegex(
            prompt_author.PromptAuthorError, "used a tool"
        ):
            self._verify(ledger_path)

    def test_duplicate_final_is_rejected_after_transcript_rehash(self) -> None:
        ledger_path, ledger = self._relocated_execution("duplicate-final")
        transcript_path = (
            ledger_path.parent / prompt_author.ARTIFACT_FILES["transcript"]
        )
        final = (
            ledger_path.parent / prompt_author.ARTIFACT_FILES["final_output"]
        ).read_text(encoding="utf-8")
        with transcript_path.open("ab") as stream:
            stream.write(
                json.dumps(
                    {
                        "method": "item/completed",
                        "params": {
                            "item": {
                                "type": "agentMessage",
                                "phase": "final_answer",
                                "text": final,
                            }
                        },
                    },
                    separators=(",", ":"),
                ).encode("utf-8")
                + b"\n"
            )
        ledger["session"]["transcript_sha256"] = prompt_author.sha256_file(
            transcript_path
        )
        self._reseal(ledger_path, ledger)
        with self.assertRaisesRegex(
            prompt_author.PromptAuthorError, "multiple finals"
        ):
            self._verify(ledger_path)

    def test_missing_thread_response_replay_is_rejected(self) -> None:
        ledger_path, ledger = self._relocated_execution("missing-response")
        transcript_path = (
            ledger_path.parent / prompt_author.ARTIFACT_FILES["transcript"]
        )
        events = [
            json.loads(line)
            for line in transcript_path.read_text(encoding="utf-8").splitlines()
        ]
        events.pop(1)
        transcript_path.write_bytes(
            b"".join(
                json.dumps(row, separators=(",", ":")).encode("utf-8") + b"\n"
                for row in events
            )
        )
        ledger["session"]["transcript_sha256"] = prompt_author.sha256_file(
            transcript_path
        )
        self._reseal(ledger_path, ledger)
        with self.assertRaisesRegex(
            prompt_author.PromptAuthorError, "does not replay"
        ):
            self._verify(ledger_path)

    def test_initialize_response_replay_is_required_exactly_once_and_first(self) -> None:
        for mutation in ("missing", "duplicate", "malformed"):
            with self.subTest(mutation=mutation):
                self.tearDown()
                self.setUp()
                ledger_path, ledger = self._relocated_execution(
                    f"initialize-{mutation}"
                )
                transcript_path = (
                    ledger_path.parent
                    / prompt_author.ARTIFACT_FILES["transcript"]
                )
                events = [
                    json.loads(line)
                    for line in transcript_path.read_text(
                        encoding="utf-8"
                    ).splitlines()
                ]
                if mutation == "missing":
                    events.pop(0)
                elif mutation == "duplicate":
                    events.insert(1, copy.deepcopy(events[0]))
                else:
                    events[0]["result"] = []
                transcript_path.write_bytes(
                    b"".join(
                        json.dumps(
                            row, separators=(",", ":")
                        ).encode("utf-8")
                        + b"\n"
                        for row in events
                    )
                )
                ledger["session"][
                    "transcript_sha256"
                ] = prompt_author.sha256_file(transcript_path)
                self._reseal(ledger_path, ledger)
                with self.assertRaisesRegex(
                    prompt_author.PromptAuthorError,
                    "initialize response",
                ):
                    self._verify(ledger_path)

    def test_merkle_root_tamper_is_rejected_after_self_rehash(self) -> None:
        ledger_path, ledger = self._relocated_execution("merkle-tamper")
        ledger["merkle"]["root_sha256"] = "0" * 64
        ledger.pop("ledger_sha256")
        ledger["ledger_sha256"] = prompt_author.sha256_bytes(
            prompt_author.canonical_json(ledger)
        )
        write_json(ledger_path, ledger)
        with self.assertRaisesRegex(
            prompt_author.PromptAuthorError, "Merkle root"
        ):
            self._verify(ledger_path)

    def test_unbound_extra_artifact_is_rejected(self) -> None:
        ledger_path, _ = self._relocated_execution("extra-artifact")
        (ledger_path.parent / "unbound.txt").write_text(
            "not allowed\n", encoding="utf-8"
        )
        with self.assertRaisesRegex(
            prompt_author.PromptAuthorError, "unbound artifacts"
        ):
            self._verify(ledger_path)

    def test_deleted_bound_artifact_is_rejected(self) -> None:
        ledger_path, _ = self._relocated_execution("deleted-artifact")
        (
            ledger_path.parent / prompt_author.ARTIFACT_FILES["brief_schema"]
        ).unlink()
        with self.assertRaisesRegex(
            prompt_author.PromptAuthorError, "artifact path is unsafe"
        ):
            self._verify(ledger_path)

    def test_prompt_seal_rejects_valid_ledger_whose_unique_output_differs(self) -> None:
        ledger_path, ledger = self._relocated_execution("different-output")
        output_path = (
            ledger_path.parent / prompt_author.ARTIFACT_FILES["authoring_output"]
        )
        authored = json.loads(output_path.read_text(encoding="utf-8"))
        authored["collection_a"][0]["initial"] += " Different valid wording."
        changed = json.dumps(authored, indent=2).encode("utf-8")
        output_path.write_bytes(changed)
        final_path = ledger_path.parent / prompt_author.ARTIFACT_FILES["final_output"]
        final_path.write_bytes(changed)
        transcript_path = (
            ledger_path.parent / prompt_author.ARTIFACT_FILES["transcript"]
        )
        events = [
            json.loads(line)
            for line in transcript_path.read_text(encoding="utf-8").splitlines()
        ]
        for event in events:
            item = event.get("params", {}).get("item", {})
            if item.get("type") == "agentMessage":
                item["text"] = changed.decode("utf-8")
        transcript_path.write_bytes(
            b"".join(
                json.dumps(row, separators=(",", ":")).encode("utf-8") + b"\n"
                for row in events
            )
        )
        ledger["session"]["final_output_sha256"] = prompt_author.sha256_bytes(changed)
        ledger["session"]["transcript_sha256"] = prompt_author.sha256_file(
            transcript_path
        )
        ledger["output"]["sha256"] = prompt_author.sha256_bytes(changed)
        ledger["output"]["bytes"] = len(changed)
        self._reseal(ledger_path, ledger)
        self._verify(ledger_path)
        with self.assertRaisesRegex(
            prompt_seal.PromptSealError, "unique author-ledger output"
        ):
            prompt_seal.verify_prompt_seal(
                self.fixture.candidate,
                self.fixture.runtime_lock_sha,
                self.fixture.candidate_sha,
                self.fixture.superpowers,
                self.fixture.superpowers_sha,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
