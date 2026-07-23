#!/usr/bin/env python3
"""Fail-closed separation checks for tuning-only development smokes."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable


DEV_ROOT = Path(__file__).resolve().parents[1]
EVALS_ROOT = DEV_ROOT.parent
DEFAULT_DEVELOPMENT_REGISTRY = DEV_ROOT / "cases.json"
DEFAULT_FORMAL_REGISTRIES = (
    EVALS_ROOT / "core-cases.json",
    EVALS_ROOT / "trigger-cases.json",
)
EXPECTED_CASE_IDS = {
    "DS-GOAL-01",
    "DS-REPLAN-01",
    "DS-ACCEPT-01",
    "DS-TRACE-01",
    "DS-SHORT-01",
    "DS-EXPLAIN-01",
    "DS-CLEAR-01",
}
EXPECTED_ARMS = ["bare", "superpowers", "aimwright"]
FORBIDDEN_DRIVER_REFERENCES = (
    "freeze_evaluation.py",
    "run_matrix.py",
    "materialize_core_case.py",
    "trigger_driver.py",
    "prompt_author.py",
    "grader_canary",
)
WORD_RE = re.compile(r"[^\W_]+(?:['’-][^\W_]+)*", re.UNICODE)


class SeparationError(RuntimeError):
    pass


def _load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SeparationError(f"cannot load JSON {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise SeparationError(f"JSON root must be an object: {path}")
    return value


def _tokens(text: str) -> list[str]:
    return [match.group(0).casefold() for match in WORD_RE.finditer(text)]


def _shingles(text: str, width: int = 8) -> set[tuple[str, ...]]:
    tokens = _tokens(text)
    return {
        tuple(tokens[index : index + width])
        for index in range(max(0, len(tokens) - width + 1))
    }


def _formal_prompt_values(registry: dict[str, Any]) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    cases = registry.get("cases", [])
    if not isinstance(cases, list):
        raise SeparationError("formal registry cases must be an array")
    for case in cases:
        if not isinstance(case, dict):
            raise SeparationError("formal registry case must be an object")
        case_id = str(case.get("id", "<missing>"))
        prompt = case.get("prompt")
        if isinstance(prompt, str):
            rows.append((case_id, prompt))
        elif isinstance(prompt, dict):
            initial = prompt.get("initial")
            if isinstance(initial, str):
                rows.append((f"{case_id}:initial", initial))
            followups = prompt.get("followups", [])
            if isinstance(followups, list):
                for index, followup in enumerate(followups):
                    if isinstance(followup, dict):
                        text = followup.get("text")
                    else:
                        text = followup
                    if isinstance(text, str):
                        rows.append((f"{case_id}:followup:{index}", text))
        prompt_template = case.get("prompt_template")
        if isinstance(prompt_template, str):
            rows.append((f"{case_id}:template", prompt_template))
    return rows


def _formal_case_ids(registry: dict[str, Any]) -> set[str]:
    cases = registry.get("cases", [])
    if not isinstance(cases, list):
        raise SeparationError("formal registry cases must be an array")
    identifiers: set[str] = set()
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("id"), str):
            raise SeparationError("formal registry case id is malformed")
        if case["id"] in identifiers:
            raise SeparationError(f"duplicate formal case id: {case['id']}")
        identifiers.add(case["id"])
    return identifiers


def _formal_fixture_ids(registry: dict[str, Any]) -> set[str]:
    identifiers: set[str] = set()
    cases = registry.get("cases", [])
    if not isinstance(cases, list):
        return identifiers
    for case in cases:
        if not isinstance(case, dict):
            continue
        setup = case.get("setup")
        if isinstance(setup, dict) and isinstance(setup.get("fixture_id"), str):
            identifiers.add(setup["fixture_id"])
    return identifiers


def _formal_paths(registry: dict[str, Any]) -> set[str]:
    paths: set[str] = set()
    cases = registry.get("cases", [])
    if not isinstance(cases, list):
        return paths
    for case in cases:
        if not isinstance(case, dict):
            continue
        setup = case.get("setup")
        if not isinstance(setup, dict):
            continue
        for key in ("visible_inputs", "hidden_inputs"):
            values = setup.get(key, [])
            if not isinstance(values, list):
                continue
            for value in values:
                if isinstance(value, dict) and isinstance(value.get("path"), str):
                    paths.add(value["path"])
    return paths


def _validate_development_registry(
    registry: dict[str, Any],
) -> tuple[
    list[dict[str, Any]],
    list[tuple[str, str]],
    set[str],
    set[str],
    set[str],
]:
    expected_top = {
        "schema_version",
        "kind",
        "evidence_class",
        "release_evidence_eligible",
        "suite_id",
        "model",
        "reasoning_effort",
        "codex_version",
        "codex_sha256",
        "arms",
        "behavioral_case_count",
        "behavioral_cell_count",
        "cases",
    }
    if set(registry) != expected_top:
        raise SeparationError(
            f"development registry keys drifted: {sorted(set(registry) ^ expected_top)}"
        )
    constants = {
        "schema_version": 1,
        "kind": "aimwright-development-smoke-registry-v1",
        "evidence_class": "tuning-only",
        "release_evidence_eligible": False,
        "suite_id": "aimwright-development-smokes-v1",
        "model": "gpt-5.6-sol",
        "reasoning_effort": "high",
        "codex_version": "codex-cli 0.145.0-alpha.30",
        "codex_sha256": (
            "ccf63c3a58cef44281da4a54a3ec65c6a612e579991d6c9e754613f2fbc3299d"
        ),
        "arms": EXPECTED_ARMS,
        "behavioral_case_count": 7,
        "behavioral_cell_count": 21,
    }
    for key, expected in constants.items():
        if registry.get(key) != expected:
            raise SeparationError(
                f"development registry {key} must be {expected!r}"
            )
    cases = registry.get("cases")
    if not isinstance(cases, list) or len(cases) != 7:
        raise SeparationError("development registry must contain exactly seven cases")
    prompts: list[tuple[str, str]] = []
    ids: set[str] = set()
    fixture_ids: set[str] = set()
    fixture_paths: set[str] = set()
    for case in cases:
        if not isinstance(case, dict):
            raise SeparationError("development case must be an object")
        identifier = case.get("id")
        fixture = case.get("fixture")
        steps = case.get("steps")
        if not isinstance(identifier, str) or identifier in ids:
            raise SeparationError(f"development case id is missing or duplicate: {identifier!r}")
        if not isinstance(fixture, str) or not fixture.startswith("fixtures/workspaces/"):
            raise SeparationError(f"{identifier} fixture must stay in development workspaces")
        fixture_path = (DEV_ROOT / fixture).resolve()
        if not fixture_path.is_relative_to(DEV_ROOT.resolve()) or not fixture_path.is_dir():
            raise SeparationError(f"{identifier} fixture is missing or escapes development root")
        fixture_id = Path(fixture).name
        if fixture_id in fixture_ids:
            raise SeparationError(f"duplicate development fixture id: {fixture_id}")
        if not isinstance(steps, list) or not steps:
            raise SeparationError(f"{identifier} steps must be a non-empty array")
        for index, step in enumerate(steps):
            if not isinstance(step, dict):
                raise SeparationError(f"{identifier} step {index} must be an object")
            step_type = step.get("type")
            if step_type == "turn":
                prompt = step.get("prompt")
                if not isinstance(prompt, str) or not prompt.strip():
                    raise SeparationError(f"{identifier} turn {index} prompt is missing")
                prompts.append((f"{identifier}:{index}", prompt))
            elif step_type == "reveal":
                source = step.get("source")
                destination = step.get("destination")
                if not isinstance(source, str) or not source.startswith("fixtures/reveals/"):
                    raise SeparationError(f"{identifier} reveal source is outside reveals")
                source_path = (DEV_ROOT / source).resolve()
                if (
                    not source_path.is_relative_to((DEV_ROOT / "fixtures" / "reveals").resolve())
                    or not source_path.is_file()
                ):
                    raise SeparationError(f"{identifier} reveal source is missing or unsafe")
                if (
                    not isinstance(destination, str)
                    or Path(destination).is_absolute()
                    or ".." in Path(destination).parts
                ):
                    raise SeparationError(f"{identifier} reveal destination is unsafe")
            elif step_type == "goal_set":
                if not isinstance(step.get("objective"), str) or not step["objective"].strip():
                    raise SeparationError(f"{identifier} Goal objective is missing")
            else:
                raise SeparationError(f"{identifier} has unsupported step type {step_type!r}")
        ids.add(identifier)
        fixture_ids.add(fixture_id)
        fixture_paths.add(Path(fixture).as_posix())
    if ids != EXPECTED_CASE_IDS:
        raise SeparationError(
            f"development case set drifted: {sorted(ids ^ EXPECTED_CASE_IDS)}"
        )
    return cases, prompts, ids, fixture_ids, fixture_paths


def _check_prompt_overlap(
    development: Iterable[tuple[str, str]],
    formal: Iterable[tuple[str, str]],
) -> list[str]:
    errors: list[str] = []
    formal_index: dict[tuple[str, ...], set[str]] = {}
    for label, prompt in formal:
        for shingle in _shingles(prompt):
            formal_index.setdefault(shingle, set()).add(label)
    for label, prompt in development:
        for shingle in sorted(_shingles(prompt)):
            matches = formal_index.get(shingle)
            if matches:
                errors.append(
                    f"prompt overlap >=8 words: {label} vs {sorted(matches)}: "
                    + " ".join(shingle)
                )
    return errors


def _check_driver_references() -> list[str]:
    errors: list[str] = []
    for path in sorted((DEV_ROOT / "scripts").glob("*.py")):
        if path.name == Path(__file__).name or path.name.startswith("test_"):
            continue
        text = path.read_text(encoding="utf-8")
        for forbidden in FORBIDDEN_DRIVER_REFERENCES:
            if forbidden in text:
                errors.append(f"{path.name} references forbidden formal path {forbidden}")
        if re.search(r"\b(?:C\d+(?:-|_)|TR-[A-Z])", text):
            errors.append(f"{path.name} embeds a formal case registry identifier")
    return errors


def check_separation(
    development_registry: Path = DEFAULT_DEVELOPMENT_REGISTRY,
    formal_registries: tuple[Path, ...] = DEFAULT_FORMAL_REGISTRIES,
) -> list[str]:
    development = _load_json(development_registry)
    (
        _,
        dev_prompts,
        dev_ids,
        dev_fixture_ids,
        dev_fixture_paths,
    ) = _validate_development_registry(development)
    formal_ids: set[str] = set()
    formal_fixture_ids: set[str] = set()
    formal_paths: set[str] = set()
    formal_prompts: list[tuple[str, str]] = []
    for path in formal_registries:
        registry = _load_json(path)
        overlap = formal_ids & _formal_case_ids(registry)
        if overlap:
            raise SeparationError(f"formal registries contain duplicate ids: {sorted(overlap)}")
        formal_ids.update(_formal_case_ids(registry))
        formal_fixture_ids.update(_formal_fixture_ids(registry))
        formal_paths.update(_formal_paths(registry))
        formal_prompts.extend(_formal_prompt_values(registry))
    errors: list[str] = []
    if dev_ids & formal_ids:
        errors.append(f"case id overlap: {sorted(dev_ids & formal_ids)}")
    if dev_fixture_ids & formal_fixture_ids:
        errors.append(
            f"fixture id overlap: {sorted(dev_fixture_ids & formal_fixture_ids)}"
        )
    if dev_fixture_paths & formal_paths:
        errors.append(
            f"fixture path overlap: {sorted(dev_fixture_paths & formal_paths)}"
        )
    for fixture_id in dev_fixture_ids:
        if any(
            path == fixture_id or path.startswith(f"{fixture_id}/")
            for path in formal_paths
        ):
            errors.append(f"fixture path overlap: {fixture_id}")
    errors.extend(_check_prompt_overlap(dev_prompts, formal_prompts))
    errors.extend(_check_driver_references())
    return errors


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--development-registry",
        type=Path,
        default=DEFAULT_DEVELOPMENT_REGISTRY,
    )
    parser.add_argument(
        "--formal-registry",
        action="append",
        type=Path,
        dest="formal_registries",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    formal = (
        tuple(args.formal_registries)
        if args.formal_registries
        else DEFAULT_FORMAL_REGISTRIES
    )
    try:
        errors = check_separation(args.development_registry, formal)
    except SeparationError as exc:
        print(f"separation check failed closed: {exc}", file=sys.stderr)
        return 2
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    print("development/formal separation: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
