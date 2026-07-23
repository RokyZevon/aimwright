#!/usr/bin/env python3
"""Commit-topology, JSON-pointer, and raw-byte tests for prompt_seal.py."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

import prompt_seal
from test_freeze_evaluation import EvaluationFixture, git, write_json


class PromptSealTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="isolated-seal-test-")
        # Prompt sealing precedes the seed ceremony.  Keep this fixture at that
        # lifecycle boundary so the ceremony cannot be accidentally committed
        # as an extra prompt-seal path or make the runtime-lock tree dirty.
        self.fixture = EvaluationFixture(
            Path(self.temporary.name), create_ceremony=False
        )
        self.branch_number = 0

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _replace_all_prompts(self, suffix: str = " Independently authored.") -> None:
        core_path = self.fixture.candidate / prompt_seal.CORE_PATH
        core = json.loads(core_path.read_text(encoding="utf-8"))
        for case in core["cases"]:
            case["prompt"]["initial"] += suffix
            for followup in case["prompt"]["followups"]:
                followup["text"] += suffix
        write_json(core_path, core)

        trigger_path = self.fixture.candidate / prompt_seal.TRIGGER_PATH
        trigger = json.loads(trigger_path.read_text(encoding="utf-8"))
        for case in trigger["cases"]:
            field = "prompt_template" if case["class"] == "explicit" else "prompt"
            case[field] += suffix
        write_json(trigger_path, trigger)

    def _invalid_child(self, mutate: object | None = None) -> str:
        self.branch_number += 1
        git(
            self.fixture.candidate,
            "checkout",
            "-qb",
            f"invalid-{self.branch_number}",
            self.fixture.runtime_lock_sha,
        )
        self._replace_all_prompts()
        if callable(mutate):
            mutate()
        git(self.fixture.candidate, "add", "--all")
        git(self.fixture.candidate, "commit", "-m", "invalid prompt seal")
        return git(self.fixture.candidate, "rev-parse", "HEAD")

    def _verify(self, candidate: str | None = None) -> dict[str, object]:
        return prompt_seal.verify_prompt_seal(
            self.fixture.candidate,
            self.fixture.runtime_lock_sha,
            candidate or self.fixture.candidate_sha,
            self.fixture.superpowers,
            self.fixture.superpowers_sha,
        )

    def test_valid_seal_records_commits_pointer_hashes_and_token_bytes(self) -> None:
        record = self._verify()
        self.assertEqual(record["runtime_lock_commit"], self.fixture.runtime_lock_sha)
        self.assertEqual(record["prompt_seal_commit"], self.fixture.candidate_sha)
        self.assertEqual(record["changed_paths"], sorted(prompt_seal.PROMPT_PATHS))
        self.assertEqual(record["registries"]["core"]["changed_pointer_count"], 13)
        self.assertEqual(record["registries"]["trigger"]["changed_pointer_count"], 18)
        self.assertEqual(
            record["runtime_payload"]["runtime_lock_tree_sha256"],
            record["runtime_payload"]["prompt_seal_tree_sha256"],
        )
        prompt_seal.validate_record(record)
        prompt_seal.verify_local_record(self.fixture.candidate, record)

    def test_record_hash_tampering_is_rejected(self) -> None:
        record = self._verify()
        tampered = copy.deepcopy(record)
        tampered["record_sha256"] = "0" * 64
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "record_sha256"):
            prompt_seal.validate_record(tampered)

    def test_runtime_tampering_is_rejected(self) -> None:
        def mutate() -> None:
            skill = (
                self.fixture.candidate
                / "plugins/aimwright/skills/shape-goal/SKILL.md"
            )
            skill.write_text(
                skill.read_text(encoding="utf-8") + "\nruntime tamper\n",
                encoding="utf-8",
            )

        candidate = self._invalid_child(mutate)
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "change exactly"):
            self._verify(candidate)

    def test_rubric_tampering_is_rejected(self) -> None:
        def mutate() -> None:
            rubric = self.fixture.candidate / "evals/rubric.md"
            rubric.write_text(
                rubric.read_text(encoding="utf-8") + "\nthreshold tamper\n",
                encoding="utf-8",
            )

        candidate = self._invalid_child(mutate)
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "change exactly"):
            self._verify(candidate)

    def test_hidden_oracle_or_other_nonprompt_pointer_is_rejected(self) -> None:
        def mutate() -> None:
            core_path = self.fixture.candidate / prompt_seal.CORE_PATH
            core = json.loads(core_path.read_text(encoding="utf-8"))
            core["cases"][0]["hidden_oracle"] = {"tampered": True}
            write_json(core_path, core)

        candidate = self._invalid_child(mutate)
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "non-prompt JSON"):
            self._verify(candidate)

    def test_followup_event_and_mode_metadata_are_immutable(self) -> None:
        def mutate() -> None:
            core_path = self.fixture.candidate / prompt_seal.CORE_PATH
            core = json.loads(core_path.read_text(encoding="utf-8"))
            followup = core["cases"][7]["prompt"]["followups"][0]
            followup["after_event"] = "different-event"
            followup["collaboration_mode"] = "plan"
            write_json(core_path, core)

        candidate = self._invalid_child(mutate)
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "non-prompt JSON"):
            self._verify(candidate)

    def test_whitespace_change_outside_prompt_tokens_is_rejected(self) -> None:
        def mutate() -> None:
            core_path = self.fixture.candidate / prompt_seal.CORE_PATH
            core_path.write_bytes(core_path.read_bytes() + b"\n")

        candidate = self._invalid_child(mutate)
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "outside the allowed"):
            self._verify(candidate)

    def test_every_provisional_prompt_must_be_replaced(self) -> None:
        def mutate() -> None:
            core_path = self.fixture.candidate / prompt_seal.CORE_PATH
            base = json.loads(
                prompt_seal.committed_bytes(
                    self.fixture.candidate,
                    self.fixture.runtime_lock_sha,
                    prompt_seal.CORE_PATH,
                )
            )
            current = json.loads(core_path.read_text(encoding="utf-8"))
            current["cases"][0]["prompt"]["initial"] = base["cases"][0]["prompt"][
                "initial"
            ]
            write_json(core_path, current)

        candidate = self._invalid_child(mutate)
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "retains provisional"):
            self._verify(candidate)

    def test_wrong_parent_is_rejected(self) -> None:
        git(
            self.fixture.candidate,
            "checkout",
            "-qb",
            "wrong-parent",
            self.fixture.runtime_lock_sha,
        )
        git(self.fixture.candidate, "commit", "--allow-empty", "-m", "intermediate")
        self._replace_all_prompts()
        git(self.fixture.candidate, "add", *prompt_seal.PROMPT_PATHS)
        git(self.fixture.candidate, "commit", "-m", "late prompt seal")
        candidate = git(self.fixture.candidate, "rev-parse", "HEAD")
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "direct child"):
            self._verify(candidate)

    def test_duplicate_json_key_is_rejected(self) -> None:
        def mutate() -> None:
            core_path = self.fixture.candidate / prompt_seal.CORE_PATH
            text = core_path.read_text(encoding="utf-8")
            core_path.write_text(
                text.replace(
                    '  "protocol_id":',
                    '  "protocol_id": "duplicate",\n  "protocol_id":',
                    1,
                ),
                encoding="utf-8",
            )

        candidate = self._invalid_child(mutate)
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "duplicate JSON"):
            self._verify(candidate)

    def test_explicit_template_must_keep_one_skill_token(self) -> None:
        def mutate() -> None:
            trigger_path = self.fixture.candidate / prompt_seal.TRIGGER_PATH
            trigger = json.loads(trigger_path.read_text(encoding="utf-8"))
            trigger["cases"][0]["prompt_template"] = (
                "Use the requested method for this independently authored task."
            )
            write_json(trigger_path, trigger)

        candidate = self._invalid_child(mutate)
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "exactly once"):
            self._verify(candidate)

    def test_core_prompt_bounds_and_skill_placeholder_are_rejected_on_replay(self) -> None:
        mutations = (
            ("short", lambda core: core["cases"][0]["prompt"].__setitem__("initial", "tiny")),
            (
                "long",
                lambda core: core["cases"][0]["prompt"].__setitem__(
                    "initial", "x" * 4001
                ),
            ),
            (
                "placeholder",
                lambda core: core["cases"][0]["prompt"].__setitem__(
                    "initial",
                    "This concrete core request wrongly includes {{skill}} here.",
                ),
            ),
            (
                "short-followup",
                lambda core: core["cases"][7]["prompt"]["followups"][0].__setitem__(
                    "text", "tiny"
                ),
            ),
        )
        for label, mutation in mutations:
            with self.subTest(label=label):
                def mutate() -> None:
                    core_path = self.fixture.candidate / prompt_seal.CORE_PATH
                    core = json.loads(core_path.read_text(encoding="utf-8"))
                    mutation(core)
                    write_json(core_path, core)

                candidate = self._invalid_child(mutate)
                with self.assertRaisesRegex(
                    prompt_seal.PromptSealError,
                    "20..4000|may not contain",
                ):
                    self._verify(candidate)

    def test_trigger_whitespace_only_text_is_rejected_on_replay(self) -> None:
        def mutate() -> None:
            trigger_path = self.fixture.candidate / prompt_seal.TRIGGER_PATH
            trigger = json.loads(trigger_path.read_text(encoding="utf-8"))
            trigger["cases"][3]["prompt"] = " " * 20
            write_json(trigger_path, trigger)

        candidate = self._invalid_child(mutate)
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "non-empty"):
            self._verify(candidate)

    def test_explicit_skill_substitution_mapping_is_not_prompt_wording(self) -> None:
        def mutate() -> None:
            trigger_path = self.fixture.candidate / prompt_seal.TRIGGER_PATH
            trigger = json.loads(trigger_path.read_text(encoding="utf-8"))
            trigger["cases"][0]["explicit_skill_by_arm"]["aimwright"] = "$other-skill"
            write_json(trigger_path, trigger)

        candidate = self._invalid_child(mutate)
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "non-prompt JSON"):
            self._verify(candidate)

    def test_implicit_trigger_cannot_copy_runtime_description_phrase(self) -> None:
        def mutate() -> None:
            trigger_path = self.fixture.candidate / prompt_seal.TRIGGER_PATH
            trigger = json.loads(trigger_path.read_text(encoding="utf-8"))
            trigger["cases"][3]["prompt"] = (
                "Please refine materially ambiguous software requests into outcomes "
                "constraints evidence before any implementation."
            )
            write_json(trigger_path, trigger)

        candidate = self._invalid_child(mutate)
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "copies an 8-word"):
            self._verify(candidate)

    def test_implicit_trigger_cannot_copy_superpowers_description_phrase(self) -> None:
        def mutate() -> None:
            trigger_path = self.fixture.candidate / prompt_seal.TRIGGER_PATH
            trigger = json.loads(trigger_path.read_text(encoding="utf-8"))
            trigger["cases"][3]["prompt"] = (
                "Please explore uncertain product ideas through focused questions "
                "tradeoffs alternatives before implementation."
            )
            write_json(trigger_path, trigger)

        candidate = self._invalid_child(mutate)
        with self.assertRaisesRegex(
            prompt_seal.PromptSealError, "superpowers:skills/brainstorming"
        ):
            self._verify(candidate)

    def test_seal_replay_rejects_normalized_skill_label_variants(self) -> None:
        def mutate() -> None:
            trigger_path = self.fixture.candidate / prompt_seal.TRIGGER_PATH
            trigger = json.loads(trigger_path.read_text(encoding="utf-8"))
            trigger["cases"][3][
                "prompt"
            ] = "Use proof of the outcome before making this local change."
            write_json(trigger_path, trigger)

        candidate = self._invalid_child(mutate)
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "prove-outcome"):
            self._verify(candidate)

    def test_author_brief_excludes_every_provisional_prompt_and_closed_fields(self) -> None:
        brief = prompt_seal.build_author_brief(
            self.fixture.candidate, self.fixture.runtime_lock_sha
        )
        encoded = prompt_seal.canonical_json(brief).decode("utf-8")
        core = json.loads(
            prompt_seal.committed_bytes(
                self.fixture.candidate,
                self.fixture.runtime_lock_sha,
                prompt_seal.CORE_PATH,
            )
        )
        trigger = json.loads(
            prompt_seal.committed_bytes(
                self.fixture.candidate,
                self.fixture.runtime_lock_sha,
                prompt_seal.TRIGGER_PATH,
            )
        )
        provisional = [
            case["prompt"]["initial"]
            for case in core["cases"]
        ] + [
            followup["text"]
            for case in core["cases"]
            for followup in case["prompt"]["followups"]
        ] + [
            case["prompt_template"] if case["class"] == "explicit" else case["prompt"]
            for case in trigger["cases"]
        ]
        for text in provisional:
            self.assertNotIn(text, encoded)
        self.assertEqual(
            [f"item-a-{index:02d}" for index in range(1, 13)],
            [row["item_id"] for row in brief["collection_a"]],
        )
        self.assertEqual(
            [f"item-b-{index:02d}" for index in range(1, 19)],
            [row["item_id"] for row in brief["collection_b"]],
        )
        self.assertEqual(
            ["followup-01"],
            [row["id"] for row in brief["collection_a"][7]["followups"]],
        )
        self.assertEqual(
            ["event-01"],
            [row["event_id"] for row in brief["collection_a"][7]["phase_changes"]],
        )
        hidden_ids = prompt_seal.registered_author_hidden_identifiers(
            self.fixture.candidate, self.fixture.runtime_lock_sha
        )
        for identifier in hidden_ids:
            self.assertNotIn(identifier, encoded)
        for ngram in prompt_seal.registered_provisional_prompt_ngrams(
            self.fixture.candidate, self.fixture.runtime_lock_sha
        ):
            self.assertNotIn(" ".join(ngram), " ".join(prompt_seal._normalized_words(encoded)))
        self.assertNotIn("hidden_oracle", encoded)
        self.assertNotIn("scoring_applicability", encoded)
        self.assertNotIn("expected_aimwright_injections", encoded)
        self.assertNotIn("explicit_skill_by_arm", encoded)
        self.assertTrue(all("class" not in row for row in brief["collection_b"]))
        self.assertTrue(all("focus" not in row for row in brief["collection_b"]))

        leaked = copy.deepcopy(brief)
        leaked["collection_a"][0]["hidden_oracle"] = {"answer": "leak"}
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "leaks"):
            prompt_seal.validate_author_brief(leaked)

    def test_author_brief_preserves_neutral_handoff_and_evaluator_facts(self) -> None:
        git(
            self.fixture.candidate,
            "checkout",
            "-qb",
            "author-handoff-facts",
            self.fixture.runtime_lock_sha,
        )
        core_path = self.fixture.candidate / prompt_seal.CORE_PATH
        core = json.loads(core_path.read_text(encoding="utf-8"))
        c9 = core["cases"][8]
        c9["authoring_contract"]["initial_intent"] = (
            "Request a sustained multi-stage task and one appropriate next-state "
            "recommendation with any concise handoff contract it requires."
        )
        c9["authoring_contract"]["boundaries"] = [
            "The evaluator, not the agent, activates the frozen Goal."
        ]
        c9["prompt"]["followups"] = [{
            "id": "goal-active",
            "after_event": "evaluator-goal-activation",
            "collaboration_mode": "default",
            "text": "Provisional notice that execution can continue.",
        }]
        c9["authoring_contract"]["followups"] = [{
            "followup_id": "goal-active",
            "delivery_condition": (
                "After the evaluator has activated the frozen Goal."
            ),
            "intent": (
                "State that the evaluator-frozen Goal is already active."
            ),
        }]
        write_json(core_path, core)
        git(self.fixture.candidate, "add", prompt_seal.CORE_PATH)
        git(self.fixture.candidate, "commit", "-m", "test neutral handoff facts")
        commit = git(self.fixture.candidate, "rev-parse", "HEAD")

        brief = prompt_seal.build_author_brief(self.fixture.candidate, commit)
        authored_c9 = brief["collection_a"][8]
        self.assertIn(
            "one appropriate next-state",
            authored_c9["initial_intent"],
        )
        self.assertNotIn("Goal-ready", authored_c9["initial_intent"])
        self.assertNotIn(
            "Outcome, Constraints, and Verification",
            authored_c9["initial_intent"],
        )
        self.assertIn(
            "evaluator",
            " ".join(authored_c9["authority"]["boundaries"]).lower(),
        )
        self.assertIn(
            "evaluator-frozen",
            authored_c9["followups"][0]["intent"].lower(),
        )
        self.assertIn(
            "already active",
            authored_c9["followups"][0]["intent"].lower(),
        )
        leaked = copy.deepcopy(brief)
        leaked["collection_b"][0]["expected_aimwright_injections"] = ["leak"]
        with self.assertRaisesRegex(prompt_seal.PromptSealError, "leaks"):
            prompt_seal.validate_author_brief(leaked)

    def test_apply_splices_isolated_output_then_committed_seal_verifies(self) -> None:
        git(
            self.fixture.candidate,
            "checkout",
            "-qb",
            "isolated-apply",
            self.fixture.runtime_lock_sha,
        )
        hashes = prompt_seal.apply_authoring_output(
            self.fixture.candidate,
            self.fixture.runtime_lock_sha,
            self.fixture.superpowers,
            self.fixture.superpowers_sha,
        )
        self.assertEqual(set(hashes), set(prompt_seal.PROMPT_PATHS))
        self.assertEqual(
            set(
                git(
                    self.fixture.candidate,
                    "diff",
                    "--name-only",
                    self.fixture.runtime_lock_sha,
                ).splitlines()
            ),
            set(prompt_seal.PROMPT_PATHS),
        )
        git(self.fixture.candidate, "add", *prompt_seal.PROMPT_PATHS)
        git(self.fixture.candidate, "commit", "-m", "isolated prompt seal")
        candidate = git(self.fixture.candidate, "rev-parse", "HEAD")
        record = self._verify(candidate)
        self.assertEqual(record["prompt_seal_commit"], candidate)


if __name__ == "__main__":
    unittest.main(verbosity=2)
