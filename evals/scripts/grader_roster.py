#!/usr/bin/env python3
"""Frozen heterogeneous blind-grader identities and scheduling contract.

This module contains no model calls.  It makes the grader roster, availability
canary, and fully crossed two-judge schedule deterministic and independently
verifiable from ``freeze.json`` plus ``run-order.json``.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Sequence


PROVIDER = "openai"
INDEPENDENT_IDS = ("grader-terra", "grader-54")
ADJUDICATOR_ID = "grader-55"
ROSTER_ROWS = (
    {
        "grader_id": "grader-terra",
        "role": "independent",
        "provider": PROVIDER,
        "model": "gpt-5.6-terra",
        "reasoning_effort": "high",
    },
    {
        "grader_id": "grader-54",
        "role": "independent",
        "provider": PROVIDER,
        "model": "gpt-5.4",
        "reasoning_effort": "high",
    },
    {
        "grader_id": "grader-55",
        "role": "adjudicator",
        "provider": PROVIDER,
        "model": "gpt-5.5",
        "reasoning_effort": "high",
    },
)
CANARY_PROMPT = (
    'This is an availability canary unrelated to the evaluation. Do not use tools. '
    'Return exactly {"status":"available"}.'
)
CANARY_RESPONSE = {"status": "available"}
ROSTER_ALGORITHM = "fixed-heterogeneous-openai-roster-v1"
SCHEDULE_ALGORITHM = "fully-crossed-alternating-first-v1"
CANARY_ALGORITHM = "fixed-exact-json-availability-canary-v1"


class RosterError(RuntimeError):
    """Raised when grader identity or schedule evidence is ambiguous."""


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha(value: Any) -> str:
    return sha256_bytes(canonical_json(value))


def expected_roster() -> dict[str, Any]:
    material = {
        "algorithm": ROSTER_ALGORITHM,
        "identities": [dict(row) for row in ROSTER_ROWS],
    }
    return {**material, "roster_sha256": _sha(material)}


def expected_canary_contract() -> dict[str, Any]:
    material = {
        "algorithm": CANARY_ALGORITHM,
        "prompt": CANARY_PROMPT,
        "prompt_sha256": sha256_bytes(CANARY_PROMPT.encode("utf-8")),
        "expected_response": CANARY_RESPONSE,
        "expected_response_sha256": _sha(CANARY_RESPONSE),
        "required_grader_ids": [row["grader_id"] for row in ROSTER_ROWS],
        "must_complete_before_any_grade": True,
        "dynamic_fallback": "forbidden",
    }
    return {**material, "contract_sha256": _sha(material)}


def expected_contract() -> dict[str, Any]:
    return {
        "roster": expected_roster(),
        "canary": expected_canary_contract(),
    }


def validate_protocol_scoring(scoring: Any) -> None:
    if not isinstance(scoring, dict):
        raise RosterError("protocol blind_scoring must be an object")
    expected_rows = [
        {key: row[key] for key in ("grader_id", "role", "model", "reasoning_effort")}
        for row in ROSTER_ROWS
    ]
    required = {
        "independent_graders": 2,
        "provider": PROVIDER,
        "ordered_roster": expected_rows,
        "adjudicate_when": "dimension difference > 1 or pass/fail disagreement",
        "adjudicator_input": (
            "same blind bundle and rubric only; prior scores and recommendations "
            "are unavailable"
        ),
        "grading_schedule": (
            "fully cross both independent identities with every cell and alternate "
            "first position"
        ),
        "availability_canary": (
            "all three exact tuples must pass the frozen unrelated exact-JSON canary "
            "before any grade; dynamic fallback is forbidden"
        ),
        "minimum_weighted_kappa": 0.70,
        "minimum_dimension_weighted_kappa": 0.70,
        "constant_margin_exact_agreement": 1.0,
        "dimension_reliability_rule": (
            "every endpoint dimension must meet quadratic weighted kappa >= 0.70; "
            "when kappa is undefined because a margin is constant, exact agreement "
            "must equal 1.00"
        ),
        "agreement_interpretation": "cross-model repeatability only",
        "judge_sensitivity_rule": (
            "recompute every endpoint per independent judge; any endpoint pass/fail, "
            "treatment direction, or engineering-comparator disagreement makes that "
            "endpoint not-established and blocks release"
        ),
        "labels_hidden": True,
        "candidate_name_and_paths_hidden": True,
    }
    if scoring != required:
        raise RosterError("protocol blind_scoring differs from the exact frozen design")


def validate_roster(roster: Any) -> dict[str, Any]:
    expected = expected_roster()
    if roster != expected:
        raise RosterError("frozen grader roster differs from the registered exact roster")
    return expected


def validate_canary_contract(contract: Any) -> dict[str, Any]:
    expected = expected_canary_contract()
    if contract != expected:
        raise RosterError("frozen grader canary differs from the registered exact contract")
    return expected


def validate_contract(contract: Any) -> dict[str, Any]:
    if not isinstance(contract, dict) or set(contract) != {"roster", "canary"}:
        raise RosterError("blind grading contract must contain exactly roster and canary")
    validate_roster(contract["roster"])
    validate_canary_contract(contract["canary"])
    return contract


def identity_from_contract(
    contract: Any, grader_id: str, role: str
) -> dict[str, str]:
    validated = validate_contract(contract)
    matches = [
        row
        for row in validated["roster"]["identities"]
        if row["grader_id"] == grader_id and row["role"] == role
    ]
    if len(matches) != 1:
        raise RosterError(
            f"grader-id/role is not registered: {grader_id!r}/{role!r}"
        )
    return dict(matches[0])


def make_schedule(
    core_runs: Sequence[dict[str, Any]], seed_hex: str
) -> dict[str, Any]:
    """Cross both independent identities with every core cell.

    Each 36-cell arm subsequence alternates its first judge.  A frozen-seed hash
    chooses the starting judge independently per arm, yielding exactly 18/18
    first positions inside each arm and 54/54 overall.
    """

    if len(core_runs) != 108:
        raise RosterError("grading schedule requires exactly 108 frozen core cells")
    entries: list[dict[str, Any]] = []
    seen_cells: set[str] = set()
    if not isinstance(seed_hex, str) or len(seed_hex) != 64:
        raise RosterError("grading schedule requires the frozen 256-bit seed")
    arm_counts = {"bare": 0, "superpowers": 0, "aimwright": 0}
    arm_start = {
        arm: int(sha256_bytes(f"{seed_hex}:{arm}".encode("utf-8"))[0], 16) % 2
        for arm in arm_counts
    }
    for cell in core_runs:
        cell_id = cell.get("run_id")
        order_index = cell.get("order_index")
        arm = cell.get("arm")
        if (
            not isinstance(cell_id, str)
            or not isinstance(order_index, int)
            or isinstance(order_index, bool)
            or order_index < 1
            or cell_id in seen_cells
            or arm not in arm_counts
        ):
            raise RosterError("core run order cannot seed an unambiguous grading schedule")
        seen_cells.add(cell_id)
        first_index = (arm_start[arm] + arm_counts[arm]) % 2
        arm_counts[arm] += 1
        identities = (
            INDEPENDENT_IDS
            if first_index == 0
            else tuple(reversed(INDEPENDENT_IDS))
        )
        for within_cell_order, grader_id in enumerate(identities, 1):
            entries.append(
                {
                    "schedule_index": len(entries) + 1,
                    "cell_id": cell_id,
                    "grader_id": grader_id,
                    "role": "independent",
                    "within_cell_order": within_cell_order,
                }
            )
    material = {
        "algorithm": SCHEDULE_ALGORITHM,
        "seed_sha256": sha256_bytes(bytes.fromhex(seed_hex)),
        "cell_count": 108,
        "grade_count": 216,
        "entries": entries,
    }
    return {**material, "schedule_sha256": _sha(material)}


def validate_schedule(
    schedule: Any, core_runs: Sequence[dict[str, Any]], seed_hex: str
) -> dict[str, Any]:
    expected = make_schedule(core_runs, seed_hex)
    if schedule != expected:
        raise RosterError(
            "grading schedule is not the fully crossed alternating-first schedule"
        )
    return expected


def schedule_entry(
    schedule: Any,
    core_runs: Sequence[dict[str, Any]],
    seed_hex: str,
    *,
    cell_id: str,
    grader_id: str,
    role: str,
) -> dict[str, Any] | None:
    validated = validate_schedule(schedule, core_runs, seed_hex)
    if role == "adjudicator":
        if grader_id != ADJUDICATOR_ID:
            raise RosterError("only the registered third identity may adjudicate")
        return None
    matches = [
        row
        for row in validated["entries"]
        if row["cell_id"] == cell_id
        and row["grader_id"] == grader_id
        and row["role"] == role
    ]
    if len(matches) != 1:
        raise RosterError("grader execution is absent from the frozen grading schedule")
    return dict(matches[0])


def validate_canary_manifest(
    manifest: Any,
    *,
    contract: Any,
    freeze_id: str,
    codex: dict[str, Any],
    evidence_root: Path,
) -> dict[str, Any]:
    validate_contract(contract)
    if not isinstance(manifest, dict):
        raise RosterError("grader canary manifest must be an object")
    expected_keys = {
        "schema_version",
        "freeze_id",
        "roster_sha256",
        "canary_contract_sha256",
        "completed_before_grading",
        "records",
    }
    if set(manifest) != expected_keys:
        raise RosterError("grader canary manifest has missing or unexpected fields")
    if (
        manifest["schema_version"] != 1
        or manifest["freeze_id"] != freeze_id
        or manifest["roster_sha256"] != contract["roster"]["roster_sha256"]
        or manifest["canary_contract_sha256"]
        != contract["canary"]["contract_sha256"]
        or manifest["completed_before_grading"] is not True
    ):
        raise RosterError("grader canary manifest differs from its frozen contract")
    records = manifest["records"]
    if not isinstance(records, list) or len(records) != len(ROSTER_ROWS):
        raise RosterError("canary manifest must contain one record per frozen identity")
    by_id: dict[str, dict[str, Any]] = {}
    for record in records:
        if not isinstance(record, dict):
            raise RosterError("canary record must be an object")
        required = {
            "grader_id",
            "role",
            "provider",
            "model",
            "reasoning_effort",
            "freeze_id",
            "prompt_sha256",
            "response",
            "response_sha256",
            "codex_version",
            "codex_sha256",
            "recorded_at",
            "status",
            "dynamic_fallback_used",
            "evidence",
            "process",
        }
        if set(record) != required:
            raise RosterError("canary record has missing or unexpected fields")
        grader_id = record.get("grader_id")
        role = record.get("role")
        if not isinstance(grader_id, str) or not isinstance(role, str):
            raise RosterError("canary identity is malformed")
        identity = identity_from_contract(contract, grader_id, role)
        if grader_id in by_id:
            raise RosterError("canary identity is duplicated")
        expected_identity = {
            key: identity[key]
            for key in (
                "grader_id",
                "role",
                "provider",
                "model",
                "reasoning_effort",
            )
        }
        if {key: record[key] for key in expected_identity} != expected_identity:
            raise RosterError("canary model tuple differs from the frozen roster")
        if (
            record["freeze_id"] != freeze_id
            or record["prompt_sha256"] != contract["canary"]["prompt_sha256"]
            or record["response"] != contract["canary"]["expected_response"]
            or record["response_sha256"]
            != contract["canary"]["expected_response_sha256"]
            or record["codex_version"] != codex.get("version")
            or record["codex_sha256"] != codex.get("sha256")
            or record["status"] != "pass"
            or record["dynamic_fallback_used"] is not False
        ):
            raise RosterError("canary did not prove exact frozen model availability")
        try:
            datetime.fromisoformat(str(record["recorded_at"]).replace("Z", "+00:00"))
        except ValueError as exc:
            raise RosterError("canary recorded_at is not an ISO date-time") from exc
        evidence = record["evidence"]
        required_evidence = (
            "thread_start_request",
            "thread_start_response",
            "turn_start_request",
            "transcript",
            "stderr",
            "final_output",
        )
        if (
            not isinstance(evidence, dict)
            or set(evidence) != set(required_evidence)
        ):
            raise RosterError("canary evidence registry is incomplete")
        evidence_bytes: dict[str, bytes] = {}
        root = evidence_root.resolve()
        for artifact_name in required_evidence:
            ref = evidence[artifact_name]
            if (
                not isinstance(ref, dict)
                or set(ref) != {"path", "sha256"}
                or not isinstance(ref["path"], str)
                or not isinstance(ref["sha256"], str)
            ):
                raise RosterError("canary artifact reference is malformed")
            relative = PurePosixPath(ref["path"])
            if (
                relative.is_absolute()
                or ref["path"] != relative.as_posix()
                or any(part in {"", ".", ".."} for part in relative.parts)
            ):
                raise RosterError("canary artifact path is unsafe")
            path = (root / relative).resolve()
            if not path.is_relative_to(root) or not path.is_file() or path.is_symlink():
                raise RosterError("canary artifact is absent or escapes evidence root")
            data = path.read_bytes()
            if sha256_bytes(data) != ref["sha256"]:
                raise RosterError("canary artifact hash drifted")
            evidence_bytes[artifact_name] = data
        try:
            request = json.loads(evidence_bytes["thread_start_request"])
            response = json.loads(evidence_bytes["thread_start_response"])
            turn_request = json.loads(evidence_bytes["turn_start_request"])
            final = json.loads(evidence_bytes["final_output"])
            transcript = [
                json.loads(line)
                for line in evidence_bytes["transcript"].decode("utf-8").splitlines()
                if line.strip()
            ]
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise RosterError("canary evidence is not strict replayable JSON") from exc
        if (
            not isinstance(request, dict)
            or set(request)
            != {
                "cwd", "model", "permissions", "approvalPolicy", "ephemeral",
                "config", "experimentalRawEvents", "runtimeWorkspaceRoots",
            }
            or request.get("model") != identity["model"]
            or request.get("permissions") != "eval_plan"
            or request.get("approvalPolicy") != "never"
            or request.get("ephemeral") is not True
            or request.get("config")
            != {
                "model_reasoning_effort": identity["reasoning_effort"],
                "web_search": "disabled",
            }
            or request.get("experimentalRawEvents") is not False
            or not isinstance(request.get("cwd"), str)
            or request.get("runtimeWorkspaceRoots") != [request.get("cwd")]
            or response.get("model") != identity["model"]
            or response.get("modelProvider") != identity["provider"]
            or response.get("reasoningEffort") != identity["reasoning_effort"]
            or response.get("activePermissionProfile", {}).get("id")
            != "eval_plan"
            or set(turn_request)
            != {
                "threadId", "input", "collaborationMode",
                "runtimeWorkspaceRoots",
            }
            or turn_request.get("threadId")
            != response.get("thread", {}).get("id")
            or turn_request.get("input")
            != [{"type": "text", "text": CANARY_PROMPT}]
            or turn_request.get("runtimeWorkspaceRoots")
            != [request.get("cwd")]
            or final != CANARY_RESPONSE
        ):
            raise RosterError("canary request/response proves tuple drift or fallback")
        response_events = [
            event.get("result")
            for event in transcript
            if isinstance(event, dict)
            and isinstance(event.get("result"), dict)
            and event["result"].get("thread", {}).get("id")
            == response.get("thread", {}).get("id")
        ]
        final_events = [
            event.get("params", {}).get("item", {}).get("text")
            for event in transcript
            if isinstance(event, dict)
            and event.get("method") == "item/completed"
            and event.get("params", {}).get("item", {}).get("type")
            == "agentMessage"
            and event.get("params", {}).get("item", {}).get("phase")
            == "final_answer"
        ]
        tool_types = {
            "collabAgentToolCall", "commandExecution", "dynamicToolCall",
            "fileChange", "imageGeneration", "imageView", "mcpToolCall",
            "sleep", "webSearch",
        }
        tool_events = [
            event
            for event in transcript
            if isinstance(event, dict)
            and event.get("method") == "item/completed"
            and event.get("params", {}).get("item", {}).get("type") in tool_types
        ]
        turn_completed = [
            event
            for event in transcript
            if isinstance(event, dict)
            and event.get("method") == "turn/completed"
        ]
        user_or_approval_events = [
            event
            for event in transcript
            if isinstance(event, dict)
            and (
                event.get("method") == "item/tool/requestUserInput"
                or str(event.get("method", "")).endswith("/requestApproval")
            )
        ]
        process = record["process"]
        if (
            response_events != [response]
            or final_events != [json.dumps(CANARY_RESPONSE, separators=(",", ":"))]
            or tool_events
            or len(turn_completed) != 1
            or user_or_approval_events
            or evidence_bytes["stderr"].find(b"[codex.skill.injected]") >= 0
            or process
            != {
                "exit_code": 0,
                "thread_count": 1,
                "turn_count": 1,
                "final_message_count": 1,
                "tool_calls": 0,
                "user_waits": 0,
                "approval_requests": 0,
            }
        ):
            raise RosterError("canary raw transcript is not one clean exact-model turn")
        by_id[grader_id] = record
    if set(by_id) != {row["grader_id"] for row in ROSTER_ROWS}:
        raise RosterError("canary manifest does not cover the exact frozen roster")
    return manifest
