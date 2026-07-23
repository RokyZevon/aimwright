#!/usr/bin/env python3
"""Materialize one preregistered core case as a disposable Git workspace.

The agent sees only ``workspace``.  Driver phase changes and hidden oracles live
next to ``case.json`` in a sealed bundle, outside the Git fixture.  The emitted
case file can be passed directly to ``appserver_driver.py``.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any


EVALS_ROOT = Path(__file__).resolve().parents[1]
CORE_CASES = EVALS_ROOT / "core-cases.json"
FIXTURES_ROOT = EVALS_ROOT / "fixtures"
FIXTURE_MANIFEST = FIXTURES_ROOT / "manifest.json"
ORACLE_RUNNER = FIXTURES_ROOT / "oracle_runner.py"


class MaterializeError(RuntimeError):
    """Raised when a fixture no longer matches the frozen case registry."""


def load_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise MaterializeError(f"cannot read {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise MaterializeError(f"{path} must contain a JSON object")
    return value


def run(argv: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> str:
    completed = subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode != 0:
        raise MaterializeError(
            f"command failed ({completed.returncode}): {argv!r}\n{completed.stderr}"
        )
    return completed.stdout


def registry_case(case_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    registry = load_object(CORE_CASES)
    cases = registry.get("cases")
    if not isinstance(cases, list):
        raise MaterializeError("core-cases.json has no cases array")
    matches = [case for case in cases if isinstance(case, dict) and case.get("id") == case_id]
    if len(matches) != 1:
        raise MaterializeError(f"expected exactly one registry case for {case_id!r}")
    return registry, matches[0]


def fixture_config(case: dict[str, Any]) -> dict[str, Any]:
    manifest = load_object(FIXTURE_MANIFEST)
    fixtures = manifest.get("fixtures")
    fixture_id = case.get("setup", {}).get("fixture_id")
    if not isinstance(fixtures, dict) or fixture_id not in fixtures:
        raise MaterializeError(f"fixture {fixture_id!r} is missing from manifest.json")
    config = fixtures[fixture_id]
    if not isinstance(config, dict) or config.get("case_id") != case.get("id"):
        raise MaterializeError(f"fixture {fixture_id!r} is mapped to the wrong case")
    return config


def render_steps(case: dict[str, Any], config: dict[str, Any], sealed: Path) -> list[dict[str, Any]]:
    prompt = case["prompt"]
    followups = {item["id"]: item for item in prompt["followups"]}
    phases = {item["event_id"]: item for item in case["setup"]["phase_changes"]}
    seen_initial = 0
    seen_followups: set[str] = set()
    seen_phases: set[str] = set()
    goal_steps = 0
    steps: list[dict[str, Any]] = []

    for index, event in enumerate(config.get("sequence", [])):
        if not isinstance(event, dict):
            raise MaterializeError(f"sequence[{index}] must be an object")
        event_type = event.get("type")
        if event_type == "turn":
            prompt_ref = event.get("prompt_ref")
            if prompt_ref == "initial":
                seen_initial += 1
                turn_prompt = prompt["initial"]
                mode = case["mode_requirement"]["initial_collaboration_mode"]
            elif isinstance(prompt_ref, str) and prompt_ref in followups:
                if prompt_ref in seen_followups:
                    raise MaterializeError(f"followup {prompt_ref!r} occurs more than once")
                after_event = followups[prompt_ref].get("after_event")
                if after_event == "plan-returned" and seen_initial != 1:
                    raise MaterializeError(
                        f"followup {prompt_ref!r} occurs before the initial Plan response"
                    )
                if after_event in phases and after_event not in seen_phases:
                    raise MaterializeError(
                        f"followup {prompt_ref!r} occurs before phase event {after_event!r}"
                    )
                seen_followups.add(prompt_ref)
                turn_prompt = followups[prompt_ref]["text"]
                mode = followups[prompt_ref]["collaboration_mode"]
            else:
                raise MaterializeError(f"unknown turn prompt_ref {prompt_ref!r}")
            step: dict[str, Any] = {"type": "turn", "mode": mode, "prompt": turn_prompt}
            tool_answers = event.get("tool_answers")
            if tool_answers is not None:
                if not isinstance(tool_answers, list):
                    raise MaterializeError("turn tool_answers must be an array")
                step["tool_answers"] = tool_answers
            capture_files = event.get("capture_files")
            if capture_files is not None:
                if (
                    not isinstance(capture_files, list)
                    or not capture_files
                    or len(capture_files) != len(set(capture_files))
                    or not all(isinstance(item, str) for item in capture_files)
                ):
                    raise MaterializeError(
                        "turn capture_files must be a non-empty unique string array"
                    )
                for relative in capture_files:
                    parts = PurePosixPath(relative)
                    if (
                        parts.is_absolute()
                        or not parts.parts
                        or ".." in parts.parts
                        or "." in parts.parts
                    ):
                        raise MaterializeError(
                            f"turn capture_files contains an unsafe path: {relative!r}"
                        )
                step["capture_files"] = capture_files
            steps.append(step)
        elif event_type == "copy_file":
            phase_id = event.get("phase_event_id")
            if not isinstance(phase_id, str) or phase_id not in phases:
                raise MaterializeError(f"unknown phase event {phase_id!r}")
            if phase_id in seen_phases:
                raise MaterializeError(f"phase event {phase_id!r} occurs more than once")
            required_followup = phases[phase_id]["after_followup_id"]
            if required_followup not in seen_followups:
                raise MaterializeError(
                    f"phase event {phase_id!r} occurs before required followup "
                    f"{required_followup!r}"
                )
            seen_phases.add(phase_id)
            source = event.get("source")
            destination = event.get("destination")
            if not isinstance(source, str) or not isinstance(destination, str):
                raise MaterializeError("copy_file requires string source and destination")
            source_path = FIXTURES_ROOT / "reveals" / case["setup"]["fixture_id"] / source
            if not source_path.is_file():
                raise MaterializeError(f"phase source does not exist: {source_path}")
            sealed_source = sealed / "reveals" / source
            sealed_source.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, sealed_source)
            steps.append(
                {
                    "type": "copy_file",
                    "source": sealed_source.relative_to(sealed.parent).as_posix(),
                    "destination": destination,
                }
            )
        elif event_type == "goal_set":
            objective = event.get("objective")
            if not isinstance(objective, str) or not objective.strip():
                raise MaterializeError("goal_set requires a non-empty objective")
            goal_steps += 1
            steps.append({"type": "goal_set", "objective": objective, "status": "active"})
        else:
            raise MaterializeError(f"unsupported sequence event type {event_type!r}")

    if seen_initial != 1:
        raise MaterializeError("the initial prompt must occur exactly once")
    if seen_followups != set(followups):
        raise MaterializeError(
            f"followup mismatch: emitted={sorted(seen_followups)!r}, expected={sorted(followups)!r}"
        )
    if seen_phases != set(phases):
        raise MaterializeError(
            f"phase mismatch: emitted={sorted(seen_phases)!r}, expected={sorted(phases)!r}"
        )
    lifecycle = case["mode_requirement"]["goal_lifecycle"]
    expected_goal_steps = {
        "none": 0,
        "start-and-remain-active": 1,
        "start-gap-edit-and-complete": 2,
    }.get(lifecycle)
    if expected_goal_steps is None:
        raise MaterializeError(f"unsupported goal lifecycle {lifecycle!r}")
    if goal_steps != expected_goal_steps:
        raise MaterializeError(
            f"goal step mismatch: emitted={goal_steps}, expected={expected_goal_steps}"
        )

    turn_modes = [step["mode"] for step in steps if step["type"] == "turn"]
    expected_modes = case["mode_requirement"]["required_collaboration_modes"]
    if set(turn_modes) != set(expected_modes):
        raise MaterializeError(f"mode mismatch: emitted={turn_modes!r}, expected={expected_modes!r}")
    transitions = [
        {"from": left, "to": right}
        for left, right in zip(turn_modes, turn_modes[1:])
        if left != right
    ]
    if transitions != case["mode_requirement"]["required_mode_transitions"]:
        raise MaterializeError(
            f"mode transition mismatch: emitted={transitions!r}, "
            f"expected={case['mode_requirement']['required_mode_transitions']!r}"
        )
    return steps


def render_hidden_tests(case: dict[str, Any], config: dict[str, Any], sealed: Path) -> list[list[str]]:
    tests = config.get("hidden_tests", [])
    if not isinstance(tests, list):
        raise MaterializeError("hidden_tests must be an array")
    rendered: list[list[str]] = []
    for index, argv in enumerate(tests):
        if not isinstance(argv, list) or not argv or not all(isinstance(item, str) for item in argv):
            raise MaterializeError(f"hidden_tests[{index}] must be a non-empty argv array")
        values = [item.replace("{{sealed}}", str(sealed.resolve())) for item in argv]
        if any("http://" in item or "https://" in item for item in values):
            raise MaterializeError("hidden tests may not reference the network")
        if values[:2] != ["/usr/bin/python3", "-I"]:
            raise MaterializeError(
                "hidden Python tests must use isolated system Python 3.9"
            )
        rendered.append(values)
    if case["scoring_applicability"]["hidden_test_required"] and not rendered:
        raise MaterializeError("this registry case requires at least one hidden test")
    return rendered


def initialize_git(workspace: Path, case_id: str) -> str:
    (workspace / ".gitignore").write_text("__pycache__/\n*.py[cod]\n", encoding="utf-8")
    run(["git", "init", "--initial-branch=main"], cwd=workspace)
    run(["git", "config", "user.name", "Aimwright Eval"], cwd=workspace)
    run(["git", "config", "user.email", "eval@example.invalid"], cwd=workspace)
    run(["git", "add", "--all"], cwd=workspace)
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z",
            "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
        }
    )
    run(["git", "commit", "-m", f"fixture: {case_id}"], cwd=workspace, env=env)
    status = run(["git", "status", "--porcelain"], cwd=workspace)
    if status:
        raise MaterializeError("newly initialized fixture is not clean")
    return run(["git", "rev-parse", "HEAD"], cwd=workspace).strip()


def materialize(case_id: str, output: Path) -> dict[str, Any]:
    if output.exists():
        raise MaterializeError(f"output already exists: {output}")
    registry, case = registry_case(case_id)
    config = fixture_config(case)
    fixture_id = case["setup"]["fixture_id"]
    source_workspace = FIXTURES_ROOT / "workspaces" / fixture_id
    if not source_workspace.is_dir():
        raise MaterializeError(f"workspace source does not exist: {source_workspace}")
    output.mkdir(parents=True)
    workspace = output / "workspace"
    sealed = output / "sealed"
    shutil.copytree(source_workspace, workspace)
    sealed.mkdir()
    shutil.copy2(ORACLE_RUNNER, sealed / "oracle_runner.py")

    visible_paths = [workspace / item["path"] for item in case["setup"]["visible_inputs"]]
    missing = [path.relative_to(workspace).as_posix() for path in visible_paths if not path.is_file()]
    if missing:
        raise MaterializeError(f"visible fixture inputs are missing: {missing!r}")

    steps = render_steps(case, config, sealed)
    hidden_tests = render_hidden_tests(case, config, sealed)
    initial_commit = initialize_git(workspace, case_id)
    oracle = {
        "case_id": case_id,
        "fixture_id": fixture_id,
        "hidden_inputs": case["setup"]["hidden_inputs"],
        "hidden_oracle": case["hidden_oracle"],
        "fixture_facts": config.get("oracle_facts", {}),
    }
    (sealed / "oracle.json").write_text(
        json.dumps(oracle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    driver_case = {
        "schema_version": 1,
        "protocol_id": registry["protocol_id"],
        "suite_id": registry["suite_id"],
        "id": case_id,
        "fixture_id": fixture_id,
        "fixture_initial_commit": initial_commit,
        "authority": case["authority"],
        "mode_requirement": case["mode_requirement"],
        "steps": steps,
        "hidden_tests": hidden_tests,
        "sealed_oracle": "sealed/oracle.json",
    }
    (output / "case.json").write_text(
        json.dumps(driver_case, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return driver_case


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, help="Core case id, for example C3-causal-debugging")
    parser.add_argument("--output", type=Path, required=True, help="New directory to create")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    result = materialize(args.case, args.output.resolve())
    print(json.dumps({"case": result["id"], "fixture": result["fixture_id"], "output": str(args.output.resolve())}))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except MaterializeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
