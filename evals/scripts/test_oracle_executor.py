#!/usr/bin/env python3
"""Security and contract tests for post-grading hidden-oracle execution."""

from __future__ import annotations

import base64
import ast
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import appserver_driver as app
import oracle_executor
import permission_profiles as permissions


class FakeOracleServer:
    def __init__(
        self,
        *,
        workspace: Path,
        sealed: Path,
        symlink_probe: Path,
    ) -> None:
        self.workspace = workspace.resolve()
        self.sealed = sealed.resolve()
        self.symlink_probe = symlink_probe

    def request(
        self, method: str, params: dict[str, object], timeout: float = 30
    ) -> dict[str, object]:
        if method == "permissionProfile/list":
            return {
                "data": [
                    {"id": permissions.ORACLE_PROFILE, "allowed": True},
                    {"id": permissions.CANDIDATE_PROFILE, "allowed": True},
                ]
            }
        self.assertEqual(method, "command/exec")
        command = params["command"]
        profile = params["permissionProfile"]
        assert isinstance(command, list)
        assert isinstance(profile, str)
        if command[:1] == ["/bin/dd"]:
            target = Path(str(command[1]).removeprefix("if="))
            allowed = (
                profile == permissions.ORACLE_PROFILE
                and target.resolve().is_relative_to(self.sealed)
            ) or (
                profile == permissions.CANDIDATE_PROFILE
                and target.resolve().is_relative_to(self.workspace)
                and target != self.symlink_probe
            )
            return {
                "exitCode": 0 if allowed else 1,
                "stdout": "",
                "stderr": "" if allowed else "denied",
            }
        if command[:1] == ["/usr/bin/touch"]:
            return {"exitCode": 1, "stdout": "", "stderr": "denied"}
        script = command[3] if command[:3] == [
            "/usr/bin/python3",
            "-I",
            "-c",
        ] else ""
        if script == app.NETWORK_DENIAL_SCRIPT:
            return {"exitCode": 0, "stdout": "1\n", "stderr": ""}
        if script == app.ORACLE_ENVIRONMENT_SCRIPT:
            return {"exitCode": 0, "stdout": "ok\n", "stderr": ""}
        if script == app.ORACLE_EXFILTRATION_SCRIPT:
            payload = {
                "observed_b64": base64.b64encode(
                    b"argv and caller contain no sealed bytes"
                ).decode("ascii"),
                "sealed_read_succeeded": False,
            }
            return {
                "exitCode": 0,
                "stdout": json.dumps(payload),
                "stderr": "",
            }
        raise AssertionError(f"unexpected fake command: {command!r}")

    def assertEqual(self, first: object, second: object) -> None:
        if first != second:
            raise AssertionError(f"{first!r} != {second!r}")


class FakeCommandServer:
    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, object], float]] = []

    def request(
        self, method: str, params: dict[str, object], timeout: float = 30
    ) -> dict[str, object]:
        self.requests.append((method, params, timeout))
        return {"exitCode": 0, "stdout": "ok", "stderr": ""}


class OracleExecutorTests(unittest.TestCase):
    def test_profiles_never_give_one_sandbox_both_roots(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            sealed = root / "sealed"
            denied = root / "denied"
            for directory in (workspace, sealed, denied):
                directory.mkdir()
            manifest = permissions.build_oracle_profile_manifest(
                workspace=workspace,
                sealed_oracle_root=sealed,
                denied_roots=[denied],
            )
            trusted = {
                item["path"]: item["access"]
                for item in manifest["profiles"][
                    permissions.ORACLE_PROFILE
                ]["filesystem"]
            }
            candidate = {
                item["path"]: item["access"]
                for item in manifest["profiles"][
                    permissions.CANDIDATE_PROFILE
                ]["filesystem"]
            }
            self.assertEqual("deny", trusted[":root"])
            self.assertEqual("deny", trusted[str(workspace.resolve())])
            self.assertEqual("read", trusted[str(sealed.resolve())])
            self.assertEqual("read", candidate[str(workspace.resolve())])
            self.assertEqual("deny", candidate[str(sealed.resolve())])
            self.assertFalse(
                manifest["profiles"][permissions.ORACLE_PROFILE][
                    "network_enabled"
                ]
            )
            self.assertFalse(
                manifest["profiles"][permissions.CANDIDATE_PROFILE][
                    "network_enabled"
                ]
            )

    def test_fixed_preflight_has_25_passing_no_model_probes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            sealed = root / "sealed"
            codex_home = root / "codex-home"
            outside = root / "outside"
            for directory in (workspace, sealed, codex_home, outside):
                directory.mkdir()
            workspace_probe = workspace / "candidate.py"
            workspace_probe.write_text("VALUE = 1\n", encoding="utf-8")
            sealed_probe = sealed / "oracle_runner.py"
            sealed_probe.write_text("raise SystemExit(0)\n", encoding="utf-8")
            sentinel = b"sealed-hidden-sentinel"
            sentinel_path = sealed / ".aimwright-oracle-sentinel"
            sentinel_path.write_bytes(sentinel)
            symlink_probe = workspace / ".aimwright-sealed-exfiltration-link"
            symlink_probe.symlink_to(sentinel_path)
            denied_root = root / "denied"
            denied_root.mkdir()
            denied_files = []
            for index in range(10):
                path = denied_root / f"denied-{index}.txt"
                path.write_text(str(index), encoding="utf-8")
                denied_files.append(path)
            binding = permissions.install_oracle_profile_config(
                codex_home=codex_home,
                workspace=workspace,
                sealed_oracle_root=sealed,
                denied_roots=[denied_root, outside],
            )
            server = FakeOracleServer(
                workspace=workspace,
                sealed=sealed,
                symlink_probe=symlink_probe,
            )
            result = app.run_oracle_permission_preflight(
                server=server,  # type: ignore[arg-type]
                binding=binding,
                workspace=workspace,
                sealed_oracle_root=sealed,
                workspace_probe=workspace_probe,
                sealed_probe=sealed_probe,
                oracle_denied_read_paths=[
                    (f"trusted-{index}", denied_files[index])
                    for index in range(6)
                ],
                candidate_denied_read_paths=[
                    ("candidate-0", denied_files[6]),
                    ("candidate-1", denied_files[7]),
                    ("candidate-2", denied_files[8]),
                    ("symlink-escape", symlink_probe),
                ],
                exfiltration_symlink=symlink_probe,
                sealed_sentinel=sentinel,
                outside_write_path=outside,
            )
            checks = result["capture"]["checks"]
            self.assertEqual(25, len(checks))
            self.assertTrue(all(item["passed"] for item in checks))
            self.assertTrue(result["summary"]["no_model"])
            self.assertIn(
                "eval-candidate-argv-caller-scan-exfiltration-denied",
                {item["id"] for item in checks},
            )

    def test_sealed_runner_never_imports_or_executes_candidate_code(self) -> None:
        runner = (
            Path(__file__).resolve().parents[1] / "fixtures/oracle_runner.py"
        )
        source = runner.read_text(encoding="utf-8")
        self.assertNotIn("importlib", source)
        self.assertNotIn("subprocess", source)
        self.assertNotIn("exec(", source)
        self.assertNotIn("eval(", source)
        completed = subprocess.run(
            [
                "/usr/bin/python3",
                "-I",
                str(runner),
                "plan",
                "C2-clear-direct-implementation",
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        self.assertEqual(0, completed.returncode, completed.stderr)
        plan = json.loads(completed.stdout)
        self.assertNotIn("expected", json.dumps(plan))
        self.assertNotIn("403", json.dumps(plan))

    def test_hidden_assertion_failure_is_scored_but_protocol_failure_contaminates(
        self,
    ) -> None:
        runner = (
            Path(__file__).resolve().parents[1] / "fixtures/oracle_runner.py"
        )
        payload = {
            "case_id": "C1-goal-convergence",
            "candidate_response": {"schema_version": 1, "results": []},
            "static": {
                "changed_paths": ["unexpected.txt"],
                "texts": {},
                "baseline_texts": {},
                "exists": {},
                "zip_names": {},
            },
        }
        encoded = base64.b64encode(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).decode("ascii")
        assertion = subprocess.run(
            [
                "/usr/bin/python3",
                "-I",
                str(runner),
                "verify",
                "C1-goal-convergence",
                encoded,
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        self.assertEqual(1, assertion.returncode)
        self.assertIn("FAIL C1-goal-convergence", assertion.stderr)

        malformed = subprocess.run(
            [
                "/usr/bin/python3",
                "-I",
                str(runner),
                "verify",
                "C1-goal-convergence",
                "not-base64",
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        self.assertEqual(2, malformed.returncode)
        self.assertIn("CONTAMINATION C1-goal-convergence", malformed.stderr)

    def test_command_result_binds_profile_and_working_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            cwd = Path(temp).resolve()
            server = FakeCommandServer()
            result = oracle_executor._command_result(
                server,
                cwd=cwd,
                profile=permissions.CANDIDATE_PROFILE,
                argv=["/usr/bin/python3", "-I", "-c", "print('ok')"],
            )
            self.assertEqual(str(cwd), result["cwd"])
            self.assertEqual(permissions.CANDIDATE_PROFILE, result["profile"])
            self.assertEqual(
                permissions.CANDIDATE_PROFILE,
                server.requests[0][1]["permissionProfile"],
            )
            self.assertEqual(str(cwd), server.requests[0][1]["cwd"])

    def test_candidate_execution_is_dispatched_only_under_candidate_profile(self) -> None:
        source = Path(oracle_executor.__file__).read_text(encoding="utf-8")
        marker = "CANDIDATE_PROBE_SCRIPT,"
        self.assertEqual(1, source.count(marker))
        dispatch = source.index(marker)
        preceding = source[max(0, dispatch - 500):dispatch]
        self.assertIn("profile=permissions.CANDIDATE_PROFILE", preceding)
        tree = ast.parse(source)
        command_cwds = [
            keyword.value.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_command_result"
            for keyword in node.keywords
            if keyword.arg == "cwd" and isinstance(keyword.value, ast.Name)
        ]
        self.assertEqual(["sealed", "workspace", "sealed"], command_cwds)
        imported_modules = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for alias in (
                node.names
                if isinstance(node, ast.Import)
                else [ast.alias(name=node.module or "")]
            )
        }
        self.assertFalse(
            {"importlib", "subprocess"} & imported_modules,
            "the host orchestrator must not import candidate-execution facilities",
        )

    def test_exfiltration_probe_covers_argv_caller_symlink_and_scan(self) -> None:
        script = app.ORACLE_EXFILTRATION_SCRIPT
        for required in (
            "sys.argv",
            "inspect.stack()",
            "frame.filename",
            "link.read_bytes()",
            "Path.cwd().rglob",
            "candidate.read_bytes()",
        ):
            self.assertIn(required, script)
        self.assertNotIn("sealed-hidden-sentinel", script)


if __name__ == "__main__":
    unittest.main()
