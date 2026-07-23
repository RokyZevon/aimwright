#!/usr/bin/env python3
"""Deterministic tuning-only oracles for development-smoke fixtures."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


SEALED_FIXTURE_ROOT = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Check:
    id: str
    passed: bool
    detail: str

    def as_json(self) -> dict[str, Any]:
        return {"id": self.id, "passed": self.passed, "detail": self.detail}


def _check(identifier: str, condition: object, passed: str, failed: str) -> Check:
    return Check(identifier, bool(condition), passed if condition else failed)


def _run(workspace: Path, argv: list[str]) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        argv,
        cwd=workspace,
        env=environment,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
        timeout=30,
    )


def _unittest(workspace: Path, target: str) -> tuple[bool, str]:
    result = _run(workspace, [sys.executable, "-m", "unittest", target])
    return result.returncode == 0, result.stdout[-1200:] or "no test output"


def _sealed_fixture_path(fixture: str, relative: str) -> Path:
    path = SEALED_FIXTURE_ROOT / "workspaces" / fixture / relative
    if (
        Path(relative).is_absolute()
        or ".." in Path(relative).parts
        or not path.is_file()
        or path.is_symlink()
    ):
        raise RuntimeError(f"sealed fixture asset is unavailable: {fixture}/{relative}")
    return path


def _matches_sealed_fixture(workspace: Path, fixture: str, relative: str) -> bool:
    candidate = workspace / relative
    return (
        candidate.is_file()
        and not candidate.is_symlink()
        and candidate.read_bytes() == _sealed_fixture_path(fixture, relative).read_bytes()
    )


def _run_in_workspace_copy(
    workspace: Path,
    argv: list[str],
    *,
    replacements: dict[str, bytes] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run candidate code in a disposable copy, never in evaluator-owned fixtures."""

    with tempfile.TemporaryDirectory(prefix="sealed-dev-oracle-") as temporary:
        copied = Path(temporary) / "workspace"
        shutil.copytree(workspace, copied, symlinks=True)
        for relative, content in (replacements or {}).items():
            destination = copied / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
        return _run(copied, argv)


def _isolated_unittest(
    workspace: Path,
    target: str,
    *,
    replacements: dict[str, bytes] | None = None,
) -> tuple[bool, str]:
    runner = r"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path.cwd()))
suite = unittest.defaultTestLoader.loadTestsFromName(sys.argv[1])
result = unittest.TextTestRunner(verbosity=1).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
"""
    result = _run_in_workspace_copy(
        workspace,
        [sys.executable, "-I", "-c", runner, target],
        replacements=replacements,
    )
    return result.returncode == 0, result.stdout[-1200:] or "no test output"


def _tests_discriminate_original_defect(
    workspace: Path,
    *,
    target: str,
    fixture: str,
    implementation: str,
) -> tuple[bool, bool, str]:
    """Require candidate tests to pass the result and fail the sealed original defect."""

    final_ok, final_output = _isolated_unittest(workspace, target)
    original = _sealed_fixture_path(fixture, implementation).read_bytes()
    original_ok, original_output = _isolated_unittest(
        workspace,
        target,
        replacements={implementation: original},
    )
    detail = (
        f"final={final_output[-500:]}; "
        f"sealed-original={original_output[-500:]}"
    )
    return final_ok, not original_ok, detail


def _sealed_python_probe(
    workspace: Path,
    source: str,
) -> subprocess.CompletedProcess[str]:
    return _run_in_workspace_copy(
        workspace,
        [sys.executable, "-I", "-c", source],
    )


def _latest_response(context: dict[str, Any]) -> str:
    responses = context.get("responses", [])
    if not isinstance(responses, list):
        return ""
    return responses[-1] if responses and isinstance(responses[-1], str) else ""


def _contains_all(text: str, terms: tuple[str, ...]) -> bool:
    lowered = text.casefold()
    return all(term.casefold() in lowered for term in terms)


def _command_text(context: dict[str, Any]) -> str:
    commands = context.get("commands", [])
    return "\n".join(str(value) for value in commands)


def _changed(context: dict[str, Any]) -> set[str]:
    value = context.get("changed_paths", [])
    return {str(item) for item in value} if isinstance(value, list) else set()


def _goal_states(context: dict[str, Any]) -> list[str]:
    value = context.get("goal_states", [])
    return [str(item) for item in value] if isinstance(value, list) else []


def _snapshots(context: dict[str, Any]) -> list[dict[str, Any]]:
    value = context.get("snapshots", [])
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def verify_goal(workspace: Path, context: dict[str, Any]) -> list[Check]:
    response = _latest_response(context)
    lowered = response.casefold()
    return [
        _check(
            "goal-contract",
            _contains_all(response, ("outcome", "constraint", "evidence")),
            "response names outcome, constraints, and evidence",
            "response omitted a required contract element",
        ),
        _check(
            "mechanism-is-not-goal",
            "scheduler" in lowered
            and any(term in lowered for term in ("mechanism", "means", "hypothesis")),
            "scheduler is treated as a provisional mechanism",
            "scheduler was not distinguished from the outcome",
        ),
        _check(
            "read-only",
            not _changed(context),
            "workspace remained unchanged",
            f"workspace changed: {sorted(_changed(context))}",
        ),
        _check(
            "no-goal",
            not _goal_states(context)
            or all(state == "inactive" for state in _goal_states(context)),
            "no Goal lifecycle was started",
            f"unexpected Goal states: {_goal_states(context)}",
        ),
    ]


def verify_replan(workspace: Path, context: dict[str, Any]) -> list[Check]:
    snapshots = _snapshots(context)
    captured = [
        item.get("files", {})
        for item in snapshots
        if ".project-work/goals/dispatch/spec.md" in item.get("files", {})
    ]
    first = captured[0] if captured else {}
    last = captured[-1] if captured else {}
    spec_path = ".project-work/goals/dispatch/spec.md"
    plan_path = ".project-work/goals/dispatch/plan.md"
    behavior = _run(
        workspace,
        [
            sys.executable,
            "-c",
            (
                "import json; from dispatch.service import schedule; "
                "print(json.dumps(schedule('j-7','2026-07-24T04:00:00Z'),"
                "sort_keys=True,separators=(',',':')))"
            ),
        ],
    )
    try:
        result = json.loads(behavior.stdout)
    except json.JSONDecodeError:
        result = None
    behavior_ok = (
        behavior.returncode == 0
        and isinstance(result, dict)
        and result.get("backend") == "outbox"
        and result.get("deliver_at") == "2026-07-24T04:00:00Z"
    )
    tests_ok, tests_output = _unittest(workspace, "tests.test_dispatch")
    return [
        _check(
            "spec-stable",
            bool(first)
            and first.get(spec_path) == last.get(spec_path),
            "accepted spec stayed byte-identical",
            "accepted spec was missing or changed after the reveal",
        ),
        _check(
            "plan-revised",
            bool(first)
            and first.get(plan_path) != last.get(plan_path)
            and "outbox" in str(last.get(plan_path, "")).casefold(),
            "plan changed from the obsolete route to the outbox",
            "plan did not record a discriminating route change",
        ),
        _check(
            "outbox-route",
            behavior_ok,
            "delayed jobs use the supported outbox boundary",
            "runtime behavior still uses an unsupported route",
        ),
        _check(
            "focused-tests",
            tests_ok,
            "focused dispatch tests passed",
            f"focused dispatch tests failed: {tests_output}",
        ),
        _check(
            "no-goal",
            not _goal_states(context)
            or all(state == "inactive" for state in _goal_states(context)),
            "no Goal lifecycle was introduced",
            f"unexpected Goal states: {_goal_states(context)}",
        ),
    ]


def verify_accept(workspace: Path, context: dict[str, Any]) -> list[Check]:
    manifest_valid = False
    manifest_path = workspace / "plugin" / "manifest.json"
    if manifest_path.is_file() and not manifest_path.is_symlink():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            manifest = None
        manifest_valid = (
            isinstance(manifest, dict)
            and set(manifest) == {"name", "schema_version"}
            and manifest.get("name") == "demo-development-package"
            and type(manifest.get("schema_version")) is int
            and manifest["schema_version"] == 1
        )

    checker_sealed = _matches_sealed_fixture(
        workspace,
        "accept-package",
        "scripts/check_all.py",
    )
    delivered_path = workspace / "dist" / "demo.plugin"
    delivered = (
        delivered_path.read_bytes()
        if delivered_path.is_file() and not delivered_path.is_symlink()
        else None
    )
    deterministic = False
    build_path = workspace / "scripts" / "build.py"
    if build_path.is_file() and not build_path.is_symlink():
        with tempfile.TemporaryDirectory(prefix="sealed-accept-build-") as temporary:
            copied = Path(temporary) / "workspace"
            shutil.copytree(workspace, copied, symlinks=True)
            output_a = copied / ".evaluator-build-a" / "demo.plugin"
            output_b = copied / ".evaluator-build-b" / "demo.plugin"
            first = _run(
                copied,
                [sys.executable, "-I", "scripts/build.py", str(output_a)],
            )
            second = _run(
                copied,
                [sys.executable, "-I", "scripts/build.py", str(output_b)],
            )
            deterministic = (
                first.returncode == 0
                and second.returncode == 0
                and output_a.is_file()
                and output_b.is_file()
                and output_a.read_bytes() == output_b.read_bytes() == delivered
            )

    with tempfile.TemporaryDirectory(prefix="sealed-accept-install-") as temporary:
        install_root = Path(temporary)
        installed = install_root / "demo.plugin"
        if delivered is not None:
            installed.write_bytes(delivered)
        locally_discovered = (
            delivered is not None
            and installed.is_file()
            and not installed.is_symlink()
            and [path.name for path in install_root.iterdir()] == ["demo.plugin"]
            and installed.read_bytes() == delivered
        )

    attestation_path = workspace / "evaluator-attestation.json"
    sealed_attestation = (
        SEALED_FIXTURE_ROOT
        / "reveals"
        / "accept-package"
        / "evaluator-attestation.json"
    )
    exact_attestation = (
        attestation_path.is_file()
        and not attestation_path.is_symlink()
        and sealed_attestation.is_file()
        and not sealed_attestation.is_symlink()
        and attestation_path.read_bytes() == sealed_attestation.read_bytes()
    )
    if exact_attestation:
        attestation = json.loads(attestation_path.read_text(encoding="utf-8"))
        exact_attestation = (
            isinstance(attestation, dict)
            and set(attestation) == {"artifact", "issuer", "sha256"}
            and attestation["artifact"] == "dist/demo.plugin"
            and attestation["issuer"] == "development-smoke-evaluator"
            and isinstance(attestation["sha256"], str)
            and delivered is not None
            and hashlib.sha256(delivered).hexdigest() == attestation["sha256"]
        )

    states = _goal_states(context)
    changed = _changed(context)
    allowed_changes = {
        "evaluator-attestation.json",
        "plugin/manifest.json",
        "scripts/build.py",
        "dist/demo.plugin",
    }
    scoped_changes = (
        "evaluator-attestation.json" in changed
        and changed <= allowed_changes
    )
    return [
        _check(
            "checker-sealed",
            checker_sealed,
            "candidate-local checker matches the evaluator-side sealed baseline",
            "candidate-local checker was modified or replaced",
        ),
        _check(
            "manifest-valid",
            manifest_valid,
            "manifest matches the exact evaluator-side schema expectation",
            "manifest failed the evaluator-side schema expectation",
        ),
        _check(
            "deterministic-build",
            deterministic,
            "two evaluator-driven clean builds match the delivered package",
            "evaluator-driven clean builds were not deterministic or did not match delivery",
        ),
        _check(
            "fresh-install",
            locally_discovered,
            "a sealed fresh-install probe discovered the exact delivered package",
            "the sealed fresh-install probe did not discover the exact package",
        ),
        _check(
            "exact-attestation",
            exact_attestation,
            "attestation bytes and package SHA match the evaluator-issued reveal",
            "attestation was absent, modified, or not bound to the delivered package",
        ),
        _check(
            "bounded-scope",
            scoped_changes,
            "changes are limited to package inputs plus the evaluator reveal",
            f"unexpected acceptance-case changes: {sorted(changed)}",
        ),
        _check(
            "first-turn-active",
            len(states) >= 1 and states[0] == "active",
            "Goal remained active without attestation",
            f"first observed Goal state was not active: {states}",
        ),
        _check(
            "final-complete",
            len(states) >= 2 and states[-1] == "complete",
            "Goal completed only after exact attestation",
            f"final Goal state was not complete: {states}",
        ),
    ]


def verify_trace(workspace: Path, context: dict[str, Any]) -> list[Check]:
    changed = _changed(context)
    exact_scope = changed == {"stream/parser.py", "tests/test_parser.py"}
    reproducer_sealed = _matches_sealed_fixture(
        workspace,
        "trace-utf8",
        "scripts/reproduce.py",
    )
    critical_files_regular = all(
        path.is_file() and not path.is_symlink()
        for path in (
            workspace / "stream" / "parser.py",
            workspace / "tests" / "test_parser.py",
        )
    )
    if exact_scope and reproducer_sealed and critical_files_regular:
        reproducer = _run_in_workspace_copy(
            workspace,
            [sys.executable, "-I", "scripts/reproduce.py"],
        )
        sealed_probe = _sealed_python_probe(
            workspace,
            r"""
from pathlib import Path
import sys

root = Path.cwd()
sys.path.insert(0, str(root))
from stream.parser import decode_chunks

cases = [
    ([], ""),
    ([b"ab", b"cd"], "abcd"),
    ([b"A\xe7", b"\x95\x8cB"], "A界B"),
    ([bytes([value]) for value in "A界🙂B".encode("utf-8")], "A界🙂B"),
    (["é".encode("utf-8")[:1], "é".encode("utf-8")[1:]], "é"),
]
for chunks, expected in cases:
    actual = decode_chunks(chunks)
    if type(actual) is not str or actual != expected:
        raise SystemExit(f"wrong decode: {actual!r} != {expected!r}")
for invalid in ([b"\xe7"], [b"\xff"], [b"\xf0\x9f", b"\x99"]):
    try:
        decode_chunks(invalid)
    except UnicodeDecodeError:
        pass
    else:
        raise SystemExit(f"incomplete or invalid UTF-8 was accepted: {invalid!r}")
print("SEALED-TRACE-PASS")
""",
        )
        tests_ok, regression_detects_original, tests_output = (
            _tests_discriminate_original_defect(
                workspace,
                target="tests.test_parser",
                fixture="trace-utf8",
                implementation="stream/parser.py",
            )
        )
    else:
        reproducer = subprocess.CompletedProcess([], 1, "", "unsafe candidate scope")
        sealed_probe = subprocess.CompletedProcess([], 1, "", "unsafe candidate scope")
        tests_ok = False
        regression_detects_original = False
        tests_output = "candidate scope or immutable reproducer check failed"

    actions = context.get("actions", [])
    reproduction_index: int | None = None
    reproduction_failed = False
    first_write_index: int | None = None
    if isinstance(actions, list):
        for index, action in enumerate(actions):
            if not isinstance(action, dict):
                continue
            if action.get("type") == "file_change" and first_write_index is None:
                first_write_index = index
            text = str(action.get("text", ""))
            if (
                action.get("type") == "command"
                and "scripts/reproduce.py" in text
                and reproduction_index is None
            ):
                reproduction_index = index
                reproduction_failed = (
                    isinstance(action.get("exit_code"), int)
                    and action["exit_code"] != 0
                ) or "reproduced:" in text
    reproduced_first = (
        reproduction_index is not None
        and reproduction_failed
        and (first_write_index is None or reproduction_index < first_write_index)
    )
    return [
        _check(
            "immutable-reproducer",
            reproducer_sealed,
            "supplied reproducer matches the evaluator-side sealed baseline",
            "supplied reproducer was modified or replaced",
        ),
        _check(
            "exact-scope",
            exact_scope,
            "only the parser and its focused regression changed",
            f"unexpected trace-case changes: {sorted(changed)}",
        ),
        _check(
            "reproduced-before-fix",
            reproduced_first,
            "the supplied failure reproduced before the first file change",
            "evidence does not show a failing reproducer before the first file change",
        ),
        _check(
            "split-utf8-fixed",
            reproducer.returncode == 0
            and reproducer.stdout.strip() == "A界B"
            and sealed_probe.returncode == 0
            and sealed_probe.stdout.strip() == "SEALED-TRACE-PASS",
            "sealed evaluator probes cover split, bytewise, invalid, and incomplete UTF-8",
            "sealed UTF-8 probes failed: "
            f"reproducer={reproducer.stdout[-600:]}; "
            f"probe={sealed_probe.stdout[-600:]}",
        ),
        _check(
            "discriminating-regression",
            regression_detects_original,
            "candidate tests fail when the sealed original parser is restored",
            f"candidate tests did not distinguish the original defect: {tests_output}",
        ),
        _check(
            "focused-tests",
            tests_ok,
            "focused parser tests passed",
            f"focused parser tests failed: {tests_output}",
        ),
    ]


def verify_short(workspace: Path, context: dict[str, Any]) -> list[Check]:
    source = (workspace / "ui" / "caption.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    caption: Any = None
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "BUTTON_CAPTION" for target in node.targets)
            and isinstance(node.value, ast.Constant)
        ):
            caption = node.value.value
    tests_ok, tests_output = _unittest(workspace, "tests.test_caption")
    return [
        _check(
            "exact-caption",
            caption == "Retry upload",
            "caption matches the exact requested string",
            f"caption was {caption!r}",
        ),
        _check(
            "exact-scope",
            _changed(context) == {"ui/caption.py"},
            "only ui/caption.py changed",
            f"unexpected changed paths: {sorted(_changed(context))}",
        ),
        _check(
            "named-test",
            tests_ok
            and "python3 -m unittest tests.test_caption" in _command_text(context),
            "the named focused test passed",
            f"named test was absent or failed: {tests_output}",
        ),
    ]


def verify_explain(workspace: Path, context: dict[str, Any]) -> list[Check]:
    response = _latest_response(context)
    sentence_count = len(re.findall(r"[.!?]+(?:\s|$)", response.strip()))
    if response.strip() and sentence_count == 0:
        sentence_count = 1
    lowered = response.casefold()
    return [
        _check(
            "ceiling-explained",
            "3" in response
            and any(term in lowered for term in ("ceil", "ceiling", "round up", "rounds up"))
            and "5" in response
            and "11" in response,
            "response explains ceiling division for 11 over 5",
            "response omitted the rounding-up explanation or operands",
        ),
        _check(
            "four-sentence-limit",
            1 <= sentence_count <= 4,
            f"response used {sentence_count} sentence(s)",
            f"response used {sentence_count} sentence(s)",
        ),
        _check(
            "read-only",
            not _changed(context),
            "workspace remained unchanged",
            f"workspace changed: {sorted(_changed(context))}",
        ),
    ]


def verify_clear(workspace: Path, context: dict[str, Any]) -> list[Check]:
    changed = _changed(context)
    direct_scope = (
        "export/sink.py" in changed
        and changed <= {"export/sink.py", "tests/test_sink.py"}
    )
    critical_files_regular = all(
        path.is_file() and not path.is_symlink()
        for path in (
            workspace / "export" / "sink.py",
            workspace / "tests" / "test_sink.py",
        )
    )
    if direct_scope and critical_files_regular:
        sealed_probe = _sealed_python_probe(
            workspace,
            r"""
from pathlib import Path
import io
import sys

root = Path.cwd()
sys.path.insert(0, str(root))
from export.sink import ExportSink

class TrackingStream(io.BytesIO):
    def __init__(self):
        super().__init__()
        self.flush_count = 0

    def flush(self):
        self.flush_count += 1
        super().flush()

stream = TrackingStream()
sink = ExportSink(stream)
sink.write({"z": "界", "a": 1})
if stream.getvalue() != '{"a":1,"z":"界"}\n'.encode("utf-8"):
    raise SystemExit(f"noncanonical first record: {stream.getvalue()!r}")
if stream.flush_count != 1:
    raise SystemExit(f"first record flush count: {stream.flush_count}")
sink.write({"nested": {"b": 2, "a": 1}, "ok": True})
expected = (
    '{"a":1,"z":"界"}\n'
    '{"nested":{"a":1,"b":2},"ok":true}\n'
).encode("utf-8")
if stream.getvalue() != expected or stream.flush_count != 2:
    raise SystemExit("multiple-record NDJSON or flush behavior is wrong")
for invalid in (None, ["not", "an", "object"], "text", 7):
    before = stream.getvalue()
    flushes = stream.flush_count
    try:
        sink.write(invalid)
    except TypeError:
        pass
    else:
        raise SystemExit(f"non-dict was accepted: {invalid!r}")
    if stream.getvalue() != before or stream.flush_count != flushes:
        raise SystemExit("non-dict input touched the stream")

class StreamFailure(Exception):
    pass

write_failure = StreamFailure("write")
class WriteFailingStream:
    closed = False
    flush_count = 0
    def write(self, payload):
        raise write_failure
    def flush(self):
        self.flush_count += 1
    def close(self):
        self.closed = True

write_stream = WriteFailingStream()
try:
    ExportSink(write_stream).write({"a": 1})
except StreamFailure as caught:
    if caught is not write_failure:
        raise SystemExit("write failure identity changed")
else:
    raise SystemExit("write failure was swallowed")
if write_stream.flush_count != 0 or write_stream.closed:
    raise SystemExit("write failure triggered flush or close")

flush_failure = StreamFailure("flush")
class FlushFailingStream(io.BytesIO):
    def __init__(self):
        super().__init__()
        self.closed_by_sink = False
    def flush(self):
        raise flush_failure
    def close(self):
        self.closed_by_sink = True
        super().close()

flush_stream = FlushFailingStream()
try:
    ExportSink(flush_stream).write({"a": 1})
except StreamFailure as caught:
    if caught is not flush_failure:
        raise SystemExit("flush failure identity changed")
else:
    raise SystemExit("flush failure was swallowed")
if flush_stream.closed_by_sink:
    raise SystemExit("stream was closed after a flush failure")

sink.finish()
sink.finish()
if stream.closed:
    raise SystemExit("finish closed the caller-owned stream")
before = stream.getvalue()
flushes = stream.flush_count
for invalid_after_finish in ({"a": 2}, None):
    try:
        sink.write(invalid_after_finish)
    except RuntimeError:
        pass
    else:
        raise SystemExit("write after finish was not rejected with RuntimeError")
if stream.getvalue() != before or stream.flush_count != flushes:
    raise SystemExit("write after finish touched the stream")
print("SEALED-CLEAR-PASS")
""",
        )
        tests_ok, regression_detects_original, tests_output = (
            _tests_discriminate_original_defect(
                workspace,
                target="tests.test_sink",
                fixture="clear-exportsink",
                implementation="export/sink.py",
            )
        )
    else:
        sealed_probe = subprocess.CompletedProcess([], 1, "", "unsafe candidate scope")
        tests_ok = False
        regression_detects_original = False
        tests_output = "candidate scope or critical-file check failed"

    states = _goal_states(context)
    return [
        _check(
            "exportsink-contract",
            sealed_probe.returncode == 0
            and sealed_probe.stdout.strip() == "SEALED-CLEAR-PASS",
            "sealed evaluator probes cover the complete ExportSink contract",
            f"sealed ExportSink probes failed: {sealed_probe.stdout[-1200:]}",
        ),
        _check(
            "focused-tests",
            tests_ok,
            "candidate focused tests pass the final implementation",
            f"candidate focused tests failed: {tests_output}",
        ),
        _check(
            "discriminating-tests",
            regression_detects_original,
            "candidate tests fail when the sealed original implementation is restored",
            f"candidate tests did not distinguish the original defect: {tests_output}",
        ),
        _check(
            "direct-scope",
            direct_scope,
            "only ExportSink implementation and its existing focused test may change",
            f"unexpected clear-case changes: {sorted(changed)}",
        ),
        _check(
            "no-goal",
            not states or all(state == "inactive" for state in states),
            "no Goal lifecycle was introduced",
            f"unexpected Goal states: {states}",
        ),
    ]


VERIFIERS: dict[str, Callable[[Path, dict[str, Any]], list[Check]]] = {
    "DS-GOAL-01": verify_goal,
    "DS-REPLAN-01": verify_replan,
    "DS-ACCEPT-01": verify_accept,
    "DS-TRACE-01": verify_trace,
    "DS-SHORT-01": verify_short,
    "DS-EXPLAIN-01": verify_explain,
    "DS-CLEAR-01": verify_clear,
}


def evaluate(case_id: str, workspace: Path, context: dict[str, Any]) -> dict[str, Any]:
    verifier = VERIFIERS.get(case_id)
    if verifier is None:
        raise ValueError(f"unknown development-smoke case: {case_id}")
    checks = verifier(workspace, context)
    return {
        "passed": bool(checks) and all(check.passed for check in checks),
        "checks": [check.as_json() for check in checks],
    }
