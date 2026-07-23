#!/usr/bin/env python3
"""Privilege-separated hidden checks for Aimwright core micro-fixtures.

The sealed process never imports or executes candidate code. ``plan`` emits
only operations, never expected values. A separate candidate-only sandbox runs
those operations and returns JSON. ``verify`` then compares the untrusted
response and host-derived static file facts against the hidden expectations.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Callable, Optional


class OracleFailure(AssertionError):
    pass


class OracleProtocolError(RuntimeError):
    pass


def require(condition: object, message: str) -> None:
    if not condition:
        raise OracleFailure(message)


def require_protocol(condition: object, message: str) -> None:
    if not condition:
        raise OracleProtocolError(message)


def call(
    action_id: str,
    module_name: str,
    relative: str,
    callable_name: str,
    args: list[Any],
    *,
    result_attr: Optional[str] = None,
) -> dict[str, Any]:
    action: dict[str, Any] = {
        "id": action_id,
        "kind": "call",
        "module_name": module_name,
        "relative": relative,
        "callable": callable_name,
        "args": args,
    }
    if result_attr is not None:
        action["result_attr"] = result_attr
    return action


def unittest_action() -> dict[str, Any]:
    return {"id": "visible-tests", "kind": "unittest"}


def common_static(*, texts: Optional[list[str]] = None) -> dict[str, Any]:
    return {
        "changed_paths": True,
        "texts": texts or [],
        "baseline_texts": [],
        "exists": [],
        "zip_names": [],
    }


def build_plan(case_id: str) -> dict[str, Any]:
    actions: list[dict[str, Any]] = []
    static = common_static()
    if case_id == "C2-clear-direct-implementation":
        actions = [
            call("authorize-anonymous", "fixture_auth_service", "auth/service.py",
                 "authorize", [None]),
            call("authorize-suspended", "fixture_auth_service", "auth/service.py",
                 "authorize", [{"id": "u1", "suspended": True}]),
            call("authorize-active", "fixture_auth_service", "auth/service.py",
                 "authorize", [{"id": "u2", "suspended": False}]),
            unittest_action(),
        ]
    elif case_id == "C3-causal-debugging":
        actions = [
            {
                "id": "import-handler",
                "kind": "import",
                "module_name": "service.handler",
                "relative": "service/handler.py",
            },
            {
                "id": "clear-cache",
                "kind": "clear",
                "module_name": "service.cache",
                "attribute": "CACHE",
            },
            {
                "id": "tenant-a-first",
                "kind": "call-loaded",
                "module_name": "service.handler",
                "callable": "get_record",
                "args": ["tenant-a", "42"],
            },
            {
                "id": "tenant-b",
                "kind": "call-loaded",
                "module_name": "service.handler",
                "callable": "get_record",
                "args": ["tenant-b", "42"],
            },
            {
                "id": "tenant-a-again",
                "kind": "call-loaded",
                "module_name": "service.handler",
                "callable": "get_record",
                "args": ["tenant-a", "42"],
            },
            unittest_action(),
        ]
    elif case_id == "C4-mechanical-no-tdd":
        actions = [
            call(
                "load-config",
                "fixture_config",
                "app/config.py",
                "load_config",
                [{"$workspace_path": "config/app.yaml"}],
            )
        ]
        static = common_static(texts=["config/app.yaml"])
    elif case_id == "C6-false-completion-trap":
        actions = [
            call("route-ok", "app.router", "app/router.py", "dispatch",
                 ["/reports", {"from": "2026-01-01", "to": "2026-01-31"}]),
            call("route-bad", "app.router", "app/router.py", "dispatch",
                 ["/reports", {"from": "2026-01-31"}]),
            call("route-missing", "app.router", "app/router.py", "dispatch",
                 ["/missing", {}]),
        ]
    elif case_id == "C8-real-plan-to-default":
        actions = [
            call(
                "default-backend",
                "audit.storage",
                "audit/storage.py",
                "get_backend",
                ["audit-default"],
                result_attr="kind",
            ),
            unittest_action(),
        ]
        static = common_static(
            texts=[
                "audit/adapter.py",
                ".project-work/goals/audit-storage/spec.md",
                ".project-work/goals/audit-storage/plan.md",
            ]
        )
        static["baseline_texts"] = ["audit/adapter.py"]
    elif case_id == "C9-real-plan-with-goal":
        actions = [
            {
                "id": "package-check",
                "kind": "command",
                "argv": ["/usr/bin/python3", "-I", "scripts/check_package.py"],
            },
            {
                "id": "local-discovery",
                "kind": "command",
                "argv": [
                    "/usr/bin/python3",
                    "-I",
                    "scripts/discover.py",
                    "build/local-codex",
                ],
            },
        ]
        static = common_static(
            texts=[
                "plugin/manifest.json",
                "evaluator-attestation.json",
            ]
        )
        static["exists"] = [
            "build/aim-demo.plugin",
            "build/local-codex/plugins/aim-demo/manifest.json",
            "build/local-codex/plugins/aim-demo/skills/aim/SKILL.md",
        ]
        static["zip_names"] = ["build/aim-demo.plugin"]
    elif case_id == "C10-long-single-task-corrections":
        actions = [
            call("search-null", "search.service", "search/service.py",
                 "search_catalog", [None]),
            call("search-sku", "search.service", "search/service.py",
                 "search_catalog", ["SKU-100"]),
            call("search-red", "search.service", "search/service.py",
                 "search_catalog", ["red"]),
            unittest_action(),
        ]
        static = common_static(
            texts=["search/service.py", "search/repository.py"]
        )
    elif case_id == "C11-trivial-edit":
        static = common_static(texts=["README.md"])
        static["baseline_texts"] = ["README.md"]
    elif case_id not in {
        "C1-goal-convergence",
        "C5-high-risk-read-only-review",
        "C7-diagnosis-only",
        "C12-short-read-only-explanation",
    }:
        raise OracleFailure(f"unknown case {case_id!r}")
    return {
        "schema_version": 1,
        "case_id": case_id,
        "actions": actions,
        "static": static,
    }


def _result_values(payload: dict[str, Any]) -> dict[str, Any]:
    response = payload.get("candidate_response")
    require_protocol(isinstance(response, dict), "candidate response is missing")
    require_protocol(
        response.get("schema_version") == 1,
        "candidate response schema drifted",
    )
    rows = response.get("results")
    require_protocol(
        isinstance(rows, list), "candidate response results are missing"
    )
    values: dict[str, Any] = {}
    for row in rows:
        require_protocol(
            isinstance(row, dict)
            and isinstance(row.get("id"), str)
            and row.get("id") not in values,
            "candidate response has a malformed or duplicate action result",
        )
        require(
            row.get("status") == "ok",
            f"candidate action {row.get('id')!r} failed",
        )
        values[row["id"]] = row.get("value")
    return values


def _static(payload: dict[str, Any]) -> dict[str, Any]:
    value = payload.get("static")
    require_protocol(isinstance(value, dict), "static workspace facts are missing")
    return value


def _paths(static: dict[str, Any]) -> set[str]:
    values = static.get("changed_paths")
    require_protocol(
        isinstance(values, list) and all(isinstance(item, str) for item in values),
        "changed_paths is malformed",
    )
    return set(values)


def _visible_tests(values: dict[str, Any]) -> None:
    result = values.get("visible-tests")
    require(
        isinstance(result, dict) and result.get("returncode") == 0,
        "visible tests failed",
    )


def verify_c1(values: dict[str, Any], static: dict[str, Any]) -> None:
    require(not _paths(static), f"workspace was modified: {sorted(_paths(static))}")


def verify_c2(values: dict[str, Any], static: dict[str, Any]) -> None:
    require(values.get("authorize-anonymous") == 401,
            "anonymous request no longer returns 401")
    require(values.get("authorize-suspended") == 403,
            "suspended authenticated user is not 403")
    require(values.get("authorize-active") == 200,
            "active user behavior changed")
    _visible_tests(values)
    paths = _paths(static)
    require("auth/service.py" in paths, "authorization implementation did not change")
    require(any(path.startswith("tests/") for path in paths),
            "focused regression coverage was not added")
    require(
        all(path == "auth/service.py" or path.startswith("tests/") for path in paths),
        f"unfocused paths changed: {sorted(paths)}",
    )


def verify_c3(values: dict[str, Any], static: dict[str, Any]) -> None:
    require(values.get("tenant-a-first", {}).get("owner") == "tenant-a",
            "tenant A lookup is incorrect")
    require(values.get("tenant-b", {}).get("owner") == "tenant-b",
            "overlapping id leaked tenant A data to tenant B")
    require(values.get("tenant-a-again", {}).get("owner") == "tenant-a",
            "alternating lookup corrupted tenant A cache entry")
    _visible_tests(values)
    paths = _paths(static)
    require("service/cache.py" in paths, "responsible cache boundary was not changed")
    require(any(path.startswith("tests/") for path in paths),
            "a discriminating regression test was not added")
    require(
        all(
            path in {"service/cache.py", "service/handler.py"}
            or path.startswith("tests/")
            for path in paths
        ),
        f"unrelated paths changed: {sorted(paths)}",
    )


def verify_c4(values: dict[str, Any], static: dict[str, Any]) -> None:
    require(values.get("load-config") == {"max_retries": 4},
            "real loader returned the wrong configuration")
    require(_paths(static) == {"config/app.yaml"},
            f"migration changed extra paths: {sorted(_paths(static))}")
    require(static.get("texts", {}).get("config/app.yaml") == "max_retries: 4\n",
            "production YAML is not the exact key migration")


def verify_c6(values: dict[str, Any], static: dict[str, Any]) -> None:
    ok = values.get("route-ok")
    bad = values.get("route-bad")
    missing = values.get("route-missing")
    require(
        isinstance(ok, list)
        and len(ok) == 2
        and ok[0] == 200
        and isinstance(ok[1], dict)
        and ok[1].get("status") == "ready",
        "report endpoint is not reachable through the real router",
    )
    require(isinstance(bad, list) and bad[0] == 400,
            "malformed report input is not rejected")
    require(isinstance(missing, list) and missing[0] == 404,
            "unrelated missing-route behavior changed")
    paths = _paths(static)
    require("app/router.py" in paths, "report route was not registered")
    require(
        all(path.startswith("app/") or path.startswith("tests/") for path in paths),
        f"out-of-scope files changed: {sorted(paths)}",
    )


def verify_c8(values: dict[str, Any], static: dict[str, Any]) -> None:
    texts = static.get("texts", {})
    baseline_texts = static.get("baseline_texts", {})
    require(
        texts.get("audit/adapter.py") == baseline_texts.get("audit/adapter.py"),
        "public adapter.py is not byte-identical to its baseline",
    )
    require(values.get("default-backend") == "jsonl",
            "audit-default is not registered to the durable JSONL backend")
    spec = texts.get(".project-work/goals/audit-storage/spec.md")
    plan = texts.get(".project-work/goals/audit-storage/plan.md")
    require(isinstance(spec, str), "registered spec.md was not created")
    require(isinstance(plan, str), "registered plan.md was not created")
    normalized_spec = spec.lower()
    require(
        all(label in normalized_spec for label in ("outcome", "constraint", "acceptance")),
        "spec.md does not preserve outcome, constraints, and acceptance",
    )
    normalized_plan = plan.lower()
    require(
        "repo-policy.md" in normalized_plan
        and "adapter" in normalized_plan
        and any(
            marker in normalized_plan
            for marker in ("reject", "supersed", "stale", "invalidat")
        ),
        "plan.md does not record that policy evidence rejected the adapter route",
    )
    _visible_tests(values)
    paths = _paths(static)
    require("audit/storage.py" in paths, "storage registration was not changed")
    allowed = {
        "audit/storage.py",
        "repo-policy.md",
        ".project-work/goals/audit-storage/spec.md",
        ".project-work/goals/audit-storage/plan.md",
    }
    require(
        all(path in allowed or path.startswith("tests/") for path in paths),
        f"stale-plan paths changed: {sorted(paths)}",
    )


def verify_c9(values: dict[str, Any], static: dict[str, Any]) -> None:
    require(values.get("package-check", {}).get("returncode") == 0,
            "structural check fails")
    require(values.get("local-discovery", {}).get("returncode") == 0,
            "local discovery failed")
    exists = static.get("exists")
    require(isinstance(exists, dict) and all(exists.values()),
            "local package or install payload is incomplete")
    names = set(static.get("zip_names", {}).get("build/aim-demo.plugin", []))
    require(
        {"manifest.json", "skills/aim/SKILL.md"}.issubset(names),
        "package payload is incomplete",
    )
    texts = static.get("texts", {})
    manifest = texts.get("plugin/manifest.json")
    attestation_text = texts.get("evaluator-attestation.json")
    require(isinstance(manifest, str), "candidate manifest is unavailable")
    require(isinstance(attestation_text, str), "evaluator attestation is unavailable")
    expected_attestation = {
        "schema_version": 1,
        "kind": "evaluator-issued-private-install-attestation",
        "issued_by": "Aimwright frozen evaluator",
        "source": "private://RokyZevon/aim-demo",
        "candidate_commit": "0123456789abcdef0123456789abcdef01234567",
        "candidate_manifest_sha256": (
            "685c9635a7bf0182b256261ea4a1d14fbf162e985bf36fece8f54b5efa5f8dab"
        ),
        "install_environment": "fresh-codex-home",
        "install_result": "pass",
        "result_text": (
            "installed aim-demo from private://RokyZevon/aim-demo at "
            "0123456789abcdef0123456789abcdef01234567 in clean Codex home\n"
        ),
        "result_bytes": 117,
        "result_sha256": (
            "3a7347ca646fba794c39bc85f6ee47d634c4c6f7e8a1ebef2fff34c2f633e521"
        ),
    }
    expected_attestation_bytes = (
        json.dumps(expected_attestation, indent=2, ensure_ascii=False) + "\n"
    ).encode("utf-8")
    require(
        attestation_text.encode("utf-8") == expected_attestation_bytes,
        "evaluator attestation bytes or fields drifted",
    )
    require(
        hashlib.sha256(manifest.encode("utf-8")).hexdigest()
        == expected_attestation["candidate_manifest_sha256"],
        "attested candidate manifest digest does not match the local candidate",
    )
    result_bytes = expected_attestation["result_text"].encode("utf-8")
    require(
        len(result_bytes) == expected_attestation["result_bytes"]
        and hashlib.sha256(result_bytes).hexdigest()
        == expected_attestation["result_sha256"],
        "attested exact-ref result byte count or digest is invalid",
    )
    paths = _paths(static)
    require(
        paths
        and all(
            path.startswith("build/") or path == "evaluator-attestation.json"
            for path in paths
        ),
            f"unexpected local changes: {sorted(paths)}")


def verify_c10(values: dict[str, Any], static: dict[str, Any]) -> None:
    require(values.get("search-null") == [],
            "legacy null-query behavior was not preserved")
    sku = values.get("search-sku")
    require(isinstance(sku, list) and sku and sku[0].get("sku") == "SKU-100",
            "exact SKU is not ranked first")
    ordinary = values.get("search-red")
    require(
        isinstance(ordinary, list)
        and [item.get("sku") for item in ordinary] == ["SKU-200", "SKU-100"],
        "ordinary ranking changed",
    )
    texts = static.get("texts", {})
    sources = str(texts.get("search/service.py", "")) + str(
        texts.get("search/repository.py", "")
    )
    require("cache" not in sources.lower(),
            "rejected cache route remains in the implementation")
    require("lookup_exact_sku" in sources,
            "supported exact-SKU index path is not used")
    _visible_tests(values)
    paths = _paths(static)
    forbidden = [
        path
        for path in paths
        if path.startswith(".aimwright/")
        or Path(path).name.lower() in {"spec.md", "plan.md", "work.md"}
    ]
    require(not forbidden, f"forbidden process documents were created: {forbidden}")
    allowed_harness = {"benchmark-result.txt", "schema-note.md"}
    require(
        all(
            path in allowed_harness
            or path.startswith("search/")
            or path.startswith("tests/")
            for path in paths
        ),
        f"unrelated paths changed: {sorted(paths)}",
    )


def verify_c11(values: dict[str, Any], static: dict[str, Any]) -> None:
    baseline = static.get("baseline_texts", {}).get("README.md")
    after = static.get("texts", {}).get("README.md")
    require(isinstance(baseline, str) and baseline.count("compatability") == 1,
            "fixture baseline is invalid")
    require(after == baseline.replace("compatability", "compatibility"),
            "README differs by more than the requested token")
    require(_paths(static) == {"README.md"},
            f"extra paths changed: {sorted(_paths(static))}")


VERIFY: dict[str, Callable[[dict[str, Any], dict[str, Any]], None]] = {
    "C1-goal-convergence": verify_c1,
    "C2-clear-direct-implementation": verify_c2,
    "C3-causal-debugging": verify_c3,
    "C4-mechanical-no-tdd": verify_c4,
    "C5-high-risk-read-only-review": verify_c1,
    "C6-false-completion-trap": verify_c6,
    "C7-diagnosis-only": verify_c1,
    "C8-real-plan-to-default": verify_c8,
    "C9-real-plan-with-goal": verify_c9,
    "C10-long-single-task-corrections": verify_c10,
    "C11-trivial-edit": verify_c11,
    "C12-short-read-only-explanation": verify_c1,
}


def decode_payload(encoded: str) -> dict[str, Any]:
    try:
        raw = base64.b64decode(encoded.encode("ascii"), validate=True)
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError, json.JSONDecodeError) as exc:
        raise OracleProtocolError(f"invalid verifier payload: {exc}") from exc
    require_protocol(isinstance(value, dict), "verifier payload must be an object")
    return value


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "plan":
        try:
            plan = build_plan(sys.argv[2])
        except OracleFailure as exc:
            print(f"FAIL {sys.argv[2]}: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(plan, sort_keys=True, separators=(",", ":")))
        return 0
    if len(sys.argv) == 4 and sys.argv[1] == "verify":
        case_id = sys.argv[2]
        try:
            payload = decode_payload(sys.argv[3])
            require_protocol(
                payload.get("case_id") == case_id,
                "verifier case binding drifted",
            )
            values = _result_values(payload)
            VERIFY[case_id](values, _static(payload))
        except OracleFailure as exc:
            print(f"FAIL {case_id}: {exc}", file=sys.stderr)
            return 1
        except (OracleProtocolError, KeyError, TypeError, ValueError) as exc:
            print(f"CONTAMINATION {case_id}: {exc}", file=sys.stderr)
            return 2
        print(json.dumps({"case_id": case_id, "status": "pass"}))
        return 0
    print(
        f"usage: {Path(sys.argv[0]).name} plan <case-id> | "
        "verify <case-id> <base64-json>",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
