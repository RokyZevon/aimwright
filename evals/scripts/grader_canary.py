#!/usr/bin/env python3
"""Run and seal the frozen exact-model availability canaries.

No fallback model is accepted.  ``run`` executes the unrelated fixed prompt
once for one registered tuple.  ``seal`` requires all three exact records and
emits the manifest that every subsequent grading execution must bind.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import appserver_driver as app
import freeze_evaluation as freeze_contract
import grader_roster as roster
import permission_profiles as permissions
import privacy_projection as privacy


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
EVALS_ROOT = REPOSITORY_ROOT / "evals"
CANONICAL_FREEZE = EVALS_ROOT / "freeze.json"
CANONICAL_RUN_ORDER = EVALS_ROOT / "run-order.json"
CANONICAL_EVIDENCE_ROOT = EVALS_ROOT / "release-evidence"
CANONICAL_CANARY_ROOT = CANONICAL_EVIDENCE_ROOT / "canaries"
CANONICAL_MANIFEST = CANONICAL_CANARY_ROOT / "manifest.json"
CANONICAL_RECORDS = {
    grader_id: CANONICAL_CANARY_ROOT / f"{grader_id}.json"
    for grader_id in ("grader-terra", "grader-54", "grader-55")
}
CANONICAL_ROLES = {
    row["grader_id"]: row["role"] for row in roster.ROSTER_ROWS
}


class CanaryError(RuntimeError):
    """Raised when exact model availability is not established."""


def _require_canonical_path(observed: Path, expected: Path, label: str) -> None:
    resolved = observed.resolve()
    canonical = expected.resolve()
    if resolved != canonical:
        raise CanaryError(
            f"formal {label} must be the module-canonical path {canonical}, not {resolved}"
        )


def require_canonical_canary_paths(args: argparse.Namespace) -> None:
    """Bind every formal canary input and output selector to one fixed tree."""

    _require_canonical_path(args.freeze, CANONICAL_FREEZE, "canary freeze")
    _require_canonical_path(
        args.run_order, CANONICAL_RUN_ORDER, "canary run order"
    )
    _require_canonical_path(
        args.evidence_root,
        CANONICAL_EVIDENCE_ROOT,
        "canary evidence root",
    )
    if args.command == "run":
        expected = CANONICAL_RECORDS.get(args.grader_id)
        expected_role = CANONICAL_ROLES.get(args.grader_id)
        if expected is None or expected_role is None:
            raise CanaryError("formal canary grader is not registered")
        if args.role != expected_role:
            raise CanaryError(
                "formal canary role must be derived from the registered grader identity"
            )
        _require_canonical_path(args.output, expected, "canary record")
    elif args.command == "seal":
        _require_canonical_path(
            args.output, CANONICAL_MANIFEST, "canary manifest"
        )
        expected_records = [
            CANONICAL_RECORDS[grader_id]
            for grader_id in ("grader-terra", "grader-54", "grader-55")
        ]
        if [path.resolve() for path in args.record] != [
            path.resolve() for path in expected_records
        ]:
            raise CanaryError(
                "formal canary seal requires the three canonical records in roster order"
            )
    else:
        raise CanaryError(f"unsupported formal canary command {args.command!r}")


def _load(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise CanaryError(f"cannot load {label}: {exc}") from exc
    if not isinstance(value, dict):
        raise CanaryError(f"{label} must be an object")
    return value


def _write_once(path: Path, value: dict[str, Any]) -> None:
    if path.exists():
        raise CanaryError(f"refusing to overwrite {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(
            json.dumps(
                value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
            ).encode("utf-8")
            + b"\n"
        )


def _render(value: Any) -> bytes:
    return (
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
        ).encode("utf-8")
        + b"\n"
    )


def _artifact_ref(path: Path, root: Path) -> dict[str, str]:
    resolved = path.resolve()
    root = root.resolve()
    if not resolved.is_relative_to(root):
        raise CanaryError("canary artifact escapes evidence root")
    return {
        "path": resolved.relative_to(root).as_posix(),
        "sha256": roster.sha256_bytes(path.read_bytes()),
    }


def _context(freeze_path: Path, order_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        frozen = freeze_contract.load_canonical_object(freeze_path, "freeze")
        order = freeze_contract.load_canonical_object(order_path, "run-order")
        freeze_contract.validate_freeze_and_order(frozen, order)
        freeze_contract.verify_ceremony_file_binding(
            frozen, REPOSITORY_ROOT
        )
    except freeze_contract.FreezeError as exc:
        raise CanaryError(f"invalid freeze/run-order: {exc}") from exc
    return frozen, order


def _codex_identity(codex: Path, frozen: dict[str, Any]) -> dict[str, str]:
    resolved = codex.resolve()
    if resolved != Path(frozen["codex"]["resolved_path"]).resolve():
        raise CanaryError("canary Codex path differs from freeze")
    if app.sha256_file(resolved) != frozen["codex"]["sha256"]:
        raise CanaryError("canary Codex bytes differ from freeze")
    version = app.run_checked([str(resolved), "--version"]).stdout.strip()
    expected = frozen["codex"]["version"]
    if version not in {expected, f"codex-cli {expected}"}:
        raise CanaryError("canary Codex version differs from freeze")
    return {"version": expected, "sha256": frozen["codex"]["sha256"]}


def run_one(args: argparse.Namespace) -> dict[str, Any]:
    require_canonical_canary_paths(args)
    frozen, _ = _context(args.freeze, args.run_order)
    contract = frozen["execution_bindings"]["blind_grading"]
    identity = roster.identity_from_contract(contract, args.grader_id, args.role)
    codex = _codex_identity(args.codex, frozen)
    private_temp = permissions.validate_model_temp_root(args.temp_root)
    temporary = Path(
        tempfile.mkdtemp(prefix="aimwright-grader-canary-", dir=private_temp)
    ).resolve()
    try:
        workspace = temporary / "workspace"
        codex_home = temporary / "codex-home"
        host_home = temporary / "host-home"
        for directory in (workspace, codex_home, host_home):
            directory.mkdir(mode=0o700)
        shutil.copy2(args.auth_file, codex_home / "auth.json")
        (codex_home / "auth.json").chmod(0o600)
        permissions.install_profile_config(
            codex_home=codex_home,
            workspace=workspace,
            plugin_roots=[],
            denied_roots=[
                app.REAL_HOME,
                Path(__file__).resolve().parents[2],
                args.auth_file.resolve(),
                codex_home / "auth.json",
                codex_home / "config.toml",
            ],
            default_workspace_access="read",
            config_name="config.toml",
        )
        server = app.AppServer(
            codex=args.codex.resolve(),
            codex_home=codex_home,
            host_home=host_home,
            transcript_path=temporary / "transcript.jsonl",
            stderr_path=temporary / "stderr.log",
            tool_answers=[],
            process_cwd=workspace,
        )
        try:
            server.initialize()
            thread_start_request = {
                "cwd": str(workspace),
                "model": identity["model"],
                "permissions": permissions.PLAN_PROFILE,
                "approvalPolicy": "never",
                "ephemeral": True,
                "config": {
                    "model_reasoning_effort": identity["reasoning_effort"],
                    "web_search": "disabled",
                },
                "experimentalRawEvents": False,
                "runtimeWorkspaceRoots": [str(workspace)],
            }
            started = server.request(
                "thread/start",
                thread_start_request,
                timeout=60,
            )
            thread = started.get("thread")
            thread_id = thread.get("id") if isinstance(thread, dict) else None
            if not isinstance(thread_id, str):
                raise CanaryError("canary omitted thread id")
            if (
                started.get("model") != identity["model"]
                or started.get("modelProvider") != identity["provider"]
                or started.get("reasoningEffort") != identity["reasoning_effort"]
                or started.get("activePermissionProfile", {}).get("id")
                != permissions.PLAN_PROFILE
            ):
                raise CanaryError("canary thread/start response proves tuple drift")
            turn_start_request = {
                "threadId": thread_id,
                "input": [{"type": "text", "text": roster.CANARY_PROMPT}],
                "collaborationMode": app.collaboration_mode("plan"),
                "runtimeWorkspaceRoots": [str(workspace)],
            }
            turn = server.request(
                "turn/start",
                turn_start_request,
            )
            turn_value = turn.get("turn")
            turn_id = turn_value.get("id") if isinstance(turn_value, dict) else None
            if not isinstance(turn_id, str):
                raise CanaryError("canary omitted turn id")
            server.wait_for(
                lambda event: event.get("method") == "turn/completed"
                and event.get("params", {}).get("turn", {}).get("id") == turn_id,
                timeout=args.timeout,
            )
        finally:
            server.close()
        finals, commands, _, tool_calls, user_waits = app.extract_evidence(server.events)
        if (
            server.process.returncode != 0
            or len(finals) != 1
            or commands
            or tool_calls
            or user_waits
            or server.approval_requests
            or server.fallback_answers_used
            or app.extract_skill_injections(server.stderr_lines)
        ):
            raise CanaryError("exact canary turn was not a clean one-response execution")
        try:
            response = json.loads(finals[0])
        except json.JSONDecodeError as exc:
            raise CanaryError("canary output is not exact JSON") from exc
        if response != roster.CANARY_RESPONSE:
            raise CanaryError("registered model failed the exact availability canary")
        if finals[0] != json.dumps(roster.CANARY_RESPONSE, separators=(",", ":")):
            raise CanaryError("registered model did not return the exact canary bytes")
        evidence_root = args.evidence_root.resolve()
        output = args.output.resolve()
        artifact_dir = output.parent / f"{output.stem}.artifacts"
        if (
            not output.is_relative_to(evidence_root)
            or not artifact_dir.is_relative_to(evidence_root)
            or output.exists()
            or artifact_dir.exists()
        ):
            raise CanaryError("canary output and new artifact directory must be below evidence root")
        projection = privacy.PathProjection({
            temporary: privacy.SYNTHETIC_ROOT + "/grader-canary",
            args.auth_file.resolve(): privacy.SYNTHETIC_ROOT + "/auth/real-auth.json",
            app.REAL_HOME.resolve(): privacy.SYNTHETIC_ROOT + "/user-home",
            Path(__file__).resolve().parents[2]: privacy.SYNTHETIC_ROOT + "/source",
            args.codex.resolve(): privacy.SYNTHETIC_ROOT + "/runtime/codex",
        })
        evidence_payloads = {
            "thread_start_request": projection.project_bytes(_render(thread_start_request)),
            "thread_start_response": projection.project_bytes(_render(started)),
            "turn_start_request": projection.project_bytes(_render(turn_start_request)),
            "transcript": projection.project_bytes(
                (temporary / "transcript.jsonl").read_bytes()
            ),
            "stderr": projection.project_bytes((temporary / "stderr.log").read_bytes()),
            "final_output": _render(response),
        }
        artifact_dir.mkdir(parents=True, exist_ok=False)
        evidence: dict[str, dict[str, str]] = {}
        for name, data in evidence_payloads.items():
            suffix = ".jsonl" if name == "transcript" else (
                ".log" if name == "stderr" else ".json"
            )
            artifact_path = artifact_dir / f"{name}{suffix}"
            artifact_path.write_bytes(data)
            evidence[name] = _artifact_ref(artifact_path, evidence_root)
        record = {
            **identity,
            "freeze_id": frozen["freeze_id"],
            "prompt_sha256": contract["canary"]["prompt_sha256"],
            "response": response,
            "response_sha256": contract["canary"]["expected_response_sha256"],
            "codex_version": codex["version"],
            "codex_sha256": codex["sha256"],
            "recorded_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "status": "pass",
            "dynamic_fallback_used": False,
            "evidence": evidence,
            "process": {
                "exit_code": 0,
                "thread_count": 1,
                "turn_count": 1,
                "final_message_count": 1,
                "tool_calls": 0,
                "user_waits": 0,
                "approval_requests": 0,
            },
        }
        _write_once(output, record)
        return record
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


def seal(args: argparse.Namespace) -> dict[str, Any]:
    require_canonical_canary_paths(args)
    frozen, _ = _context(args.freeze, args.run_order)
    if not args.output.resolve().is_relative_to(args.evidence_root.resolve()):
        raise CanaryError("canary manifest output must be below evidence root")
    contract = frozen["execution_bindings"]["blind_grading"]
    records = [_load(path, f"canary record {path}") for path in args.record]
    manifest = {
        "schema_version": 1,
        "freeze_id": frozen["freeze_id"],
        "roster_sha256": contract["roster"]["roster_sha256"],
        "canary_contract_sha256": contract["canary"]["contract_sha256"],
        "completed_before_grading": True,
        "records": records,
    }
    roster.validate_canary_manifest(
        manifest,
        contract=contract,
        freeze_id=frozen["freeze_id"],
        codex={
            "version": frozen["codex"]["version"],
            "sha256": frozen["codex"]["sha256"],
        },
        evidence_root=args.evidence_root,
    )
    _write_once(args.output, manifest)
    return manifest


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--freeze", type=Path, required=True)
    run.add_argument("--run-order", type=Path, required=True)
    run.add_argument("--grader-id", required=True)
    run.add_argument("--role", choices=("independent", "adjudicator"), required=True)
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--evidence-root", type=Path, required=True)
    run.add_argument("--codex", type=Path, default=app.DEFAULT_CODEX)
    run.add_argument("--auth-file", type=Path, default=app.DEFAULT_AUTH)
    run.add_argument("--temp-root", type=Path, required=True)
    run.add_argument("--timeout", type=float, default=120.0)
    seal_parser = commands.add_parser("seal")
    seal_parser.add_argument("--freeze", type=Path, required=True)
    seal_parser.add_argument("--run-order", type=Path, required=True)
    seal_parser.add_argument("--record", type=Path, action="append", required=True)
    seal_parser.add_argument("--output", type=Path, required=True)
    seal_parser.add_argument("--evidence-root", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        run_one(args) if args.command == "run" else seal(args)
    except (
        CanaryError,
        roster.RosterError,
        permissions.PermissionProfileError,
        app.DriverError,
        OSError,
        UnicodeError,
    ) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
