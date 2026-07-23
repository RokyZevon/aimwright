#!/usr/bin/env python3
"""Run exactly one technically isolated blind-grader session.

The driver gives the model one de-identified bundle, the frozen rubric, and the
closed score schema.  A separate no-model app-server process first proves the
named permission profile.  Only privacy-projected artifacts are persisted.
"""

from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import appserver_driver as app
import evidence_pipeline as pipeline
import permission_profiles as permissions
import privacy_projection as privacy
import grader_roster as roster
import grading_control as grading_one_shot


DEFAULT_CODEX = app.DEFAULT_CODEX
DEFAULT_AUTH = app.DEFAULT_AUTH
class GraderDriverError(RuntimeError):
    """Raised when an isolated grader execution cannot be sealed."""


def _write_json(path: Path, value: Any) -> None:
    path.write_bytes(pipeline.rendered_json_bytes(value))


def _probe_file(root: Path) -> Path:
    if root.is_file():
        return root.resolve()
    files = sorted(
        path for path in root.rglob("*")
        if path.is_file() and not path.is_symlink() and ".git" not in path.parts
    )
    if not files:
        raise GraderDriverError(f"permission probe root has no file: {root}")
    return files[0].resolve()


def _verify_codex(codex: Path, expected: dict[str, Any], freeze: dict[str, Any]) -> None:
    resolved = codex.resolve()
    if resolved != Path(freeze["codex"]["resolved_path"]).resolve():
        raise GraderDriverError("grader Codex path differs from the frozen binary")
    if app.sha256_file(resolved) != expected["codex_sha256"]:
        raise GraderDriverError("grader Codex binary hash differs from the freeze")
    version = app.run_checked([str(resolved), "--version"]).stdout.strip()
    if version not in {
        expected["codex_version"], f"codex-cli {expected['codex_version']}"
    }:
        raise GraderDriverError("grader Codex version differs from the freeze")


def _adjudication_basis(
    *,
    role: str,
    independent_paths: list[Path],
    bundle_path: Path,
    evidence_root: Path,
    grader_id: str,
) -> dict[str, Any] | None:
    if role == "independent":
        if independent_paths:
            raise GraderDriverError("independent grader forbids prior grader records")
        return None
    if len(independent_paths) != 2:
        raise GraderDriverError("adjudicator requires exactly two independent records")
    if grader_id != roster.ADJUDICATOR_ID:
        raise GraderDriverError("only the registered GPT-5.5 identity may adjudicate")
    first = pipeline.load_grader_record(
        independent_paths[0], bundle_path, evidence_root
    )
    second = pipeline.load_grader_record(
        independent_paths[1], bundle_path, evidence_root
    )
    if first["role"] != "independent" or second["role"] != "independent":
        raise GraderDriverError("adjudication basis must contain independent records")
    if {first["grader_id"], second["grader_id"]} != set(roster.INDEPENDENT_IDS):
        raise GraderDriverError(
            "adjudication requires the registered Terra and GPT-5.4 records"
        )
    if grader_id in {first["grader_id"], second["grader_id"]}:
        raise GraderDriverError("adjudicator identity must be fresh")
    triggers = pipeline.adjudication_triggers(first, second)
    if not triggers:
        raise GraderDriverError("a third grader is forbidden without disagreement")
    return {
        "independent_record_sha256": [
            pipeline.sha256_file(path) for path in independent_paths
        ],
        "triggers": triggers,
    }


def _projection(
    *,
    temporary_root: Path,
    workspace: Path,
    codex_home: Path,
    preflight_home: Path,
    host_home: Path,
    artifact_dir: Path,
    evidence_root: Path,
    mapping_path: Path,
    bundle_path: Path,
    auth_file: Path,
    codex: Path,
    session_alias: str,
) -> privacy.PathProjection:
    session_root = privacy.SYNTHETIC_ROOT + f"/sessions/{session_alias}"
    return privacy.PathProjection({
        workspace.resolve(): session_root + "/workspace",
        codex_home.resolve(): session_root + "/codex-home",
        preflight_home.resolve(): session_root + "/preflight-codex-home",
        host_home.resolve(): session_root + "/host-home",
        temporary_root.resolve(): session_root + "/temporary-root",
        artifact_dir.resolve(): session_root + "/grader-artifacts",
        mapping_path.resolve(): privacy.SYNTHETIC_ROOT + "/private/blind-mapping.json",
        bundle_path.resolve(): privacy.SYNTHETIC_ROOT + "/input/blind-bundle.json",
        evidence_root.resolve(): privacy.SYNTHETIC_ROOT + "/evidence",
        pipeline.REPOSITORY_ROOT.resolve(): privacy.SYNTHETIC_ROOT + "/source",
        auth_file.resolve(): privacy.SYNTHETIC_ROOT + "/auth/real-auth.json",
        app.REAL_HOME.resolve(): privacy.SYNTHETIC_ROOT + "/user-home",
        codex.resolve(): privacy.SYNTHETIC_ROOT + "/runtime/codex",
    })


def _artifact_rows(
    artifact_dir: Path,
    projection: privacy.PathProjection,
) -> tuple[list[dict[str, Any]], dict[str, privacy.ProjectedArtifact]]:
    projected: dict[str, privacy.ProjectedArtifact] = {}
    profile_names = {
        "manifest": pipeline.GRADER_ARTIFACT_PATHS["profile_manifest"],
        "base": pipeline.GRADER_ARTIFACT_PATHS["profile_base_config"],
        "fragment": pipeline.GRADER_ARTIFACT_PATHS["profile_fragment"],
        "effective": pipeline.GRADER_ARTIFACT_PATHS["profile_effective_config"],
    }
    profile_paths = {
        key: artifact_dir / filename for key, filename in profile_names.items()
    }
    executed_profile_bytes = {
        key: path.read_bytes() for key, path in profile_paths.items()
    }
    raw_manifest = pipeline.parse_json_bytes(
        executed_profile_bytes["manifest"], "executed grader profile manifest"
    )
    if not isinstance(raw_manifest, dict):
        raise GraderDriverError("executed grader profile manifest must be an object")
    projected_manifest = permissions.remap_profile_manifest(
        raw_manifest, projection.project_text
    )
    projected_profile_bytes = {
        "manifest": pipeline.rendered_json_bytes(projected_manifest),
        "base": projection.project_bytes(executed_profile_bytes["base"]),
        "fragment": permissions.render_profile_config(projected_manifest),
    }
    projected_profile_bytes["effective"] = permissions.compose_effective_config(
        projected_profile_bytes["base"], projected_profile_bytes["fragment"]
    )
    for key, path in profile_paths.items():
        content = projected_profile_bytes[key]
        path.write_bytes(content)
        projected[path.name] = privacy.ProjectedArtifact(
            executed_sha256=privacy.sha256_bytes(executed_profile_bytes[key]),
            projected_sha256=privacy.sha256_bytes(content),
            projected_bytes=len(content),
        )
    for role, filename in pipeline.GRADER_ARTIFACT_PATHS.items():
        if role == "privacy_projection" or filename in projected:
            continue
        projected[filename] = projection.project_file(artifact_dir / filename)
    manifest = privacy.projection_manifest(projected, projection=projection)
    manifest_path = artifact_dir / pipeline.GRADER_ARTIFACT_PATHS["privacy_projection"]
    manifest_path.write_bytes(privacy.rendered_json(manifest))
    manifest_bytes = manifest_path.read_bytes()
    projection.assert_safe(manifest_bytes)
    projected[manifest_path.name] = privacy.ProjectedArtifact(
        executed_sha256=privacy.sha256_bytes(manifest_bytes),
        projected_sha256=privacy.sha256_bytes(manifest_bytes),
        projected_bytes=len(manifest_bytes),
    )
    rows: list[dict[str, Any]] = []
    for role, filename in pipeline.GRADER_ARTIFACT_PATHS.items():
        rows.append({"role": role, "path": filename, **projected[filename].as_record()})
    return rows, projected


def run(args: argparse.Namespace) -> Path:
    evidence_root = args.evidence_root.resolve()
    mapping_path = args.mapping.resolve()
    bundle_path = args.bundle.resolve()
    artifact_dir = args.output_dir.resolve()
    if artifact_dir.exists() or not artifact_dir.is_relative_to(evidence_root):
        raise GraderDriverError("grader output must be a new directory below evidence_root")
    if not args.grader_id or not all(
        character.islower() or character.isdigit() or character in "._-"
        for character in args.grader_id
    ):
        raise GraderDriverError("grader_id must be a lowercase opaque identifier")

    mapping, bundle, _ = pipeline.verify_blind_mapping(mapping_path, evidence_root)
    mapped_bundle = pipeline.verify_artifact_ref(
        {"path": mapping["bundle"]["path"], "sha256": mapping["bundle"]["sha256"]},
        evidence_root,
        "grader mapped bundle",
    )
    if mapped_bundle != bundle_path:
        raise GraderDriverError("grader bundle differs from the private mapping")
    expected_environment, freeze = pipeline._grader_environment(
        evidence_root, args.grader_id, args.role
    )
    blind_grading = freeze["execution_bindings"]["blind_grading"]
    try:
        identity = roster.identity_from_contract(
            blind_grading, args.grader_id, args.role
        )
        run_order = pipeline.load_json(
            evidence_root.parent / "run-order.json", "grader run-order"
        )
        schedule_entry = roster.schedule_entry(
            run_order["grading"],
            run_order["core"]["runs"],
            run_order["randomization"]["seed_hex"],
            cell_id=mapping["cell_id"],
            grader_id=args.grader_id,
            role=args.role,
        )
        canary_manifest = pipeline.load_json(
            args.canary_manifest.resolve(), "grader availability canary"
        )
        roster.validate_canary_manifest(
            canary_manifest,
            contract=blind_grading,
            freeze_id=freeze["freeze_id"],
            codex={
                "version": freeze["codex"]["version"],
                "sha256": freeze["codex"]["sha256"],
            },
            evidence_root=evidence_root,
        )
    except roster.RosterError as exc:
        raise GraderDriverError(f"frozen grader identity/canary failed: {exc}") from exc
    if pipeline.sha256_file(Path(__file__).resolve()) != expected_environment["driver_sha256"]:
        raise GraderDriverError("grader driver bytes differ from the frozen harness")
    if (
        pipeline.sha256_file(Path(grading_one_shot.__file__).resolve())
        != expected_environment["grading_control_sha256"]
    ):
        raise GraderDriverError("grading exposure control bytes differ from the frozen harness")
    if (
        pipeline.sha256_file(pipeline.EVALS_ROOT / "schemas/grading-runner-entry.schema.json")
        != expected_environment["grading_runner_entry_schema_sha256"]
        or pipeline.sha256_file(
            pipeline.EVALS_ROOT / "schemas/grading-exposure-marker.schema.json"
        )
        != expected_environment["grading_exposure_marker_schema_sha256"]
    ):
        raise GraderDriverError("grading one-shot schemas differ from the frozen harness")
    _verify_codex(args.codex, expected_environment, freeze)
    basis = _adjudication_basis(
        role=args.role,
        independent_paths=[path.resolve() for path in args.independent_record],
        bundle_path=bundle_path,
        evidence_root=evidence_root,
        grader_id=args.grader_id,
    )

    model_temp_root = permissions.validate_model_temp_root(args.temp_root)
    permissions.validate_sensitive_paths([
        evidence_root,
        mapping_path,
        bundle_path,
        args.auth_file.resolve(),
        pipeline.REPOSITORY_ROOT.resolve(),
    ])
    artifact_dir.mkdir(parents=True, exist_ok=False)
    setattr(args, "_output_created_by_driver", True)
    temporary_root = Path(
        tempfile.mkdtemp(prefix="aimwright-grader-", dir=model_temp_root)
    ).resolve()
    atexit.register(shutil.rmtree, temporary_root, ignore_errors=True)
    workspace = temporary_root / "workspace"
    codex_home = temporary_root / "codex-home"
    preflight_home = temporary_root / "preflight-codex-home"
    host_home = temporary_root / "host-home"
    for directory in (workspace, codex_home, preflight_home, host_home):
        directory.mkdir(mode=0o700)

    workspace_files = {
        "blind-bundle.json": bundle_path.read_bytes(),
        "rubric.md": pipeline.DEFAULT_RUBRIC.read_bytes(),
        "grader-score-input.schema.json": pipeline.DEFAULT_GRADER_SCORE_SCHEMA.read_bytes(),
    }
    for name, content in workspace_files.items():
        (workspace / name).write_bytes(content)
    shutil.copy2(args.auth_file, codex_home / "auth.json")
    (codex_home / "auth.json").chmod(0o600)
    auth_secrets = app.auth_secret_values(args.auth_file)

    permission_config_path = codex_home / "config.toml"
    denied_roots = [
        app.REAL_HOME,
        pipeline.REPOSITORY_ROOT,
        evidence_root,
        mapping_path,
        bundle_path,
        args.auth_file.resolve(),
        codex_home / "auth.json",
        permission_config_path,
    ]
    try:
        binding = permissions.install_profile_config(
            codex_home=codex_home,
            workspace=workspace,
            plugin_roots=[],
            denied_roots=denied_roots,
            default_workspace_access="read",
            config_name="config.toml",
        )
    except permissions.PermissionProfileError as exc:
        raise GraderDriverError(f"cannot install grader permission profile: {exc}") from exc

    _write_json(artifact_dir / "permission-profile-manifest.json", binding.manifest)
    (artifact_dir / "permission-base-config.toml").write_bytes(binding.base_config_bytes)
    (artifact_dir / "permission-profile-fragment.toml").write_bytes(
        binding.profile_fragment_bytes
    )
    (artifact_dir / "permission-effective-config.toml").write_bytes(
        binding.config_path.read_bytes()
    )

    preflight_config = preflight_home / "config.toml"
    shutil.copy2(binding.config_path, preflight_config)
    preflight_binding = permissions.PermissionProfileBinding(
        preflight_config,
        binding.config_sha256,
        binding.base_config_sha256,
        binding.profile_fragment_sha256,
        binding.manifest,
        binding.base_config_bytes,
        binding.profile_fragment_bytes,
    )
    symlink_probe = workspace / ".denied-mapping-link"
    symlink_probe.symlink_to(mapping_path)
    denied_probes = [
        ("candidate-evaluation-source", Path(pipeline.__file__).resolve()),
        ("materialized-case-contract", mapping_path),
        ("real-auth", args.auth_file.resolve()),
        ("isolated-auth", (codex_home / "auth.json").resolve()),
        ("permission-config", binding.config_path.resolve()),
        ("candidate-source", _probe_file(pipeline.REPOSITORY_ROOT / "plugins/aimwright")),
        ("superpowers-source", _probe_file(pipeline.REPOSITORY_ROOT / "README.md")),
        ("symlink-escape", symlink_probe),
    ]
    preflight_server = app.AppServer(
        codex=args.codex.resolve(),
        codex_home=preflight_home,
        host_home=host_home,
        transcript_path=artifact_dir / "permission-preflight-transcript.jsonl",
        stderr_path=artifact_dir / "permission-preflight-stderr.log",
        tool_answers=[],
        process_cwd=workspace,
    )
    preflight_pid = preflight_server.process.pid
    try:
        preflight_server.initialize()
        preflight_result = app.run_permission_preflight(
            server=preflight_server,
            binding=preflight_binding,
            workspace=workspace,
            workspace_probe=workspace / "blind-bundle.json",
            arm_payload_probe=workspace / "rubric.md",
            denied_read_paths=denied_probes,
            outside_write_path=artifact_dir,
        )
    except (app.DriverError, app.ContaminationError) as exc:
        raise GraderDriverError(f"grader no-model permission preflight failed: {exc}") from exc
    finally:
        preflight_server.close()
        symlink_probe.unlink(missing_ok=True)
    _write_json(
        artifact_dir / "permission-preflight-capture.json",
        preflight_result["capture"],
    )

    prompt = pipeline.render_grader_prompt(
        bundle,
        pipeline.DEFAULT_RUBRIC.read_text(encoding="utf-8"),
        pipeline.load_json(pipeline.DEFAULT_GRADER_SCORE_SCHEMA, "grader score schema"),
    )
    (artifact_dir / "blind-bundle.json").write_bytes(bundle_path.read_bytes())
    (artifact_dir / "rubric.md").write_bytes(pipeline.DEFAULT_RUBRIC.read_bytes())
    (artifact_dir / "grader-score-input.schema.json").write_bytes(
        pipeline.DEFAULT_GRADER_SCORE_SCHEMA.read_bytes()
    )
    (artifact_dir / "rendered-prompt.txt").write_text(prompt, encoding="utf-8")

    started = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    started_monotonic = time.monotonic()
    server = app.AppServer(
        codex=args.codex.resolve(),
        codex_home=codex_home,
        host_home=host_home,
        transcript_path=artifact_dir / "transcript.jsonl",
        stderr_path=artifact_dir / "stderr.log",
        tool_answers=[],
        process_cwd=workspace,
    )
    scored_pid = server.process.pid
    thread_id: str | None = None
    turn_id: str | None = None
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
        start = server.request(
            "thread/start",
            thread_start_request,
            timeout=60,
        )
        _write_json(artifact_dir / "thread-start-request.json", thread_start_request)
        _write_json(artifact_dir / "thread-start-response.json", start)
        thread = start.get("thread")
        thread_id = thread.get("id") if isinstance(thread, dict) else None
        if not isinstance(thread_id, str):
            raise GraderDriverError("grader thread/start omitted a thread id")
        active = app.active_permission_profile_id(
            start.get("activePermissionProfile"), "grader thread/start"
        )
        if active != permissions.PLAN_PROFILE:
            raise GraderDriverError("grader thread did not activate eval_plan")
        if (
            start.get("model") != identity["model"]
            or start.get("modelProvider") != identity["provider"]
            or start.get("reasoningEffort") != identity["reasoning_effort"]
        ):
            raise GraderDriverError(
                "grader thread/start response differs from the frozen exact tuple"
            )
        # This is the irreversible model-exposure boundary.  The canonical
        # runner entry is durably occupied before the prompt can reach
        # ``turn/start``; any later timeout, malformed JSON, interruption, or
        # crash therefore cannot be retried under a new output directory.
        grading_one_shot.seal_exposure_marker(
            control_root=args.runner_control_dir,
            entry_path=args.runner_entry,
            evidence_root=evidence_root,
            freeze_id=mapping["freeze_id"],
            cell_id=mapping["cell_id"],
            grader_id=args.grader_id,
            role=args.role,
            schedule_entry=schedule_entry,
        )
        turn = server.request(
            "turn/start",
            {
                "threadId": thread_id,
                "input": [{"type": "text", "text": prompt}],
                "collaborationMode": app.collaboration_mode("plan"),
                "runtimeWorkspaceRoots": [str(workspace)],
            },
        )
        turn_value = turn.get("turn")
        turn_id = turn_value.get("id") if isinstance(turn_value, dict) else None
        if not isinstance(turn_id, str):
            raise GraderDriverError("grader turn/start omitted a turn id")
        server.wait_for(
            lambda value: value.get("method") == "turn/completed"
            and value.get("params", {}).get("turn", {}).get("id") == turn_id,
            timeout=args.timeout,
        )
    finally:
        server.close()
    process_exit = server.process.returncode
    if process_exit != 0 or thread_id is None or turn_id is None:
        raise GraderDriverError("grader scored app-server did not exit cleanly")
    finals, commands, _, tool_calls, user_waits = app.extract_evidence(server.events)
    if (
        len(finals) != 1
        or commands
        or tool_calls != 0
        or user_waits != 0
        or server.approval_requests
        or server.fallback_answers_used != 0
    ):
        raise GraderDriverError(
            "grader used a tool, requested input/approval, or emitted multiple finals"
        )
    if app.extract_skill_injections(server.stderr_lines):
        raise GraderDriverError("grader loaded an undeclared skill")
    final_text = finals[0]
    score = pipeline._validate_grader_score(
        pipeline.parse_json_bytes(final_text.encode("utf-8"), "grader final output"),
        bundle,
        label="grader final output",
    )
    (artifact_dir / "final-output.json").write_text(final_text, encoding="utf-8")
    (artifact_dir / "score-input.json").write_bytes(pipeline.rendered_json_bytes(score))
    _write_json(artifact_dir / "scored-process.json", {
        "process_id": scored_pid,
        "exit_code": process_exit,
        "thread_id": thread_id,
        "turn_id": turn_id,
        "thread_count": 1,
        "turn_count": 1,
    })
    if set(item.name for item in workspace.iterdir()) != set(workspace_files):
        raise GraderDriverError("grader workspace acquired an unexpected file")
    leaked = app.find_auth_leaks(artifact_dir, auth_secrets)
    if leaked:
        app.redact_auth_leaks(artifact_dir, auth_secrets)
        raise GraderDriverError("auth material reached grader artifacts")

    projection = _projection(
        temporary_root=temporary_root,
        workspace=workspace,
        codex_home=codex_home,
        preflight_home=preflight_home,
        host_home=host_home,
        artifact_dir=artifact_dir,
        evidence_root=evidence_root,
        mapping_path=mapping_path,
        bundle_path=bundle_path,
        auth_file=args.auth_file,
        codex=args.codex,
        session_alias=hashlib.sha256(thread_id.encode("utf-8")).hexdigest()[:16],
    )
    artifact_rows, commitments = _artifact_rows(artifact_dir, projection)
    projected_manifest = pipeline.load_json(
        artifact_dir / "permission-profile-manifest.json",
        "projected grader profile manifest",
    )
    projected_preflight = pipeline.load_json(
        artifact_dir / "permission-preflight-capture.json",
        "projected grader preflight",
    )
    profile_records = {
        role: next(item for item in artifact_rows if item["role"] == role)
        for role in (
            "profile_manifest", "profile_base_config", "profile_fragment",
            "profile_effective_config", "preflight_capture",
            "preflight_transcript", "preflight_stderr", "privacy_projection",
        )
    }
    process = {
        "exit_code": 0,
        "thread_started": True,
        "turn_completed": True,
        "final_message_count": 1,
        "tool_calls": 0,
        "user_input_requests": 0,
        "approval_requests": 0,
        "skill_injections": 0,
        "score_parsed": True,
        "output_leak_scan_passed": True,
    }
    execution = {
        "$schema": "./schemas/grader-execution.schema.json",
        "schema_version": 1,
        "kind": "aimwright-isolated-blind-grader-v1",
        "protocol_id": mapping["protocol_id"],
        "freeze_id": mapping["freeze_id"],
        "bundle_id": bundle["bundle_id"],
        "bundle_sha256": pipeline.sha256_file(bundle_path),
        "cell_id": mapping["cell_id"],
        "grader_id": args.grader_id,
        "role": args.role,
        "grader_identity": identity,
        "grading_schedule_entry": schedule_entry,
        "availability_canary": pipeline.artifact_ref(
            args.canary_manifest.resolve(), evidence_root
        ),
        "started_at": started,
        "duration_ms": max(0, int((time.monotonic() - started_monotonic) * 1000)),
        "environment": expected_environment,
        "isolation": {
            "fresh_codex_home": True,
            "fresh_workspace": True,
            "one_bundle_only": True,
            "user_memory_loaded": False,
            "unrelated_custom_skills_loaded": False,
            "network_enabled": False,
            "mapping_available_to_grader": False,
            "runtime_source_available_to_grader": False,
            "evaluation_source_available_to_grader": False,
            "model_process_cwd_is_workspace": True,
            "workspace_files": sorted(workspace_files),
            "permission_profile": {
                "id": permissions.PLAN_PROFILE,
                "config_source": "isolated-base-config",
                "config_sha256": profile_records["profile_effective_config"]["projected_sha256"],
                "base_config_sha256": profile_records["profile_base_config"]["projected_sha256"],
                "profile_fragment_sha256": profile_records["profile_fragment"]["projected_sha256"],
                "manifest_sha256": profile_records["profile_manifest"]["projected_sha256"],
                "executed_config_sha256": profile_records["profile_effective_config"]["executed_sha256"],
                "executed_base_config_sha256": profile_records["profile_base_config"]["executed_sha256"],
                "executed_profile_fragment_sha256": profile_records["profile_fragment"]["executed_sha256"],
                "executed_manifest_sha256": profile_records["profile_manifest"]["executed_sha256"],
                "root_access": "deny",
                "minimal_runtime_access": "read",
                "workspace_access": "read",
            },
            "preflight": {
                "passed": projected_preflight["passed"],
                "process_id": preflight_pid,
                "process_cwd_is_workspace": True,
                "isolated_from_scored_session": True,
                "capture_sha256": profile_records["preflight_capture"]["projected_sha256"],
                "transcript_sha256": profile_records["preflight_transcript"]["projected_sha256"],
                "stderr_sha256": profile_records["preflight_stderr"]["projected_sha256"],
            },
            "privacy_projection": {
                "algorithm": privacy.ALGORITHM,
                "namespace_root": privacy.SYNTHETIC_ROOT,
                "manifest_sha256": profile_records["privacy_projection"]["projected_sha256"],
            },
        },
        "session": {
            "process_id": scored_pid,
            "thread_id": thread_id,
            "turn_id": turn_id,
            "permission_profile": permissions.PLAN_PROFILE,
            "approval_policy": "never",
            "runtime_workspace_roots": 1,
            "thread_count": 1,
            "turn_count": 1,
            "ephemeral": True,
        },
        "adjudication_basis": basis,
        "artifacts": artifact_rows,
        "artifact_merkle_sha256": pipeline.grader_artifact_merkle(artifact_rows),
        "process": process,
    }
    pipeline.validate_with_schema(execution, pipeline.DEFAULT_GRADER_EXECUTION_SCHEMA)
    execution_path = artifact_dir / "grader-execution.json"
    execution_bytes = pipeline.rendered_json_bytes(execution)
    projection.assert_safe(execution_bytes)
    execution_path.write_bytes(execution_bytes)
    pipeline.verify_grader_execution(execution_path, bundle_path, evidence_root)
    shutil.rmtree(temporary_root, ignore_errors=True)
    return execution_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--mapping", type=Path, required=True)
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--grader-id", required=True)
    parser.add_argument("--role", choices=("independent", "adjudicator"), required=True)
    parser.add_argument("--canary-manifest", type=Path, required=True)
    parser.add_argument("--independent-record", type=Path, action="append", default=[])
    parser.add_argument(
        "--runner-control-dir",
        type=Path,
        required=True,
        help="canonical grading-runner control root; not an output selector",
    )
    parser.add_argument(
        "--runner-entry",
        type=Path,
        required=True,
        help="canonical immutable one-shot entry selected by grading_runner.py",
    )
    parser.add_argument("--codex", type=Path, default=DEFAULT_CODEX)
    parser.add_argument("--auth-file", type=Path, default=DEFAULT_AUTH)
    parser.add_argument("--temp-root", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=240.0)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    setattr(args, "_output_created_by_driver", False)
    try:
        path = run(args)
    except (
        GraderDriverError,
        pipeline.EvidenceError,
        permissions.PermissionProfileError,
        privacy.ProjectionError,
        grading_one_shot.GradingControlError,
        app.DriverError,
        OSError,
        UnicodeError,
    ) as exc:
        if getattr(args, "_output_created_by_driver", False) and args.output_dir.exists():
            shutil.rmtree(args.output_dir, ignore_errors=True)
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
