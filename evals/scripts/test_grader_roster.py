#!/usr/bin/env python3
"""Tests for the frozen heterogeneous blind-grader contract."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

import grader_roster as roster


def core_runs() -> list[dict[str, object]]:
    return [
        {
            "run_id": f"core-{index:03d}",
            "order_index": index,
            "arm": ("bare", "superpowers", "aimwright")[(index - 1) % 3],
        }
        for index in range(1, 109)
    ]


class GraderRosterTests(unittest.TestCase):
    def test_exact_roster_and_hash_are_closed(self) -> None:
        contract = roster.expected_contract()
        roster.validate_contract(contract)
        self.assertEqual(
            [
                (row["grader_id"], row["role"], row["provider"], row["model"], row["reasoning_effort"])
                for row in contract["roster"]["identities"]
            ],
            [
                ("grader-terra", "independent", "openai", "gpt-5.6-terra", "high"),
                ("grader-54", "independent", "openai", "gpt-5.4", "high"),
                ("grader-55", "adjudicator", "openai", "gpt-5.5", "high"),
            ],
        )
        forged = copy.deepcopy(contract)
        forged["roster"]["identities"][0]["model"] = "gpt-5.6-sol"
        with self.assertRaisesRegex(roster.RosterError, "exact roster"):
            roster.validate_contract(forged)

    def test_schedule_fully_crosses_and_alternates_first_position(self) -> None:
        seed = "01" * 32
        schedule = roster.make_schedule(core_runs(), seed)
        roster.validate_schedule(schedule, core_runs(), seed)
        self.assertEqual(216, len(schedule["entries"]))
        first = [row for row in schedule["entries"] if row["within_cell_order"] == 1]
        self.assertEqual(54, sum(row["grader_id"] == "grader-terra" for row in first))
        self.assertEqual(54, sum(row["grader_id"] == "grader-54" for row in first))
        arm_by_cell = {row["run_id"]: row["arm"] for row in core_runs()}
        for arm in ("bare", "superpowers", "aimwright"):
            arm_first = [row for row in first if arm_by_cell[row["cell_id"]] == arm]
            self.assertEqual(18, sum(row["grader_id"] == "grader-terra" for row in arm_first))
            self.assertEqual(18, sum(row["grader_id"] == "grader-54" for row in arm_first))
        for index in range(0, 216, 2):
            pair = schedule["entries"][index:index + 2]
            self.assertEqual(1, len({row["cell_id"] for row in pair}))
            self.assertEqual({"grader-terra", "grader-54"}, {row["grader_id"] for row in pair})

    def test_schedule_rejects_missing_or_reordered_grade(self) -> None:
        seed = "01" * 32
        schedule = roster.make_schedule(core_runs(), seed)
        forged = copy.deepcopy(schedule)
        forged["entries"][0], forged["entries"][1] = forged["entries"][1], forged["entries"][0]
        with self.assertRaisesRegex(roster.RosterError, "fully crossed"):
            roster.validate_schedule(forged, core_runs(), seed)

    def test_canary_is_fail_closed_for_missing_tuple_or_fallback(self) -> None:
        contract = roster.expected_contract()
        codex = {"version": "1.2.3", "sha256": "a" * 64}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            records = []
            for index, identity in enumerate(contract["roster"]["identities"]):
                thread_id = f"thread-{index}"
                request = {
                    "cwd": "/__aimwright_eval__/grader-canary/workspace",
                    "model": identity["model"],
                    "permissions": "eval_plan",
                    "approvalPolicy": "never",
                    "ephemeral": True,
                    "config": {
                        "model_reasoning_effort": "high",
                        "web_search": "disabled",
                    },
                    "experimentalRawEvents": False,
                    "runtimeWorkspaceRoots": [
                        "/__aimwright_eval__/grader-canary/workspace"
                    ],
                }
                response = {
                    "thread": {"id": thread_id},
                    "model": identity["model"],
                    "modelProvider": "openai",
                    "reasoningEffort": "high",
                    "activePermissionProfile": {"id": "eval_plan"},
                }
                turn = {
                    "threadId": thread_id,
                    "input": [{"type": "text", "text": roster.CANARY_PROMPT}],
                    "collaborationMode": {"mode": "plan"},
                    "runtimeWorkspaceRoots": [
                        "/__aimwright_eval__/grader-canary/workspace"
                    ],
                }
                final_text = '{"status":"available"}'
                transcript = [
                    {"id": 2, "result": response},
                    {"method": "item/completed", "params": {"item": {
                        "type": "agentMessage", "phase": "final_answer",
                        "text": final_text,
                    }}},
                    {"method": "turn/completed", "params": {"turn": {"id": "t"}}},
                ]
                payloads = {
                    "thread_start_request": json.dumps(request).encode(),
                    "thread_start_response": json.dumps(response).encode(),
                    "turn_start_request": json.dumps(turn).encode(),
                    "transcript": b"".join(
                        json.dumps(item).encode() + b"\n" for item in transcript
                    ),
                    "stderr": b"",
                    "final_output": json.dumps(
                        roster.CANARY_RESPONSE, separators=(",", ":")
                    ).encode(),
                }
                evidence = {}
                for name, data in payloads.items():
                    path = root / f"{index}-{name}"
                    path.write_bytes(data)
                    evidence[name] = {
                        "path": path.relative_to(root).as_posix(),
                        "sha256": roster.sha256_bytes(data),
                    }
                records.append({
                    **identity,
                    "freeze_id": "b" * 64,
                    "prompt_sha256": contract["canary"]["prompt_sha256"],
                    "response": contract["canary"]["expected_response"],
                    "response_sha256": contract["canary"]["expected_response_sha256"],
                    "codex_version": codex["version"],
                    "codex_sha256": codex["sha256"],
                    "recorded_at": "2026-07-23T00:00:00Z",
                    "status": "pass",
                    "dynamic_fallback_used": False,
                    "evidence": evidence,
                    "process": {
                        "exit_code": 0, "thread_count": 1, "turn_count": 1,
                        "final_message_count": 1, "tool_calls": 0,
                        "user_waits": 0, "approval_requests": 0,
                    },
                })
            manifest = {
                "schema_version": 1,
                "freeze_id": "b" * 64,
                "roster_sha256": contract["roster"]["roster_sha256"],
                "canary_contract_sha256": contract["canary"]["contract_sha256"],
                "completed_before_grading": True,
                "records": records,
            }
            roster.validate_canary_manifest(
                manifest, contract=contract, freeze_id="b" * 64,
                codex=codex, evidence_root=root,
            )
            forged = copy.deepcopy(manifest)
            forged["records"][0]["dynamic_fallback_used"] = True
            with self.assertRaisesRegex(roster.RosterError, "availability"):
                roster.validate_canary_manifest(
                    forged, contract=contract, freeze_id="b" * 64,
                    codex=codex, evidence_root=root,
                )
            forged = copy.deepcopy(manifest)
            forged["records"][0]["evidence"]["thread_start_response"]["sha256"] = "0" * 64
            with self.assertRaisesRegex(roster.RosterError, "hash"):
                roster.validate_canary_manifest(
                    forged, contract=contract, freeze_id="b" * 64,
                    codex=codex, evidence_root=root,
                )


if __name__ == "__main__":
    unittest.main()
