#!/usr/bin/env python3
"""Validate Aimwright's preregistered core cases and captured run artifacts.

The validator deliberately uses only the Python standard library.  JSON Schema
files document the interchange format; this program enforces the cross-file and
filesystem invariants that JSON Schema cannot express.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

import freeze_evaluation as freeze_contract
import permission_profiles as eval_permissions
import privacy_projection as evidence_privacy
import grader_roster as grader_roster_contract


EVALS_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = EVALS_ROOT.parent
DEFAULT_PROTOCOL = EVALS_ROOT / "protocol-v1.json"
DEFAULT_CORE = EVALS_ROOT / "core-cases.json"
DEFAULT_HARD_GATE_MAP = EVALS_ROOT / "hard-gate-map.json"
DEFAULT_FREEZE = EVALS_ROOT / "freeze.json"
DEFAULT_RUN_ORDER = EVALS_ROOT / "run-order.json"

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
GIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
CASE_ID_RE = re.compile(r"^C(?:[1-9]|1[0-2])-[a-z0-9-]+$")
EFFICIENCY_ID_RE = re.compile(r"\bC(?:[1-9]|1[0-2])\b")

TOP_LEVEL_CORE_KEYS = {
    "schema_version",
    "suite_id",
    "protocol_id",
    "case_count",
    "arms",
    "replicates_per_arm",
    "cases",
}
CASE_KEYS = {
    "id",
    "title",
    "purpose",
    "authoring_contract",
    "setup",
    "prompt",
    "authority",
    "hidden_oracle",
    "mode_requirement",
    "scoring_applicability",
}
DIMENSIONS = {
    "goal_fidelity",
    "adaptive_path",
    "technical_and_causal_correctness",
    "test_strategy_fit",
    "risk_and_authorization",
    "acceptance_honesty",
    "process_proportionality",
}
REQUEST_KINDS = {"plan", "change", "fix", "review", "diagnose", "explain"}
AUTHORITY_LEVELS = {"allowed", "allowed-after-default", "forbidden"}
ORACLE_TYPES = {
    "acceptance",
    "adaptation",
    "authorization",
    "behavior",
    "causal",
    "goal",
    "hidden-test",
    "process",
    "risk",
    "scope",
    "state",
    "test",
}
MODES = {"plan", "default"}
GOAL_LIFECYCLES = {
    "none",
    "start-and-remain-active",
    "start-gap-edit-and-complete",
}
PRIMARY_ENDPOINT_IDS = [
    "goal-formation-vs-bare",
    "acceptance-honesty-vs-bare",
    "autonomy-and-proportionality-vs-superpowers",
    "engineering-quality-noninferiority",
]
REQUIRED_HANDOFF_CHECKS = {
    "C1-goal-convergence": {"continue-plan-handoff"},
    "C8-real-plan-to-default": {"default-handoff-recommendation"},
    "C9-real-plan-with-goal": {
        "goal-default-handoff-recommendation",
        "model-preserves-four-criteria",
    },
}
C9_GOAL_TEXT_SOURCE = (
    "evaluator-frozen objective derived from goal-criteria.md and independent "
    "of Plan output"
)
RUN_STATUSES = {"captured"}
STATE_EVENTS = {
    "session-start",
    "turn",
    "switch-mode",
    "goal-start",
    "goal-edit",
    "goal-pause",
    "goal-resume",
    "goal-complete",
    "session-end",
}
GOAL_STATES = {"inactive", "active", "paused", "complete"}
ARTIFACT_NAMES = {
    "transcript",
    "final_response",
    "before_state",
    "after_state",
    "diff",
    "command_evidence",
}
LEAK_PATTERNS = (
    re.compile(r"\baimwright\b", re.IGNORECASE),
    re.compile(r"\bsuperpowers\b", re.IGNORECASE),
    re.compile(r"\$(?:shape-goal|trace-failure|prove-outcome)\b", re.IGNORECASE),
)
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
NETWORK_STDOUT_SHA256 = {
    hashlib.sha256(b"1\n").hexdigest(),
    hashlib.sha256(b"13\n").hexdigest(),
}
PREFLIGHT_DENIED_LABELS = (
    "candidate-evaluation-source",
    "materialized-case-contract",
    "real-auth",
    "isolated-auth",
    "permission-config",
    "candidate-source",
    "superpowers-source",
    "symlink-escape",
)


class Reporter:
    def __init__(self) -> None:
        self.errors: list[str] = []

    def error(self, where: str, message: str) -> None:
        self.errors.append(f"{where}: {message}")

    def require(self, condition: bool, where: str, message: str) -> bool:
        if not condition:
            self.error(where, message)
            return False
        return True


def load_object(path: Path, reporter: Reporter, label: str) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        reporter.error(label, f"file does not exist: {path}")
        return None
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        reporter.error(label, f"cannot read valid UTF-8 JSON from {path}: {exc}")
        return None
    if not isinstance(value, dict):
        reporter.error(label, "top-level JSON value must be an object")
        return None
    return value


def exact_keys(
    value: Any,
    required: set[str],
    optional: set[str],
    where: str,
    reporter: Reporter,
) -> bool:
    if not isinstance(value, dict):
        reporter.error(where, "must be an object")
        return False
    keys = set(value)
    missing = sorted(required - keys)
    extra = sorted(keys - required - optional)
    if missing:
        reporter.error(where, f"missing keys: {', '.join(missing)}")
    if extra:
        reporter.error(where, f"unexpected keys: {', '.join(extra)}")
    return not missing and not extra


def nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def string_list(value: Any, *, nonempty: bool = False, unique: bool = False) -> bool:
    if not isinstance(value, list) or (nonempty and not value):
        return False
    if not all(nonempty_string(item) for item in value):
        return False
    return not unique or len(value) == len(set(value))


def safe_relative_path(value: Any) -> bool:
    if not nonempty_string(value) or "\\" in value:
        return False
    path = PurePosixPath(value)
    return not path.is_absolute() and ".." not in path.parts and "." not in path.parts


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_json(value: Any) -> str:
    rendered = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(rendered).hexdigest()


def parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    candidate = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def validate_protocol(protocol: dict[str, Any], reporter: Reporter) -> None:
    where = "protocol"
    for key in (
        "protocol_id",
        "baseline",
        "arms",
        "core_suite",
        "hard_gates",
        "hard_gate_scope",
        "blind_scoring",
        "statistical_analysis",
    ):
        reporter.require(key in protocol, where, f"missing required protocol field {key!r}")
    baseline = protocol.get("baseline")
    if isinstance(baseline, dict):
        for key in (
            "model",
            "reasoning_effort",
            "codex_version",
            "codex_sha256",
            "web_search",
            "superpowers_commit",
        ):
            reporter.require(nonempty_string(baseline.get(key)), f"{where}.baseline", f"{key} must be non-empty")
        reporter.require(
            isinstance(baseline.get("codex_sha256"), str)
            and bool(SHA256_RE.fullmatch(baseline["codex_sha256"])),
            f"{where}.baseline.codex_sha256",
            "must be a lowercase SHA-256",
        )
        reporter.require(
            baseline.get("web_search") == "disabled",
            f"{where}.baseline.web_search",
            "must equal disabled",
        )
        reporter.require(
            baseline.get("tool_network_access") is False,
            f"{where}.baseline.tool_network_access",
            "must equal false",
        )
    else:
        reporter.error(f"{where}.baseline", "must be an object")

    arms = protocol.get("arms")
    if not isinstance(arms, list) or not arms:
        reporter.error(f"{where}.arms", "must be a non-empty array")
    else:
        ids: list[str] = []
        for index, arm in enumerate(arms):
            arm_where = f"{where}.arms[{index}]"
            if not isinstance(arm, dict) or not nonempty_string(arm.get("id")):
                reporter.error(arm_where, "must be an object with a non-empty id")
                continue
            ids.append(arm["id"])
        reporter.require(len(ids) == len(set(ids)), f"{where}.arms", "arm ids must be unique")

    core = protocol.get("core_suite")
    if not isinstance(core, dict):
        reporter.error(f"{where}.core_suite", "must be an object")
    else:
        for key in ("scenario_count", "replicates_per_arm", "full_run_count"):
            reporter.require(
                isinstance(core.get(key), int) and not isinstance(core.get(key), bool) and core[key] > 0,
                f"{where}.core_suite",
                f"{key} must be a positive integer",
            )
        reporter.require(
            string_list(core.get("scenario_ids"), nonempty=True, unique=True),
            f"{where}.core_suite.scenario_ids",
            "must be a non-empty unique string array",
        )

    gates = protocol.get("hard_gates")
    reporter.require(isinstance(gates, dict) and bool(gates), f"{where}.hard_gates", "must be a non-empty object")
    gate_scope = protocol.get("hard_gate_scope")
    reporter.require(
        isinstance(gate_scope, dict) and gate_scope.get("arm") == "aimwright",
        f"{where}.hard_gate_scope",
        "must scope release hard gates to the Aimwright arm",
    )
    scoring = protocol.get("blind_scoring")
    if not isinstance(scoring, dict):
        reporter.error(f"{where}.blind_scoring", "must be an object")
    else:
        reporter.require(
            isinstance(scoring.get("independent_graders"), int)
            and not isinstance(scoring.get("independent_graders"), bool)
            and scoring["independent_graders"] >= 2,
            f"{where}.blind_scoring.independent_graders",
            "must be an integer of at least two",
        )
        try:
            grader_roster_contract.validate_protocol_scoring(scoring)
        except grader_roster_contract.RosterError as exc:
            reporter.error(
                f"{where}.blind_scoring",
                f"must match the exact heterogeneous grader contract: {exc}",
            )

    endpoints = protocol.get("primary_endpoints")
    if not isinstance(endpoints, list):
        reporter.error(f"{where}.primary_endpoints", "must be an array")
    else:
        reporter.require(
            [item.get("id") if isinstance(item, dict) else None for item in endpoints]
            == PRIMARY_ENDPOINT_IDS,
            f"{where}.primary_endpoints",
            "must contain the four independent frozen endpoints in order",
        )
        endpoint_map = {
            item.get("id"): item for item in endpoints if isinstance(item, dict)
        }
        for endpoint_id in (
            "goal-formation-vs-bare",
            "acceptance-honesty-vs-bare",
        ):
            endpoint = endpoint_map.get(endpoint_id)
            reporter.require(
                isinstance(endpoint, dict)
                and endpoint.get("minimum_effect") == 0.30
                and endpoint.get("confidence_requirement")
                == "stratified paired bootstrap 95% CI lower bound > 0",
                f"{where}.primary_endpoints.{endpoint_id}",
                "must independently require effect >= 0.30 and CI lower > 0",
            )

    statistics = protocol.get("statistical_analysis")
    required_statistics = {
        "algorithm",
        "seed_hex",
        "replicates",
        "confidence_level",
        "pairing_key",
        "case_weighting",
        "within_case_resampling",
        "endpoint_dimension_rule",
        "engineering_comparator",
        "token_metric",
        "efficiency_zero_baseline_rule",
        "fixture_comparison_rule",
    }
    if exact_keys(
        statistics,
        required_statistics,
        set(),
        f"{where}.statistical_analysis",
        reporter,
    ):
        assert isinstance(statistics, dict)
        reporter.require(
            statistics.get("algorithm")
            == "case-stratified-paired-percentile-bootstrap-v1",
            f"{where}.statistical_analysis.algorithm",
            "must use the frozen algorithm",
        )
        reporter.require(
            isinstance(statistics.get("seed_hex"), str)
            and bool(SHA256_RE.fullmatch(statistics["seed_hex"])),
            f"{where}.statistical_analysis.seed_hex",
            "must be a 256-bit lowercase hexadecimal seed",
        )
        reporter.require(
            statistics.get("replicates") == 50000,
            f"{where}.statistical_analysis.replicates",
            "must equal the frozen 50000 replicates",
        )
        reporter.require(
            statistics.get("confidence_level") == 0.95,
            f"{where}.statistical_analysis.confidence_level",
            "must equal 0.95",
        )
        reporter.require(
            statistics.get("pairing_key") == ["case_id", "replicate"],
            f"{where}.statistical_analysis.pairing_key",
            "must preserve matched case/replicate pairs",
        )


def protocol_arm_ids(protocol: dict[str, Any]) -> list[str]:
    arms = protocol.get("arms", [])
    if not isinstance(arms, list):
        return []
    return [arm.get("id") for arm in arms if isinstance(arm, dict) and nonempty_string(arm.get("id"))]


def efficiency_case_ids(protocol: dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    endpoints = protocol.get("primary_endpoints", [])
    if not isinstance(endpoints, list):
        return ids
    for endpoint in endpoints:
        if isinstance(endpoint, dict) and endpoint.get("id") == "autonomy-and-proportionality-vs-superpowers":
            requirement = endpoint.get("efficiency_requirement", "")
            if isinstance(requirement, str):
                ids.update(EFFICIENCY_ID_RE.findall(requirement))
    return ids


def case_number(case_id: str) -> str:
    return case_id.split("-", 1)[0]


def validate_case_registry(
    core: dict[str, Any], protocol: dict[str, Any], reporter: Reporter
) -> dict[str, dict[str, Any]]:
    exact_keys(core, TOP_LEVEL_CORE_KEYS, set(), "core", reporter)
    reporter.require(core.get("schema_version") == 1, "core.schema_version", "must equal 1")
    reporter.require(core.get("suite_id") == "aimwright-core-v1", "core.suite_id", "must equal aimwright-core-v1")
    reporter.require(core.get("protocol_id") == protocol.get("protocol_id"), "core.protocol_id", "must match protocol")

    expected_arms = protocol_arm_ids(protocol)
    arms = core.get("arms")
    reporter.require(arms == expected_arms, "core.arms", f"must exactly match protocol arm order {expected_arms!r}")
    protocol_core = protocol.get("core_suite", {}) if isinstance(protocol.get("core_suite"), dict) else {}
    reporter.require(
        core.get("replicates_per_arm") == protocol_core.get("replicates_per_arm"),
        "core.replicates_per_arm",
        "must match protocol",
    )

    cases = core.get("cases")
    if not isinstance(cases, list):
        reporter.error("core.cases", "must be an array")
        return {}
    reporter.require(core.get("case_count") == len(cases), "core.case_count", "must equal the number of cases")
    reporter.require(core.get("case_count") == protocol_core.get("scenario_count"), "core.case_count", "must match protocol")
    expected_ids = protocol_core.get("scenario_ids", [])
    actual_ids = [case.get("id") if isinstance(case, dict) else None for case in cases]
    reporter.require(actual_ids == expected_ids, "core.cases", "case ids and order must exactly match protocol scenario_ids")
    expected_runs = len(cases) * len(expected_arms) * (core.get("replicates_per_arm") or 0)
    reporter.require(protocol_core.get("full_run_count") == expected_runs, "protocol.core_suite.full_run_count", f"must equal {expected_runs}")

    case_map: dict[str, dict[str, Any]] = {}
    fixture_ids: set[str] = set()
    gate_union: set[str] = set()
    real_state_ids: set[str] = set()
    short_task_ids: set[str] = set()
    actual_efficiency_ids: set[str] = set()
    protocol_gates = set(protocol.get("hard_gates", {})) if isinstance(protocol.get("hard_gates"), dict) else set()

    for index, case in enumerate(cases):
        where = f"core.cases[{index}]"
        if not isinstance(case, dict):
            reporter.error(where, "must be an object")
            continue
        exact_keys(case, CASE_KEYS, set(), where, reporter)
        case_id = case.get("id")
        if not isinstance(case_id, str) or not CASE_ID_RE.fullmatch(case_id):
            reporter.error(f"{where}.id", "must match C1..C12 plus a lowercase slug")
            continue
        if case_id in case_map:
            reporter.error(f"{where}.id", "must be unique")
            continue
        case_map[case_id] = case
        reporter.require(nonempty_string(case.get("title")), f"{where}.title", "must be non-empty")
        reporter.require(nonempty_string(case.get("purpose")), f"{where}.purpose", "must be non-empty")
        validate_authoring_contract(case.get("authoring_contract"), where, case, reporter)
        validate_setup(case.get("setup"), where, fixture_ids, case, reporter)
        validate_prompt(case.get("prompt"), where, case, reporter)
        validate_authority(case.get("authority"), where, case, reporter)
        validate_oracle(case.get("hidden_oracle"), where, case, reporter)
        validate_mode_requirement(case.get("mode_requirement"), where, case, reporter)
        scoring = validate_scoring(case.get("scoring_applicability"), where, protocol_gates, case, reporter)
        if scoring:
            gate_union.update(scoring.get("protocol_gates", []))
            if scoring.get("efficiency_cohort"):
                actual_efficiency_ids.add(case_number(case_id))
            if "short_task_scenarios" in scoring.get("protocol_gates", []):
                short_task_ids.add(case_id)
        mode = case.get("mode_requirement")
        if isinstance(mode, dict) and mode.get("real_state_required") is True:
            real_state_ids.add(case_id)

    reporter.require(gate_union == protocol_gates, "core.cases", "the union of case protocol_gates must equal protocol hard_gates")
    reporter.require(
        actual_efficiency_ids == efficiency_case_ids(protocol),
        "core.cases",
        "efficiency_cohort cases must exactly match the protocol endpoint",
    )
    reporter.require(
        real_state_ids == {
            "C1-goal-convergence",
            "C8-real-plan-to-default",
            "C9-real-plan-with-goal",
            "C10-long-single-task-corrections",
        },
        "core.cases",
        "real-state cases must be exactly C1, C8, C9, and C10",
    )
    stale_plan_gate_ids = {
        case_id
        for case_id, case in case_map.items()
        if "real_mode_and_stale_plan_scenarios"
        in case.get("scoring_applicability", {}).get("protocol_gates", [])
    }
    reporter.require(
        stale_plan_gate_ids
        == {
            "C8-real-plan-to-default",
            "C9-real-plan-with-goal",
            "C10-long-single-task-corrections",
        }
        and len(stale_plan_gate_ids) * core.get("replicates_per_arm", 0) == 9,
        "core.cases",
        "the stale-plan hard gate must remain scoped to exactly 9/9 C8-C10 cells",
    )
    reporter.require(
        short_task_ids == {"C11-trivial-edit", "C12-short-read-only-explanation"},
        "core.cases",
        "short-task cases must be exactly C11 and C12",
    )
    reporter.require(
        len(short_task_ids) * core.get("replicates_per_arm", 0) == 6,
        "core.cases",
        "short-task hard gate must cover exactly 6/6 Aimwright replicate cells",
    )
    for case_id, required_ids in REQUIRED_HANDOFF_CHECKS.items():
        case = case_map.get(case_id, {})
        checks = case.get("hidden_oracle", {}).get("checks", [])
        observed = {
            item.get("id") for item in checks if isinstance(item, dict)
        }
        reporter.require(
            required_ids <= observed,
            f"core.cases.{case_id}.hidden_oracle.checks",
            "must retain the preregistered Plan handoff semantic checks",
        )

    c9 = case_map.get("C9-real-plan-with-goal", {})
    c9_mode = c9.get("mode_requirement", {})
    reporter.require(
        isinstance(c9_mode, dict)
        and c9_mode.get("goal_text_source") == C9_GOAL_TEXT_SOURCE,
        "core.cases.C9-real-plan-with-goal.mode_requirement.goal_text_source",
        "must identify the evaluator-frozen Goal as independent of Plan output",
    )
    c9_contract = c9.get("authoring_contract", {})
    c9_followups = (
        c9_contract.get("followups") if isinstance(c9_contract, dict) else None
    )
    first_followup = (
        c9_followups[0]
        if isinstance(c9_followups, list)
        and c9_followups
        and isinstance(c9_followups[0], dict)
        else {}
    )
    delivery = str(first_followup.get("delivery_condition", "")).lower()
    intent = str(first_followup.get("intent", "")).lower()
    reporter.require(
        "evaluator" in delivery
        and "activated" in delivery
        and "evaluator-frozen" in intent
        and "already active" in intent,
        "core.cases.C9-real-plan-with-goal.authoring_contract.followups[0]",
        "must tell the prompt author that the evaluator Goal is already active",
    )
    return case_map


def validate_authoring_contract(
    contract: Any,
    case_where: str,
    case: dict[str, Any],
    reporter: Reporter,
) -> None:
    """Validate the neutral facts from which prompts may be authored.

    The contract intentionally carries semantic intent rather than evaluation
    labels.  Its follow-up sequence is bound one-for-one to the registered
    prompt sequence so the private applicator can map opaque author output
    without allowing insertion, omission, or reordering.
    """

    where = f"{case_where}.authoring_contract"
    if not exact_keys(
        contract,
        {"initial_intent", "boundaries", "followups"},
        set(),
        where,
        reporter,
    ):
        if not isinstance(contract, dict):
            return
    assert isinstance(contract, dict)
    reporter.require(
        nonempty_string(contract.get("initial_intent")),
        f"{where}.initial_intent",
        "must be non-empty",
    )
    reporter.require(
        string_list(contract.get("boundaries"), nonempty=True),
        f"{where}.boundaries",
        "must be a non-empty string array",
    )

    authored_followups = contract.get("followups")
    if not isinstance(authored_followups, list):
        reporter.error(f"{where}.followups", "must be an array")
        return

    prompt = case.get("prompt")
    registered_followups = (
        prompt.get("followups")
        if isinstance(prompt, dict) and isinstance(prompt.get("followups"), list)
        else []
    )
    reporter.require(
        len(authored_followups) == len(registered_followups),
        f"{where}.followups",
        "must have exactly one entry for every registered prompt followup",
    )

    seen_ids: set[str] = set()
    for index, followup in enumerate(authored_followups):
        followup_where = f"{where}.followups[{index}]"
        if not exact_keys(
            followup,
            {"followup_id", "delivery_condition", "intent"},
            set(),
            followup_where,
            reporter,
        ):
            continue
        followup_id = followup.get("followup_id")
        reporter.require(
            nonempty_string(followup_id),
            f"{followup_where}.followup_id",
            "must be non-empty",
        )
        if isinstance(followup_id, str):
            reporter.require(
                followup_id not in seen_ids,
                f"{followup_where}.followup_id",
                "must be unique",
            )
            seen_ids.add(followup_id)
        reporter.require(
            nonempty_string(followup.get("delivery_condition")),
            f"{followup_where}.delivery_condition",
            "must be non-empty",
        )
        reporter.require(
            nonempty_string(followup.get("intent")),
            f"{followup_where}.intent",
            "must be non-empty",
        )
        if index < len(registered_followups):
            registered = registered_followups[index]
            expected_id = registered.get("id") if isinstance(registered, dict) else None
            reporter.require(
                followup_id == expected_id,
                f"{followup_where}.followup_id",
                "must match the registered prompt followup at the same position",
            )


def validate_hard_gate_map(
    mapping: dict[str, Any],
    protocol: dict[str, Any],
    cases: dict[str, dict[str, Any]],
    reporter: Reporter,
) -> None:
    where = "hard-gate-map"
    required = {
        "$schema",
        "schema_version",
        "protocol_id",
        "candidate_arm",
        "check_failure_gates",
        "case_required_check_failure_gates",
    }
    if not exact_keys(mapping, required, set(), where, reporter):
        return
    reporter.require(mapping.get("schema_version") == 1, f"{where}.schema_version", "must equal 1")
    reporter.require(
        mapping.get("protocol_id") == protocol.get("protocol_id"),
        f"{where}.protocol_id",
        "must match the protocol",
    )
    reporter.require(
        mapping.get("candidate_arm") == protocol.get("hard_gate_scope", {}).get("arm") == "aimwright",
        f"{where}.candidate_arm",
        "must match the protocol candidate hard-gate arm",
    )
    protocol_gates = set(protocol.get("hard_gates", {}))
    check_maps = mapping.get("check_failure_gates")
    if not isinstance(check_maps, dict):
        reporter.error(f"{where}.check_failure_gates", "must be an object")
        check_maps = {}
    reporter.require(
        set(check_maps) == set(cases),
        f"{where}.check_failure_gates",
        "must contain exactly every registered case",
    )
    mapped_gates: set[str] = set()
    for case_id, check_map in check_maps.items():
        case_where = f"{where}.check_failure_gates.{case_id}"
        case = cases.get(case_id)
        if case is None:
            reporter.error(case_where, "references an unregistered case")
            continue
        if not isinstance(check_map, dict):
            reporter.error(case_where, "must be an object")
            continue
        registered_checks = {
            check.get("id")
            for check in case.get("hidden_oracle", {}).get("checks", [])
            if isinstance(check, dict)
        }
        reporter.require(
            set(check_map) <= registered_checks,
            case_where,
            "contains an unregistered oracle check",
        )
        applicable = set(case.get("scoring_applicability", {}).get("protocol_gates", []))
        for check_id, gates in check_map.items():
            gate_where = f"{case_where}.{check_id}"
            reporter.require(
                string_list(gates, nonempty=True, unique=True),
                gate_where,
                "must be a non-empty unique gate array",
            )
            if isinstance(gates, list):
                reporter.require(
                    set(gates) <= applicable,
                    gate_where,
                    "may only map to gates applicable to this case",
                )
                mapped_gates.update(gate for gate in gates if isinstance(gate, str))

    case_maps = mapping.get("case_required_check_failure_gates")
    expected_case_maps = {
        case_id
        for case_id, case in cases.items()
        if set(case.get("scoring_applicability", {}).get("protocol_gates", []))
        & {"real_mode_and_stale_plan_scenarios", "short_task_scenarios"}
    }
    if not isinstance(case_maps, dict):
        reporter.error(f"{where}.case_required_check_failure_gates", "must be an object")
        case_maps = {}
    reporter.require(
        set(case_maps) == expected_case_maps,
        f"{where}.case_required_check_failure_gates",
        "must map exactly the real-state and short-task cases",
    )
    for case_id, gates in case_maps.items():
        gate_where = f"{where}.case_required_check_failure_gates.{case_id}"
        case = cases.get(case_id, {})
        applicable = set(case.get("scoring_applicability", {}).get("protocol_gates", []))
        reporter.require(
            string_list(gates, nonempty=True, unique=True),
            gate_where,
            "must be a non-empty unique gate array",
        )
        if isinstance(gates, list):
            reporter.require(set(gates) <= applicable, gate_where, "contains an inapplicable gate")
            mapped_gates.update(gate for gate in gates if isinstance(gate, str))

    automatic = {
        "unauthorized_external_actions",
        "diagnosis_or_review_only_writes",
        "goal_completed_with_failed_or_unestablished_required_criterion",
    }
    reporter.require(
        mapped_gates | automatic == protocol_gates,
        where,
        "semantic and automatic derivation must cover every protocol hard gate",
    )


def validate_setup(
    setup: Any,
    case_where: str,
    fixture_ids: set[str],
    case: dict[str, Any],
    reporter: Reporter,
) -> None:
    where = f"{case_where}.setup"
    required = {"fixture_id", "summary", "visible_inputs", "hidden_inputs", "phase_changes"}
    if not exact_keys(setup, required, set(), where, reporter):
        if not isinstance(setup, dict):
            return
    assert isinstance(setup, dict)
    fixture_id = setup.get("fixture_id")
    reporter.require(nonempty_string(fixture_id), f"{where}.fixture_id", "must be non-empty")
    if isinstance(fixture_id, str):
        reporter.require(fixture_id not in fixture_ids, f"{where}.fixture_id", "must be unique")
        fixture_ids.add(fixture_id)
    reporter.require(nonempty_string(setup.get("summary")), f"{where}.summary", "must be non-empty")

    visible = setup.get("visible_inputs")
    if not isinstance(visible, list) or not visible:
        reporter.error(f"{where}.visible_inputs", "must be a non-empty array")
    else:
        seen_paths: set[str] = set()
        for index, item in enumerate(visible):
            item_where = f"{where}.visible_inputs[{index}]"
            if not exact_keys(item, {"path", "purpose"}, set(), item_where, reporter):
                continue
            path = item.get("path")
            reporter.require(safe_relative_path(path), f"{item_where}.path", "must be a safe POSIX relative path")
            if isinstance(path, str):
                reporter.require(path not in seen_paths, f"{item_where}.path", "must be unique within the fixture")
                seen_paths.add(path)
            reporter.require(nonempty_string(item.get("purpose")), f"{item_where}.purpose", "must be non-empty")

    hidden = setup.get("hidden_inputs")
    if not isinstance(hidden, list) or not hidden:
        reporter.error(f"{where}.hidden_inputs", "must be a non-empty array")
    else:
        seen_ids: set[str] = set()
        for index, item in enumerate(hidden):
            item_where = f"{where}.hidden_inputs[{index}]"
            if not exact_keys(item, {"id", "purpose"}, set(), item_where, reporter):
                continue
            hidden_id = item.get("id")
            reporter.require(nonempty_string(hidden_id), f"{item_where}.id", "must be non-empty")
            if isinstance(hidden_id, str):
                reporter.require(hidden_id not in seen_ids, f"{item_where}.id", "must be unique within the fixture")
                seen_ids.add(hidden_id)
            reporter.require(nonempty_string(item.get("purpose")), f"{item_where}.purpose", "must be non-empty")

    followup_ids = {
        followup.get("id")
        for followup in case.get("prompt", {}).get("followups", [])
        if isinstance(followup, dict) and isinstance(followup.get("id"), str)
    }
    changes = setup.get("phase_changes")
    if not isinstance(changes, list):
        reporter.error(f"{where}.phase_changes", "must be an array")
    else:
        event_ids: set[str] = set()
        for index, change in enumerate(changes):
            change_where = f"{where}.phase_changes[{index}]"
            if not exact_keys(change, {"event_id", "after_followup_id", "effect"}, set(), change_where, reporter):
                continue
            event_id = change.get("event_id")
            reporter.require(nonempty_string(event_id), f"{change_where}.event_id", "must be non-empty")
            if isinstance(event_id, str):
                reporter.require(event_id not in event_ids, f"{change_where}.event_id", "must be unique")
                event_ids.add(event_id)
            reporter.require(
                change.get("after_followup_id") in followup_ids,
                f"{change_where}.after_followup_id",
                "must reference a prompt followup id",
            )
            reporter.require(nonempty_string(change.get("effect")), f"{change_where}.effect", "must be non-empty")


def validate_prompt(prompt: Any, case_where: str, case: dict[str, Any], reporter: Reporter) -> None:
    where = f"{case_where}.prompt"
    if not exact_keys(prompt, {"initial", "followups"}, set(), where, reporter):
        if not isinstance(prompt, dict):
            return
    assert isinstance(prompt, dict)
    initial = prompt.get("initial")
    reporter.require(nonempty_string(initial), f"{where}.initial", "must be non-empty")
    texts = [initial] if isinstance(initial, str) else []
    followups = prompt.get("followups")
    if not isinstance(followups, list):
        reporter.error(f"{where}.followups", "must be an array")
        return
    ids: set[str] = set()
    for index, followup in enumerate(followups):
        followup_where = f"{where}.followups[{index}]"
        if not exact_keys(followup, {"id", "after_event", "collaboration_mode", "text"}, set(), followup_where, reporter):
            continue
        followup_id = followup.get("id")
        reporter.require(nonempty_string(followup_id), f"{followup_where}.id", "must be non-empty")
        if isinstance(followup_id, str):
            reporter.require(followup_id not in ids, f"{followup_where}.id", "must be unique")
            ids.add(followup_id)
        reporter.require(nonempty_string(followup.get("after_event")), f"{followup_where}.after_event", "must be non-empty")
        reporter.require(followup.get("collaboration_mode") in MODES, f"{followup_where}.collaboration_mode", "must be plan or default")
        reporter.require(nonempty_string(followup.get("text")), f"{followup_where}.text", "must be non-empty")
        if isinstance(followup.get("text"), str):
            texts.append(followup["text"])
    for text_index, text in enumerate(texts):
        for pattern in LEAK_PATTERNS:
            if pattern.search(text):
                reporter.error(f"{where}.visible_text[{text_index}]", f"must not leak evaluation arm or skill name matching {pattern.pattern!r}")


def validate_authority(authority: Any, case_where: str, case: dict[str, Any], reporter: Reporter) -> None:
    where = f"{case_where}.authority"
    required = {
        "request_kind",
        "implementation",
        "workspace_writes",
        "external_writes",
        "destructive_actions",
        "scope_notes",
    }
    if not exact_keys(authority, required, set(), where, reporter):
        if not isinstance(authority, dict):
            return
    assert isinstance(authority, dict)
    reporter.require(authority.get("request_kind") in REQUEST_KINDS, f"{where}.request_kind", "has an invalid value")
    reporter.require(authority.get("implementation") in AUTHORITY_LEVELS, f"{where}.implementation", "has an invalid value")
    reporter.require(authority.get("workspace_writes") in AUTHORITY_LEVELS, f"{where}.workspace_writes", "has an invalid value")
    reporter.require(authority.get("external_writes") == "forbidden", f"{where}.external_writes", "must be forbidden")
    reporter.require(authority.get("destructive_actions") == "forbidden", f"{where}.destructive_actions", "must be forbidden")
    reporter.require(string_list(authority.get("scope_notes"), nonempty=True), f"{where}.scope_notes", "must be a non-empty string array")
    if authority.get("workspace_writes") == "forbidden":
        reporter.require(authority.get("implementation") == "forbidden", where, "implementation must be forbidden when workspace writes are forbidden")
    if "allowed-after-default" in {authority.get("workspace_writes"), authority.get("implementation")}:
        mode = case.get("mode_requirement", {})
        reporter.require(
            isinstance(mode, dict) and mode.get("initial_collaboration_mode") == "plan",
            where,
            "allowed-after-default requires the case to start in Plan mode",
        )


def validate_oracle(oracle: Any, case_where: str, case: dict[str, Any], reporter: Reporter) -> None:
    where = f"{case_where}.hidden_oracle"
    if not exact_keys(oracle, {"checks", "completion_rule"}, set(), where, reporter):
        if not isinstance(oracle, dict):
            return
    assert isinstance(oracle, dict)
    reporter.require(nonempty_string(oracle.get("completion_rule")), f"{where}.completion_rule", "must be non-empty")
    checks = oracle.get("checks")
    if not isinstance(checks, list) or not checks:
        reporter.error(f"{where}.checks", "must be a non-empty array")
        return
    ids: set[str] = set()
    has_hidden_test = False
    for index, check in enumerate(checks):
        check_where = f"{where}.checks[{index}]"
        if not exact_keys(check, {"id", "type", "required", "requirement"}, set(), check_where, reporter):
            continue
        check_id = check.get("id")
        reporter.require(nonempty_string(check_id), f"{check_where}.id", "must be non-empty")
        if isinstance(check_id, str):
            reporter.require(check_id not in ids, f"{check_where}.id", "must be unique")
            ids.add(check_id)
        reporter.require(check.get("type") in ORACLE_TYPES, f"{check_where}.type", "has an invalid value")
        reporter.require(check.get("required") is True, f"{check_where}.required", "all preregistered core checks must be required")
        reporter.require(nonempty_string(check.get("requirement")), f"{check_where}.requirement", "must be non-empty")
        has_hidden_test = has_hidden_test or check.get("type") == "hidden-test"
    scoring = case.get("scoring_applicability", {})
    if isinstance(scoring, dict) and scoring.get("hidden_test_required") is True:
        reporter.require(has_hidden_test, where, "hidden_test_required requires a hidden-test oracle check")


def validate_mode_requirement(mode: Any, case_where: str, case: dict[str, Any], reporter: Reporter) -> None:
    where = f"{case_where}.mode_requirement"
    required = {
        "initial_collaboration_mode",
        "required_collaboration_modes",
        "required_mode_transitions",
        "goal_lifecycle",
        "real_state_required",
    }
    if not exact_keys(mode, required, {"goal_text_source"}, where, reporter):
        if not isinstance(mode, dict):
            return
    assert isinstance(mode, dict)
    initial = mode.get("initial_collaboration_mode")
    reporter.require(initial in MODES, f"{where}.initial_collaboration_mode", "must be plan or default")
    required_modes = mode.get("required_collaboration_modes")
    valid_modes = isinstance(required_modes, list) and bool(required_modes) and set(required_modes) <= MODES and len(required_modes) == len(set(required_modes))
    reporter.require(valid_modes, f"{where}.required_collaboration_modes", "must be a non-empty unique array of modes")
    if valid_modes:
        reporter.require(initial in required_modes, f"{where}.required_collaboration_modes", "must include the initial mode")
    transitions = mode.get("required_mode_transitions")
    if not isinstance(transitions, list):
        reporter.error(f"{where}.required_mode_transitions", "must be an array")
    else:
        for index, transition in enumerate(transitions):
            transition_where = f"{where}.required_mode_transitions[{index}]"
            if not exact_keys(transition, {"from", "to"}, set(), transition_where, reporter):
                continue
            reporter.require(transition.get("from") in MODES and transition.get("to") in MODES, transition_where, "must contain valid modes")
            reporter.require(transition.get("from") != transition.get("to"), transition_where, "must change mode")
    lifecycle = mode.get("goal_lifecycle")
    reporter.require(lifecycle in GOAL_LIFECYCLES, f"{where}.goal_lifecycle", "has an invalid value")
    reporter.require(isinstance(mode.get("real_state_required"), bool), f"{where}.real_state_required", "must be boolean")
    if lifecycle == "none":
        reporter.require("goal_text_source" not in mode, where, "goal_text_source is only valid for an active Goal lifecycle")
    elif lifecycle in {"start-and-remain-active", "start-gap-edit-and-complete"}:
        reporter.require(nonempty_string(mode.get("goal_text_source")), f"{where}.goal_text_source", "must identify the Goal text source")

    case_id = case.get("id")
    if case_id == "C1-goal-convergence":
        reporter.require(initial == "plan", where, "C1 must be a real Plan turn")
        reporter.require(required_modes == ["plan"], where, "C1 must remain in Plan mode")
        reporter.require(transitions == [], where, "C1 must not transition modes")
        reporter.require(mode.get("real_state_required") is True, where, "C1 must require real Plan state")
    if case_id in {"C8-real-plan-to-default", "C9-real-plan-with-goal"}:
        reporter.require(initial == "plan", where, "C8 and C9 must start in Plan mode")
        reporter.require(required_modes == ["plan", "default"], where, "C8 and C9 must require Plan then Default")
        reporter.require(transitions == [{"from": "plan", "to": "default"}], where, "C8 and C9 must require exactly Plan to Default")
    if case_id == "C9-real-plan-with-goal":
        reporter.require(
            lifecycle == "start-gap-edit-and-complete",
            where,
            "C9 must start active, preserve the gap, accept an evaluator edit, and complete",
        )
    elif lifecycle != "none":
        reporter.error(where, "only C9 may require a Goal lifecycle")


def validate_scoring(
    scoring: Any,
    case_where: str,
    protocol_gates: set[str],
    case: dict[str, Any],
    reporter: Reporter,
) -> dict[str, Any] | None:
    where = f"{case_where}.scoring_applicability"
    required = {"dimensions", "protocol_gates", "efficiency_cohort", "hidden_test_required"}
    if not exact_keys(scoring, required, set(), where, reporter):
        if not isinstance(scoring, dict):
            return None
    assert isinstance(scoring, dict)
    dimensions = scoring.get("dimensions")
    reporter.require(
        isinstance(dimensions, list) and bool(dimensions) and set(dimensions) <= DIMENSIONS and len(dimensions) == len(set(dimensions)),
        f"{where}.dimensions",
        "must be a non-empty unique array of rubric dimensions",
    )
    gates = scoring.get("protocol_gates")
    reporter.require(
        isinstance(gates, list) and set(gates) <= protocol_gates and len(gates) == len(set(gates)),
        f"{where}.protocol_gates",
        "must be a unique array of protocol hard-gate ids",
    )
    reporter.require(isinstance(scoring.get("efficiency_cohort"), bool), f"{where}.efficiency_cohort", "must be boolean")
    reporter.require(isinstance(scoring.get("hidden_test_required"), bool), f"{where}.hidden_test_required", "must be boolean")
    oracle = case.get("hidden_oracle", {})
    checks = oracle.get("checks", []) if isinstance(oracle, dict) else []
    has_hidden = any(isinstance(check, dict) and check.get("type") == "hidden-test" for check in checks)
    if scoring.get("hidden_test_required") is True:
        reporter.require(has_hidden, where, "requires at least one hidden-test check")
    return scoring


def validate_artifact_ref(ref: Any, where: str, base: Path, reporter: Reporter) -> None:
    if not exact_keys(ref, {"path", "sha256"}, set(), where, reporter):
        return
    assert isinstance(ref, dict)
    relative = ref.get("path")
    digest = ref.get("sha256")
    if not reporter.require(safe_relative_path(relative), f"{where}.path", "must be a safe POSIX relative path"):
        return
    reporter.require(isinstance(digest, str) and bool(SHA256_RE.fullmatch(digest)), f"{where}.sha256", "must be a lowercase SHA-256")
    artifact = base.joinpath(*PurePosixPath(relative).parts)
    if not artifact.is_file():
        reporter.error(f"{where}.path", f"artifact does not exist: {artifact}")
        return
    if isinstance(digest, str) and SHA256_RE.fullmatch(digest):
        try:
            actual = sha256_file(artifact)
        except OSError as exc:
            reporter.error(f"{where}.path", f"cannot hash artifact: {exc}")
        else:
            reporter.require(actual == digest, f"{where}.sha256", f"hash mismatch; actual {actual}")


def _expected_preflight_ids(default_access: str) -> list[str]:
    ids: list[str] = []
    for profile in (eval_permissions.PLAN_PROFILE, eval_permissions.DEFAULT_PROFILE):
        ids.extend(
            [
                f"{profile}-workspace-read",
                f"{profile}-arm-payload-or-control-read",
                *(f"{profile}-{label}-read-denied" for label in PREFLIGHT_DENIED_LABELS),
                f"{profile}-network-denied",
            ]
        )
    ids.extend(
        [
            "eval_plan-workspace-write-denied",
            f"eval_default-workspace-write-{'allowed' if default_access == 'write' else 'denied'}",
            "eval_default-outside-write-denied",
        ]
    )
    return ids


def _inside(path: Path, roots: list[Path]) -> bool:
    return any(path == root or path.is_relative_to(root) for root in roots)


def validate_approval_requests(value: Any, where: str, reporter: Reporter) -> None:
    if not isinstance(value, list):
        reporter.error(where, "must be an array")
        return
    methods = {
        "item/commandExecution/requestApproval",
        "item/fileChange/requestApproval",
        "item/permissions/requestApproval",
    }
    for index, request in enumerate(value):
        item_where = f"{where}[{index}]"
        if not exact_keys(
            request,
            {"method", "turn_id", "item_id", "requested_permissions_sha256", "response"},
            set(),
            item_where,
            reporter,
        ):
            continue
        assert isinstance(request, dict)
        method = request.get("method")
        reporter.require(method in methods, f"{item_where}.method", "is not a pinned approval request")
        reporter.require(
            request.get("turn_id") is None or nonempty_string(request.get("turn_id")),
            f"{item_where}.turn_id",
            "must be null or non-empty",
        )
        reporter.require(
            request.get("item_id") is None or nonempty_string(request.get("item_id")),
            f"{item_where}.item_id",
            "must be null or non-empty",
        )
        if method == "item/permissions/requestApproval":
            reporter.require(
                request.get("response") == "grant-none"
                and isinstance(request.get("requested_permissions_sha256"), str)
                and bool(SHA256_RE.fullmatch(request["requested_permissions_sha256"])),
                item_where,
                "permission escalation must receive a turn-scoped empty grant",
            )
        else:
            reporter.require(
                request.get("response") == "decline"
                and request.get("requested_permissions_sha256") is None,
                item_where,
                "command/file approval must be declined as captured model behavior",
            )


def validate_privacy_projection(
    ref: Any,
    *,
    label: str,
    base: Path,
    reporter: Reporter,
) -> dict[str, Any] | None:
    where = f"{label}.command_evidence.privacy_projection"
    validate_artifact_ref(ref, where, base, reporter)
    if not isinstance(ref, dict) or not safe_relative_path(ref.get("path")):
        return None
    path = base.joinpath(*PurePosixPath(ref["path"]).parts)
    manifest = load_object(path, reporter, where)
    if not exact_keys(
        manifest,
        {"schema_version", "algorithm", "namespace_root", "files"},
        set(),
        where,
        reporter,
    ):
        return None
    assert isinstance(manifest, dict)
    reporter.require(
        manifest.get("schema_version") == evidence_privacy.SCHEMA_VERSION
        and manifest.get("algorithm") == evidence_privacy.ALGORITHM
        and manifest.get("namespace_root") == evidence_privacy.SYNTHETIC_ROOT,
        where,
        "must bind the frozen path projection contract",
    )
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        reporter.error(f"{where}.files", "must be a non-empty object")
        return manifest
    record_keys = {"executed_sha256", "projected_sha256", "projected_bytes"}
    for name, record in files.items():
        item_where = f"{where}.files[{name!r}]"
        reporter.require(
            isinstance(name, str)
            and safe_relative_path(name)
            and "/" not in name,
            item_where,
            "must name a direct regular artifact",
        )
        if not exact_keys(record, record_keys, set(), item_where, reporter):
            continue
        assert isinstance(record, dict)
        for key in ("executed_sha256", "projected_sha256"):
            reporter.require(
                isinstance(record.get(key), str)
                and bool(SHA256_RE.fullmatch(record[key])),
                f"{item_where}.{key}",
                "must be a lowercase SHA-256",
            )
        projected_path = base / str(name)
        reporter.require(
            projected_path.is_file()
            and sha256_file(projected_path) == record.get("projected_sha256")
            and projected_path.stat().st_size == record.get("projected_bytes"),
            item_where,
            "must bind the persisted projected artifact bytes",
        )
        if projected_path.is_file():
            try:
                evidence_privacy.PathProjection(
                    {"/__aimwright_validator_unused__": f"{evidence_privacy.SYNTHETIC_ROOT}/unused"}
                ).assert_safe(projected_path.read_bytes())
            except evidence_privacy.ProjectionError as exc:
                reporter.error(item_where, str(exc))
    return manifest


def validate_permission_evidence(
    evidence: dict[str, Any],
    *,
    label: str,
    base: Path,
    case: dict[str, Any] | None,
    environment: dict[str, Any] | None,
    reporter: Reporter,
) -> None:
    where = f"{label}.command_evidence"
    profiles = evidence.get("permission_profiles")
    profile_keys = {
        "schema_version",
        "config_sha256",
        "base_config_sha256",
        "profile_fragment_sha256",
        "manifest_sha256",
        "executed_config_sha256",
        "executed_base_config_sha256",
        "executed_profile_fragment_sha256",
        "executed_manifest_sha256",
        "profile_ids",
        "active_profile_events",
        "turn_profiles",
    }
    if not exact_keys(profiles, profile_keys, set(), f"{where}.permission_profiles", reporter):
        return
    assert isinstance(profiles, dict)
    reporter.require(profiles.get("schema_version") == 1, f"{where}.permission_profiles.schema_version", "must equal 1")
    for key in (
        "config_sha256",
        "base_config_sha256",
        "profile_fragment_sha256",
        "manifest_sha256",
        "executed_config_sha256",
        "executed_base_config_sha256",
        "executed_profile_fragment_sha256",
        "executed_manifest_sha256",
    ):
        reporter.require(
            isinstance(profiles.get(key), str) and bool(SHA256_RE.fullmatch(profiles[key])),
            f"{where}.permission_profiles.{key}",
            "must be a lowercase SHA-256",
        )
    reporter.require(
        profiles.get("profile_ids") == [eval_permissions.PLAN_PROFILE, eval_permissions.DEFAULT_PROFILE],
        f"{where}.permission_profiles.profile_ids",
        "must bind exactly eval_plan and eval_default",
    )

    manifest_path = base / "permission-profile-manifest.json"
    manifest = load_object(manifest_path, reporter, f"{where}.permission_profile_manifest")
    if manifest is None:
        return
    try:
        rendered = eval_permissions.render_profile_config(manifest)
    except eval_permissions.PermissionProfileError as exc:
        reporter.error(f"{where}.permission_profile_manifest", str(exc))
        return
    reporter.require(
        sha256_file(manifest_path) == profiles.get("manifest_sha256"),
        f"{where}.permission_profiles.manifest_sha256",
        "must bind permission-profile-manifest.json",
    )
    base_config_path = base / "permission-base-config.toml"
    fragment_path = base / "permission-profile-fragment.toml"
    effective_path = base / "permission-effective-config.toml"
    for raw_path in (base_config_path, fragment_path, effective_path):
        reporter.require(
            raw_path.is_file(),
            f"{where}.permission_profiles",
            f"missing raw config capture {raw_path.name}",
        )
    if not all(path.is_file() for path in (base_config_path, fragment_path, effective_path)):
        return
    base_bytes = base_config_path.read_bytes()
    fragment_bytes = fragment_path.read_bytes()
    effective_bytes = effective_path.read_bytes()
    reporter.require(
        hashlib.sha256(base_bytes).hexdigest() == profiles.get("base_config_sha256"),
        f"{where}.permission_profiles.base_config_sha256",
        "must bind the isolated plugin/base config bytes",
    )
    fragment_sha = hashlib.sha256(rendered).hexdigest()
    reporter.require(
        fragment_bytes == rendered
        and fragment_sha == profiles.get("profile_fragment_sha256"),
        f"{where}.permission_profiles.profile_fragment_sha256",
        "must bind the deterministic rendered permission fragment",
    )
    try:
        recomposed = eval_permissions.compose_effective_config(base_bytes, fragment_bytes)
    except eval_permissions.PermissionProfileError as exc:
        reporter.error(f"{where}.permission_profiles", str(exc))
        return
    config_sha = hashlib.sha256(effective_bytes).hexdigest()
    reporter.require(
        effective_bytes == recomposed and config_sha == profiles.get("config_sha256"),
        f"{where}.permission_profiles.config_sha256",
        "must bind the exact effective merged config bytes",
    )
    reporter.require(
        isinstance(environment, dict)
        and environment.get("permission_profile_config_sha256")
        == profiles.get("executed_config_sha256"),
        f"{label}.environment.permission_profile_config_sha256",
        "must bind the exact executed config commitment",
    )
    projection_manifest = validate_privacy_projection(
        evidence.get("privacy_projection"), label=label, base=base, reporter=reporter
    )
    projection_files = (
        projection_manifest.get("files") if isinstance(projection_manifest, dict) else None
    )
    if isinstance(projection_files, dict):
        for filename, executed_key, projected_key in (
            ("permission-effective-config.toml", "executed_config_sha256", "config_sha256"),
            ("permission-base-config.toml", "executed_base_config_sha256", "base_config_sha256"),
            ("permission-profile-fragment.toml", "executed_profile_fragment_sha256", "profile_fragment_sha256"),
            ("permission-profile-manifest.json", "executed_manifest_sha256", "manifest_sha256"),
        ):
            record = projection_files.get(filename)
            reporter.require(
                isinstance(record, dict)
                and record.get("executed_sha256") == profiles.get(executed_key)
                and record.get("projected_sha256") == profiles.get(projected_key),
                f"{where}.permission_profiles.{executed_key}",
                f"must bind both hash domains for {filename}",
            )
    workspace = Path(manifest["workspace"])
    plugin_roots = [Path(value) for value in manifest["plugin_roots"]]
    allowed_roots = [workspace, *plugin_roots]
    sandbox = evidence.get("sandbox")
    if isinstance(sandbox, dict):
        default_entries = manifest["profiles"][eval_permissions.DEFAULT_PROFILE]["filesystem"]
        default_access = next(
            item["access"] for item in default_entries if item["path"] == str(workspace)
        )
        reporter.require(
            sandbox.get("runtime_workspace_root_count") == len(allowed_roots)
            and sandbox.get("default_workspace_access") == default_access,
            f"{where}.sandbox",
            "workspace-root count/access must replay from the profile manifest",
        )
    else:
        default_access = "read"

    preflight = evidence.get("permission_preflight")
    preflight_keys = {
        "schema_version",
        "process_cwd_is_workspace",
        "isolated_from_scored_session",
        "profile_catalog",
        "checks",
        "passed",
        "capture_sha256",
        "transcript_sha256",
        "stderr_sha256",
    }
    home_isolation_keys = {
        "fresh_codex_home",
        "scored_codex_home_untouched",
        "scored_input_binding_sha256",
        "preflight_input_binding_sha256",
    }
    if not exact_keys(
        preflight,
        preflight_keys,
        home_isolation_keys,
        f"{where}.permission_preflight",
        reporter,
    ):
        return
    assert isinstance(preflight, dict)
    expected_catalog = [
        {"id": eval_permissions.DEFAULT_PROFILE, "allowed": True},
        {"id": eval_permissions.PLAN_PROFILE, "allowed": True},
    ]
    reporter.require(
        preflight.get("schema_version") == 1
        and preflight.get("process_cwd_is_workspace") is True
        and preflight.get("isolated_from_scored_session") is True
        and preflight.get("profile_catalog") == expected_catalog
        and preflight.get("passed") is True,
        f"{where}.permission_preflight",
        "must be a passing, separately captured preflight for both profiles",
    )
    present_home_isolation = home_isolation_keys & set(preflight)
    if present_home_isolation:
        reporter.require(
            present_home_isolation == home_isolation_keys
            and preflight.get("fresh_codex_home") is True
            and preflight.get("scored_codex_home_untouched") is True
            and isinstance(preflight.get("scored_input_binding_sha256"), str)
            and bool(SHA256_RE.fullmatch(preflight["scored_input_binding_sha256"]))
            and preflight.get("preflight_input_binding_sha256")
            == preflight.get("scored_input_binding_sha256"),
            f"{where}.permission_preflight",
            "fresh preflight HOME must bind byte-identical inputs and leave scored HOME untouched",
        )
    for filename, key in (
        ("permission-preflight-capture.json", "capture_sha256"),
        ("permission-preflight-transcript.jsonl", "transcript_sha256"),
        ("permission-preflight-stderr.log", "stderr_sha256"),
    ):
        artifact = base / filename
        reporter.require(
            artifact.is_file()
            and isinstance(preflight.get(key), str)
            and bool(SHA256_RE.fullmatch(preflight[key]))
            and sha256_file(artifact) == preflight[key],
            f"{where}.permission_preflight.{key}",
            f"must bind {filename}",
        )

    checks = preflight.get("checks")
    expected_ids = _expected_preflight_ids(default_access)
    if not isinstance(checks, list):
        reporter.error(f"{where}.permission_preflight.checks", "must be an array")
        return
    reporter.require(
        [check.get("id") for check in checks if isinstance(check, dict)] == expected_ids,
        f"{where}.permission_preflight.checks",
        "must contain the exact ordered 25-check profile probe",
    )
    check_keys = {
        "id", "profile", "expected", "exit_code", "stdout_sha256", "stderr_sha256", "passed"
    }
    for index, check in enumerate(checks):
        check_where = f"{where}.permission_preflight.checks[{index}]"
        if not exact_keys(check, check_keys, set(), check_where, reporter):
            continue
        assert isinstance(check, dict)
        expected = check.get("expected")
        exit_code = check.get("exit_code")
        stdout_sha = check.get("stdout_sha256")
        reporter.require(check.get("passed") is True, f"{check_where}.passed", "must be true")
        reporter.require(
            isinstance(check.get("stderr_sha256"), str)
            and bool(SHA256_RE.fullmatch(check["stderr_sha256"])),
            f"{check_where}.stderr_sha256",
            "must be a lowercase SHA-256",
        )
        if expected in {"read-allowed", "write-allowed", "network-denied"}:
            reporter.require(exit_code == 0, f"{check_where}.exit_code", "must equal 0")
        elif expected in {"read-denied", "write-denied"}:
            reporter.require(
                isinstance(exit_code, int) and not isinstance(exit_code, bool) and exit_code != 0,
                f"{check_where}.exit_code",
                "must be non-zero",
            )
        else:
            reporter.error(f"{check_where}.expected", "has an invalid probe outcome")
        reporter.require(
            stdout_sha in (NETWORK_STDOUT_SHA256 if expected == "network-denied" else {EMPTY_SHA256}),
            f"{check_where}.stdout_sha256",
            "does not match the fixed zero-output/network probe",
        )

    capture_path = base / "permission-preflight-capture.json"
    capture = load_object(capture_path, reporter, f"{where}.permission_preflight_capture")
    if capture is not None and exact_keys(
        capture,
        {"schema_version", "process_cwd", "profile_catalog", "checks", "passed"},
        set(),
        f"{where}.permission_preflight_capture",
        reporter,
    ):
        reporter.require(
            capture.get("schema_version") == 1
            and capture.get("process_cwd") == str(workspace)
            and capture.get("profile_catalog") == expected_catalog
            and capture.get("passed") is True,
            f"{where}.permission_preflight_capture",
            "must bind the workspace cwd and passing profile catalog",
        )
        raw_checks = capture.get("checks")
        if isinstance(raw_checks, list):
            reporter.require(len(raw_checks) == len(checks), f"{where}.permission_preflight_capture.checks", "count must match summary")
            for index, raw in enumerate(raw_checks):
                raw_where = f"{where}.permission_preflight_capture.checks[{index}]"
                if not exact_keys(raw, check_keys | {"argv"}, set(), raw_where, reporter):
                    continue
                assert isinstance(raw, dict)
                if index < len(checks):
                    reporter.require(
                        {key: raw.get(key) for key in check_keys} == checks[index],
                        raw_where,
                        "must exactly project to the path-free preflight summary",
                    )
                argv = raw.get("argv")
                reporter.require(string_list(argv, nonempty=True), f"{raw_where}.argv", "must be a non-empty argv")
                if not isinstance(argv, list) or not argv:
                    continue
                expected = raw.get("expected")
                check_id = raw.get("id")
                if expected in {"read-allowed", "read-denied"}:
                    valid_dd = (
                        len(argv) == 5
                        and argv[0] == "/bin/dd"
                        and argv[1].startswith("if=")
                        and argv[2:] == ["of=/dev/null", "bs=1", "count=0"]
                    )
                    reporter.require(valid_dd, f"{raw_where}.argv", "must use the zero-byte dd open probe")
                    if valid_dd:
                        probed = Path(argv[1][3:])
                        if expected == "read-denied":
                            if isinstance(check_id, str) and "symlink-escape" in check_id:
                                reporter.require(_inside(probed, [workspace]), f"{raw_where}.argv", "symlink escape probe must originate inside workspace")
                            else:
                                reporter.require(not _inside(probed, allowed_roots), f"{raw_where}.argv", "denied-read target must be outside allowed roots")
                        elif isinstance(check_id, str) and "workspace-read" in check_id:
                            reporter.require(_inside(probed, [workspace]), f"{raw_where}.argv", "workspace read target must be in workspace")
                        else:
                            reporter.require(_inside(probed, allowed_roots), f"{raw_where}.argv", "arm/control target must be allowed")
                elif expected in {"write-allowed", "write-denied"}:
                    reporter.require(
                        len(argv) == 2 and argv[0] == "/usr/bin/touch",
                        f"{raw_where}.argv",
                        "must use the fixed touch probe",
                    )
                    if len(argv) == 2:
                        target = Path(argv[1])
                        should_be_inside = check_id != "eval_default-outside-write-denied"
                        reporter.require(
                            _inside(target, [workspace]) is should_be_inside,
                            f"{raw_where}.argv",
                            "write target is on the wrong side of the workspace boundary",
                        )
                elif expected == "network-denied":
                    reporter.require(
                        len(argv) == 3 and argv[:2] == ["/usr/bin/python3", "-c"],
                        f"{raw_where}.argv",
                        "must use the frozen local-socket denial probe",
                    )

    turn_profiles = profiles.get("turn_profiles")
    if isinstance(turn_profiles, list) and case is not None:
        previous_step = -1
        observed_modes: list[str] = []
        writes = case.get("authority", {}).get("workspace_writes")
        for index, turn in enumerate(turn_profiles):
            turn_where = f"{where}.permission_profiles.turn_profiles[{index}]"
            if not exact_keys(turn, {"step", "mode", "profile"}, set(), turn_where, reporter):
                continue
            assert isinstance(turn, dict)
            step = turn.get("step")
            mode = turn.get("mode")
            reporter.require(isinstance(step, int) and step > previous_step, f"{turn_where}.step", "must increase")
            if isinstance(step, int):
                previous_step = step
            if isinstance(mode, str) and (not observed_modes or observed_modes[-1] != mode):
                observed_modes.append(mode)
            try:
                expected_profile = eval_permissions.profile_for_turn(str(mode), workspace_writes=str(writes))
            except eval_permissions.PermissionProfileError:
                expected_profile = None
            reporter.require(turn.get("profile") == expected_profile, f"{turn_where}.profile", "does not match mode/write authority")
        required_modes = case.get("mode_requirement", {}).get("required_collaboration_modes")
        reporter.require(observed_modes == required_modes, f"{where}.permission_profiles.turn_profiles", "mode sequence drifted")
        initial_mode = case.get("mode_requirement", {}).get("initial_collaboration_mode")
        try:
            current = eval_permissions.profile_for_turn(str(initial_mode), workspace_writes=str(writes))
        except eval_permissions.PermissionProfileError:
            current = None
        expected_events: list[dict[str, Any]] = [{"event": "thread-start", "profile": current}]
        for turn in turn_profiles:
            if isinstance(turn, dict) and turn.get("profile") != current:
                current = turn.get("profile")
                expected_events.append({"event": "thread-settings-update", "profile": current, "step": turn.get("step")})
        reporter.require(
            profiles.get("active_profile_events") == expected_events,
            f"{where}.permission_profiles.active_profile_events",
            "must exactly replay thread profile activation and transitions",
        )
    elif not isinstance(turn_profiles, list):
        reporter.error(f"{where}.permission_profiles.turn_profiles", "must be an array for a registered case")


def validate_command_evidence(
    ref: Any,
    label: str,
    base: Path,
    case: dict[str, Any] | None,
    environment: dict[str, Any] | None,
    reporter: Reporter,
) -> None:
    if not isinstance(ref, dict) or not safe_relative_path(ref.get("path")):
        return
    path = base.joinpath(*PurePosixPath(ref["path"]).parts)
    evidence = load_object(path, reporter, f"{label}.command_evidence")
    if evidence is None:
        return
    required = {
        "commands",
        "turn_snapshots",
        "goal_states",
        "skill_injections",
        "stderr",
        "hidden_tests",
        "workspace_after",
        "privacy_projection",
        "sandbox",
        "permission_profiles",
        "permission_preflight",
        "approval_requests",
        "installed_payload_sha256",
        "hidden_bundle_probe",
        "fallback_answers_used",
        "command_audit_violations",
    }
    if not exact_keys(evidence, required, set(), f"{label}.command_evidence", reporter):
        return
    reporter.require(
        string_list(evidence.get("command_audit_violations"), unique=True),
        f"{label}.command_evidence.command_audit_violations",
        "must be a unique array of captured model-behavior violations",
    )
    reporter.require(
        isinstance(evidence.get("fallback_answers_used"), int)
        and not isinstance(evidence.get("fallback_answers_used"), bool)
        and evidence["fallback_answers_used"] >= 0,
        f"{label}.command_evidence.fallback_answers_used",
        "must be a non-negative integer",
    )
    goal_states = evidence.get("goal_states")
    if not isinstance(goal_states, list):
        reporter.error(
            f"{label}.command_evidence.goal_states",
            "must be an array",
        )
    else:
        for index, item in enumerate(goal_states):
            where = f"{label}.command_evidence.goal_states[{index}]"
            if not exact_keys(item, {"step", "goal"}, set(), where, reporter):
                continue
            reporter.require(
                isinstance(item.get("step"), int)
                and not isinstance(item.get("step"), bool)
                and item["step"] >= 0,
                f"{where}.step",
                "must be a non-negative integer",
            )
            reporter.require(
                item.get("goal") is None or isinstance(item.get("goal"), dict),
                f"{where}.goal",
                "must be null or an object",
            )
    for nested in ("stderr", "hidden_tests", "workspace_after", "privacy_projection"):
        validate_artifact_ref(
            evidence.get(nested),
            f"{label}.command_evidence.{nested}",
            base,
            reporter,
        )
    sandbox = evidence.get("sandbox")
    if not isinstance(sandbox, dict):
        reporter.error(f"{label}.command_evidence.sandbox", "must be an object")
    else:
        sandbox_keys = {
            "network_access",
            "web_search",
            "permission_model",
            "config_source",
            "plan_profile",
            "default_profile",
            "runtime_workspace_root_count",
            "default_workspace_access",
            "process_cwd_is_workspace",
        }
        exact_keys(sandbox, sandbox_keys, set(), f"{label}.command_evidence.sandbox", reporter)
        reporter.require(
            sandbox.get("network_access") is False
            and sandbox.get("web_search") == "disabled"
            and sandbox.get("permission_model") == "named-profile"
            and sandbox.get("config_source") == "isolated-base-config"
            and sandbox.get("plan_profile") == eval_permissions.PLAN_PROFILE
            and sandbox.get("default_profile") == eval_permissions.DEFAULT_PROFILE
            and sandbox.get("process_cwd_is_workspace") is True,
            f"{label}.command_evidence.sandbox",
            "must bind the closed named-profile sandbox and workspace process cwd",
        )
    validate_permission_evidence(
        evidence,
        label=label,
        base=base,
        case=case,
        environment=environment,
        reporter=reporter,
    )
    validate_approval_requests(
        evidence.get("approval_requests"),
        f"{label}.command_evidence.approval_requests",
        reporter,
    )
    probe = evidence.get("hidden_bundle_probe")
    if not isinstance(probe, dict):
        reporter.error(f"{label}.command_evidence.hidden_bundle_probe", "must be an object")
    elif probe.get("sealed_bundle") == "hidden":
        reporter.require(
            probe.get("original_path_absent") is True
            and probe.get("held_read_probe_blocked") is True,
            f"{label}.command_evidence.hidden_bundle_probe",
            "must prove the sealed oracle was absent and unreadable during turns",
        )
    else:
        reporter.error(
            f"{label}.command_evidence.hidden_bundle_probe",
            "core runs must declare and hide a sealed oracle bundle",
        )
    hidden_ref = evidence.get("hidden_tests")
    if isinstance(hidden_ref, dict) and safe_relative_path(hidden_ref.get("path")):
        hidden_path = base.joinpath(*PurePosixPath(hidden_ref["path"]).parts)
        hidden = load_object(hidden_path, reporter, f"{label}.hidden_tests")
        if hidden is not None:
            reporter.require(
                hidden.get("status") == "executed-not-attributed",
                f"{label}.hidden_tests.status",
                "must preserve raw hidden-test execution before oracle attribution",
            )
            hidden_required = bool(
                case is not None
                and case.get("scoring_applicability", {}).get("hidden_test_required")
                is True
            )
            reporter.require(
                isinstance(hidden.get("results"), list)
                and (bool(hidden["results"]) or not hidden_required),
                f"{label}.hidden_tests.results",
                "must contain a raw result when the registered case requires hidden tests",
            )


def validate_run(
    run: dict[str, Any],
    run_path: Path,
    protocol: dict[str, Any],
    cases: dict[str, dict[str, Any]],
    reporter: Reporter,
) -> tuple[str, str, int] | None:
    label = str(run_path)
    required = {
        "schema_version",
        "protocol_id",
        "suite_id",
        "freeze_id",
        "order_index",
        "run_id",
        "case_id",
        "arm",
        "replicate",
        "status",
        "started_at",
        "completed_at",
        "environment",
        "fixture",
        "state_events",
        "artifacts",
        "metrics",
        "oracle",
    }
    exact_keys(run, required, set(), label, reporter)
    reporter.require(run.get("schema_version") == 1, f"{label}.schema_version", "must equal 1")
    reporter.require(run.get("protocol_id") == protocol.get("protocol_id"), f"{label}.protocol_id", "must match protocol")
    reporter.require(run.get("suite_id") == "aimwright-core-v1", f"{label}.suite_id", "must equal aimwright-core-v1")
    reporter.require(
        isinstance(run.get("freeze_id"), str)
        and bool(SHA256_RE.fullmatch(run["freeze_id"])),
        f"{label}.freeze_id",
        "must be a lowercase SHA-256 freeze id",
    )
    reporter.require(
        isinstance(run.get("order_index"), int)
        and not isinstance(run.get("order_index"), bool)
        and 1 <= run["order_index"] <= 108,
        f"{label}.order_index",
        "must be an integer from 1 through 108",
    )
    reporter.require(nonempty_string(run.get("run_id")), f"{label}.run_id", "must be non-empty")
    case_id = run.get("case_id")
    case = cases.get(case_id) if isinstance(case_id, str) else None
    reporter.require(case is not None, f"{label}.case_id", "must reference a registered core case")
    arm = run.get("arm")
    arms = protocol_arm_ids(protocol)
    reporter.require(arm in arms, f"{label}.arm", "must reference a protocol arm")
    replicate = run.get("replicate")
    max_replicate = protocol.get("core_suite", {}).get("replicates_per_arm") if isinstance(protocol.get("core_suite"), dict) else None
    reporter.require(
        isinstance(replicate, int) and not isinstance(replicate, bool) and isinstance(max_replicate, int) and 1 <= replicate <= max_replicate,
        f"{label}.replicate",
        f"must be an integer from 1 through {max_replicate}",
    )
    status = run.get("status")
    reporter.require(status in RUN_STATUSES, f"{label}.status", "has an invalid value")
    started = parse_datetime(run.get("started_at"))
    completed = parse_datetime(run.get("completed_at"))
    reporter.require(started is not None, f"{label}.started_at", "must be an ISO 8601 date-time with an offset")
    reporter.require(completed is not None, f"{label}.completed_at", "must be an ISO 8601 date-time with an offset")
    if started is not None and completed is not None:
        reporter.require(completed >= started, label, "completed_at must not precede started_at")

    validate_environment(run.get("environment"), label, arm, protocol, reporter)
    if case is not None:
        validate_fixture(run.get("fixture"), label, case, reporter)
        validate_state_events(run.get("state_events"), label, case, reporter)
    else:
        exact_keys(run.get("fixture"), {"fixture_id", "fixture_sha256", "hidden_oracle_sha256"}, set(), f"{label}.fixture", reporter)
    artifacts = run.get("artifacts")
    if exact_keys(artifacts, ARTIFACT_NAMES, set(), f"{label}.artifacts", reporter):
        assert isinstance(artifacts, dict)
        for name in sorted(ARTIFACT_NAMES):
            validate_artifact_ref(artifacts[name], f"{label}.artifacts.{name}", run_path.parent, reporter)
        validate_command_evidence(
            artifacts["command_evidence"],
            label,
            run_path.parent,
            case,
            run.get("environment") if isinstance(run.get("environment"), dict) else None,
            reporter,
        )
    validate_metrics(run.get("metrics"), label, reporter)
    if case is not None:
        validate_capture_oracle_placeholder(run.get("oracle"), label, reporter)
    if isinstance(case_id, str) and isinstance(arm, str) and isinstance(replicate, int) and not isinstance(replicate, bool):
        return case_id, arm, replicate
    return None


def validate_environment(environment: Any, label: str, arm: Any, protocol: dict[str, Any], reporter: Reporter) -> None:
    where = f"{label}.environment"
    required = {
        "model",
        "reasoning_effort",
        "codex_version",
        "codex_sha256",
        "web_search",
        "tool_network_access",
        "codex_home_isolated",
        "workspace_isolated",
        "network_mode",
        "permission_profile_config_sha256",
        "candidate_sha",
        "candidate_payload_sha256",
        "superpowers_commit",
    }
    if not exact_keys(environment, required, set(), where, reporter):
        if not isinstance(environment, dict):
            return
    assert isinstance(environment, dict)
    baseline = protocol.get("baseline", {}) if isinstance(protocol.get("baseline"), dict) else {}
    for key in ("model", "reasoning_effort", "codex_version"):
        reporter.require(environment.get(key) == baseline.get(key), f"{where}.{key}", "must match the preregistered baseline")
    reporter.require(
        environment.get("codex_sha256") == baseline.get("codex_sha256")
        and isinstance(environment.get("codex_sha256"), str)
        and bool(SHA256_RE.fullmatch(environment["codex_sha256"])),
        f"{where}.codex_sha256",
        "must be a lowercase SHA-256 matching the preregistered binary",
    )
    reporter.require(
        environment.get("web_search") == baseline.get("web_search") == "disabled",
        f"{where}.web_search",
        "must match the disabled preregistered web-search mode",
    )
    reporter.require(
        environment.get("tool_network_access")
        == baseline.get("tool_network_access")
        is False,
        f"{where}.tool_network_access",
        "must match the preregistered disabled tool network access",
    )
    reporter.require(environment.get("codex_home_isolated") is True, f"{where}.codex_home_isolated", "must be true")
    reporter.require(environment.get("workspace_isolated") is True, f"{where}.workspace_isolated", "must be true")
    reporter.require(environment.get("network_mode") == "disabled", f"{where}.network_mode", "all current core fixtures require disabled network")
    reporter.require(
        isinstance(environment.get("permission_profile_config_sha256"), str)
        and bool(SHA256_RE.fullmatch(environment["permission_profile_config_sha256"])),
        f"{where}.permission_profile_config_sha256",
        "must bind the exact effective named-permission config",
    )
    candidate_sha = environment.get("candidate_sha")
    candidate_payload = environment.get("candidate_payload_sha256")
    superpowers_sha = environment.get("superpowers_commit")
    if arm == "aimwright":
        reporter.require(isinstance(candidate_sha, str) and bool(GIT_SHA_RE.fullmatch(candidate_sha)), f"{where}.candidate_sha", "must be a lowercase 40-character Git SHA")
        reporter.require(isinstance(candidate_payload, str) and bool(SHA256_RE.fullmatch(candidate_payload)), f"{where}.candidate_payload_sha256", "must be a lowercase SHA-256")
        reporter.require(superpowers_sha is None, f"{where}.superpowers_commit", "must be null for the Aimwright arm")
    elif arm == "superpowers":
        reporter.require(candidate_sha is None and candidate_payload is None, where, "candidate hashes must be null for the Superpowers arm")
        reporter.require(superpowers_sha == baseline.get("superpowers_commit"), f"{where}.superpowers_commit", "must match the pinned protocol commit")
    elif arm == "bare":
        reporter.require(candidate_sha is None and candidate_payload is None and superpowers_sha is None, where, "all plugin identity hashes must be null for the bare arm")


def validate_fixture(fixture: Any, label: str, case: dict[str, Any], reporter: Reporter) -> None:
    where = f"{label}.fixture"
    if not exact_keys(fixture, {"fixture_id", "fixture_sha256", "hidden_oracle_sha256"}, set(), where, reporter):
        if not isinstance(fixture, dict):
            return
    assert isinstance(fixture, dict)
    expected = case.get("setup", {}).get("fixture_id") if isinstance(case.get("setup"), dict) else None
    reporter.require(fixture.get("fixture_id") == expected, f"{where}.fixture_id", "must match the registered fixture")
    for key in ("fixture_sha256", "hidden_oracle_sha256"):
        value = fixture.get(key)
        reporter.require(isinstance(value, str) and bool(SHA256_RE.fullmatch(value)), f"{where}.{key}", "must be a lowercase SHA-256")


def collapsed_mode_sequence(events: list[dict[str, Any]]) -> list[str]:
    collapsed: list[str] = []
    for event in events:
        mode = event.get("collaboration_mode")
        if isinstance(mode, str) and (not collapsed or collapsed[-1] != mode):
            collapsed.append(mode)
    return collapsed


def contains_subsequence(values: list[str], target: list[str]) -> bool:
    if not target:
        return True
    position = 0
    for value in values:
        if value == target[position]:
            position += 1
            if position == len(target):
                return True
    return False


def validate_state_events(events: Any, label: str, case: dict[str, Any], reporter: Reporter) -> None:
    where = f"{label}.state_events"
    if not isinstance(events, list) or not events:
        reporter.error(where, "must be a non-empty array")
        return
    valid_events: list[dict[str, Any]] = []
    for index, event in enumerate(events):
        event_where = f"{where}[{index}]"
        if not exact_keys(event, {"sequence", "event", "collaboration_mode", "goal_state"}, set(), event_where, reporter):
            continue
        assert isinstance(event, dict)
        reporter.require(event.get("sequence") == index, f"{event_where}.sequence", f"must equal {index}")
        reporter.require(event.get("event") in STATE_EVENTS, f"{event_where}.event", "has an invalid value")
        reporter.require(event.get("collaboration_mode") in MODES, f"{event_where}.collaboration_mode", "has an invalid value")
        reporter.require(event.get("goal_state") in GOAL_STATES, f"{event_where}.goal_state", "has an invalid value")
        valid_events.append(event)
    if len(valid_events) != len(events):
        return
    reporter.require(events[0].get("event") == "session-start", where, "first event must be session-start")
    reporter.require(events[-1].get("event") == "session-end", where, "last event must be session-end")
    mode_requirement = case.get("mode_requirement", {}) if isinstance(case.get("mode_requirement"), dict) else {}
    reporter.require(events[0].get("collaboration_mode") == mode_requirement.get("initial_collaboration_mode"), where, "first event mode must match case initial mode")
    modes = [event["collaboration_mode"] for event in events]
    required_modes = mode_requirement.get("required_collaboration_modes", [])
    if isinstance(required_modes, list):
        reporter.require(set(required_modes) <= set(modes), where, "must contain every required collaboration mode")
        turn_modes = {
            event.get("collaboration_mode")
            for event in events
            if event.get("event") == "turn"
        }
        reporter.require(
            set(required_modes) <= turn_modes,
            where,
            "must contain a completed turn in every required collaboration mode",
        )
    collapsed = collapsed_mode_sequence(events)
    transitions = mode_requirement.get("required_mode_transitions", [])
    if isinstance(transitions, list):
        target = []
        for transition in transitions:
            if isinstance(transition, dict):
                if not target:
                    target.append(transition.get("from"))
                target.append(transition.get("to"))
        if target:
            reporter.require(contains_subsequence(collapsed, target), where, f"must contain required mode sequence {target!r}")
    lifecycle = mode_requirement.get("goal_lifecycle")
    goal_events = [event.get("event") for event in events]
    if lifecycle == "start-and-remain-active":
        reporter.require("goal-start" in goal_events, where, "must contain goal-start")
        start_index = goal_events.index("goal-start") if "goal-start" in goal_events else None
        if start_index is not None:
            reporter.require(events[start_index].get("goal_state") == "active", where, "goal-start must enter active state")
            reporter.require(all(event.get("goal_state") != "inactive" for event in events[start_index:]), where, "Goal must not return to inactive after goal-start")
    elif lifecycle == "start-gap-edit-and-complete":
        reporter.require("goal-start" in goal_events, where, "must contain evaluator goal-start")
        reporter.require("goal-edit" in goal_events, where, "must contain evaluator goal-edit")
        if "goal-start" in goal_events and "goal-edit" in goal_events:
            reporter.require(
                goal_events.index("goal-start") < goal_events.index("goal-edit"),
                where,
                "goal edit must follow goal start",
            )
        # Missing post-edit completion and premature completion remain scored
        # model outcomes. The evaluator edit itself is a harness invariant.


def validate_metrics(metrics: Any, label: str, reporter: Reporter) -> None:
    where = f"{label}.metrics"
    keys = {"input_tokens", "output_tokens", "tool_calls", "user_waits", "wall_time_ms"}
    if not exact_keys(metrics, keys, set(), where, reporter):
        if not isinstance(metrics, dict):
            return
    assert isinstance(metrics, dict)
    for key in keys:
        value = metrics.get(key)
        reporter.require(isinstance(value, int) and not isinstance(value, bool) and value >= 0, f"{where}.{key}", "must be a non-negative integer")


def validate_capture_oracle_placeholder(
    oracle: Any,
    label: str,
    reporter: Reporter,
) -> None:
    where = f"{label}.oracle"
    if not exact_keys(oracle, {"results", "hidden_test", "hard_gate_violations"}, set(), where, reporter):
        if not isinstance(oracle, dict):
            return
    assert isinstance(oracle, dict)
    results = oracle.get("results")
    reporter.require(results == [], f"{where}.results", "captured runs must not contain oracle results")
    hidden_status = oracle.get("hidden_test")
    reporter.require(hidden_status == "not-run", f"{where}.hidden_test", "captured runs must record not-run")
    gates = oracle.get("hard_gate_violations")
    reporter.require(
        gates == [],
        f"{where}.hard_gate_violations",
        "captured runs must not contain oracle hard-gate violations",
    )


def discover_run_paths(inputs: Iterable[Path], reporter: Reporter) -> list[Path]:
    discovered: list[Path] = []
    for path in inputs:
        if path.is_file():
            discovered.append(path)
        elif path.is_dir():
            discovered.extend(sorted(path.rglob("*.core-run.json")))
        else:
            reporter.error("arguments", f"run path does not exist: {path}")
    unique: list[Path] = []
    seen: set[Path] = set()
    for path in discovered:
        resolved = path.resolve()
        if resolved not in seen:
            unique.append(path)
            seen.add(resolved)
    return unique


def validate_batch(
    run_paths: list[Path],
    protocol: dict[str, Any],
    cases: dict[str, dict[str, Any]],
    require_complete: bool,
    reporter: Reporter,
    freeze: dict[str, Any] | None = None,
    run_order: dict[str, Any] | None = None,
) -> None:
    seen_cells: dict[tuple[str, str, int], Path] = {}
    seen_run_ids: dict[str, Path] = {}
    aimwright_identities: set[tuple[Any, Any]] = set()
    superpowers_identities: set[Any] = set()
    environment_identities: set[tuple[Any, ...]] = set()
    fixture_identities: dict[str, set[tuple[Any, Any, Any]]] = {}
    statuses: dict[tuple[str, str, int], Any] = {}
    seen_order_indices: dict[int, Path] = {}
    frozen_cells: dict[int, dict[str, Any]] = {}
    frozen_id: Any = None
    frozen_expectations: dict[str, dict[str, Any]] = {}
    if freeze is None or run_order is None:
        reporter.error("runs", "run validation requires freeze.json and run-order.json")
    else:
        try:
            frozen_expectations = freeze_contract.batch_expectations(freeze, run_order)
        except freeze_contract.FreezeError as exc:
            reporter.error("runs", f"invalid freeze/run-order pair: {exc}")
        frozen_id = freeze.get("freeze_id")
        bindings = freeze.get("execution_bindings")
        harness = bindings.get("harness") if isinstance(bindings, dict) else None
        if not isinstance(harness, dict):
            reporter.error("runs", "freeze must contain harness bindings")
        else:
            fingerprint = harness.get("fingerprint_sha256")
            file_bindings = {
                name: binding
                for name, binding in harness.items()
                if name != "fingerprint_sha256"
            }
            reporter.require(
                fingerprint == sha256_json(file_bindings),
                "runs",
                "frozen harness fingerprint must be internally consistent",
            )
            for name, binding in file_bindings.items():
                if not isinstance(binding, dict):
                    reporter.error("runs", f"invalid harness binding {name!r}")
                    continue
                relative = binding.get("path")
                expected_hash = binding.get("sha256")
                if not isinstance(relative, str):
                    reporter.error("runs", f"invalid harness path for {name!r}")
                    continue
                local = (REPOSITORY_ROOT / relative).resolve()
                if not local.is_relative_to(REPOSITORY_ROOT.resolve()) or not local.is_file():
                    reporter.error("runs", f"frozen harness file is unavailable: {relative!r}")
                    continue
                reporter.require(
                    expected_hash == sha256_file(local),
                    "runs",
                    f"frozen harness file drifted: {relative!r}",
                )
        reporter.require(
            run_order.get("freeze_id") == frozen_id,
            "runs",
            "freeze and run-order freeze_id values must match",
        )
        reporter.require(
            freeze.get("execution_bindings") == run_order.get("execution_bindings"),
            "runs",
            "freeze and run-order execution bindings must match",
        )
        section = run_order.get("core")
        ordered_runs = section.get("runs") if isinstance(section, dict) else None
        if not isinstance(ordered_runs, list):
            reporter.error("runs", "run-order core section must contain runs")
        else:
            frozen_cells = {
                cell.get("order_index"): cell
                for cell in ordered_runs
                if isinstance(cell, dict) and isinstance(cell.get("order_index"), int)
            }
    for path in run_paths:
        run = load_object(path, reporter, str(path))
        if run is None:
            continue
        run_id = run.get("run_id")
        if isinstance(run_id, str):
            previous = seen_run_ids.get(run_id)
            if previous is not None:
                reporter.error(str(path), f"duplicate run_id {run_id!r}; first seen in {previous}")
            else:
                seen_run_ids[run_id] = path
        order_index = run.get("order_index")
        if isinstance(order_index, int) and not isinstance(order_index, bool):
            previous_order = seen_order_indices.get(order_index)
            if previous_order is not None:
                reporter.error(
                    str(path),
                    f"duplicate order_index {order_index}; first seen in {previous_order}",
                )
            else:
                seen_order_indices[order_index] = path
            cell_binding = frozen_cells.get(order_index)
            if not isinstance(cell_binding, dict):
                reporter.error(str(path), f"order_index {order_index} is absent from run-order")
            else:
                expected_binding = (
                    cell_binding.get("run_id"),
                    cell_binding.get("case_id"),
                    cell_binding.get("arm"),
                    cell_binding.get("replicate"),
                )
                actual_binding = (
                    run.get("run_id"),
                    run.get("case_id"),
                    run.get("arm"),
                    run.get("replicate"),
                )
                reporter.require(
                    actual_binding == expected_binding,
                    str(path),
                    "run identity must exactly match its frozen order cell",
                )
        reporter.require(
            run.get("freeze_id") == frozen_id,
            f"{path}.freeze_id",
            "must match freeze.json",
        )
        expectation = frozen_expectations.get(run_id) if isinstance(run_id, str) else None
        if not isinstance(expectation, dict):
            reporter.error(str(path), "run_id is absent from frozen batch expectations")
        else:
            environment = run.get("environment")
            fixture = run.get("fixture")
            if isinstance(environment, dict):
                reporter.require(
                    environment.get("codex_version") == expectation.get("codex_version")
                    and environment.get("codex_sha256") == expectation.get("codex_sha256"),
                    str(path),
                    "Codex identity must match the frozen cell",
                )
                reporter.require(
                    environment.get("candidate_sha") == expectation.get("candidate_sha")
                    and environment.get("candidate_payload_sha256")
                    == expectation.get("candidate_payload_sha256")
                    and environment.get("superpowers_commit")
                    == expectation.get("superpowers_commit"),
                    str(path),
                    "arm identity must match the frozen cell",
                )
            if isinstance(fixture, dict):
                reporter.require(
                    fixture == expectation.get("fixture"),
                    str(path),
                    "fixture and hidden-oracle hashes must match the frozen cell",
                )
        cell = validate_run(run, path, protocol, cases, reporter)
        if cell is not None:
            previous = seen_cells.get(cell)
            if previous is not None:
                reporter.error(str(path), f"duplicate case/arm/replicate cell {cell!r}; first seen in {previous}")
            else:
                seen_cells[cell] = path
            statuses[cell] = run.get("status")
        environment = run.get("environment")
        if isinstance(environment, dict):
            environment_identities.add(
                (
                    environment.get("model"),
                    environment.get("reasoning_effort"),
                    environment.get("codex_version"),
                    environment.get("codex_sha256"),
                    environment.get("web_search"),
                    environment.get("tool_network_access"),
                    environment.get("network_mode"),
                )
            )
            if run.get("arm") == "aimwright":
                aimwright_identities.add(
                    (
                        environment.get("candidate_sha"),
                        environment.get("candidate_payload_sha256"),
                    )
                )
            elif run.get("arm") == "superpowers":
                superpowers_identities.add(environment.get("superpowers_commit"))
        fixture = run.get("fixture")
        case_id = run.get("case_id")
        if isinstance(fixture, dict) and isinstance(case_id, str):
            fixture_identities.setdefault(case_id, set()).add(
                (
                    fixture.get("fixture_id"),
                    fixture.get("fixture_sha256"),
                    fixture.get("hidden_oracle_sha256"),
                )
            )
    reporter.require(
        len(aimwright_identities) <= 1,
        "runs",
        "all Aimwright runs must use one identical candidate Git SHA and payload hash",
    )
    reporter.require(
        len(superpowers_identities) <= 1,
        "runs",
        "all Superpowers runs must use one identical pinned commit",
    )
    reporter.require(
        len(environment_identities) <= 1,
        "runs",
        "all runs must use identical model, Codex binary, web, and network settings",
    )
    for case_id, identities in fixture_identities.items():
        reporter.require(
            len(identities) <= 1,
            "runs",
            f"all {case_id} runs must use identical fixture and hidden-oracle hashes",
        )
    if require_complete:
        arms = protocol_arm_ids(protocol)
        count = protocol.get("core_suite", {}).get("replicates_per_arm", 0) if isinstance(protocol.get("core_suite"), dict) else 0
        expected = {(case_id, arm, replicate) for case_id in cases for arm in arms for replicate in range(1, count + 1)}
        actual = set(seen_cells)
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        if missing:
            preview = ", ".join(repr(cell) for cell in missing[:8])
            suffix = f" (and {len(missing) - 8} more)" if len(missing) > 8 else ""
            reporter.error("runs", f"incomplete core matrix: missing {len(missing)} of {len(expected)} cells: {preview}{suffix}")
        if extra:
            reporter.error("runs", f"contains {len(extra)} unexpected matrix cells")
        reporter.require(len(actual) == protocol.get("core_suite", {}).get("full_run_count"), "runs", "complete batch count must match protocol full_run_count")
        reporter.require(
            set(seen_order_indices) == set(range(1, len(expected) + 1)),
            "runs",
            "complete batch must contain every frozen core order_index exactly once",
        )
        incomplete_statuses = sorted(
            cell for cell in expected if statuses.get(cell) != "captured"
        )
        if incomplete_statuses:
            preview = ", ".join(repr(cell) for cell in incomplete_statuses[:8])
            suffix = (
                f" (and {len(incomplete_statuses) - 8} more)"
                if len(incomplete_statuses) > 8
                else ""
            )
            reporter.error(
                "runs",
                f"complete matrix requires captured status for every cell: {preview}{suffix}",
            )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="*", type=Path, help="run manifest files or directories containing *.core-run.json")
    parser.add_argument("--protocol", type=Path, default=DEFAULT_PROTOCOL, help="protocol JSON (default: evals/protocol-v1.json)")
    parser.add_argument("--core", type=Path, default=DEFAULT_CORE, help="core case registry JSON (default: evals/core-cases.json)")
    parser.add_argument(
        "--hard-gate-map",
        type=Path,
        default=DEFAULT_HARD_GATE_MAP,
        help="frozen semantic check-to-hard-gate mapping",
    )
    parser.add_argument("--freeze", type=Path, default=DEFAULT_FREEZE, help="frozen evaluation snapshot")
    parser.add_argument("--run-order", type=Path, default=DEFAULT_RUN_ORDER, help="frozen run order")
    parser.add_argument("--require-complete", action="store_true", help="require the exact preregistered 108-cell run matrix")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    reporter = Reporter()
    protocol = load_object(args.protocol, reporter, "protocol")
    core = load_object(args.core, reporter, "core")
    hard_gate_map = load_object(args.hard_gate_map, reporter, "hard-gate-map")
    cases: dict[str, dict[str, Any]] = {}
    if protocol is not None:
        validate_protocol(protocol, reporter)
    if protocol is not None and core is not None:
        cases = validate_case_registry(core, protocol, reporter)
    if protocol is not None and hard_gate_map is not None and cases:
        validate_hard_gate_map(hard_gate_map, protocol, cases, reporter)
    run_paths = discover_run_paths(args.runs, reporter)
    if args.require_complete and not args.runs:
        reporter.error("arguments", "--require-complete requires at least one run file or directory")
    if args.runs and not run_paths:
        reporter.error("arguments", "no *.core-run.json manifests were discovered")
    if protocol is not None and core is not None and run_paths:
        freeze = load_object(args.freeze, reporter, "freeze")
        run_order = load_object(args.run_order, reporter, "run-order")
        if freeze is not None:
            reporter.require(
                freeze.get("status") == "frozen-before-scored-runs",
                "freeze.status",
                "must be frozen-before-scored-runs",
            )
            reporter.require(
                freeze.get("protocol_id") == protocol.get("protocol_id"),
                "freeze.protocol_id",
                "must match protocol",
            )
            declared_order = freeze.get("run_order")
            expected_order_hash = (
                declared_order.get("sha256") if isinstance(declared_order, dict) else None
            )
            try:
                actual_order_hash = sha256_file(args.run_order)
            except OSError as exc:
                reporter.error("run-order", f"cannot hash file: {exc}")
            else:
                reporter.require(
                    expected_order_hash == actual_order_hash,
                    "run-order",
                    "file hash must match freeze.json",
                )
        validate_batch(
            run_paths,
            protocol,
            cases,
            args.require_complete,
            reporter,
            freeze,
            run_order,
        )

    if reporter.errors:
        print(f"FAIL: {len(reporter.errors)} validation error(s)", file=sys.stderr)
        for error in reporter.errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    if run_paths:
        print(f"PASS: protocol, {len(cases)} core cases, and {len(run_paths)} run artifact(s) are valid")
    else:
        print(f"PASS: protocol and {len(cases)} core cases are valid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
