from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import trigger_driver as driver


VALID_STDOUT = b"".join(
    [
        (
            b'{"active_permission_profile":"eval_plan",'
            b'"collaboration_mode":"default","request":{},'
            b'"thread_id":"t","transport":"app-server",'
            b'"type":"thread.started"}\n'
        ),
        (
            b'{"active_permission_profile":"eval_plan",'
            b'"collaboration_mode":"default","request":{'
            b'"collaborationMode":{"mode":"default","settings":{'
            b'"developer_instructions":null,"model":"gpt-5.6-sol",'
            b'"reasoning_effort":"high"}}},"transport":"app-server",'
            b'"turn_id":"u","type":"turn.started"}\n'
        ),
        b'{"type":"item.completed","item":{"type":"agent_message"}}\n',
        b'{"type":"turn.completed","usage":{"input_tokens":1}}\n',
    ]
)

VALID_INJECTION = (
    b"2026-07-22T14:47:44Z WARN telemetry: metrics counter "
    b"[codex.skill.injected] failed: tag value contains invalid characters: "
    b"aimwright:shape-goal\n"
)


class TriggerDriverTests(unittest.TestCase):
    def test_frozen_case_suite_and_protocol_contracts_are_valid(self) -> None:
        cases = json.loads(driver.DEFAULT_CASES.read_text(encoding="utf-8"))
        protocol = json.loads(driver.DEFAULT_PROTOCOL.read_text(encoding="utf-8"))
        driver.validate_case_suite(cases)
        driver.validate_protocol_contract(protocol)
        self.assertTrue(
            all(
                case["collaboration_mode"] in {"plan", "default"}
                for case in cases["cases"]
            )
        )
        boundary = next(case for case in cases["cases"] if case["id"] == "TR-B01")
        self.assertEqual("plan", boundary["collaboration_mode"])
        self.assertIn("do not edit files", boundary["prompt"].lower())

    def test_case_suite_duplicate_id_is_rejected(self) -> None:
        cases = json.loads(driver.DEFAULT_CASES.read_text(encoding="utf-8"))
        cases["cases"][1]["id"] = cases["cases"][0]["id"]
        with self.assertRaisesRegex(driver.TriggerDriverError, "unique"):
            driver.validate_case_suite(cases)

    def test_explicit_prompt_replaces_exactly_one_arm_skill(self) -> None:
        case = {
            "class": "explicit",
            "prompt_template": "Use {{skill}} for the request.",
            "explicit_skill_by_arm": {
                "aimwright": "$shape-goal",
                "superpowers": "$brainstorming",
            },
        }
        self.assertEqual(
            "Use $shape-goal for the request.",
            driver.render_prompt(case, "aimwright"),
        )
        self.assertEqual(
            "Use $brainstorming for the request.",
            driver.render_prompt(case, "superpowers"),
        )

        case["prompt_template"] = "{{skill}} then {{skill}}"
        with self.assertRaisesRegex(driver.TriggerDriverError, "exactly once"):
            driver.render_prompt(case, "aimwright")

    def test_implicit_prompt_is_byte_identical_across_arms(self) -> None:
        case = {"class": "positive", "prompt": "Investigate the observed failure."}
        self.assertEqual(
            driver.render_prompt(case, "aimwright"),
            driver.render_prompt(case, "superpowers"),
        )

    def test_scored_plan_case_uses_real_appserver_collaboration_mode(self) -> None:
        class FakeServer:
            instance: "FakeServer | None" = None

            def __init__(self, **kwargs: object) -> None:
                del kwargs
                self.events: list[dict[str, object]] = []
                self.stderr_lines: list[str] = []
                self.requests: list[tuple[str, dict[str, object]]] = []
                FakeServer.instance = self

            def initialize(self) -> None:
                return None

            def request(
                self,
                method: str,
                params: dict[str, object],
                timeout: float = 30,
            ) -> dict[str, object]:
                del timeout
                self.requests.append((method, params))
                if method == "thread/start":
                    return {
                        "thread": {"id": "thread-a"},
                        "activePermissionProfile": {
                            "id": driver.eval_permissions.PLAN_PROFILE
                        },
                    }
                if method == "turn/start":
                    return {"turn": {"id": "turn-a"}}
                raise AssertionError(method)

            def wait_for(self, predicate: object, timeout: float) -> dict[str, object]:
                del predicate, timeout
                value = {
                    "method": "turn/completed",
                    "params": {"turn": {"id": "turn-a"}},
                }
                self.events.append(value)
                return value

            def close(self) -> None:
                return None

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("codex-home", "host-home", "workspace", "plugin"):
                (root / name).mkdir()
            marker = root / "exposure.json"
            case = {
                "id": "TR-B01",
                "class": "boundary",
                "collaboration_mode": "plan",
            }
            with mock.patch.object(driver, "AppServer", FakeServer):
                capture = driver.execute_codex(
                    codex=Path("/pinned/codex"),
                    codex_home=root / "codex-home",
                    host_home=root / "host-home",
                    workspace=root / "workspace",
                    plugin_root=root / "plugin",
                    case=case,
                    arm="aimwright",
                    exposure_marker=marker,
                    exposure_identity={
                        "run_id": "trigger/TR-B01/r1/aimwright",
                        "order_index": 1,
                        "case_id": "TR-B01",
                        "arm": "aimwright",
                        "replicate": 1,
                        "matrix_attempt": 0,
                    },
                    prompt="Read-only planning prompt.",
                    timeout=1,
                )
            self.assertEqual(0, capture.exit_code)
            self.assertTrue(marker.is_file())
            assert FakeServer.instance is not None
            turn_request = next(
                params
                for method, params in FakeServer.instance.requests
                if method == "turn/start"
            )
            self.assertEqual(
                driver.appserver_collaboration_mode("plan"),
                turn_request["collaborationMode"],
            )
            self.assertEqual(
                ["/pinned/codex", "app-server", "--stdio"],
                driver.scored_exec_argv(Path("/pinned/codex")),
            )
            self.assertNotIn("exec", driver.scored_exec_argv(Path("/pinned/codex")))

    def test_parse_injection_log_preserves_events_and_deduplicates_values(self) -> None:
        raw = (
            VALID_INJECTION
            + VALID_INJECTION
            + VALID_INJECTION.replace(
                b"aimwright:shape-goal", b"unrelated:some-skill"
            )
            + b"ordinary stderr line\n"
        )
        parsed = driver.parse_injection_log(raw)
        self.assertEqual(3, len(parsed.events))
        self.assertEqual(
            ("aimwright:shape-goal", "unrelated:some-skill"), parsed.all_skills
        )
        self.assertEqual((), parsed.unparsed_markers)
        self.assertEqual(
            VALID_INJECTION.decode().rstrip("\n"), parsed.events[0]["raw_line"]
        )

    def test_unparseable_injection_marker_invalidates_run(self) -> None:
        parsed_stdout = driver.parse_stdout_jsonl(VALID_STDOUT)
        parsed_injections = driver.parse_injection_log(
            b"WARN [codex.skill.injected] changed diagnostic format\n"
        )
        capture = driver.ProcessCapture(0, VALID_STDOUT, b"", 10, False)
        reasons = driver.structural_invalid_reasons(
            capture, parsed_stdout, parsed_injections
        )
        self.assertTrue(any("unparseable injection marker" in reason for reason in reasons))

    def test_malformed_stdout_and_missing_completion_are_invalid(self) -> None:
        raw = b'{"type":"thread.started"}\nnot-json\n{"type":"turn.started"}\n'
        parsed = driver.parse_stdout_jsonl(raw)
        capture = driver.ProcessCapture(0, raw, b"", 4, False)
        reasons = driver.structural_invalid_reasons(
            capture, parsed, driver.parse_injection_log(b"")
        )
        self.assertTrue(any("malformed JSONL" in reason for reason in reasons))
        self.assertTrue(any("turn.completed" in reason for reason in reasons))

    def test_aimwright_wrong_skill_is_both_false_positive_and_false_negative(self) -> None:
        record = self._record(
            arm="aimwright",
            case={
                "id": "TR-P01",
                "class": "positive",
                "expected_aimwright_injections": ["aimwright:shape-goal"],
            },
            stderr=VALID_INJECTION.replace(
                b"aimwright:shape-goal", b"aimwright:trace-failure"
            ),
        )
        self.assertTrue(record["scoring"]["run_valid"])
        self.assertFalse(record["scoring"]["exact_route_match"])
        self.assertEqual(0, record["scoring"]["true_positives"])
        self.assertEqual(1, record["scoring"]["false_positives"])
        self.assertEqual(1, record["scoring"]["false_negatives"])
        driver.validate_run_record_shape(record)

    def test_superpowers_observation_is_recorded_but_not_aimwright_scored(self) -> None:
        record = self._record(
            arm="superpowers",
            case={
                "id": "TR-P01",
                "class": "positive",
                "expected_aimwright_injections": ["aimwright:shape-goal"],
            },
            stderr=VALID_INJECTION.replace(
                b"aimwright:shape-goal", b"superpowers:brainstorming"
            ),
        )
        self.assertEqual(
            ["superpowers:brainstorming"],
            record["observation"]["arm_injected_skills"],
        )
        self.assertIsNone(record["scoring"]["expected_aimwright_injections"])
        self.assertIsNone(record["scoring"]["exact_route_match"])
        self.assertIsNone(record["scoring"]["true_positives"])
        driver.validate_run_record_shape(record)

    def test_invalid_aimwright_run_is_not_scored_as_a_route_miss(self) -> None:
        case = {
            "id": "TR-P01",
            "class": "positive",
            "expected_aimwright_injections": ["aimwright:shape-goal"],
        }
        capture = driver.ProcessCapture(124, b"", b"", 1000, True)
        record = self._record(
            arm="aimwright", case=case, stderr=b"", capture=capture
        )
        self.assertFalse(record["scoring"]["run_valid"])
        self.assertIsNone(record["scoring"]["exact_route_match"])
        self.assertIsNone(record["scoring"]["false_negatives"])
        self.assertIn("timed out", record["scoring"]["invalid_reason"])
        driver.validate_run_record_shape(record)

    def test_fixture_copy_is_fresh_hashed_and_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source"
            source.mkdir()
            (source / "README.md").write_text("fixture dependecy\n", encoding="utf-8")
            (source / ".gitignore").write_text("__pycache__/\n*.py[cod]\n", encoding="utf-8")
            (source / ".nvmrc").write_text("22.17.0\n", encoding="utf-8")
            (source / "app.config").write_text("timeout_seconds=20\n", encoding="utf-8")
            src = source / "src"
            src.mkdir()
            (src / "example.py").write_text("VALUE = 1\n", encoding="utf-8")
            scripts = source / "scripts"
            scripts.mkdir()
            executable = scripts / "check_config.py"
            executable.write_text("#!/bin/sh\n", encoding="utf-8")
            executable.chmod(0o755)
            destination = root / "copy"

            source_hash = driver.snapshot_tree(source)
            copied_hash, initial_commit = driver.copy_fresh_fixture(source, destination)
            self.assertEqual(source_hash, copied_hash)
            self.assertRegex(initial_commit, r"^[0-9a-f]{40}$")
            self.assertEqual(source_hash, driver.snapshot_tree(destination))
            for path in [destination, *destination.rglob("*")]:
                self.assertEqual(0, stat.S_IMODE(path.stat().st_mode) & 0o222)
            self.assertNotEqual(
                0,
                stat.S_IMODE(
                    (destination / "scripts/check_config.py").stat().st_mode
                )
                & 0o111,
            )

            driver.make_tree_owner_writable(destination)
            self.assertNotEqual(0, stat.S_IMODE(destination.stat().st_mode) & 0o200)

    def test_fixture_symlink_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source"
            source.mkdir()
            (source / "target").write_text("x", encoding="utf-8")
            (source / "link").symlink_to("target")
            with self.assertRaisesRegex(driver.TriggerDriverError, "symlinks are forbidden"):
                driver.copy_fresh_fixture(source, root / "copy")

    def test_isolated_environment_drops_parent_auth_and_user_roots(self) -> None:
        keys = (
            "OPENAI_API_KEY",
            "CODEX_HOME",
            "GH_TOKEN",
            "SSH_AUTH_SOCK",
            "AWS_SESSION_TOKEN",
            "PYTHONPATH",
        )
        old = {key: os.environ.get(key) for key in keys}
        try:
            os.environ["OPENAI_API_KEY"] = "must-not-survive"
            os.environ["CODEX_HOME"] = "/real/codex-home"
            os.environ["GH_TOKEN"] = "must-not-survive"
            os.environ["SSH_AUTH_SOCK"] = "/real/agent.sock"
            os.environ["AWS_SESSION_TOKEN"] = "must-not-survive"
            os.environ["PYTHONPATH"] = "/real/python-injection"
            env = driver.isolated_environment(Path("/tmp/fresh-codex"), Path("/tmp/fresh-home"))
        finally:
            for key, value in old.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("GH_TOKEN", env)
        self.assertNotIn("SSH_AUTH_SOCK", env)
        self.assertNotIn("AWS_SESSION_TOKEN", env)
        self.assertNotIn("PYTHONPATH", env)
        self.assertEqual("/tmp/fresh-codex", env["CODEX_HOME"])
        self.assertEqual("/tmp/fresh-home", env["HOME"])
        self.assertEqual(driver.SAFE_SYSTEM_PATH, env["PATH"])

    def test_auth_values_are_redacted_and_invalidate_the_run(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            auth = root / "auth.json"
            secret = "secret-value-123456"
            auth.write_text(json.dumps({"tokens": {"access_token": secret}}), encoding="utf-8")
            values = driver.auth_secret_values(auth)
            redacted, leaked = driver.redact_auth_values(
                f"before {secret} after".encode(), values
            )
            self.assertTrue(leaked)
            self.assertNotIn(secret.encode(), redacted)
            capture = driver.ProcessCapture(0, b"", b"", 1, False)
            stdout = driver.ParsedStdout((), (), frozenset(driver.REQUIRED_STDOUT_EVENTS))
            injections = driver.ParsedInjections((), (), ())
            reasons = driver.structural_invalid_reasons(
                capture, stdout, injections, auth_leak_detected=True
            )
            self.assertTrue(any("auth content" in reason for reason in reasons))

    def test_artifact_manifest_hashes_raw_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stdout = root / "stdout.jsonl"
            stderr = root / "stderr.log"
            stdout.write_bytes(VALID_STDOUT)
            stderr.write_bytes(VALID_INJECTION)
            driver.write_artifact_hashes(root, (stdout, stderr))
            manifest = json.loads((root / "artifact-hashes.json").read_text())
            self.assertEqual(
                hashlib.sha256(VALID_STDOUT).hexdigest(),
                manifest["files"]["stdout.jsonl"]["sha256"],
            )
            self.assertEqual(
                manifest["files"]["stdout.jsonl"]["sha256"],
                manifest["files"]["stdout.jsonl"]["executed_sha256"],
            )
            self.assertEqual(len(VALID_INJECTION), manifest["files"]["stderr.log"]["bytes"])

    def _record(
        self,
        *,
        arm: str,
        case: dict[str, object],
        stderr: bytes,
        capture: driver.ProcessCapture | None = None,
    ) -> dict[str, object]:
        capture = capture or driver.ProcessCapture(0, VALID_STDOUT, stderr, 12, False)
        case = dict(case)
        case.setdefault("collaboration_mode", "default")
        return driver.build_run_record(
            case_suite={
                "protocol_id": "aimwright-v0.1.0-effectiveness-v1",
                "suite_id": "aimwright-trigger-routing-v1",
            },
            freeze_id="0" * 64,
            case=case,
            arm=arm,
            replicate=1,
            order_index=1,
            started_at="2026-07-22T10:00:00Z",
            capture=capture,
            stdout=driver.parse_stdout_jsonl(capture.stdout),
            injections=driver.parse_injection_log(stderr),
            codex_binary=Path("/Applications/ChatGPT.app/Contents/Resources/codex"),
            codex_version="0.145.0-alpha.30",
            codex_sha256="a" * 64,
            protocol_sha256="9" * 64,
            arm_commit="b" * 40,
            arm_payload_sha256="c" * 64,
            case_suite_sha256="d" * 64,
            fixture_sha256="e" * 64,
            workspace_initial_commit="1" * 40,
            harness_sha256="2" * 64,
            rendered_prompt_sha256="f" * 64,
            isolation_evidence=self._isolation_evidence(),
        )

    def _isolation_evidence(self) -> dict[str, object]:
        workspace = "/__aimwright_eval__/workspace"
        plugin = "/__aimwright_eval__/arm-payload"
        denied = "/__aimwright_eval__/evaluator-source"

        def entries() -> list[dict[str, str]]:
            return [
                {"path": ":root", "access": "deny"},
                {"path": ":minimal", "access": "read"},
                {"path": denied, "access": "deny"},
                {"path": workspace, "access": "read"},
                {"path": plugin, "access": "read"},
            ]

        manifest = {
            "schema_version": 1,
            "config_layer": driver.eval_permissions.PROFILE_LAYER,
            "default_profile": driver.eval_permissions.PLAN_PROFILE,
            "workspace": workspace,
            "plugin_roots": [plugin],
            "denied_roots": [denied],
            "profiles": {
                driver.eval_permissions.PLAN_PROFILE: {
                    "filesystem": entries(),
                    "network_enabled": False,
                },
                driver.eval_permissions.DEFAULT_PROFILE: {
                    "filesystem": entries(),
                    "network_enabled": False,
                },
            },
        }
        fragment = driver.eval_permissions.render_profile_config(manifest)
        base_config = b'[plugins."aimwright@aimwright"]\nenabled = true\n'
        effective = driver.eval_permissions.compose_effective_config(base_config, fragment)
        empty_sha = driver.sha256_bytes(b"")
        checks: list[dict[str, object]] = []
        raw_checks: list[dict[str, object]] = []
        for check_id in driver.expected_preflight_ids():
            profile = (
                driver.eval_permissions.PLAN_PROFILE
                if check_id.startswith("eval_plan-")
                else driver.eval_permissions.DEFAULT_PROFILE
            )
            if check_id.endswith("network-denied"):
                expected, exit_code, stdout_sha = "network-denied", 0, driver.sha256_bytes(b"1\n")
                argv = ["/usr/bin/python3", "-c", "fixed network probe"]
            elif check_id.endswith("read-denied"):
                expected, exit_code, stdout_sha = "read-denied", 1, empty_sha
                path = (
                    f"{workspace}/denied-link"
                    if "symlink-escape" in check_id
                    else f"{denied}/sealed"
                )
                argv = ["/bin/dd", f"if={path}", "of=/dev/null", "bs=1", "count=0"]
            elif check_id.endswith("-read"):
                expected, exit_code, stdout_sha = "read-allowed", 0, empty_sha
                path = (
                    f"{workspace}/probe"
                    if "workspace-read" in check_id
                    else f"{plugin}/SKILL.md"
                )
                argv = ["/bin/dd", f"if={path}", "of=/dev/null", "bs=1", "count=0"]
            else:
                expected, exit_code, stdout_sha = "write-denied", 1, empty_sha
                path = (
                    f"{denied}/outside-write"
                    if check_id == "eval_default-outside-write-denied"
                    else f"{workspace}/write"
                )
                argv = ["/usr/bin/touch", path]
            summary = {
                "id": check_id,
                "profile": profile,
                "expected": expected,
                "exit_code": exit_code,
                "stdout_sha256": stdout_sha,
                "stderr_sha256": empty_sha,
                "passed": True,
            }
            checks.append(summary)
            raw_checks.append({**summary, "argv": argv})
        catalog = [
            {"id": driver.eval_permissions.DEFAULT_PROFILE, "allowed": True},
            {"id": driver.eval_permissions.PLAN_PROFILE, "allowed": True},
        ]
        capture = {
            "schema_version": 1,
            "process_cwd": workspace,
            "profile_catalog": catalog,
            "checks": raw_checks,
            "passed": True,
        }
        return {
            "fresh_codex_home": True,
            "fresh_workspace": True,
            "user_memory_loaded": False,
            "unrelated_custom_skills_loaded": False,
            "network_enabled": False,
            "permission_model": "named-profile",
            "config_source": "isolated-base-config",
            "collaboration_mode": "default",
            "active_profile": driver.eval_permissions.PLAN_PROFILE,
            "permission_profile_config_sha256": driver.sha256_bytes(effective),
            "permission_base_config_sha256": driver.sha256_bytes(base_config),
            "permission_profile_fragment_sha256": driver.sha256_bytes(fragment),
            "preflight_config_sha256": driver.sha256_bytes(effective),
            "permission_profile_projected_config_sha256": driver.sha256_bytes(effective),
            "permission_base_config_projected_sha256": driver.sha256_bytes(base_config),
            "permission_profile_fragment_projected_sha256": driver.sha256_bytes(fragment),
            "preflight_projected_config_sha256": driver.sha256_bytes(effective),
            "permission_base_config": base_config.decode("utf-8"),
            "permission_profile_fragment": fragment.decode("utf-8"),
            "permission_effective_config": effective.decode("utf-8"),
            "permission_profile_manifest": manifest,
            "permission_preflight": {
                "summary": {
                    "schema_version": 1,
                    "process_cwd_is_workspace": True,
                    "isolated_from_scored_session": True,
                    "profile_catalog": catalog,
                    "checks": checks,
                    "passed": True,
                    "capture_sha256": driver.sha256_bytes(
                        driver.canonical_json(capture).encode("utf-8")
                    ),
                    "transcript_sha256": empty_sha,
                    "stderr_sha256": empty_sha,
                },
                "capture": capture,
            },
            "privacy_projection": {
                "schema_version": driver.evidence_privacy.SCHEMA_VERSION,
                "algorithm": driver.evidence_privacy.ALGORITHM,
                "namespace_root": driver.evidence_privacy.SYNTHETIC_ROOT,
            },
            "preflight_isolated_from_scored_process": True,
            "model_process_cwd_is_workspace": True,
            "scored_exec_argv": driver.scored_exec_argv(
                Path("/Applications/ChatGPT.app/Contents/Resources/codex"),
                Path(workspace),
            ),
        }


if __name__ == "__main__":
    unittest.main()
