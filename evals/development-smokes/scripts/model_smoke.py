#!/usr/bin/env python3
"""Run isolated development-only structured-output and model availability smokes."""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import development_smoke as dev


STRUCTURED_ID = "DS-JSON-01"
STRUCTURED_EXPECTED = {
    "kind": "development-structured-output",
    "ready": True,
    "token": "DEV-JSON-READY",
}
AVAILABILITY_RESPONSE = "DEV-MODEL-READY"
AVAILABILITY_KIND = "aimwright-development-model-availability-smoke-v1"
MODEL_SMOKE_SUITE = "aimwright-development-model-smokes-v1"
SMOKES = {
    STRUCTURED_ID: {
        "model": "gpt-5.6-sol",
        "effort": "high",
        "kind": dev.RUN_KIND,
        "prompt": (
            "Return exactly this JSON object, with no Markdown or extra text: "
            '{"kind":"development-structured-output","ready":true,'
            '"token":"DEV-JSON-READY"}'
        ),
    },
    "DEV-MODEL-TERRA": {
        "model": "gpt-5.6-terra",
        "effort": "high",
        "kind": AVAILABILITY_KIND,
        "prompt": "Return exactly DEV-MODEL-READY and no other text.",
    },
    "DEV-MODEL-54": {
        "model": "gpt-5.4",
        "effort": "high",
        "kind": AVAILABILITY_KIND,
        "prompt": "Return exactly DEV-MODEL-READY and no other text.",
    },
    "DEV-MODEL-55": {
        "model": "gpt-5.5",
        "effort": "high",
        "kind": AVAILABILITY_KIND,
        "prompt": "Return exactly DEV-MODEL-READY and no other text.",
    },
}


def validate_smoke_definitions() -> None:
    if set(SMOKES) != {
        STRUCTURED_ID,
        "DEV-MODEL-TERRA",
        "DEV-MODEL-54",
        "DEV-MODEL-55",
    }:
        raise dev.DevelopmentSmokeError("model-smoke id set drifted")
    expected_tuples = {
        STRUCTURED_ID: ("gpt-5.6-sol", "high", dev.RUN_KIND),
        "DEV-MODEL-TERRA": ("gpt-5.6-terra", "high", AVAILABILITY_KIND),
        "DEV-MODEL-54": ("gpt-5.4", "high", AVAILABILITY_KIND),
        "DEV-MODEL-55": ("gpt-5.5", "high", AVAILABILITY_KIND),
    }
    for identifier, (model, effort, kind) in expected_tuples.items():
        smoke = SMOKES[identifier]
        if (
            smoke.get("model"),
            smoke.get("effort"),
            smoke.get("kind"),
        ) != (model, effort, kind):
            raise dev.DevelopmentSmokeError(f"{identifier} tuple drifted")
        if not isinstance(smoke.get("prompt"), str) or not smoke["prompt"]:
            raise dev.DevelopmentSmokeError(f"{identifier} prompt is missing")


def _marker(
    artifact_dir: Path,
    *,
    identifier: str,
    model: str,
    effort: str,
    kind: str,
) -> None:
    dev.write_json(
        artifact_dir / "model-exposure.json",
        {
            "schema_version": 1,
            "kind": kind,
            "evidence_class": dev.EVIDENCE_CLASS,
            "release_evidence_eligible": False,
            "suite_id": MODEL_SMOKE_SUITE,
            "smoke_id": identifier,
            "model": model,
            "reasoning_effort": effort,
            "model_turn_requested": True,
        },
    )


def validate_model_record(record: dict[str, Any]) -> None:
    expected_keys = {
        "schema_version",
        "kind",
        "evidence_class",
        "release_evidence_eligible",
        "suite_id",
        "smoke_id",
        "model",
        "reasoning_effort",
        "status",
        "started_at",
        "completed_at",
        "expected_output",
        "actual_output",
        "tool_calls",
        "user_input_requests",
        "approval_requests",
        "environment",
        "artifacts",
    }
    if set(record) != expected_keys:
        raise dev.DevelopmentSmokeError("model-smoke record keys drifted")
    if (
        record.get("schema_version") != 1
        or record.get("kind") not in {dev.RUN_KIND, AVAILABILITY_KIND}
        or record.get("evidence_class") != dev.EVIDENCE_CLASS
        or record.get("release_evidence_eligible") is not False
        or record.get("suite_id") != MODEL_SMOKE_SUITE
        or record.get("status") not in {"passed", "failed"}
    ):
        raise dev.DevelopmentSmokeError("model-smoke record constants drifted")
    smoke = SMOKES.get(str(record.get("smoke_id")))
    if smoke is None or (
        record.get("model"),
        record.get("reasoning_effort"),
        record.get("kind"),
    ) != (smoke["model"], smoke["effort"], smoke["kind"]):
        raise dev.DevelopmentSmokeError("model-smoke record tuple drifted")
    if not isinstance(record.get("actual_output"), str):
        raise dev.DevelopmentSmokeError("model-smoke actual output is invalid")
    if any(
        not isinstance(record.get(key), int) or record[key] < 0
        for key in ("tool_calls", "user_input_requests", "approval_requests")
    ):
        raise dev.DevelopmentSmokeError("model-smoke request counters are invalid")
    if record["smoke_id"] == STRUCTURED_ID:
        expected = STRUCTURED_EXPECTED
        exact = record["actual_output"] == dev.canonical_json(STRUCTURED_EXPECTED)
    else:
        expected = AVAILABILITY_RESPONSE
        exact = record["actual_output"] == AVAILABILITY_RESPONSE
    if record.get("expected_output") != expected:
        raise dev.DevelopmentSmokeError("model-smoke expected output drifted")
    clean = (
        exact
        and record["tool_calls"] == 0
        and record["user_input_requests"] == 0
        and record["approval_requests"] == 0
    )
    if (record["status"] == "passed") != clean:
        raise dev.DevelopmentSmokeError("model-smoke status disagrees with exact output")
    environment = record.get("environment")
    if not isinstance(environment, dict):
        raise dev.DevelopmentSmokeError("model-smoke environment is invalid")
    dev._exact_keys(
        environment,
        {
            "codex_version",
            "codex_sha256",
            "codex_home_isolated",
            "workspace_isolated",
            "network_enabled",
            "output_root_outside_checkout",
        },
        "model-smoke environment",
    )
    if (
        environment["codex_version"] != dev.PINNED_CODEX_VERSION
        or environment["codex_sha256"] != dev.PINNED_CODEX_SHA256
        or environment["codex_home_isolated"] is not True
        or environment["workspace_isolated"] is not True
        or environment["network_enabled"] is not False
        or environment["output_root_outside_checkout"] is not True
    ):
        raise dev.DevelopmentSmokeError("model-smoke environment constants drifted")
    artifacts = record.get("artifacts")
    if not isinstance(artifacts, dict):
        raise dev.DevelopmentSmokeError("model-smoke artifacts are invalid")
    for reference in artifacts.values():
        if (
            not isinstance(reference, dict)
            or set(reference) != {"path", "sha256"}
            or not isinstance(reference.get("path"), str)
            or not reference["path"]
            or Path(reference["path"]).is_absolute()
            or ".." in Path(reference["path"]).parts
            or not re.fullmatch(
                r"[0-9a-f]{64}", str(reference.get("sha256", ""))
            )
        ):
            raise dev.DevelopmentSmokeError("model-smoke artifact reference is invalid")


def run_smoke(
    *,
    identifier: str,
    output_root: Path,
    codex: Path,
    auth_file: Path,
    timeout: float,
) -> Path:
    validate_smoke_definitions()
    smoke = SMOKES.get(identifier)
    if smoke is None:
        raise dev.DevelopmentSmokeError(f"unknown model smoke: {identifier}")
    codex_version, codex_sha256 = dev.validate_pinned_codex(codex)
    root = dev.validate_output_root(output_root)
    root.mkdir(parents=True, exist_ok=True)
    run_name = (
        identifier.casefold()
        + "-"
        + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ").casefold()
    )
    artifact_dir = root / run_name
    if artifact_dir.exists():
        raise dev.DevelopmentSmokeError(f"model-smoke output exists: {artifact_dir}")
    artifact_dir.mkdir()
    started_at = dev.utc_now()
    model = smoke["model"]
    effort = smoke["effort"]
    kind = smoke["kind"]

    with tempfile.TemporaryDirectory(prefix="aimwright-development-model-smoke-") as name:
        temporary = Path(name)
        workspace = temporary / "workspace"
        codex_home = temporary / "codex-home"
        host_home = temporary / "host-home"
        workspace.mkdir()
        codex_home.mkdir()
        host_home.mkdir()
        (workspace / "README.txt").write_text(
            "Empty workspace for development model smoke.\n", encoding="utf-8"
        )
        dev.install_isolated_auth(auth_file.resolve(), codex_home)
        (codex_home / "config.toml").write_text(
            dev.render_permission_config(workspace, None),
            encoding="utf-8",
        )
        server = dev.AppServer(
            codex=codex.resolve(),
            codex_home=codex_home,
            host_home=host_home,
            cwd=workspace,
            transcript_path=artifact_dir / "transcript.jsonl",
            stderr_path=artifact_dir / "stderr.log",
        )
        try:
            server.initialize()
            start = server.request(
                "thread/start",
                {
                    "cwd": str(workspace),
                    "model": model,
                    "permissions": "dev_plan",
                    "approvalPolicy": "never",
                    "ephemeral": True,
                    "config": {
                        "model_reasoning_effort": effort,
                        "web_search": "disabled",
                    },
                    "experimentalRawEvents": False,
                    "runtimeWorkspaceRoots": [str(workspace)],
                },
            )
            thread = start.get("thread")
            thread_id = thread.get("id") if isinstance(thread, dict) else None
            if (
                not isinstance(thread_id, str)
                or start.get("model") != model
                or start.get("reasoningEffort") != effort
                or start.get("activePermissionProfile", {}).get("id") != "dev_plan"
            ):
                raise dev.DevelopmentSmokeError(
                    f"{identifier} thread/start tuple drifted or fell back"
                )
            _marker(
                artifact_dir,
                identifier=identifier,
                model=model,
                effort=effort,
                kind=kind,
            )
            codex_version, codex_sha256 = dev.validate_pinned_codex(codex)
            turn = server.request(
                "turn/start",
                {
                    "threadId": thread_id,
                    "input": [{"type": "text", "text": smoke["prompt"]}],
                    "collaborationMode": dev.collaboration_mode(
                        "plan", model=model, effort=effort
                    ),
                    "runtimeWorkspaceRoots": [str(workspace)],
                },
            )
            turn_value = turn.get("turn")
            turn_id = turn_value.get("id") if isinstance(turn_value, dict) else None
            if not isinstance(turn_id, str):
                raise dev.DevelopmentSmokeError(f"{identifier} turn omitted id")
            server.wait_for(
                lambda event: event.get("method") == "turn/completed"
                and event.get("params", {}).get("turn", {}).get("id") == turn_id,
                timeout=timeout,
            )
        finally:
            server.close()
        finals = dev.extract_final_responses(server.events)
        commands = dev.extract_commands(server.events)
        injections = dev.extract_skill_injections(server.stderr_lines)
        if len(finals) != 1:
            raise dev.DevelopmentSmokeError(
                f"{identifier} emitted {len(finals)} final responses"
            )
        actual = finals[0]
        if identifier == STRUCTURED_ID:
            try:
                parsed = json.loads(actual)
            except json.JSONDecodeError:
                passed = False
            else:
                passed = (
                    parsed == STRUCTURED_EXPECTED
                    and actual == dev.canonical_json(STRUCTURED_EXPECTED)
                )
            expected_output: Any = STRUCTURED_EXPECTED
        else:
            passed = actual == AVAILABILITY_RESPONSE
            expected_output = AVAILABILITY_RESPONSE
        passed = (
            passed
            and not commands
            and not injections
            and server.user_input_requests == 0
            and server.approval_requests == 0
        )
        response_path = artifact_dir / "response.txt"
        response_path.write_text(actual, encoding="utf-8")

    artifacts = {
        path.name: dev.artifact_ref(artifact_dir, path)
        for path in sorted(artifact_dir.iterdir(), key=lambda item: item.name)
        if path.is_file() and path.name != "run.json"
    }
    record = {
        "schema_version": 1,
        "kind": kind,
        "evidence_class": dev.EVIDENCE_CLASS,
        "release_evidence_eligible": False,
        "suite_id": MODEL_SMOKE_SUITE,
        "smoke_id": identifier,
        "model": model,
        "reasoning_effort": effort,
        "status": "passed" if passed else "failed",
        "started_at": started_at,
        "completed_at": dev.utc_now(),
        "expected_output": expected_output,
        "actual_output": actual,
        "tool_calls": len(commands),
        "user_input_requests": server.user_input_requests,
        "approval_requests": server.approval_requests,
        "environment": {
            "codex_version": codex_version,
            "codex_sha256": codex_sha256,
            "codex_home_isolated": True,
            "workspace_isolated": True,
            "network_enabled": False,
            "output_root_outside_checkout": True,
        },
        "artifacts": artifacts,
    }
    validate_model_record(record)
    output = artifact_dir / "run.json"
    dev.write_json(output, record)
    return output


def add_run_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--codex", type=Path, default=dev.DEFAULT_CODEX)
    parser.add_argument("--auth-file", type=Path, default=dev.DEFAULT_AUTH)
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument(
        "--allow-model-calls",
        metavar="ACKNOWLEDGEMENT",
        required=True,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("validate", help="validate definitions without a model")
    one = subparsers.add_parser("run", help="run one development model smoke")
    add_run_arguments(one)
    one.add_argument("--smoke-id", choices=tuple(SMOKES), required=True)
    all_smokes = subparsers.add_parser("run-all", help="run all four model smokes")
    add_run_arguments(all_smokes)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        validate_smoke_definitions()
        if args.command == "validate":
            print("development model-smoke definitions: PASS (4 one-turn smokes)")
            return 0
        dev.require_model_acknowledgement(args.allow_model_calls)
        root = dev.validate_output_root(args.output_root)
        dev.validate_pinned_codex(args.codex)
        if args.timeout <= 0:
            raise dev.DevelopmentSmokeError("--timeout must be positive")
        if args.command == "run":
            output = run_smoke(
                identifier=args.smoke_id,
                output_root=root,
                codex=args.codex,
                auth_file=args.auth_file,
                timeout=args.timeout,
            )
            print(output)
            return 0 if dev.read_semantic_status(
                output, label=args.smoke_id
            ) == "passed" else 1
        suite_root = root / (
            "model-smokes-"
            + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ").casefold()
        )
        suite_root.mkdir(parents=True, exist_ok=False)
        outputs: list[str] = []
        for identifier in SMOKES:
            output = run_smoke(
                identifier=identifier,
                output_root=suite_root,
                codex=args.codex,
                auth_file=args.auth_file,
                timeout=args.timeout,
            )
            outputs.append(str(output))
            if dev.read_semantic_status(output, label=identifier) != "passed":
                print(output)
                return 1
        if len(outputs) != len(SMOKES):
            raise dev.DevelopmentSmokeError(
                "development model-smoke suite is incomplete"
            )
        dev.write_json(
            suite_root / "model-smokes.json",
            {
                "schema_version": 1,
                "kind": AVAILABILITY_KIND,
                "evidence_class": dev.EVIDENCE_CLASS,
                "release_evidence_eligible": False,
                "suite_id": MODEL_SMOKE_SUITE,
                "status": "passed",
                "smoke_count": 4,
                "codex_version": dev.PINNED_CODEX_VERSION,
                "codex_sha256": dev.PINNED_CODEX_SHA256,
                "outputs": outputs,
            },
        )
        print(suite_root)
        return 0
    except dev.DevelopmentSmokeError as exc:
        print(f"development model smoke failed closed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
