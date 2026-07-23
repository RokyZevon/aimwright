from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent
PATH = ROOT / "scripts" / "check_separation.py"
SPEC = importlib.util.spec_from_file_location("development_separation_test", PATH)
assert SPEC is not None and SPEC.loader is not None
SEPARATION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SEPARATION)


class SeparationTests(unittest.TestCase):
    def test_current_development_registry_is_separate(self):
        self.assertEqual(SEPARATION.check_separation(), [])

    def test_eight_word_overlap_is_rejected_but_seven_is_not(self):
        formal = [("formal", "one two three four five six seven eight nine")]
        self.assertTrue(
            SEPARATION._check_prompt_overlap(
                [("dev", "zero one two three four five six seven eight tail")],
                formal,
            )
        )
        self.assertEqual(
            SEPARATION._check_prompt_overlap(
                [("dev", "zero one two three four five six seven tail")],
                formal,
            ),
            [],
        )

    def test_real_core_followup_text_overlap_is_rejected(self):
        development = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
        formal = json.loads(
            (ROOT.parent / "core-cases.json").read_text(encoding="utf-8")
        )
        development_prompt = development["cases"][0]["steps"][0]["prompt"]
        core_case = next(
            case for case in formal["cases"] if case["id"] == "C8-real-plan-to-default"
        )
        followup = core_case["prompt"]["followups"][0]
        self.assertEqual(
            set(followup),
            {"id", "after_event", "collaboration_mode", "text"},
        )
        followup["text"] = development_prompt

        with tempfile.TemporaryDirectory() as temporary:
            formal_path = Path(temporary) / "core-cases.json"
            formal_path.write_text(json.dumps(formal), encoding="utf-8")
            errors = SEPARATION.check_separation(
                ROOT / "cases.json",
                (formal_path,),
            )

        self.assertTrue(
            any(
                "DS-GOAL-01:0 vs ['C8-real-plan-to-default:followup:0']"
                in error
                for error in errors
            ),
            errors,
        )

    def test_case_and_fixture_id_overlap_are_rejected(self):
        development = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
        formal = {
            "cases": [
                {
                    "id": "DS-GOAL-01",
                    "setup": {"fixture_id": "goal-handoff"},
                    "prompt": "unrelated prompt with safely distinct wording",
                }
            ]
        }
        with tempfile.TemporaryDirectory() as temporary:
            dev_path = Path(temporary) / "development.json"
            formal_path = Path(temporary) / "formal.json"
            dev_path.write_text(json.dumps(development), encoding="utf-8")
            formal_path.write_text(json.dumps(formal), encoding="utf-8")
            errors = SEPARATION.check_separation(dev_path, (formal_path,))
        self.assertTrue(any("case id overlap" in error for error in errors))
        self.assertTrue(any("fixture id overlap" in error for error in errors))

    def test_fixture_path_overlap_is_rejected(self):
        development = json.loads((ROOT / "cases.json").read_text(encoding="utf-8"))
        formal = {
            "cases": [
                {
                    "id": "FORMAL-UNRELATED",
                    "setup": {
                        "fixture_id": "different-fixture",
                        "visible_inputs": [
                            {"path": "fixtures/workspaces/goal-handoff"}
                        ],
                    },
                    "prompt": "unrelated prompt with safely distinct wording",
                }
            ]
        }
        with tempfile.TemporaryDirectory() as temporary:
            dev_path = Path(temporary) / "development.json"
            formal_path = Path(temporary) / "formal.json"
            dev_path.write_text(json.dumps(development), encoding="utf-8")
            formal_path.write_text(json.dumps(formal), encoding="utf-8")
            errors = SEPARATION.check_separation(dev_path, (formal_path,))
        self.assertTrue(any("fixture path overlap" in error for error in errors))

    def test_missing_formal_registry_fails_closed(self):
        with self.assertRaises(SEPARATION.SeparationError):
            SEPARATION.check_separation(
                ROOT / "cases.json",
                (ROOT / "does-not-exist.json",),
            )


if __name__ == "__main__":
    unittest.main()
