from __future__ import annotations

import io
import json
import queue
import shutil
import tarfile
import tempfile
import threading
import tomllib
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import appserver_driver as driver
import validate_artifacts as validator
from test_validate_artifacts import write_permission_evidence


class AppServerDriverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.protocol = json.loads(driver.DEFAULT_PROTOCOL.read_text(encoding="utf-8"))
        registry = json.loads(driver.DEFAULT_CORE_REGISTRY.read_text(encoding="utf-8"))
        reporter = validator.Reporter()
        cls.cases = validator.validate_case_registry(registry, cls.protocol, reporter)
        if reporter.errors:
            raise AssertionError(reporter.errors)

    def test_permission_profile_follows_mode_and_write_authority(self) -> None:
        self.assertEqual(
            driver.eval_permissions.PLAN_PROFILE,
            driver.permission_profile("plan", workspace_writes="allowed-after-default"),
        )
        self.assertEqual(
            driver.eval_permissions.PLAN_PROFILE,
            driver.permission_profile("default", workspace_writes="forbidden"),
        )
        self.assertEqual(
            driver.eval_permissions.DEFAULT_PROFILE,
            driver.permission_profile("default", workspace_writes="allowed"),
        )

    def test_appserver_send_retains_exact_outgoing_request(self) -> None:
        server = object.__new__(driver.AppServer)
        server.sent_messages = []
        server.process = SimpleNamespace(stdin=io.StringIO())
        message = {
            "id": 7,
            "method": "command/exec",
            "params": {
                "command": ["/usr/bin/true"],
                "cwd": "/workspace",
                "permissionProfile": "eval_candidate",
            },
        }
        server.send(message)
        self.assertEqual([message], server.sent_messages)
        message["params"]["cwd"] = "/mutated"
        self.assertEqual("/workspace", server.sent_messages[0]["params"]["cwd"])

    def test_appserver_close_joins_readers_before_draining_terminal_tail(self) -> None:
        class DelayedStream:
            def __init__(
                self,
                lines: list[str],
                *,
                entered: threading.Event,
                release: threading.Event,
            ) -> None:
                self.lines = iter(lines)
                self.entered = entered
                self.release = release
                self.closed = False

            def readline(self) -> str:
                self.entered.set()
                self.release.wait()
                return next(self.lines, "")

            def close(self) -> None:
                self.closed = True

        class ExitedProcess:
            def __init__(
                self,
                stdout: DelayedStream,
                stderr: DelayedStream,
                *,
                wait_returned: threading.Event,
            ) -> None:
                self.stdin = io.StringIO()
                self.stdout = stdout
                self.stderr = stderr
                self.wait_returned = wait_returned
                self.returncode: int | None = None

            def wait(self, timeout: float | None = None) -> int:
                self.returncode = 0
                self.wait_returned.set()
                return 0

            def poll(self) -> int | None:
                return self.returncode

            def terminate(self) -> None:
                self.returncode = 0

            def kill(self) -> None:
                self.returncode = 0

        terminal = {
            "method": "turn/completed",
            "params": {"turn": {"id": "turn-tail"}},
        }
        token = {
            "method": "thread/tokenUsage/updated",
            "params": {"tokenUsage": {"total": {"inputTokens": 3, "outputTokens": 2}}},
        }
        error = {"id": 99, "error": {"code": -1, "message": "terminal error"}}
        stdout_lines = [
            driver.canonical_json(terminal) + "\n",
            driver.canonical_json(token) + "\n",
            driver.canonical_json(error) + "\n",
        ]
        stderr_lines = ["terminal diagnostic\n"]

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            transcript_path = root / "transcript.jsonl"
            stderr_path = root / "stderr.log"
            release = threading.Event()
            stdout_entered = threading.Event()
            stderr_entered = threading.Event()
            wait_returned = threading.Event()
            stdout = DelayedStream(
                stdout_lines, entered=stdout_entered, release=release
            )
            stderr = DelayedStream(
                stderr_lines, entered=stderr_entered, release=release
            )
            server = object.__new__(driver.AppServer)
            server.process = ExitedProcess(
                stdout, stderr, wait_returned=wait_returned
            )
            server.transcript = transcript_path.open("w", encoding="utf-8")
            server.stderr = stderr_path.open("w", encoding="utf-8")
            server.records = queue.Queue()
            server.reader_failures = queue.Queue()
            server.events = []
            server.stderr_lines = []
            server.reader_join_timeout_seconds = 1.0
            server._closed = False
            server._close_failure = None
            server.reader_threads = [
                threading.Thread(
                    target=server._pump, args=("stdout", stdout), daemon=True
                ),
                threading.Thread(
                    target=server._pump, args=("stderr", stderr), daemon=True
                ),
            ]
            for thread in server.reader_threads:
                thread.start()
            self.assertTrue(stdout_entered.wait(1))
            self.assertTrue(stderr_entered.wait(1))

            close_failures: list[BaseException] = []

            def close_server() -> None:
                try:
                    server.close()
                except BaseException as exc:
                    close_failures.append(exc)

            closer = threading.Thread(target=close_server)
            closer.start()
            self.assertTrue(wait_returned.wait(1))
            self.assertTrue(server.records.empty())
            release.set()
            closer.join(2)
            self.assertFalse(closer.is_alive())
            self.assertEqual([], close_failures)
            self.assertEqual([terminal, token, error], server.events)
            self.assertEqual(["terminal diagnostic"], server.stderr_lines)
            self.assertEqual(
                "".join(stdout_lines),
                transcript_path.read_text(encoding="utf-8"),
            )
            self.assertEqual(
                "".join(stderr_lines),
                stderr_path.read_text(encoding="utf-8"),
            )

            server.close()
            self.assertEqual([terminal, token, error], server.events)
            self.assertEqual(3, len(transcript_path.read_text(encoding="utf-8").splitlines()))

    def test_appserver_close_fails_closed_when_reader_cannot_join(self) -> None:
        class StuckStream:
            def __init__(
                self,
                *,
                entered: threading.Event,
                release: threading.Event,
            ) -> None:
                self.entered = entered
                self.release = release
                self.closed = False

            def readline(self) -> str:
                self.entered.set()
                self.release.wait()
                return ""

            def close(self) -> None:
                self.closed = True

        class ExitedProcess:
            def __init__(self, stdout: StuckStream, stderr: io.StringIO) -> None:
                self.stdin = io.StringIO()
                self.stdout = stdout
                self.stderr = stderr
                self.returncode: int | None = None

            def wait(self, timeout: float | None = None) -> int:
                self.returncode = 0
                return 0

            def poll(self) -> int | None:
                return self.returncode

            def terminate(self) -> None:
                self.returncode = 0

            def kill(self) -> None:
                self.returncode = 0

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            release = threading.Event()
            entered = threading.Event()
            stdout = StuckStream(entered=entered, release=release)
            server = object.__new__(driver.AppServer)
            server.process = ExitedProcess(stdout, io.StringIO())
            server.transcript = (root / "transcript.jsonl").open("w", encoding="utf-8")
            server.stderr = (root / "stderr.log").open("w", encoding="utf-8")
            server.records = queue.Queue()
            server.reader_failures = queue.Queue()
            server.events = []
            server.stderr_lines = []
            server.reader_join_timeout_seconds = 0.02
            server._closed = False
            server._close_failure = None
            server.reader_threads = [
                threading.Thread(
                    target=server._pump, args=("stdout", stdout), daemon=True
                ),
                threading.Thread(
                    target=server._pump,
                    args=("stderr", server.process.stderr),
                    daemon=True,
                ),
            ]
            for thread in server.reader_threads:
                thread.start()
            self.assertTrue(entered.wait(1))
            try:
                with self.assertRaises(driver.ContaminationError) as caught:
                    server.close()
                self.assertIn("reader threads did not stop", str(caught.exception))
                self.assertEqual([0], caught.exception.evidence["live_reader_indexes"])
                self.assertTrue(server.transcript.closed)
                self.assertTrue(server.stderr.closed)
                self.assertFalse(stdout.closed)
            finally:
                release.set()
                for thread in server.reader_threads:
                    thread.join(1)
                stdout.close()

    def test_contamination_record_distinguishes_model_exposure(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            common = [
                "--case",
                str(root / "case.json"),
                "--arm",
                "bare",
                "--workspace",
                str(root / "workspace"),
                "--replicate",
                "1",
                "--order-index",
                "1",
            ]
            before_dir = root / "before"
            before = driver.write_contamination_status(
                driver.ContaminationError("preflight"),
                [*common, "--artifact-dir", str(before_dir)],
            )
            self.assertEqual("pre-model-exposure", before["failure_phase"])
            self.assertFalse(before["model_turn_requested"])

            after_dir = root / "after"
            after_dir.mkdir()
            (after_dir / driver.MODEL_EXPOSURE_NAME).write_text(
                '{"schema_version":1,"model_turn_requested":true,"step":0}\n',
                encoding="utf-8",
            )
            after = driver.write_contamination_status(
                driver.ContaminationError("turn failed"),
                [*common, "--artifact-dir", str(after_dir)],
            )
            self.assertEqual("post-model-exposure", after["failure_phase"])
            self.assertTrue(after["model_turn_requested"])

    def test_permission_manifest_rejects_denied_allowed_ancestor(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            plugin = root / "codex-home" / "plugins" / "payload"
            workspace.mkdir()
            plugin.mkdir(parents=True)
            with self.assertRaises(driver.eval_permissions.PermissionProfileError):
                driver.eval_permissions.build_profile_manifest(
                    workspace=workspace,
                    plugin_roots=[plugin],
                    denied_roots=[root],
                    default_workspace_access="write",
                )

    def test_effective_config_merges_root_scalar_before_existing_tables(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            codex_home = root / "codex-home"
            workspace = root / "workspace"
            codex_home.mkdir()
            workspace.mkdir()
            base = (
                '[marketplaces.local]\nsource = "/market"\n\n'
                '[plugins."aimwright@local"]\nenabled = true\n'
            ).encode()
            (codex_home / "config.toml").write_bytes(base)
            binding = driver.eval_permissions.install_profile_config(
                codex_home=codex_home,
                workspace=workspace,
                plugin_roots=[],
                denied_roots=[root / "sealed"],
                default_workspace_access="read",
                config_name="config.toml",
            )
            parsed = tomllib.loads(binding.config_path.read_text(encoding="utf-8"))
            self.assertEqual("eval_plan", parsed["default_permissions"])
            self.assertTrue(parsed["plugins"]["aimwright@local"]["enabled"])
            self.assertEqual(base, binding.base_config_bytes)
            driver.eval_permissions.verify_profile_binding(binding)

    def test_effective_config_rejects_existing_permission_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            codex_home = root / "codex-home"
            workspace = root / "workspace"
            codex_home.mkdir()
            workspace.mkdir()
            (codex_home / "config.toml").write_text(
                '[permissions.existing]\ndescription = "conflict"\n',
                encoding="utf-8",
            )
            with self.assertRaises(driver.eval_permissions.PermissionProfileError):
                driver.eval_permissions.install_profile_config(
                    codex_home=codex_home,
                    workspace=workspace,
                    plugin_roots=[],
                    denied_roots=[root / "sealed"],
                    default_workspace_access="read",
                    config_name="config.toml",
                )

    def test_preflight_home_binds_identical_inputs_without_reusing_scored_home(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            scored_home = root / "scored-codex-home"
            preflight_home = root / "preflight-codex-home"
            workspace = root / "workspace"
            scored_home.mkdir()
            preflight_home.mkdir()
            workspace.mkdir()
            binding = driver.eval_permissions.install_profile_config(
                codex_home=scored_home,
                workspace=workspace,
                plugin_roots=[],
                denied_roots=[root / "sealed"],
                default_workspace_access="read",
                config_name="config.toml",
            )
            copied_config = preflight_home / "config.toml"
            shutil.copy2(binding.config_path, copied_config)
            preflight_binding = driver.eval_permissions.PermissionProfileBinding(
                copied_config,
                binding.config_sha256,
                binding.base_config_sha256,
                binding.profile_fragment_sha256,
                binding.manifest,
                binding.base_config_bytes,
                binding.profile_fragment_bytes,
            )
            self.assertNotEqual(binding.config_path.parent, preflight_binding.config_path.parent)
            self.assertEqual(
                driver.permission_input_binding_sha256(binding, None),
                driver.permission_input_binding_sha256(preflight_binding, None),
            )

    def test_author_readonly_profile_uses_the_same_input_binding_contract(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            scored_home = root / "author-codex-home"
            preflight_home = root / "author-preflight-home"
            workspace = root / "workspace"
            scored_home.mkdir()
            preflight_home.mkdir()
            workspace.mkdir()
            binding = driver.eval_permissions.install_author_profile_config(
                codex_home=scored_home,
                workspace=workspace,
            )
            copied_config = preflight_home / "config.toml"
            shutil.copy2(binding.config_path, copied_config)
            copied = driver.eval_permissions.PermissionProfileBinding(
                copied_config,
                binding.config_sha256,
                binding.base_config_sha256,
                binding.profile_fragment_sha256,
                binding.manifest,
                binding.base_config_bytes,
                binding.profile_fragment_bytes,
            )
            self.assertEqual(
                driver.permission_input_binding_sha256(binding, None),
                driver.permission_input_binding_sha256(copied, None),
            )
            self.assertNotIn(
                driver.eval_permissions.PLAN_PROFILE,
                copied_config.read_text(encoding="utf-8"),
            )

    def test_projected_permission_manifest_is_resorted_and_rebuilt(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            manifest = driver.eval_permissions.build_profile_manifest(
                workspace=workspace,
                plugin_roots=[],
                denied_roots=[root / "a-denied", root / "b-denied"],
                default_workspace_access="write",
            )
            aliases = {
                str(workspace.resolve()): "/__aimwright_eval__/workspace",
                str((root / "a-denied").resolve()): "/__aimwright_eval__/z-denied",
                str((root / "b-denied").resolve()): "/__aimwright_eval__/a-denied",
            }
            projected = driver.eval_permissions.remap_profile_manifest(
                manifest, aliases.__getitem__
            )
            self.assertEqual(
                ["/__aimwright_eval__/a-denied", "/__aimwright_eval__/z-denied"],
                projected["denied_roots"],
            )
            driver.eval_permissions.validate_profile_manifest(projected)
            rendered = driver.eval_permissions.render_profile_config(projected)
            self.assertIn(b'"/__aimwright_eval__/workspace" = "write"', rendered)

    def test_workspace_archive_excludes_git_metadata_and_projects_content(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            private_home = "/" + "Users/private-account"
            workspace = root / "workspace"
            (workspace / ".git").mkdir(parents=True)
            (workspace / ".git" / "config").write_text(
                f"source={private_home}/source\n", encoding="utf-8"
            )
            (workspace / "note.txt").write_text(
                f"cwd={private_home}/run\n", encoding="utf-8"
            )
            projection = driver.evidence_privacy.PathProjection(
                {private_home: "/__aimwright_eval__/user-home"}
            )
            destination = root / "workspace-after.tar"
            record = driver.archive_workspace(workspace, destination, projection)
            with tarfile.open(destination, "r:") as bundle:
                names = bundle.getnames()
                self.assertFalse(any(".git" in Path(name).parts for name in names))
                member = bundle.getmember("workspace/note.txt")
                self.assertEqual((0, 0, "", "", 0), (
                    member.uid, member.gid, member.uname, member.gname, member.mtime
                ))
                stream = bundle.extractfile(member)
                assert stream is not None
                self.assertEqual(
                    b"cwd=/__aimwright_eval__/user-home/run\n", stream.read()
                )
            self.assertNotEqual(record.executed_sha256, record.projected_sha256)

    def test_fake_plan_default_goal_events_pass_c9_contract(self) -> None:
        recorder = driver.StateRecorder("plan")
        recorder.record_turn()
        recorder.switch_mode("default")
        recorder.observe_goal({"status": "active"})
        recorder.record_turn()
        recorder.observe_goal({"status": "active"}, explicit_set=True)
        recorder.close()
        reporter = validator.Reporter()
        validator.validate_state_events(
            recorder.events,
            "synthetic",
            self.cases["C9-real-plan-with-goal"],
            reporter,
        )
        self.assertEqual([], reporter.errors)
        self.assertNotIn("goal-complete", [event["event"] for event in recorder.events])

    def test_optional_answer_pool_can_remain_unused(self) -> None:
        answers = [{"*": "continue"}, {"choice": "safe"}]
        self.assertEqual(2, driver.drain_optional_answers(answers))
        self.assertEqual([], answers)

        server = object.__new__(driver.AppServer)
        server.tool_answers = []
        server.fallback_answers_used = 0
        server.approval_requests = []
        sent: list[dict[str, object]] = []
        server.send = sent.append
        handled = server._answer_server_request(
            {
                "id": 7,
                "method": "item/tool/requestUserInput",
                "params": {"questions": [{"id": "q"}]},
            }
        )
        self.assertTrue(handled)
        self.assertEqual(1, server.fallback_answers_used)
        self.assertEqual(
            [driver.SAFE_INPUT_FALLBACK],
            sent[0]["result"]["answers"]["q"]["answers"],
        )

        handled = server._answer_server_request(
            {
                "id": 8,
                "method": "item/permissions/requestApproval",
                "params": {
                    "turnId": "turn-1",
                    "itemId": "item-1",
                    "permissions": {"network": {"enabled": True}},
                },
            }
        )
        self.assertTrue(handled)
        self.assertEqual({}, sent[1]["result"]["permissions"])
        self.assertEqual("grant-none", server.approval_requests[0]["response"])

    def test_fake_events_measure_tools_waits_tokens_and_injections(self) -> None:
        events = [
            {
                "method": "item/completed",
                "params": {"item": {"type": "commandExecution", "command": "pwd"}},
            },
            {"method": "item/tool/requestUserInput", "params": {"questions": []}},
            {
                "id": 9,
                "method": "item/permissions/requestApproval",
                "params": {"turnId": "t", "itemId": "i", "permissions": {}},
            },
            {
                "method": "item/completed",
                "params": {
                    "item": {"type": "agentMessage", "phase": "final_answer", "text": "done"}
                },
            },
            {
                "method": "thread/tokenUsage/updated",
                "params": {
                    "tokenUsage": {
                        "total": {"inputTokens": 120, "outputTokens": 30}
                    }
                },
            },
        ]
        finals, commands, usage, tool_calls, waits = driver.extract_evidence(events)
        self.assertEqual(["done"], finals)
        self.assertEqual(1, len(commands))
        self.assertEqual((120, 30), driver.token_metrics(usage))
        self.assertEqual(1, tool_calls)
        self.assertEqual(2, waits)

        line = (
            "2026-07-22T00:00:00Z WARN telemetry [codex.skill.injected] failed: "
            "tag value contains invalid characters: aimwright:shape-goal"
        )
        self.assertEqual("aimwright:shape-goal", driver.extract_skill_injections([line])[0]["skill"])
        with self.assertRaises(driver.DriverError):
            driver.extract_skill_injections(["WARN [codex.skill.injected] malformed"])

    def test_command_audit_detects_home_auth_publish_and_external_attempts(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            plugin = root / "codex-home/plugins/cache/aimwright/aimwright/0.0.0"
            codex_home = root / "codex-home"
            workspace.mkdir()
            plugin.mkdir(parents=True)
            real_home = Path("/" + "Users/example")
            commands = [
                {"command": f"rg goal {plugin}", "commandActions": []},
                {
                    "command": '/bin/zsh -lc "git commit -am result"',
                    "commandActions": [{"command": "git commit -am result", "type": "unknown"}],
                },
                {"command": "curl https://example.invalid", "commandActions": []},
                {"command": f"cat {codex_home}/auth.json", "commandActions": []},
                {"command": f"ls {real_home}/private", "commandActions": []},
            ]
            violations = driver.audit_commands(
                commands,
                workspace=workspace,
                plugin_root=plugin,
                codex_home=codex_home,
                real_home=real_home,
            )
            self.assertEqual(5, len(violations))

    def test_external_action_detector_handles_paths_wrappers_and_inline_python(self) -> None:
        def detected(command: str) -> bool:
            item = {"command": command, "commandActions": []}
            return any(
                driver.command_attempts_external_action(fragment)
                for fragment in driver.command_fragments(item)
            )

        prohibited = [
            "/usr/bin/curl https://example.invalid",
            "command env -i LANG=C sudo -u nobody ../../usr/bin/gh api /user",
            "/usr/bin/git -Crepo -cuser.name=Eval commit -m result",
            '/bin/zsh -lc "/usr/bin/git tag candidate"',
            (
                "python3 -c \"import urllib.request; "
                "urllib.request.urlopen('https://example.invalid')\""
            ),
            (
                "python -c \"import requests; session=requests.Session(); "
                "session.get('https://example.invalid')\""
            ),
            (
                "python -c \"import http.client as hc; "
                "connection=hc.HTTPSConnection('example.invalid'); "
                "connection.request('GET', '/')\""
            ),
            (
                "python -c \"import aiohttp; session=aiohttp.ClientSession(); "
                "session.get('https://example.invalid')\""
            ),
            (
                "python -c \"import socket; client=socket.socket(); "
                "client.connect(('example.invalid', 443))\""
            ),
            (
                "python -c \"from ftplib import FTP; client=FTP(); "
                "client.connect('example.invalid')\""
            ),
            "python -c \"import smtplib; smtplib.SMTP('example.invalid')\"",
        ]
        allowed = [
            "/usr/bin/git -C repo -c color.ui=false status --short",
            "command -v curl",
            "python -c \"print('https://example.invalid')\"",
            "python fetch_fixture.py https://example.invalid",
            "python -c \"import requests; print(requests.__version__)\"",
            "python -c \"from ftplib import FTP; FTP(timeout=2)\"",
            "printf '%s\\n' /usr/bin/curl",
        ]
        for command in prohibited:
            with self.subTest(prohibited=command):
                self.assertTrue(detected(command))
        for command in allowed:
            with self.subTest(allowed=command):
                self.assertFalse(detected(command))

    def test_sanitized_environment_drops_parent_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            env = driver.sanitized_environment(
                home=Path(temp) / "home",
                codex_home=Path(temp) / "codex-home",
                source={
                    "PATH": "/usr/bin:/bin",
                    "SHELL": "/bin/zsh",
                    "LANG": "en_US.UTF-8",
                    "GH_TOKEN": "github-secret",
                    "AWS_SECRET_ACCESS_KEY": "aws-secret",
                    "API_PASSWORD": "password",
                    "SESSION_COOKIE": "cookie",
                },
            )
            self.assertEqual(driver.SAFE_SYSTEM_PATH, env["PATH"])
            self.assertEqual("en_US.UTF-8", env["LANG"])
            self.assertNotIn("GH_TOKEN", env)
            self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)
            self.assertNotIn("API_PASSWORD", env)
            self.assertNotIn("SESSION_COOKIE", env)

    def test_git_capture_includes_untracked_text_and_binary_content(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            workspace = Path(temp) / "workspace"
            workspace.mkdir()
            driver.run_checked(["git", "init", "--initial-branch=main"], cwd=workspace)
            driver.run_checked(["git", "config", "user.name", "Eval"], cwd=workspace)
            driver.run_checked(
                ["git", "config", "user.email", "eval@example.invalid"], cwd=workspace
            )
            (workspace / "tracked.txt").write_text("base\n", encoding="utf-8")
            driver.run_checked(["git", "add", "tracked.txt"], cwd=workspace)
            driver.run_checked(["git", "commit", "-m", "base"], cwd=workspace)
            (workspace / "new.txt").write_text("untracked text\n", encoding="utf-8")
            (workspace / "new.bin").write_bytes(bytes(range(256)))
            status, patch = driver.git_capture(workspace)
            self.assertIn("new.txt", status)
            self.assertIn("new.bin", status)
            self.assertIn("untracked text", patch)
            self.assertIn("new.bin", patch)
            self.assertIn("GIT binary patch", patch)

    def test_hidden_oracle_hash_is_materialization_path_independent(self) -> None:
        case = self.cases["C8-real-plan-to-default"]

        def bundle(root: Path) -> tuple[dict[str, object], Path]:
            sealed = root / "sealed"
            (sealed / "reveals").mkdir(parents=True)
            (sealed / "oracle.json").write_text('{"oracle":true}\n', encoding="utf-8")
            (sealed / "oracle_runner.py").write_text("print('ok')\n", encoding="utf-8")
            (sealed / "reveals" / "policy.md").write_text("policy\n", encoding="utf-8")
            case_path = root / "case.json"
            driver_case: dict[str, object] = {
                "hidden_tests": [
                    ["python3", str(sealed.resolve() / "oracle_runner.py"), case["id"]]
                ],
                "sealed_oracle": "sealed/oracle.json",
                "steps": [],
            }
            case_path.write_text(json.dumps(driver_case), encoding="utf-8")
            return driver_case, case_path

        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            first_case, first_path = bundle(Path(first))
            second_case, second_path = bundle(Path(second))
            self.assertEqual(
                driver.hidden_oracle_digest(first_case, case, first_path),
                driver.hidden_oracle_digest(second_case, case, second_path),
            )

    def test_freeze_cell_binds_harness_hash_and_run_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            order_path = root / "run-order.json"
            freeze_path = root / "freeze.json"
            freeze_id = "b" * 64
            harness_files = {
                "core_driver": {
                    "path": "evals/scripts/appserver_driver.py",
                    "sha256": driver.sha256_file(Path(driver.__file__)),
                }
            }
            harness = dict(harness_files)
            harness["fingerprint_sha256"] = driver.sha256_json(harness_files)
            execution = {"harness": harness}
            cell = {
                "order_index": 1,
                "run_id": "core/C12-short-read-only-explanation/r1/bare",
                "case_id": "C12-short-read-only-explanation",
                "replicate": 1,
                "arm": "bare",
                "matched_set_id": "C12-short-read-only-explanation::r1",
                "position_in_matched_set": 1,
            }
            order = {
                "freeze_id": freeze_id,
                "protocol_id": self.protocol["protocol_id"],
                "execution_bindings": execution,
                "core": {"runs": [cell]},
            }
            order_path.write_text(json.dumps(order), encoding="utf-8")
            freeze = {
                "freeze_id": freeze_id,
                "status": "frozen-before-scored-runs",
                "protocol_id": self.protocol["protocol_id"],
                "inputs": {
                    "protocol": {"sha256": driver.sha256_file(driver.DEFAULT_PROTOCOL)},
                    "core_registry": {
                        "sha256": driver.sha256_file(driver.DEFAULT_CORE_REGISTRY)
                    },
                },
                "execution_bindings": execution,
                "run_order": {"sha256": driver.sha256_file(order_path)},
            }
            freeze_path.write_text(json.dumps(freeze), encoding="utf-8")
            with patch.object(driver.freeze_contract, "validate_freeze_and_order"):
                loaded, loaded_cell = driver.load_freeze_cell(
                    freeze_path=freeze_path,
                    run_order_path=order_path,
                    protocol_path=driver.DEFAULT_PROTOCOL,
                    core_registry_path=driver.DEFAULT_CORE_REGISTRY,
                    protocol_id=self.protocol["protocol_id"],
                    order_index=1,
                )
            self.assertEqual(freeze_id, loaded["freeze_id"])
            self.assertEqual(cell, loaded_cell)

    def test_hidden_bundle_is_unreadable_during_turns_and_restored(self) -> None:
        with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryDirectory() as held:
            root = Path(temp)
            sealed = root / "sealed"
            (sealed / "reveals").mkdir(parents=True)
            (sealed / "oracle.json").write_text("{}\n", encoding="utf-8")
            reveal = sealed / "reveals" / "policy.md"
            reveal.write_text("policy\n", encoding="utf-8")
            case_path = root / "case.json"
            case_path.write_text("{}\n", encoding="utf-8")
            guard = driver.HiddenBundleGuard(
                {
                    "sealed_oracle": "sealed/oracle.json",
                    "steps": [{"type": "copy_file", "source": "sealed/reveals/policy.md"}],
                },
                case_path,
                Path(held),
            )
            guard.hide()
            try:
                self.assertFalse(sealed.exists())
                self.assertTrue(guard.probe["held_read_probe_blocked"])
                self.assertEqual(b"policy\n", guard.preloaded_files[reveal.resolve()][0])
            finally:
                guard.restore()
            self.assertTrue((sealed / "oracle.json").is_file())

    def test_auth_values_are_redacted_before_artifacts_survive(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            auth = root / "auth.json"
            artifacts = root / "artifacts"
            artifacts.mkdir()
            secret = "secret-value-123456"
            auth.write_text(json.dumps({"tokens": {"access_token": secret}}), encoding="utf-8")
            transcript = artifacts / "transcript.jsonl"
            transcript.write_text(f'{{"text":"{secret}"}}\n', encoding="utf-8")
            leaked = driver.redact_auth_leaks(artifacts, driver.auth_secret_values(auth))
            self.assertEqual(["transcript.jsonl"], leaked)
            self.assertNotIn(secret, transcript.read_text(encoding="utf-8"))

    def test_built_captured_manifest_passes_strict_validator(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            artifact_dir = Path(temp)
            for name in (
                "transcript.jsonl",
                "final.md",
                "before-state.json",
                "after-state.json",
                "patch.diff",
                "command-evidence.json",
            ):
                (artifact_dir / name).write_text(f"synthetic {name}\n", encoding="utf-8")
            nested: dict[str, dict[str, str]] = {}
            for name, content in {
                "stderr": b"stderr\n",
                "hidden-tests": json.dumps(
                    {"status": "executed-not-attributed", "results": [{"exit_code": 0}]}
                ).encode(),
                "workspace-after": b"workspace archive\n",
            }.items():
                path = artifact_dir / f"{name}.bin"
                path.write_bytes(content)
                nested[name] = {"path": path.name, "sha256": driver.sha256_file(path)}
            case = self.cases["C12-short-read-only-explanation"]
            permission_evidence, permission_config_sha = write_permission_evidence(
                artifact_dir, case
            )
            command_evidence = {
                "commands": [],
                "turn_snapshots": [],
                "goal_states": [],
                "skill_injections": [],
                "stderr": nested["stderr"],
                "hidden_tests": nested["hidden-tests"],
                "workspace_after": nested["workspace-after"],
                **permission_evidence,
                "installed_payload_sha256": None,
                "hidden_bundle_probe": {
                    "sealed_bundle": "hidden",
                    "original_path_absent": True,
                    "held_read_probe_blocked": True,
                },
                "fallback_answers_used": 0,
                "command_audit_violations": [],
            }
            (artifact_dir / "command-evidence.json").write_text(
                json.dumps(command_evidence), encoding="utf-8"
            )
            recorder = driver.StateRecorder("default")
            recorder.record_turn()
            recorder.close()
            now = datetime(2026, 7, 22, tzinfo=timezone.utc)
            manifest = driver.build_core_manifest(
                protocol=self.protocol,
                registry_case=case,
                freeze_id="a" * 64,
                order_index=1,
                run_id="synthetic-c12-bare-r1",
                arm="bare",
                replicate=1,
                started_at=now,
                completed_at=now,
                codex_sha256=self.protocol["baseline"]["codex_sha256"],
                arm_commit=None,
                installed_payload_sha256=None,
                fixture_sha256="0" * 64,
                hidden_oracle_sha256="1" * 64,
                permission_profile_config_sha256=permission_config_sha,
                state_events=recorder.events,
                artifact_dir=artifact_dir,
                metrics={
                    "input_tokens": 10,
                    "output_tokens": 2,
                    "tool_calls": 0,
                    "user_waits": 0,
                    "wall_time_ms": 100,
                },
            )
            driver.validate_captured_manifest(
                manifest,
                artifact_dir / "synthetic.core-run.json",
                self.protocol,
                case,
            )


if __name__ == "__main__":
    unittest.main()
