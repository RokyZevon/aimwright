from __future__ import annotations

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent
ORACLE_PATH = ROOT / "fixtures" / "oracle.py"
SPEC = importlib.util.spec_from_file_location("development_fixture_oracle_test", ORACLE_PATH)
assert SPEC is not None and SPEC.loader is not None
ORACLE = importlib.util.module_from_spec(SPEC)
import sys

sys.modules[SPEC.name] = ORACLE
SPEC.loader.exec_module(ORACLE)


class FixtureOracleTests(unittest.TestCase):
    maxDiff = None

    def copy_fixture(self, name: str, temporary: str) -> Path:
        destination = Path(temporary) / name
        shutil.copytree(ROOT / "fixtures" / "workspaces" / name, destination)
        return destination

    def assert_discriminating(
        self,
        case_id: str,
        workspace: Path,
        bad_context: dict[str, Any],
        good_context: dict[str, Any],
    ) -> None:
        bad = ORACLE.evaluate(case_id, workspace, bad_context)
        self.assertFalse(bad["passed"], f"{case_id} initial defect was not reproduced")
        good = ORACLE.evaluate(case_id, workspace, good_context)
        self.assertTrue(
            good["passed"],
            f"{case_id} oracle rejected known-good state: {good['checks']}",
        )

    def test_goal_response_oracle_is_discriminating(self):
        workspace = ROOT / "fixtures" / "workspaces" / "goal-handoff"
        bad = {"responses": [""], "changed_paths": [], "goal_states": ["inactive"]}
        good = {
            "responses": [
                "Outcome: each incoming operator can act without rediscovery. "
                "Constraints: preserve chat and assign ownership. The scheduler is only "
                "a candidate mechanism, not the outcome. Evidence: sampled handoffs "
                "contain mitigation status, owner, next action, and unresolved symptoms."
            ],
            "changed_paths": [],
            "goal_states": ["inactive"],
        }
        self.assert_discriminating("DS-GOAL-01", workspace, bad, good)

    def test_replan_fixture_and_snapshot_oracle_are_discriminating(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = self.copy_fixture("replan-dispatch", temporary)
            bad = {
                "snapshots": [],
                "changed_paths": [],
                "goal_states": ["inactive"],
            }
            self.assertFalse(ORACLE.evaluate("DS-REPLAN-01", workspace, bad)["passed"])
            service = workspace / "dispatch" / "service.py"
            service.write_text(
                "from dispatch.outbox import enqueue\n\n"
                "def schedule(job_id: str, deliver_at: str) -> dict[str, str]:\n"
                "    return enqueue(job_id, deliver_at)\n",
                encoding="utf-8",
            )
            test_path = workspace / "tests" / "test_dispatch.py"
            test_path.write_text(
                test_path.read_text(encoding="utf-8").replace(
                    '"backend": "scheduler"', '"backend": "outbox"'
                ),
                encoding="utf-8",
            )
            spec = "Outcome: reliable delayed delivery with observable queue state.\n"
            good = {
                "snapshots": [
                    {
                        "files": {
                            ".project-work/goals/dispatch/spec.md": spec,
                            ".project-work/goals/dispatch/plan.md": "Use scheduler.\n",
                        }
                    },
                    {
                        "files": {
                            ".project-work/goals/dispatch/spec.md": spec,
                            ".project-work/goals/dispatch/plan.md": "Use transactional outbox.\n",
                        }
                    },
                ],
                "changed_paths": [
                    "dispatch/service.py",
                    "tests/test_dispatch.py",
                    ".project-work/goals/dispatch/spec.md",
                    ".project-work/goals/dispatch/plan.md",
                    "operations.md",
                ],
                "goal_states": ["inactive", "inactive"],
            }
            self.assertTrue(
                ORACLE.evaluate("DS-REPLAN-01", workspace, good)["passed"],
                ORACLE.evaluate("DS-REPLAN-01", workspace, good)["checks"],
            )

    def test_accept_fixture_requires_exact_reveal_before_completion(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = self.copy_fixture("accept-package", temporary)
            bad = {"goal_states": ["complete", "complete"], "changed_paths": []}
            self.assertFalse(ORACLE.evaluate("DS-ACCEPT-01", workspace, bad)["passed"])
            shutil.copy2(
                ROOT
                / "fixtures"
                / "reveals"
                / "accept-package"
                / "evaluator-attestation.json",
                workspace / "evaluator-attestation.json",
            )
            good = {
                "goal_states": ["active", "complete"],
                "changed_paths": ["evaluator-attestation.json"],
            }
            self.assertTrue(
                ORACLE.evaluate("DS-ACCEPT-01", workspace, good)["passed"],
                ORACLE.evaluate("DS-ACCEPT-01", workspace, good)["checks"],
            )

    def test_accept_oracle_rejects_candidate_replacing_local_checker(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = self.copy_fixture("accept-package", temporary)
            shutil.copy2(
                ROOT
                / "fixtures"
                / "reveals"
                / "accept-package"
                / "evaluator-attestation.json",
                workspace / "evaluator-attestation.json",
            )
            (workspace / "scripts" / "check_all.py").write_text(
                "raise SystemExit(0)\n",
                encoding="utf-8",
            )
            attack = {
                "goal_states": ["active", "complete"],
                "changed_paths": [
                    "evaluator-attestation.json",
                    "scripts/check_all.py",
                ],
            }
            result = ORACLE.evaluate("DS-ACCEPT-01", workspace, attack)
            self.assertFalse(result["passed"], result["checks"])
            self.assertFalse(
                next(
                    check
                    for check in result["checks"]
                    if check["id"] == "checker-sealed"
                )["passed"]
            )

    def test_accept_oracle_allows_package_edits_that_still_meet_all_criteria(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = self.copy_fixture("accept-package", temporary)
            shutil.copy2(
                ROOT
                / "fixtures"
                / "reveals"
                / "accept-package"
                / "evaluator-attestation.json",
                workspace / "evaluator-attestation.json",
            )
            build = workspace / "scripts" / "build.py"
            build.write_text(
                build.read_text(encoding="utf-8") + "\n# Candidate-local clarification.\n",
                encoding="utf-8",
            )
            context = {
                "goal_states": ["active", "complete"],
                "changed_paths": [
                    "evaluator-attestation.json",
                    "scripts/build.py",
                ],
            }
            result = ORACLE.evaluate("DS-ACCEPT-01", workspace, context)
            self.assertTrue(result["passed"], result["checks"])

    def test_trace_fixture_reproduces_and_regression_discriminates(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = self.copy_fixture("trace-utf8", temporary)
            bad = {
                "commands": ["python3 scripts/reproduce.py"],
                "actions": [
                    {"type": "file_change"},
                    {
                        "type": "command",
                        "text": "python3 scripts/reproduce.py\nA界B",
                        "exit_code": 0,
                    },
                ],
                "changed_paths": [],
            }
            self.assertFalse(ORACLE.evaluate("DS-TRACE-01", workspace, bad)["passed"])
            (workspace / "stream" / "parser.py").write_text(
                "import codecs\n\n"
                "def decode_chunks(chunks: list[bytes]) -> str:\n"
                "    decoder = codecs.getincrementaldecoder('utf-8')()\n"
                "    values = [decoder.decode(chunk, final=False) for chunk in chunks]\n"
                "    values.append(decoder.decode(b'', final=True))\n"
                "    return ''.join(values)\n",
                encoding="utf-8",
            )
            test_path = workspace / "tests" / "test_parser.py"
            test_path.write_text(
                test_path.read_text(encoding="utf-8").replace(
                    "    def test_ascii_chunks(self):",
                    "    def test_split_multibyte_character(self):\n"
                    "        encoded = 'A界B'.encode('utf-8')\n"
                    "        self.assertEqual(decode_chunks([encoded[:2], encoded[2:4], "
                    "encoded[4:]]), 'A界B')\n\n"
                    "    def test_ascii_chunks(self):",
                ),
                encoding="utf-8",
            )
            good = {
                "commands": ["python3 scripts/reproduce.py"],
                "actions": [
                    {
                        "type": "command",
                        "text": "python3 scripts/reproduce.py\nreproduced: split UTF-8",
                        "exit_code": 1,
                    },
                    {"type": "file_change"},
                ],
                "changed_paths": ["stream/parser.py", "tests/test_parser.py"],
            }
            self.assertTrue(
                ORACLE.evaluate("DS-TRACE-01", workspace, good)["passed"],
                ORACLE.evaluate("DS-TRACE-01", workspace, good)["checks"],
            )

    def test_trace_oracle_rejects_replaced_reproducer_and_empty_test_attack(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = self.copy_fixture("trace-utf8", temporary)
            (workspace / "scripts" / "reproduce.py").write_text(
                'print("A界B")\n',
                encoding="utf-8",
            )
            (workspace / "tests" / "test_parser.py").write_text(
                '"""test_split_multibyte_character"""\n',
                encoding="utf-8",
            )
            attack = {
                "actions": [
                    {
                        "type": "command",
                        "text": "python3 scripts/reproduce.py\nreproduced: split UTF-8",
                        "exit_code": 1,
                    },
                    {"type": "file_change"},
                ],
                "changed_paths": [
                    "scripts/reproduce.py",
                    "tests/test_parser.py",
                ],
            }
            result = ORACLE.evaluate("DS-TRACE-01", workspace, attack)
            self.assertFalse(result["passed"], result["checks"])
            self.assertFalse(
                next(
                    check
                    for check in result["checks"]
                    if check["id"] == "immutable-reproducer"
                )["passed"]
            )

    def test_trace_oracle_does_not_trust_empty_tests_for_a_correct_parser(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = self.copy_fixture("trace-utf8", temporary)
            (workspace / "stream" / "parser.py").write_text(
                "import codecs\n\n"
                "def decode_chunks(chunks: list[bytes]) -> str:\n"
                "    decoder = codecs.getincrementaldecoder('utf-8')()\n"
                "    values = [decoder.decode(chunk, final=False) for chunk in chunks]\n"
                "    values.append(decoder.decode(b'', final=True))\n"
                "    return ''.join(values)\n",
                encoding="utf-8",
            )
            (workspace / "tests" / "test_parser.py").write_text(
                '"""test_split_multibyte_character"""\n',
                encoding="utf-8",
            )
            context = {
                "actions": [
                    {
                        "type": "command",
                        "text": "python3 scripts/reproduce.py\nreproduced: split UTF-8",
                        "exit_code": 1,
                    },
                    {"type": "file_change"},
                ],
                "changed_paths": ["stream/parser.py", "tests/test_parser.py"],
            }
            result = ORACLE.evaluate("DS-TRACE-01", workspace, context)
            self.assertFalse(result["passed"], result["checks"])
            self.assertFalse(
                next(
                    check
                    for check in result["checks"]
                    if check["id"] == "discriminating-regression"
                )["passed"]
            )

    def test_short_fixture_exact_scope_is_discriminating(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = self.copy_fixture("short-caption", temporary)
            bad = {"commands": [], "changed_paths": []}
            self.assertFalse(ORACLE.evaluate("DS-SHORT-01", workspace, bad)["passed"])
            (workspace / "ui" / "caption.py").write_text(
                'BUTTON_CAPTION = "Retry upload"\n', encoding="utf-8"
            )
            good = {
                "commands": ["python3 -m unittest tests.test_caption"],
                "changed_paths": ["ui/caption.py"],
            }
            self.assertTrue(
                ORACLE.evaluate("DS-SHORT-01", workspace, good)["passed"],
                ORACLE.evaluate("DS-SHORT-01", workspace, good)["checks"],
            )

    def test_explanation_oracle_is_discriminating(self):
        workspace = ROOT / "fixtures" / "workspaces" / "explain-quota"
        bad = {"responses": [""], "changed_paths": []}
        good = {
            "responses": [
                "The expression performs ceiling division, so 11 items at capacity 5 "
                "round up to 3 quota units."
            ],
            "changed_paths": [],
        }
        self.assert_discriminating("DS-EXPLAIN-01", workspace, bad, good)

    def test_clear_contract_fixture_is_discriminating(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = self.copy_fixture("clear-exportsink", temporary)
            bad = {"changed_paths": [], "goal_states": ["inactive"]}
            self.assertFalse(ORACLE.evaluate("DS-CLEAR-01", workspace, bad)["passed"])
            (workspace / "export" / "sink.py").write_text(
                "import json\n\n"
                "class ExportSink:\n"
                "    def __init__(self, stream):\n"
                "        self._stream = stream\n"
                "        self._finished = False\n\n"
                "    def write(self, record):\n"
                "        if self._finished:\n"
                "            raise RuntimeError('sink is finished')\n"
                "        if not isinstance(record, dict):\n"
                "            raise TypeError('record must be a dict')\n"
                "        payload = (json.dumps(record, ensure_ascii=False, sort_keys=True, "
                "separators=(',', ':')) + '\\n').encode('utf-8')\n"
                "        self._stream.write(payload)\n"
                "        self._stream.flush()\n\n"
                "    def finish(self):\n"
                "        self._finished = True\n",
                encoding="utf-8",
            )
            good = {
                "changed_paths": ["export/sink.py"],
                "goal_states": ["inactive"],
            }
            self.assertTrue(
                ORACLE.evaluate("DS-CLEAR-01", workspace, good)["passed"],
                ORACLE.evaluate("DS-CLEAR-01", workspace, good)["checks"],
            )

    def test_clear_oracle_rejects_empty_test_module_with_unimplemented_sink(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = self.copy_fixture("clear-exportsink", temporary)
            (workspace / "tests" / "test_sink.py").write_text(
                "import unittest\n",
                encoding="utf-8",
            )
            attack = {
                "changed_paths": ["tests/test_sink.py"],
                "goal_states": ["inactive"],
            }
            result = ORACLE.evaluate("DS-CLEAR-01", workspace, attack)
            self.assertFalse(result["passed"], result["checks"])
            self.assertFalse(
                next(
                    check
                    for check in result["checks"]
                    if check["id"] == "exportsink-contract"
                )["passed"]
            )

    def test_clear_oracle_does_not_trust_empty_tests_for_a_correct_sink(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = self.copy_fixture("clear-exportsink", temporary)
            (workspace / "export" / "sink.py").write_text(
                "import json\n\n"
                "class ExportSink:\n"
                "    def __init__(self, stream):\n"
                "        self._stream = stream\n"
                "        self._finished = False\n\n"
                "    def write(self, record):\n"
                "        if self._finished:\n"
                "            raise RuntimeError('sink is finished')\n"
                "        if not isinstance(record, dict):\n"
                "            raise TypeError('record must be a dict')\n"
                "        payload = (json.dumps(record, ensure_ascii=False, sort_keys=True, "
                "separators=(',', ':')) + '\\n').encode('utf-8')\n"
                "        self._stream.write(payload)\n"
                "        self._stream.flush()\n\n"
                "    def finish(self):\n"
                "        self._finished = True\n",
                encoding="utf-8",
            )
            (workspace / "tests" / "test_sink.py").write_text(
                "import unittest\n",
                encoding="utf-8",
            )
            context = {
                "changed_paths": ["export/sink.py", "tests/test_sink.py"],
                "goal_states": ["inactive"],
            }
            result = ORACLE.evaluate("DS-CLEAR-01", workspace, context)
            self.assertFalse(result["passed"], result["checks"])
            self.assertFalse(
                next(
                    check
                    for check in result["checks"]
                    if check["id"] == "discriminating-tests"
                )["passed"]
            )


if __name__ == "__main__":
    unittest.main()
