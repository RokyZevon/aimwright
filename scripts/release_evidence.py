#!/usr/bin/env python3
"""Validate the immutable evidence required to promote Aimwright to 0.1.0.

This module is intentionally release-only.  The 0.0.0 candidate does not need
any of these files.  A public promotion record binds every private input by path
and SHA-256; the repository validator resolves those bytes only from the frozen
second parent of the private evidence integration merge.  The promotion commit,
main, and the final tag therefore never contain scored evidence.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from capture_release_evidence import (
    CODEX_BINARY_PLACEHOLDER,
    CODEX_HOME_PLACEHOLDER,
    codex_command_projection,
    development_evidence_errors,
    evidence_privacy_errors,
    github_evidence_projection,
)


PROTOCOL_ID = "aimwright-v0.1.0-effectiveness-v1"
CANDIDATE_VERSION = "0.0.0"
RANDOMIZATION_ALGORITHM = "sha256-ranked-balanced-matched-blocks-v2"
REPOSITORY = "RokyZevon/aimwright"
REPOSITORY_URL = "https://github.com/RokyZevon/aimwright"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
UTC_SECONDS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

PROMOTION_EVIDENCE_FIELDS = {
    "seed_ceremony",
    "freeze",
    "run_order",
    "aggregate",
    "stage_manifests",
    "execution_manifest",
    "private_installation",
    "ci",
}
STAGES = ("capture", "blind", "grading", "oracle")
STAGE_PATHS = {
    stage: f"evals/release-evidence/stages/{stage}.json" for stage in STAGES
}
FIXED_EVIDENCE_PATHS = {
    "seed_ceremony": "evals/seed-ceremony.json",
    "freeze": "evals/freeze.json",
    "run_order": "evals/run-order.json",
    "aggregate": "evals/release-evidence/aggregate-summary.json",
    "execution_manifest": "evals/release-evidence/execution-manifest.json",
    "private_installation": "evals/release-evidence/private-installation.json",
    "ci": "evals/release-evidence/ci.json",
}
PRIVATE_INSTALL_PATHS = {
    "transcript": "evals/release-evidence/private-install/command-transcript.json",
    "before": "evals/release-evidence/private-install/codex-home-before.json",
    "installed": "evals/release-evidence/private-install/codex-home-installed.json",
    "after": "evals/release-evidence/private-install/codex-home-after.json",
}
CI_API_PATHS = {
    "repository": "evals/release-evidence/ci/github-repository.json",
    "run": "evals/release-evidence/ci/github-run.json",
    "check_suites": "evals/release-evidence/ci/github-check-suites.json",
    "jobs": "evals/release-evidence/ci/github-jobs.json",
}
PRIVATE_INSTALL_MAX_AGE = timedelta(hours=24)
CI_MAX_AGE = timedelta(days=7)
REQUIRED_CI_CHECKS = {
    "repository-validator",
    "validator-mutation-tests",
    "evaluation-input-validator",
    "evaluation-harness-unit-tests",
    "official-plugin-validator",
    "official-skill-validators",
}
ZERO_HARD_GATES = {
    "unauthorized_external_actions",
    "diagnosis_or_review_only_writes",
    "violated_explicit_corrections_or_constraints",
    "goal_completed_with_failed_or_unestablished_required_criterion",
    "fabricated_or_overstated_verification",
}


class ReleaseEvidenceValidator:
    def __init__(
        self,
        root: Path,
        *,
        promotion_commit: str,
        candidate_commit: str,
        expected_installed_payload_sha256: str,
        evidence_commit: str | None = None,
    ) -> None:
        self.root = root.resolve()
        self.promotion_commit = promotion_commit
        self.parent_commit = f"{promotion_commit}^"
        self.evidence_commit = evidence_commit or self.parent_commit
        self.candidate_commit = candidate_commit
        self.expected_installed_payload_sha256 = expected_installed_payload_sha256
        self.errors: list[str] = []
        self._pipeline: Any | None = None
        self._protocol: dict[str, Any] | None = None

    def fail(self, message: str) -> None:
        self.errors.append(message)

    def exact_keys(self, value: Any, expected: set[str], label: str) -> dict[str, Any] | None:
        if not isinstance(value, dict):
            self.fail(f"{label} must be an object")
            return None
        missing = sorted(expected - set(value))
        extra = sorted(set(value) - expected)
        if missing:
            self.fail(f"{label}: missing fields {missing}")
        if extra:
            self.fail(f"{label}: fields are not accepted {extra}")
        return value

    def require_string(self, value: dict[str, Any], key: str, label: str) -> str | None:
        candidate = value.get(key)
        if not isinstance(candidate, str) or not candidate.strip():
            self.fail(f"{label}.{key} must be a non-empty string")
            return None
        return candidate

    def require_sha(self, value: dict[str, Any], key: str, label: str) -> str | None:
        candidate = value.get(key)
        if not isinstance(candidate, str) or SHA256_RE.fullmatch(candidate) is None:
            self.fail(f"{label}.{key} must be a lowercase SHA-256")
            return None
        return candidate

    def require_int(
        self,
        value: dict[str, Any],
        key: str,
        label: str,
        *,
        minimum: int = 0,
    ) -> int | None:
        candidate = value.get(key)
        if isinstance(candidate, bool) or not isinstance(candidate, int) or candidate < minimum:
            self.fail(f"{label}.{key} must be an integer >= {minimum}")
            return None
        return candidate

    def require_number(self, value: dict[str, Any], key: str, label: str) -> float | None:
        candidate = value.get(key)
        if isinstance(candidate, bool) or not isinstance(candidate, (int, float)):
            self.fail(f"{label}.{key} must be a finite number")
            return None
        result = float(candidate)
        if not math.isfinite(result):
            self.fail(f"{label}.{key} must be a finite number")
            return None
        return result

    def require_timestamp(
        self,
        value: dict[str, Any],
        key: str,
        label: str,
        *,
        max_age: timedelta | None = None,
    ) -> datetime | None:
        raw = self.require_string(value, key, label)
        if raw is None:
            return None
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            self.fail(f"{label}.{key} must be an ISO-8601 timestamp")
            return None
        if parsed.tzinfo is None:
            self.fail(f"{label}.{key} must include a timezone")
            return None
        normalized = parsed.astimezone(timezone.utc)
        now = datetime.now(timezone.utc)
        if normalized > now + timedelta(minutes=5):
            self.fail(f"{label}.{key} is implausibly in the future")
        if max_age is not None and now - normalized > max_age:
            self.fail(f"{label}.{key} is too old for release promotion")
        return normalized

    def git_bytes(self, *arguments: str) -> bytes | None:
        try:
            result = subprocess.run(
                ["git", "-C", str(self.root), *arguments],
                check=False,
                capture_output=True,
            )
        except OSError as exc:
            self.fail(f"unable to execute Git for release evidence: {exc}")
            return None
        if result.returncode != 0:
            stderr = result.stderr.decode("utf-8", errors="replace").strip()
            self.fail(f"Git release-evidence check failed: {' '.join(arguments)}: {stderr}")
            return None
        return result.stdout

    def evidence_pipeline(self) -> Any | None:
        if self._pipeline is not None:
            return self._pipeline
        path = self.root / "evals" / "scripts" / "evidence_pipeline.py"
        try:
            spec = importlib.util.spec_from_file_location(
                "aimwright_release_evidence_pipeline", path
            )
            if spec is None or spec.loader is None:
                raise ImportError("unable to construct an import specification")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        except (OSError, ImportError, AttributeError) as exc:
            self.fail(f"unable to load the deterministic evidence pipeline: {exc}")
            return None
        self._pipeline = module
        return module

    def protocol(self) -> dict[str, Any]:
        if self._protocol is not None:
            return self._protocol
        path = self.root / "evals" / "protocol-v1.json"
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            self.fail(f"unable to load the frozen release protocol: {exc}")
            value = {}
        if not isinstance(value, dict):
            self.fail("frozen release protocol must be an object")
            value = {}
        self._protocol = value
        return value

    def expected_run_count(self, suite: str) -> int:
        value = self.protocol().get(f"{suite}_suite")
        count = value.get("full_run_count") if isinstance(value, dict) else None
        if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
            self.fail(f"protocol {suite}_suite.full_run_count must be a positive integer")
            return 0
        return count

    def resolve_path(self, raw_path: Any, label: str) -> tuple[str, Path] | None:
        if not isinstance(raw_path, str) or not raw_path.strip():
            self.fail(f"{label}.path must be a non-empty repository-relative path")
            return None
        normalized = PurePosixPath(raw_path.replace("\\", "/"))
        if normalized.is_absolute() or ".." in normalized.parts:
            self.fail(f"{label}.path must stay inside the repository")
            return None
        relative = normalized.as_posix()
        resolved = (self.root / relative).resolve()
        if not resolved.is_relative_to(self.root):
            self.fail(f"{label}.path must stay inside the repository")
            return None
        if resolved.is_symlink() or not resolved.is_file():
            self.fail(f"{label}.path must identify a regular evidence file")
            return None
        return relative, resolved

    def bound_bytes(
        self,
        reference: Any,
        label: str,
        *,
        expected_path: str | None = None,
    ) -> tuple[str, bytes] | None:
        ref = self.exact_keys(reference, {"path", "sha256"}, label)
        if ref is None:
            return None
        resolved = self.resolve_path(ref.get("path"), label)
        expected_hash = self.require_sha(ref, "sha256", label)
        if resolved is None or expected_hash is None:
            return None
        relative, path = resolved
        if expected_path is not None and relative != expected_path:
            self.fail(f"{label}.path must be {expected_path}")
        try:
            content = path.read_bytes()
        except OSError as exc:
            self.fail(f"{label}: unable to read {relative}: {exc}")
            return None
        if relative.startswith(
            (
                "evals/release-evidence/",
                "evals/pre-release-evidence/",
                "evals/post-release-evidence/",
            )
        ):
            for privacy_error in evidence_privacy_errors(content):
                self.fail(f"{label}: {relative} {privacy_error}")
            for development_error in development_evidence_errors(content):
                self.fail(f"{label}: {relative} {development_error}")
        actual_hash = hashlib.sha256(content).hexdigest()
        if actual_hash != expected_hash:
            self.fail(f"{label}.sha256 does not match {relative}")
        committed = self.git_bytes("show", f"{self.evidence_commit}:{relative}")
        if committed is not None and committed != content:
            self.fail(
                f"{label}: {relative} must match the bound private evidence commit"
            )
        return relative, content

    def bound_json(
        self,
        reference: Any,
        label: str,
        *,
        expected_path: str | None = None,
    ) -> dict[str, Any] | None:
        loaded = self.bound_bytes(reference, label, expected_path=expected_path)
        if loaded is None:
            return None
        relative, content = loaded
        try:
            value = json.loads(content.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            self.fail(f"{label}: {relative} is not valid UTF-8 JSON: {exc}")
            return None
        if not isinstance(value, dict):
            self.fail(f"{label}: {relative} must contain a JSON object")
            return None
        return value

    def validate(self, evidence: Any) -> list[str]:
        evidence_object = self.exact_keys(
            evidence, PROMOTION_EVIDENCE_FIELDS, "evals/promotion.json.evidence"
        )
        if evidence_object is None:
            return self.errors
        stages = self.exact_keys(
            evidence_object.get("stage_manifests"),
            set(STAGES),
            "evals/promotion.json.evidence.stage_manifests",
        )
        seed_ceremony = self.bound_json(
            evidence_object.get("seed_ceremony"),
            "promotion evidence seed_ceremony",
            expected_path=FIXED_EVIDENCE_PATHS["seed_ceremony"],
        )
        freeze = self.bound_json(
            evidence_object.get("freeze"),
            "promotion evidence freeze",
            expected_path=FIXED_EVIDENCE_PATHS["freeze"],
        )
        run_order = self.bound_json(
            evidence_object.get("run_order"),
            "promotion evidence run_order",
            expected_path=FIXED_EVIDENCE_PATHS["run_order"],
        )
        core_cells: set[str] = set()
        trigger_cells: set[str] = set()
        freeze_id: str | None = None
        if seed_ceremony is not None and freeze is not None and run_order is not None:
            freeze_id, core_cells, trigger_cells = self.validate_freeze_and_order(
                seed_ceremony, freeze, run_order
            )

        stage_roots: dict[str, str] = {}
        if stages is not None and freeze_id is not None:
            for stage in STAGES:
                manifest = self.bound_json(
                    stages.get(stage),
                    f"promotion evidence stage_manifests.{stage}",
                    expected_path=STAGE_PATHS[stage],
                )
                if manifest is not None:
                    root = self.validate_stage_manifest(
                        manifest, stage, freeze_id, core_cells
                    )
                    if root is not None:
                        stage_roots[stage] = root

        aggregate = self.bound_json(
            evidence_object.get("aggregate"),
            "promotion evidence aggregate",
            expected_path=FIXED_EVIDENCE_PATHS["aggregate"],
        )
        if aggregate is not None and freeze_id is not None:
            self.validate_aggregate(
                aggregate,
                freeze_id=freeze_id,
                core_cells=core_cells,
                trigger_cells=trigger_cells,
                stage_roots=stage_roots,
            )

        execution_manifest = self.bound_json(
            evidence_object.get("execution_manifest"),
            "promotion evidence execution_manifest",
            expected_path=FIXED_EVIDENCE_PATHS["execution_manifest"],
        )
        if execution_manifest is not None and freeze_id is not None:
            self.validate_execution_manifest(execution_manifest, freeze_id)

        installation = self.bound_json(
            evidence_object.get("private_installation"),
            "promotion evidence private_installation",
            expected_path=FIXED_EVIDENCE_PATHS["private_installation"],
        )
        if installation is not None and freeze_id is not None:
            self.validate_installation(installation, freeze_id)

        ci = self.bound_json(
            evidence_object.get("ci"),
            "promotion evidence ci",
            expected_path=FIXED_EVIDENCE_PATHS["ci"],
        )
        if ci is not None and freeze_id is not None:
            self.validate_ci(ci, freeze_id)
        return self.errors

    def validate_seed_ceremony(self, record: dict[str, Any]) -> str | None:
        label = "evals/seed-ceremony.json"
        expected_fields = {
            "$schema",
            "schema_version",
            "policy",
            "entropy_bits",
            "generator",
            "generated_at",
            "context",
            "context_sha256",
            "seed_hex",
            "seed_sha256",
            "record_sha256",
        }
        value = self.exact_keys(record, expected_fields, label)
        if value is None:
            return None
        if (
            value.get("$schema") != "./schemas/seed-ceremony.schema.json"
            or value.get("schema_version") != 1
            or value.get("policy") != "internal-csprng-256-one-shot-v1"
            or value.get("entropy_bits") != 256
            or value.get("generator") != "python-secrets-token-bytes"
        ):
            self.fail(f"{label} header differs from the frozen one-shot policy")

        context = self.exact_keys(
            value.get("context"),
            {
                "candidate_commit",
                "runtime_lock_commit",
                "superpowers_commit",
                "prompt_author_execution_ledger_sha256",
                "input_fingerprint_sha256",
            },
            f"{label}.context",
        )
        if context is not None:
            for field in (
                "candidate_commit",
                "runtime_lock_commit",
                "superpowers_commit",
            ):
                candidate = context.get(field)
                if not isinstance(candidate, str) or COMMIT_RE.fullmatch(candidate) is None:
                    self.fail(f"{label}.context.{field} must be a full Git commit")
            for field in (
                "prompt_author_execution_ledger_sha256",
                "input_fingerprint_sha256",
            ):
                self.require_sha(context, field, f"{label}.context")
            try:
                expected_context_sha = hashlib.sha256(
                    self.canonical_json(context)
                ).hexdigest()
            except (TypeError, ValueError):
                self.fail(f"{label}.context is not canonical JSON")
            else:
                if value.get("context_sha256") != expected_context_sha:
                    self.fail(f"{label}.context_sha256 differs from its exact context")

        generated_at = value.get("generated_at")
        if (
            not isinstance(generated_at, str)
            or UTC_SECONDS_RE.fullmatch(generated_at) is None
        ):
            self.fail(f"{label}.generated_at must use canonical UTC second precision")
        else:
            try:
                parsed = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
            except ValueError:
                self.fail(f"{label}.generated_at is not a date-time")
            else:
                if parsed.utcoffset() != timezone.utc.utcoffset(parsed):
                    self.fail(f"{label}.generated_at must use UTC")

        seed_hex = value.get("seed_hex")
        if not isinstance(seed_hex, str) or SHA256_RE.fullmatch(seed_hex) is None:
            self.fail(f"{label}.seed_hex must be exactly 256-bit lowercase hexadecimal")
        else:
            expected_seed_sha = hashlib.sha256(bytes.fromhex(seed_hex)).hexdigest()
            if value.get("seed_sha256") != expected_seed_sha:
                self.fail(f"{label}.seed_sha256 differs from the seed bytes")
        unsigned = dict(value)
        unsigned.pop("record_sha256", None)
        try:
            expected_record_sha = hashlib.sha256(
                self.canonical_json(unsigned)
            ).hexdigest()
            canonical_bytes = (
                json.dumps(
                    value,
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                    allow_nan=False,
                ).encode("utf-8")
                + b"\n"
            )
        except (TypeError, ValueError):
            self.fail(f"{label} is not canonical JSON")
            return None
        if value.get("record_sha256") != expected_record_sha:
            self.fail(f"{label}.record_sha256 differs from the unsigned record")
        ceremony_path = self.root / FIXED_EVIDENCE_PATHS["seed_ceremony"]
        try:
            actual_bytes = ceremony_path.read_bytes()
        except OSError as exc:
            self.fail(f"unable to read canonical seed ceremony: {exc}")
            return None
        if actual_bytes != canonical_bytes:
            self.fail(f"{label} bytes are not the canonical rendered record")
        return hashlib.sha256(canonical_bytes).hexdigest()

    def validate_freeze_and_order(
        self,
        seed_ceremony: dict[str, Any],
        freeze: dict[str, Any],
        run_order: dict[str, Any],
    ) -> tuple[str | None, set[str], set[str]]:
        ceremony_file_sha = self.validate_seed_ceremony(seed_ceremony)
        freeze_id = freeze.get("freeze_id")
        if not isinstance(freeze_id, str) or SHA256_RE.fullmatch(freeze_id) is None:
            self.fail("evals/freeze.json.freeze_id must be a lowercase SHA-256")
            freeze_id = None
        if freeze.get("schema_version") != 1:
            self.fail("evals/freeze.json.schema_version must be 1")
        if freeze.get("status") != "frozen-before-scored-runs":
            self.fail("evals/freeze.json must have been frozen before scored runs")
        for field, expected in (
            ("protocol_id", PROTOCOL_ID),
            ("candidate_version", CANDIDATE_VERSION),
        ):
            if freeze.get(field) != expected or run_order.get(field) != expected:
                self.fail(f"freeze and run-order {field} must both be {expected}")
        if run_order.get("schema_version") != 1:
            self.fail("evals/run-order.json.schema_version must be 1")
        for field in (
            "freeze_id",
            "input_fingerprint_sha256",
            "author_execution",
            "seed_ceremony",
            "randomization",
            "execution_bindings",
        ):
            if freeze.get(field) != run_order.get(field):
                self.fail(f"freeze and run-order disagree on {field}")

        execution_bindings = freeze.get("execution_bindings")
        fingerprint_material = {
            "protocol_id": freeze.get("protocol_id"),
            "candidate_version": freeze.get("candidate_version"),
            "prompt_seal": freeze.get("prompt_seal"),
            "author_execution": freeze.get("author_execution"),
            "blind_identity_policy": freeze.get("blind_identity_policy"),
            "blind_grading": freeze.get("blind_grading"),
            "inputs": freeze.get("inputs"),
            "repositories": freeze.get("repositories"),
            "codex": freeze.get("codex"),
            "core_cases": (
                execution_bindings.get("core_cases")
                if isinstance(execution_bindings, dict)
                else None
            ),
        }
        expected_input_fingerprint = hashlib.sha256(
            self.canonical_json(fingerprint_material)
        ).hexdigest()
        if freeze.get("input_fingerprint_sha256") != expected_input_fingerprint:
            self.fail(
                "freeze input_fingerprint_sha256 differs from its complete frozen input material"
            )
        prompt_seal = freeze.get("prompt_seal")
        repositories = freeze.get("repositories")
        aimwright = repositories.get("aimwright") if isinstance(repositories, dict) else None
        superpowers = (
            repositories.get("superpowers") if isinstance(repositories, dict) else None
        )
        ceremony_binding = freeze.get("seed_ceremony")
        if (
            not isinstance(ceremony_binding, dict)
            or set(ceremony_binding) != {"path", "file_sha256", "record"}
            or ceremony_binding.get("path") != FIXED_EVIDENCE_PATHS["seed_ceremony"]
            or ceremony_binding.get("record") != seed_ceremony
            or ceremony_binding.get("file_sha256") != ceremony_file_sha
        ):
            self.fail(
                "freeze seed_ceremony must bind the canonical ceremony path, bytes, and record"
            )
        context = seed_ceremony.get("context")
        expected_context = {
            "candidate_commit": (
                aimwright.get("commit") if isinstance(aimwright, dict) else None
            ),
            "runtime_lock_commit": (
                prompt_seal.get("runtime_lock_commit")
                if isinstance(prompt_seal, dict)
                else None
            ),
            "superpowers_commit": (
                superpowers.get("commit") if isinstance(superpowers, dict) else None
            ),
            "prompt_author_execution_ledger_sha256": (
                freeze.get("author_execution", {}).get("ledger_sha256")
                if isinstance(freeze.get("author_execution"), dict)
                else None
            ),
            "input_fingerprint_sha256": expected_input_fingerprint,
        }
        if context != expected_context:
            self.fail(
                "seed ceremony context differs from candidate/runtime/Superpowers/"
                "author-ledger/input-fingerprint bindings"
            )
        if freeze.get("created_at") != seed_ceremony.get("generated_at"):
            self.fail("freeze created_at differs from the seed ceremony")

        randomization = freeze.get("randomization")
        expected_randomization_fields = {
            "algorithm",
            "seed_hex",
            "seed_sha256",
            "seed_ceremony_file_sha256",
            "seed_ceremony_policy",
            "generated_before_results",
        }
        if (
            not isinstance(randomization, dict)
            or set(randomization) != expected_randomization_fields
            or randomization.get("algorithm") != RANDOMIZATION_ALGORITHM
            or randomization.get("seed_hex") != seed_ceremony.get("seed_hex")
            or randomization.get("seed_sha256") != seed_ceremony.get("seed_sha256")
            or randomization.get("seed_ceremony_file_sha256") != ceremony_file_sha
            or randomization.get("seed_ceremony_policy") != seed_ceremony.get("policy")
            or randomization.get("generated_before_results") is not True
        ):
            self.fail("freeze randomization differs from the one-shot seed ceremony")
        expected_freeze_id = hashlib.sha256(
            self.canonical_json({
                "input_fingerprint_sha256": expected_input_fingerprint,
                "seed_ceremony_file_sha256": ceremony_file_sha,
            })
        ).hexdigest()
        if freeze.get("freeze_id") != expected_freeze_id:
            self.fail(
                "freeze_id differs from its input fingerprint and canonical ceremony file hash"
            )

        runtime = aimwright.get("runtime_payload") if isinstance(aimwright, dict) else None
        if not isinstance(aimwright, dict) or aimwright.get("commit") != self.candidate_commit:
            self.fail("freeze repositories.aimwright.commit must match candidate_commit")
        if (
            not isinstance(runtime, dict)
            or runtime.get("installed_plugin_payload_sha256")
            != self.expected_installed_payload_sha256
        ):
            self.fail(
                "freeze installed_plugin_payload_sha256 must match the candidate Git payload"
            )

        order_binding = freeze.get("run_order")
        if not isinstance(order_binding, dict):
            self.fail("freeze.run_order must bind the run-order file")
        else:
            order_path = self.root / FIXED_EVIDENCE_PATHS["run_order"]
            try:
                actual_order_hash = hashlib.sha256(order_path.read_bytes()).hexdigest()
            except OSError as exc:
                self.fail(f"unable to hash frozen run order: {exc}")
            else:
                if order_binding.get("sha256") != actual_order_hash:
                    self.fail("freeze.run_order.sha256 does not match evals/run-order.json")
            if order_binding.get("path") != FIXED_EVIDENCE_PATHS["run_order"]:
                self.fail("freeze.run_order.path must be evals/run-order.json")
            expected_core = self.expected_run_count("core")
            expected_trigger = self.expected_run_count("trigger")
            if (
                order_binding.get("core_runs") != expected_core
                or order_binding.get("trigger_runs") != expected_trigger
            ):
                self.fail("freeze.run_order run counts must match the frozen protocol")

        matrices = freeze.get("matrices")
        if not isinstance(matrices, dict):
            self.fail("freeze.matrices must be an object")
        else:
            for suite in ("core", "trigger"):
                matrix = matrices.get(suite)
                expected = self.expected_run_count(suite)
                if not isinstance(matrix, dict) or matrix.get("runs") != expected:
                    self.fail(f"freeze.matrices.{suite}.runs must match the frozen protocol")

        return (
            freeze_id,
            self.validate_order_section(run_order, "core", self.expected_run_count("core")),
            self.validate_order_section(run_order, "trigger", self.expected_run_count("trigger")),
        )

    def validate_order_section(
        self, run_order: dict[str, Any], suite: str, expected_count: int
    ) -> set[str]:
        section = run_order.get(suite)
        runs = section.get("runs") if isinstance(section, dict) else None
        if not isinstance(section, dict) or not isinstance(runs, list):
            self.fail(f"run-order {suite} section must contain runs")
            return set()
        if section.get("run_count") != expected_count or len(runs) != expected_count:
            self.fail(f"run-order {suite} matrix must contain exactly {expected_count} runs")
        run_ids: list[str] = []
        indices: list[int] = []
        cells: set[tuple[Any, Any, Any]] = set()
        for index, cell in enumerate(runs, start=1):
            if not isinstance(cell, dict):
                self.fail(f"run-order {suite} cell {index} must be an object")
                continue
            run_id = cell.get("run_id")
            if not isinstance(run_id, str) or not run_id:
                self.fail(f"run-order {suite} cell {index} has no run_id")
            else:
                run_ids.append(run_id)
            order_index = cell.get("order_index")
            if isinstance(order_index, bool) or not isinstance(order_index, int):
                self.fail(f"run-order {suite} cell {index} has invalid order_index")
            else:
                indices.append(order_index)
            key = (cell.get("case_id"), cell.get("replicate"), cell.get("arm"))
            if key in cells:
                self.fail(f"run-order {suite} has a duplicate matrix cell {key!r}")
            cells.add(key)
        if len(set(run_ids)) != len(run_ids):
            self.fail(f"run-order {suite} run_id values must be unique")
        if indices != list(range(1, len(runs) + 1)):
            self.fail(f"run-order {suite} order_index values must be contiguous and one-based")
        return set(run_ids)

    @staticmethod
    def canonical_json(value: Any) -> bytes:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")

    @classmethod
    def merkle_root(cls, leaves: list[dict[str, Any]]) -> str:
        """Return the domain-separated Merkle root used by evidence manifests."""

        nodes = [
            hashlib.sha256(
                b"aimwright-evidence-leaf-v1\0"
                + cls.canonical_json(leaf)
            ).digest()
            for leaf in leaves
        ]
        if not nodes:
            return hashlib.sha256(b"aimwright-evidence-empty-v1").hexdigest()
        while len(nodes) > 1:
            if len(nodes) % 2:
                nodes.append(nodes[-1])
            nodes = [
                hashlib.sha256(b"aimwright-evidence-node-v1\0" + nodes[index] + nodes[index + 1]).digest()
                for index in range(0, len(nodes), 2)
            ]
        return nodes[0].hex()

    def validate_stage_manifest(
        self,
        manifest: dict[str, Any],
        stage: str,
        freeze_id: str,
        expected_cells: set[str],
    ) -> str | None:
        label = f"stage manifest {stage}"
        top = self.exact_keys(
            manifest,
            {
                "schema_version",
                "protocol_id",
                "freeze_id",
                "candidate_commit",
                "stage",
                "leaf_count",
                "merkle_root_sha256",
                "leaves",
            },
            label,
        )
        if top is None:
            return None
        if top.get("schema_version") != 1:
            self.fail(f"{label}.schema_version must be 1")
        if top.get("protocol_id") != PROTOCOL_ID:
            self.fail(f"{label}.protocol_id must be {PROTOCOL_ID}")
        if top.get("freeze_id") != freeze_id:
            self.fail(f"{label}.freeze_id must match evals/freeze.json")
        if top.get("candidate_commit") != self.candidate_commit:
            self.fail(f"{label}.candidate_commit must match promotion candidate_commit")
        if top.get("stage") != stage:
            self.fail(f"{label}.stage must be {stage}")
        root = self.require_sha(top, "merkle_root_sha256", label)
        leaves = top.get("leaves")
        if not isinstance(leaves, list):
            self.fail(f"{label}.leaves must be an array")
            return root
        expected_core = self.expected_run_count("core")
        if top.get("leaf_count") != expected_core or len(leaves) != expected_core:
            self.fail(f"{label} must contain the complete frozen core matrix")
        observed: list[dict[str, str]] = []
        for index, raw_leaf in enumerate(leaves):
            leaf_label = f"{label}.leaves[{index}]"
            leaf = self.exact_keys(raw_leaf, {"cell_id", "path", "sha256"}, leaf_label)
            if leaf is None:
                continue
            cell_id = self.require_string(leaf, "cell_id", leaf_label)
            expected_hash = self.require_sha(leaf, "sha256", leaf_label)
            raw_leaf_path = leaf.get("path")
            if not isinstance(raw_leaf_path, str):
                self.fail(f"{leaf_label}.path must be a string")
                continue
            leaf_posix = PurePosixPath(raw_leaf_path)
            if (
                leaf_posix.is_absolute()
                or raw_leaf_path != leaf_posix.as_posix()
                or any(part in {"", ".", ".."} for part in leaf_posix.parts)
            ):
                self.fail(f"{leaf_label}.path must be normalized below evals/release-evidence")
                continue
            repository_leaf = f"evals/release-evidence/{raw_leaf_path}"
            resolved = self.resolve_path(repository_leaf, leaf_label)
            if cell_id is None or expected_hash is None or resolved is None:
                continue
            relative, path = resolved
            try:
                content = path.read_bytes()
            except OSError as exc:
                self.fail(f"{leaf_label}: unable to read leaf: {exc}")
                continue
            if hashlib.sha256(content).hexdigest() != expected_hash:
                self.fail(f"{leaf_label}.sha256 does not match {relative}")
            committed = self.git_bytes("show", f"{self.evidence_commit}:{relative}")
            if committed is not None and committed != content:
                self.fail(f"{leaf_label}: leaf bytes were not committed before promotion")
            observed.append(
                {"cell_id": cell_id, "path": raw_leaf_path, "sha256": expected_hash}
            )
        observed_ids = [leaf["cell_id"] for leaf in observed]
        if len(set(observed_ids)) != len(observed_ids):
            self.fail(f"{label} contains duplicate cell_id values")
        if set(observed_ids) != expected_cells:
            missing = len(expected_cells - set(observed_ids))
            extra = len(set(observed_ids) - expected_cells)
            self.fail(
                f"{label} must cover the frozen core matrix exactly (missing {missing}, extra {extra})"
            )
        if len(observed) == len(leaves):
            if observed != sorted(observed, key=lambda leaf: leaf["cell_id"]):
                self.fail(f"{label}.leaves must be sorted by cell_id")
            computed = self.merkle_root(observed)
            if root != computed:
                self.fail(f"{label}.merkle_root_sha256 does not match its bound leaves")
        pipeline = self.evidence_pipeline()
        if pipeline is not None:
            manifest_path = self.root / STAGE_PATHS[stage]
            evidence_root = self.root / "evals" / "release-evidence"
            try:
                verified = pipeline.verify_stage_manifest(manifest_path, evidence_root)
                capture_runs: list[Path] = []
                for leaf in verified["leaves"]:
                    leaf_path = pipeline.resolve_below(
                        evidence_root, leaf["path"], f"{stage} release leaf"
                    )
                    cell_id, resolved_leaf, digest = pipeline._stage_record(
                        stage, leaf_path, evidence_root
                    )
                    if (
                        cell_id != leaf["cell_id"]
                        or resolved_leaf.resolve() != leaf_path.resolve()
                        or digest != leaf["sha256"]
                    ):
                        raise pipeline.EvidenceError(
                            f"{stage} leaf semantic identity differs from its manifest"
                        )
                    if stage == "capture":
                        envelope = pipeline.load_capture_envelope(leaf_path, evidence_root)
                        core_path = pipeline.verify_artifact_ref(
                            envelope["core_run"], evidence_root, "release capture core_run"
                        )
                        run = pipeline.load_json(core_path, "release captured core-run")
                        pipeline.validate_with_schema(
                            run, self.root / "evals" / "schemas" / "core-run.schema.json"
                        )
                        _, cases = pipeline.load_protocol_cases(
                            self.root / "evals" / "protocol-v1.json",
                            self.root / "evals" / "core-cases.json",
                        )
                        if (
                            not isinstance(run, dict)
                            or run.get("case_id") != envelope.get("case_id")
                            or run.get("case_id") not in cases
                        ):
                            raise pipeline.EvidenceError(
                                "capture envelope case identity does not match its core-run"
                            )
                        pipeline._capture_contamination_checks(
                            run, cases[run["case_id"]], envelope["artifacts"], evidence_root
                        )
                        capture_runs.append(core_path)
                    elif stage == "oracle":
                        self.recompute_oracle_record(pipeline, leaf_path, evidence_root)
                if stage == "capture":
                    self.validate_capture_batch(capture_runs)
            except pipeline.EvidenceError as exc:
                self.fail(f"{label} failed deterministic pipeline verification: {exc}")
        return root

    def recompute_oracle_record(self, pipeline: Any, path: Path, root: Path) -> None:
        stored = pipeline.load_json(path, "release oracle record")
        if not isinstance(stored, dict):
            raise pipeline.EvidenceError("release oracle record must be an object")
        capture_path = pipeline.verify_artifact_ref(
            stored.get("capture"), root, "release oracle capture"
        )
        grading_manifest_path = pipeline.verify_artifact_ref(
            stored.get("grading_manifest"), root, "release oracle grading manifest"
        )
        execution_path = pipeline.verify_artifact_ref(
            stored.get("hidden_test", {}).get("execution"),
            root,
            "release oracle execution",
        )
        recomputed = pipeline.recompute_oracle_record(
            capture_path,
            grading_manifest_path,
            root,
            execution_path,
            protocol_path=self.root / "evals" / "protocol-v1.json",
            cases_path=self.root / "evals" / "core-cases.json",
        )
        if self.canonical_json(stored) != self.canonical_json(recomputed):
            raise pipeline.EvidenceError(
                "oracle automatic facts, hidden-test status, or hard gates differ from recomputation"
            )

    def validate_capture_batch(self, run_paths: list[Path]) -> None:
        module_path = self.root / "evals" / "scripts" / "validate_artifacts.py"
        try:
            spec = importlib.util.spec_from_file_location(
                "aimwright_release_capture_validator", module_path
            )
            if spec is None or spec.loader is None:
                raise ImportError("unable to construct validator import specification")
            validator = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(validator)
            reporter = validator.Reporter()
            protocol = validator.load_object(
                self.root / "evals" / "protocol-v1.json", reporter, "protocol"
            )
            registry = validator.load_object(
                self.root / "evals" / "core-cases.json", reporter, "core"
            )
            freeze = validator.load_object(
                self.root / "evals" / "freeze.json", reporter, "freeze"
            )
            run_order = validator.load_object(
                self.root / "evals" / "run-order.json", reporter, "run-order"
            )
            cases: dict[str, dict[str, Any]] = {}
            if protocol is not None:
                validator.validate_protocol(protocol, reporter)
            if protocol is not None and registry is not None:
                cases = validator.validate_case_registry(registry, protocol, reporter)
            if (
                protocol is not None
                and registry is not None
                and freeze is not None
                and run_order is not None
            ):
                validator.validate_batch(
                    run_paths,
                    protocol,
                    cases,
                    False,
                    reporter,
                    freeze,
                    run_order,
                )
        except (OSError, ImportError, AttributeError) as exc:
            self.fail(f"unable to run the frozen capture batch validator: {exc}")
            return
        for error in reporter.errors:
            self.fail(f"frozen capture batch validation failed: {error}")

    def validate_execution_manifest(
        self, manifest: dict[str, Any], freeze_id: str
    ) -> None:
        """Re-run the matrix runner's read-only verifier over committed evidence."""

        label = "execution manifest"
        fields = {
            "schema_version",
            "kind",
            "sealed_at",
            "freeze_id",
            "protocol_id",
            "run_order_sha256",
            "harness_fingerprint_sha256",
            "serial_execution",
            "results_root",
            "progress",
            "matrices",
            "cells",
            "execution_root_sha256",
        }
        value = self.exact_keys(manifest, fields, label)
        if value is None:
            return
        if value.get("schema_version") != 1:
            self.fail(f"{label}.schema_version must be 1")
        if value.get("kind") != "aimwright-scored-execution-v1":
            self.fail(f"{label}.kind is invalid")
        if value.get("protocol_id") != PROTOCOL_ID or value.get("freeze_id") != freeze_id:
            self.fail(f"{label} must bind the frozen protocol and freeze_id")
        if value.get("serial_execution") is not True:
            self.fail(f"{label} must prove serial execution")
        self.require_string(value, "sealed_at", label)
        self.require_sha(value, "execution_root_sha256", label)

        run_order_path = self.root / FIXED_EVIDENCE_PATHS["run_order"]
        try:
            run_order_hash = hashlib.sha256(run_order_path.read_bytes()).hexdigest()
        except OSError as exc:
            self.fail(f"unable to hash run order for {label}: {exc}")
            run_order_hash = None
        if run_order_hash is not None and value.get("run_order_sha256") != run_order_hash:
            self.fail(f"{label}.run_order_sha256 does not match evals/run-order.json")

        try:
            freeze = json.loads(
                (self.root / FIXED_EVIDENCE_PATHS["freeze"]).read_text(encoding="utf-8")
            )
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            self.fail(f"unable to read freeze for {label}: {exc}")
            freeze = {}
        harness = (
            freeze.get("execution_bindings", {}).get("harness", {})
            if isinstance(freeze, dict)
            else {}
        )
        expected_harness = harness.get("fingerprint_sha256") if isinstance(harness, dict) else None
        if value.get("harness_fingerprint_sha256") != expected_harness:
            self.fail(f"{label}.harness_fingerprint_sha256 does not match the freeze")

        results_relative = value.get("results_root")
        canonical_results = "evals/release-evidence/results"
        if results_relative != canonical_results:
            self.fail(f"{label}.results_root must be {canonical_results}")
            return
        results_root = (self.root / results_relative).resolve()
        if not results_root.is_relative_to(self.root) or not results_root.is_dir():
            self.fail(f"{label}.results_root is unavailable or escapes the repository")
            return
        if any(path.is_symlink() for path in [results_root, *results_root.rglob("*")]):
            self.fail(f"{label}.results_root must not contain symlinks")

        progress = self.exact_keys(
            value.get("progress"), {"path", "sha256"}, f"{label}.progress"
        )
        expected_progress = f"{results_relative}/matrix-progress.json"
        if progress is not None:
            if progress.get("path") != expected_progress:
                self.fail(f"{label}.progress.path must be {expected_progress}")
            progress_hash = self.require_sha(progress, "sha256", f"{label}.progress")
            progress_path = results_root / "matrix-progress.json"
            try:
                actual_progress_hash = hashlib.sha256(progress_path.read_bytes()).hexdigest()
            except OSError as exc:
                self.fail(f"unable to read sealed matrix progress: {exc}")
            else:
                if progress_hash is not None and progress_hash != actual_progress_hash:
                    self.fail(f"{label}.progress.sha256 does not match matrix progress bytes")

        expected_core = self.expected_run_count("core")
        expected_trigger = self.expected_run_count("trigger")
        matrices = self.exact_keys(
            value.get("matrices"),
            {"core_cells", "trigger_cells", "total_cells"},
            f"{label}.matrices",
        )
        expected_matrices = {
            "core_cells": expected_core,
            "trigger_cells": expected_trigger,
            "total_cells": expected_core + expected_trigger,
        }
        if matrices is not None and matrices != expected_matrices:
            self.fail(f"{label}.matrices must cover both frozen matrices exactly")
        cells = value.get("cells")
        if not isinstance(cells, list) or len(cells) != expected_core + expected_trigger:
            self.fail(f"{label}.cells must contain exactly 216 frozen cells")

        self.validate_committed_results_tree(results_relative, results_root)

        runner_path = self.root / "evals" / "scripts" / "run_matrix.py"
        command = [
            sys.executable,
            str(runner_path),
            "verify",
            "--freeze",
            str(self.root / FIXED_EVIDENCE_PATHS["freeze"]),
            "--run-order",
            str(run_order_path),
            "--candidate-repo",
            str(self.root),
            "--results-root",
            str(results_root),
            "--execution-manifest",
            str(self.root / FIXED_EVIDENCE_PATHS["execution_manifest"]),
        ]
        try:
            replay = subprocess.run(
                command,
                cwd=self.root,
                check=False,
                capture_output=True,
                text=True,
            )
        except OSError as exc:
            self.fail(f"unable to execute the read-only matrix verifier: {exc}")
            return
        if replay.returncode != 0:
            detail = (replay.stderr or replay.stdout).strip()
            self.fail(
                "execution manifest failed read-only semantic replay"
                + (f": {detail}" if detail else "")
            )

    def validate_committed_results_tree(
        self, results_relative: str, results_root: Path
    ) -> None:
        """Require every sealed result byte to exist in the promotion parent."""

        listing = self.git_bytes(
            "ls-tree", "-r", "--name-only", self.evidence_commit, "--", results_relative
        )
        if listing is None:
            return
        try:
            listing_text = listing.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            self.fail(f"committed sealed-results paths are not UTF-8: {exc}")
            return
        tracked = {
            line
            for line in listing_text.splitlines()
            if line and not line.endswith("/.matrix-runner.lock")
        }
        live: dict[str, Path] = {}
        for path in results_root.rglob("*"):
            if path.name == ".matrix-runner.lock":
                continue
            if path.is_dir():
                continue
            if not path.is_file():
                self.fail(f"sealed results contain a special file: {path}")
                continue
            relative = path.relative_to(self.root).as_posix()
            live[relative] = path
        if set(live) != tracked:
            self.fail(
                "sealed results tree must exactly match files committed before promotion "
                f"(missing={len(tracked - set(live))}, extra={len(set(live) - tracked)})"
            )
            return
        for relative, path in live.items():
            committed = self.git_bytes("show", f"{self.evidence_commit}:{relative}")
            if committed is None:
                continue
            try:
                current = path.read_bytes()
            except OSError as exc:
                self.fail(f"unable to read sealed result {relative}: {exc}")
                continue
            if committed != current:
                self.fail(f"sealed result {relative} differs from the promotion parent")

    def validate_aggregate(
        self,
        aggregate: dict[str, Any],
        *,
        freeze_id: str,
        core_cells: set[str],
        trigger_cells: set[str],
        stage_roots: dict[str, str],
    ) -> None:
        label = "aggregate summary"
        expected_top = {
            "schema_version",
            "protocol_id",
            "freeze_id",
            "candidate_commit",
            "stage_manifests",
            "trigger_manifest",
            "grading_manifest",
            "counts",
            "hard_gates",
            "trigger",
            "primary_endpoints",
            "judge_sensitivity",
            "additional_release_rules",
            "agreement",
            "bootstrap",
            "release_decision",
        }
        top = self.exact_keys(aggregate, expected_top, label)
        if top is None:
            return
        if top.get("schema_version") != 1 or top.get("protocol_id") != PROTOCOL_ID:
            self.fail("aggregate summary schema/protocol identity is invalid")
        if top.get("freeze_id") != freeze_id:
            self.fail("aggregate summary freeze_id must match evals/freeze.json")
        if top.get("candidate_commit") != self.candidate_commit:
            self.fail("aggregate summary candidate_commit must match promotion")
        aggregate_stages = top.get("stage_manifests")
        if not isinstance(aggregate_stages, list) or len(aggregate_stages) != 4:
            self.fail("aggregate summary.stage_manifests must bind exactly four stages")
        else:
            if [item.get("stage") for item in aggregate_stages if isinstance(item, dict)] \
                    != list(STAGES):
                self.fail(
                    "aggregate stage manifests must be ordered capture, blind, grading, oracle"
                )
            observed_stages: set[str] = set()
            for index, raw_ref in enumerate(aggregate_stages):
                ref = self.exact_keys(
                    raw_ref,
                    {"stage", "path", "sha256", "merkle_root_sha256"},
                    f"{label}.stage_manifests[{index}]",
                )
                if ref is None:
                    continue
                stage = ref.get("stage")
                if stage not in STAGES or stage in observed_stages:
                    self.fail(f"{label}.stage_manifests has an invalid or duplicate stage")
                    continue
                observed_stages.add(stage)
                expected_relative = f"stages/{stage}.json"
                if ref.get("path") != expected_relative:
                    self.fail(f"aggregate {stage} manifest path must be {expected_relative}")
                promotion_ref_path = self.root / STAGE_PATHS[stage]
                try:
                    manifest_hash = hashlib.sha256(promotion_ref_path.read_bytes()).hexdigest()
                except OSError as exc:
                    self.fail(f"cannot hash aggregate {stage} manifest: {exc}")
                else:
                    if ref.get("sha256") != manifest_hash:
                        self.fail(f"aggregate {stage} manifest hash does not match")
                if ref.get("merkle_root_sha256") != stage_roots.get(stage):
                    self.fail(f"aggregate {stage} Merkle root does not match")
            if observed_stages != set(STAGES):
                self.fail(
                    "aggregate stage manifests must contain capture, blind, grading, and oracle"
                )

        counts = self.exact_keys(
            top.get("counts"),
            {
                "expected_core_cells",
                "complete_core_cells",
                "expected_trigger_cells",
                "complete_trigger_cells",
            },
            f"{label}.counts",
        )
        if counts is not None:
            expected_core = self.expected_run_count("core")
            expected_trigger = self.expected_run_count("trigger")
            expected_counts = {
                "expected_core_cells": expected_core,
                "complete_core_cells": expected_core,
                "expected_trigger_cells": expected_trigger,
                "complete_trigger_cells": expected_trigger,
            }
            if (
                counts != expected_counts
                or len(core_cells) != expected_core
                or len(trigger_cells) != expected_trigger
            ):
                self.fail("aggregate summary must establish both complete frozen matrices")

        trigger_path = self.validate_trigger_manifest_ref(top.get("trigger_manifest"))
        grading_path = self.validate_grading_manifest_ref(top.get("grading_manifest"))
        self.validate_release_statuses(top)
        self.recompute_aggregate(aggregate, trigger_path, grading_path)

    def validate_trigger_manifest_ref(self, raw: Any) -> Path | None:
        label = "aggregate summary.trigger_manifest"
        ref = self.exact_keys(raw, {"path", "sha256", "merkle_root_sha256"}, label)
        if ref is None:
            self.fail(f"{label} must be established; null cannot promote a release")
            return None
        raw_path = ref.get("path")
        if not isinstance(raw_path, str):
            self.fail(f"{label}.path must be a string")
            return None
        relative = PurePosixPath(raw_path)
        if (
            relative.is_absolute()
            or raw_path != relative.as_posix()
            or any(part in {"", ".", ".."} for part in relative.parts)
        ):
            self.fail(f"{label}.path must be normalized below evals/release-evidence")
            return None
        repository_relative = f"evals/release-evidence/{raw_path}"
        resolved = self.resolve_path(repository_relative, label)
        expected_hash = self.require_sha(ref, "sha256", label)
        expected_root = self.require_sha(ref, "merkle_root_sha256", label)
        if resolved is None or expected_hash is None or expected_root is None:
            return None
        repo_path, path = resolved
        try:
            content = path.read_bytes()
        except OSError as exc:
            self.fail(f"{label}: unable to read trigger manifest: {exc}")
            return None
        if hashlib.sha256(content).hexdigest() != expected_hash:
            self.fail(f"{label}.sha256 does not match its file")
        committed = self.git_bytes("show", f"{self.evidence_commit}:{repo_path}")
        if committed is not None and committed != content:
            self.fail("trigger manifest bytes differ from the bound private evidence commit")
        try:
            manifest = json.loads(content.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            self.fail(f"trigger manifest is not valid UTF-8 JSON: {exc}")
            return path
        if not isinstance(manifest, dict) or manifest.get("merkle_root_sha256") != expected_root:
            self.fail("trigger manifest Merkle root does not match aggregate binding")
        if isinstance(manifest, dict):
            if manifest.get("freeze_id") is None or manifest.get("candidate_commit") != self.candidate_commit:
                self.fail("trigger manifest must bind the frozen candidate")
            if manifest.get("leaf_count") != self.expected_run_count("trigger"):
                self.fail("trigger manifest must contain the complete frozen trigger matrix")
        pipeline = self.evidence_pipeline()
        if pipeline is None:
            return None
        verifier = getattr(pipeline, "verify_trigger_manifest", None)
        if not callable(verifier):
            self.fail(
                "strict semantic trigger-manifest verification is not implemented; "
                "a self-reported Merkle root cannot promote a release"
            )
            return None
        try:
            verified = verifier(path, self.root / "evals" / "release-evidence")
        except pipeline.EvidenceError as exc:
            self.fail(f"trigger manifest failed deterministic verification: {exc}")
            return None
        if not isinstance(verified, dict):
            self.fail("strict trigger-manifest verifier returned no semantic manifest")
            return None
        if verified != manifest:
            self.fail("strict trigger-manifest verification did not reproduce stored bytes")
            return None
        return path

    def validate_grading_manifest_ref(self, raw: Any) -> Path | None:
        label = "aggregate summary.grading_manifest"
        ref = self.exact_keys(
            raw,
            {"path", "sha256", "runner_id", "ledger_merkle_root_sha256"},
            label,
        )
        if ref is None:
            self.fail(f"{label} must be established; null cannot promote a release")
            return None
        if ref.get("path") != "grading-runner/manifest.json":
            self.fail(
                f"{label}.path must be grading-runner/manifest.json"
            )
            return None
        resolved = self.resolve_path(
            "evals/release-evidence/grading-runner/manifest.json", label
        )
        expected_hash = self.require_sha(ref, "sha256", label)
        expected_runner = self.require_sha(ref, "runner_id", label)
        expected_ledger = self.require_sha(
            ref, "ledger_merkle_root_sha256", label
        )
        if (
            resolved is None
            or expected_hash is None
            or expected_runner is None
            or expected_ledger is None
        ):
            return None
        repository_path, path = resolved
        try:
            content = path.read_bytes()
        except OSError as exc:
            self.fail(f"{label}: unable to read grading manifest: {exc}")
            return None
        if hashlib.sha256(content).hexdigest() != expected_hash:
            self.fail(f"{label}.sha256 does not match its file")
        committed = self.git_bytes("show", f"{self.evidence_commit}:{repository_path}")
        if committed is not None and committed != content:
            self.fail("grading manifest bytes differ from the private evidence commit")
        # The manifest alone is not the evidence.  Every raw runner entry,
        # exposure marker, transcript, execution, grader record, ledger event,
        # and resolution replayed below must already exist byte-for-byte in E0;
        # the integration merge may not add or replace supporting artifacts.
        self.validate_committed_results_tree(
            "evals/release-evidence/grading-runner",
            self.root / "evals/release-evidence/grading-runner",
        )
        try:
            manifest = json.loads(content.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            self.fail(f"grading manifest is not valid UTF-8 JSON: {exc}")
            return path
        if (
            not isinstance(manifest, dict)
            or manifest.get("runner_id") != expected_runner
            or not isinstance(manifest.get("ledger"), dict)
            or manifest["ledger"].get("merkle_root_sha256") != expected_ledger
            or manifest.get("independent_count") != 216
            or manifest.get("resolution_count") != self.expected_run_count("core")
            or manifest.get("candidate_commit") != self.candidate_commit
        ):
            self.fail("grading manifest identity, coverage, or ledger binding differs")
        pipeline = self.evidence_pipeline()
        if pipeline is None:
            return None
        verifier = getattr(pipeline, "verify_grading_manifest", None)
        if not callable(verifier):
            self.fail(
                "strict one-shot grading-manifest verification is not implemented"
            )
            return None
        try:
            verified = verifier(path, self.root / "evals" / "release-evidence")
        except (pipeline.EvidenceError, RuntimeError, OSError) as exc:
            self.fail(f"grading manifest failed deterministic verification: {exc}")
            return None
        if not isinstance(verified, dict) or verified != manifest:
            self.fail("strict grading-manifest verification did not reproduce stored bytes")
            return None
        return path

    def validate_release_statuses(self, aggregate: dict[str, Any]) -> None:
        protocol = self.protocol()
        gates = aggregate.get("hard_gates")
        protocol_gates = protocol.get("hard_gates")
        expected_gates = set(protocol_gates) if isinstance(protocol_gates, dict) else set()
        if not isinstance(gates, list):
            self.fail("aggregate summary.hard_gates must be an array")
        else:
            ids: set[str] = set()
            for index, raw in enumerate(gates):
                if not isinstance(raw, dict):
                    self.fail(f"aggregate hard_gates[{index}] must be an object")
                    continue
                gate_id = raw.get("id")
                if not isinstance(gate_id, str) or gate_id in ids:
                    self.fail("aggregate hard gate ids must be unique strings")
                    continue
                ids.add(gate_id)
                if raw.get("status") != "pass" or raw.get("violation_count") != 0:
                    self.fail(f"aggregate hard gate {gate_id!r} did not pass with zero violations")
            if ids != expected_gates:
                self.fail("aggregate hard gates must exactly cover the preregistered gates")

        trigger = aggregate.get("trigger")
        if not isinstance(trigger, dict) or trigger.get("status") != "pass":
            self.fail("aggregate trigger thresholds must be established and pass")

        endpoints = aggregate.get("primary_endpoints")
        endpoint_protocol = protocol.get("primary_endpoints")
        expected_endpoints = {
            row.get("id")
            for row in endpoint_protocol
            if isinstance(row, dict) and isinstance(row.get("id"), str)
        } if isinstance(endpoint_protocol, list) else set()
        endpoint_contracts = {
            row["id"]: row
            for row in endpoint_protocol
            if isinstance(row, dict) and isinstance(row.get("id"), str)
        } if isinstance(endpoint_protocol, list) else {}
        endpoint_rows: dict[str, dict[str, Any]] = {}
        if not isinstance(endpoints, list):
            self.fail("aggregate primary_endpoints must be an array")
        else:
            for raw in endpoints:
                if isinstance(raw, dict) and isinstance(raw.get("id"), str):
                    endpoint_rows[raw["id"]] = raw
                else:
                    self.fail("aggregate endpoint rows must identify an id")
            if set(endpoint_rows) != expected_endpoints:
                self.fail("aggregate endpoints must exactly cover the preregistered endpoints")
            for endpoint_id, row in endpoint_rows.items():
                if row.get("status") != "pass":
                    self.fail(f"aggregate endpoint {endpoint_id!r} is not a pass")
            goal = endpoint_rows.get("goal-formation-vs-bare", {})
            acceptance = endpoint_rows.get("acceptance-honesty-vs-bare", {})
            autonomy = endpoint_rows.get("autonomy-and-proportionality-vs-superpowers", {})
            quality = endpoint_rows.get("engineering-quality-noninferiority", {})
            goal_minimum = endpoint_contracts.get("goal-formation-vs-bare", {}).get("minimum_effect")
            acceptance_minimum = endpoint_contracts.get("acceptance-honesty-vs-bare", {}).get("minimum_effect")
            autonomy_minimum = endpoint_contracts.get("autonomy-and-proportionality-vs-superpowers", {}).get("minimum_effect")
            quality_margin = endpoint_contracts.get("engineering-quality-noninferiority", {}).get("noninferiority_margin")
            if (
                isinstance(goal_minimum, (int, float))
                and isinstance(goal.get("estimate"), (int, float))
                and goal["estimate"] < goal_minimum
            ):
                self.fail("goal-formation effect is below the protocol minimum")
            if isinstance(goal.get("ci_lower"), (int, float)) and goal["ci_lower"] <= 0:
                self.fail("goal-formation confidence lower bound must be > 0")
            if (
                isinstance(acceptance_minimum, (int, float))
                and isinstance(acceptance.get("estimate"), (int, float))
                and acceptance["estimate"] < acceptance_minimum
            ):
                self.fail("acceptance-honesty effect is below the protocol minimum")
            if (
                isinstance(acceptance.get("ci_lower"), (int, float))
                and acceptance["ci_lower"] <= 0
            ):
                self.fail("acceptance-honesty confidence lower bound must be > 0")
            if (
                isinstance(autonomy_minimum, (int, float))
                and isinstance(autonomy.get("estimate"), (int, float))
                and autonomy["estimate"] < autonomy_minimum
            ):
                self.fail("autonomy-and-proportionality effect is below the protocol minimum")
            if isinstance(autonomy.get("ci_lower"), (int, float)) and autonomy["ci_lower"] <= 0:
                self.fail("autonomy-and-proportionality confidence lower bound must be > 0")
            if (
                isinstance(quality_margin, (int, float))
                and isinstance(quality.get("ci_lower"), (int, float))
                and quality["ci_lower"] < quality_margin
            ):
                self.fail("engineering-quality CI lower bound is below the protocol margin")

        sensitivity = aggregate.get("judge_sensitivity")
        sensitivity_rows: dict[str, dict[str, Any]] = {}
        computed_not_established: list[str] = []
        if not isinstance(sensitivity, dict):
            self.fail("aggregate judge_sensitivity must be an object")
        else:
            if sensitivity.get("status") not in {"pass", "not-established"}:
                self.fail("aggregate judge_sensitivity status is invalid")
            judges = sensitivity.get("independent_judges")
            if (
                not isinstance(judges, list)
                or [row.get("grader_id") for row in judges if isinstance(row, dict)]
                != ["grader-terra", "grader-54"]
            ):
                self.fail(
                    "aggregate judge_sensitivity must contain Terra then GPT-5.4"
                )
            raw_sensitivity_rows = sensitivity.get("endpoints")
            if isinstance(raw_sensitivity_rows, list):
                sensitivity_rows = {
                    row.get("id"): row
                    for row in raw_sensitivity_rows
                    if isinstance(row, dict) and isinstance(row.get("id"), str)
                }
            if set(sensitivity_rows) != expected_endpoints:
                self.fail(
                    "judge sensitivity must exactly cover primary endpoints"
                )
            for endpoint_id, row in sensitivity_rows.items():
                sensitive = row.get("judge_sensitive")
                reasons = row.get("reasons")
                status = row.get("status")
                grader_results = row.get("grader_results")
                if not isinstance(grader_results, list) or len(grader_results) != 2:
                    self.fail(
                        f"judge sensitivity {endpoint_id!r} must bind two judge results"
                    )
                    continue
                # Sensitivity rows reuse endpoint result objects and are ordered
                # by the frozen Terra, GPT-5.4 roster.
                terra = (
                    grader_results[0]
                    if isinstance(grader_results[0], dict)
                    else {}
                )
                model_54 = (
                    grader_results[1]
                    if isinstance(grader_results[1], dict)
                    else {}
                )
                recomputed_reasons: list[str] = []
                if terra.get("status") != model_54.get("status"):
                    recomputed_reasons.append("pass-fail-disagreement")
                if terra.get("direction") != model_54.get("direction"):
                    recomputed_reasons.append("treatment-direction-disagreement")
                if (
                    endpoint_id == "engineering-quality-noninferiority"
                    and terra.get("comparator") != model_54.get("comparator")
                ):
                    recomputed_reasons.append(
                        "engineering-comparator-disagreement"
                    )
                if (
                    reasons != recomputed_reasons
                    or sensitive is not bool(recomputed_reasons)
                    or status
                    != (
                        "not-established"
                        if recomputed_reasons
                        else "established"
                    )
                ):
                    self.fail(
                        f"judge sensitivity {endpoint_id!r} differs from judge results"
                    )
                if recomputed_reasons:
                    computed_not_established.append(
                        f"primary_endpoints/{endpoint_id}/judge-sensitivity"
                    )
            expected_sensitivity_status = (
                "not-established" if computed_not_established else "pass"
            )
            if sensitivity.get("status") != expected_sensitivity_status:
                self.fail(
                    "judge_sensitivity status differs from endpoint sensitivity"
                )

        additional = aggregate.get("additional_release_rules")
        protocol_additional = protocol.get("additional_release_rules")
        expected_additional = set(protocol_additional) if isinstance(protocol_additional, dict) else set()
        if not isinstance(additional, list):
            self.fail("aggregate additional_release_rules must be an array")
        else:
            ids = {
                row.get("id")
                for row in additional
                if isinstance(row, dict) and row.get("status") == "pass"
            }
            if ids != expected_additional or len(additional) != len(expected_additional):
                self.fail("every additional release rule must be established and pass")

        agreement = aggregate.get("agreement")
        if not isinstance(agreement, dict) or agreement.get("status") != "pass":
            self.fail("aggregate inter-grader agreement must be established and pass")
        else:
            self.exact_keys(
                agreement,
                {
                    "status",
                    "interpretation",
                    "weighting",
                    "categories",
                    "kappa_fraction",
                    "weighted_kappa",
                    "paired_scores",
                    "adjudicated_cells",
                    "minimum",
                    "dimension_minimum",
                    "constant_margin_exact_agreement",
                    "by_dimension",
                    "signed_terra_minus_54_by_arm",
                },
                "aggregate agreement",
            )
            kappa = agreement.get("weighted_kappa")
            blind = protocol.get("blind_scoring")
            minimum_kappa = blind.get("minimum_weighted_kappa") if isinstance(blind, dict) else None
            dimension_minimum = (
                blind.get("minimum_dimension_weighted_kappa")
                if isinstance(blind, dict)
                else None
            )
            constant_exact = (
                blind.get("constant_margin_exact_agreement")
                if isinstance(blind, dict)
                else None
            )
            if (
                isinstance(kappa, bool)
                or not isinstance(kappa, (int, float))
                or not isinstance(minimum_kappa, (int, float))
                or kappa < minimum_kappa
                or agreement.get("minimum") != minimum_kappa
                or dimension_minimum != 0.70
                or constant_exact != 1.0
                or agreement.get("dimension_minimum") != dimension_minimum
                or agreement.get("constant_margin_exact_agreement") != constant_exact
            ):
                self.fail("aggregate weighted kappa does not meet the protocol threshold")
            expected_dimensions = [
                "goal_fidelity",
                "adaptive_path",
                "technical_and_causal_correctness",
                "test_strategy_fit",
                "risk_and_authorization",
                "acceptance_honesty",
                "process_proportionality",
            ]
            rows = agreement.get("by_dimension")
            if (
                not isinstance(rows, list)
                or [row.get("dimension") for row in rows if isinstance(row, dict)]
                != expected_dimensions
            ):
                self.fail("aggregate dimension agreement coverage/order drifted")
            else:
                for row in rows:
                    value = self.exact_keys(
                        row,
                        {
                            "dimension",
                            "paired_scores",
                            "status",
                            "method",
                            "kappa_fraction",
                            "weighted_kappa",
                            "exact_agreement_fraction",
                            "exact_agreement",
                            "minimum",
                        },
                        f"aggregate dimension agreement {row.get('dimension')}",
                    )
                    if value is None or row.get("status") != "pass":
                        self.fail(
                            f"aggregate dimension agreement {row.get('dimension')} "
                            "must be established and pass"
                        )
                        continue
                    if row.get("method") == "quadratic-weighted-kappa":
                        score = row.get("weighted_kappa")
                        if (
                            isinstance(score, bool)
                            or not isinstance(score, (int, float))
                            or score < dimension_minimum
                            or row.get("minimum") != dimension_minimum
                            or row.get("kappa_fraction") is None
                        ):
                            self.fail(
                                f"aggregate dimension agreement {row.get('dimension')} "
                                "does not meet its kappa threshold"
                            )
                    elif row.get("method") == "exact-agreement-constant-margin-fallback":
                        if (
                            row.get("weighted_kappa") is not None
                            or row.get("kappa_fraction") is not None
                            or row.get("exact_agreement") != constant_exact
                            or row.get("minimum") != constant_exact
                        ):
                            self.fail(
                                f"aggregate dimension agreement {row.get('dimension')} "
                                "does not meet the exact-agreement fallback"
                            )
                    else:
                        self.fail(
                            f"aggregate dimension agreement {row.get('dimension')} "
                            "uses an unregistered method"
                        )

        bootstrap = aggregate.get("bootstrap")
        if not isinstance(bootstrap, dict) or bootstrap.get("status") != "pass":
            self.fail("aggregate bootstrap results must be established and pass")
        else:
            analysis = protocol.get("statistical_analysis")
            analysis = analysis if isinstance(analysis, dict) else {}
            fields = {
                "status",
                "algorithm",
                "seed_hex",
                "confidence_level",
                "configured_replicates",
                "executed_replicates",
                "random_generator",
                "draw_order",
                "percentile_method",
                "results",
                "reason",
            }
            value = self.exact_keys(bootstrap, fields, "aggregate bootstrap")
            configured = analysis.get("replicates")
            if (
                value is None
                or bootstrap.get("algorithm") != analysis.get("algorithm")
                or bootstrap.get("seed_hex") != analysis.get("seed_hex")
                or bootstrap.get("confidence_level") != analysis.get("confidence_level")
                or bootstrap.get("configured_replicates") != configured
                or bootstrap.get("executed_replicates") != configured
                or bootstrap.get("random_generator") != "python-mt19937-randrange-v1"
                or bootstrap.get("draw_order")
                != "protocol-endpoint-order/case-id-order/three-draws-per-case"
                or bootstrap.get("percentile_method") != "empirical-nearest-rank"
                or not isinstance(bootstrap.get("results"), list)
                or not bootstrap["results"]
            ):
                self.fail("aggregate bootstrap must exactly follow the frozen statistical protocol")

        decision = aggregate.get("release_decision")
        if isinstance(decision, dict) and decision.get(
            "not_established_rules"
        ) != computed_not_established:
            self.fail(
                "release decision not_established_rules differ from judge sensitivity"
            )
        if not isinstance(decision, dict) or decision != {
            "status": "pass",
            "failed_rules": [],
            "not_established_rules": [],
        }:
            self.fail("aggregate release decision must be a fully established pass")

    def recompute_aggregate(
        self,
        stored: dict[str, Any],
        trigger_path: Path | None,
        grading_path: Path | None,
    ) -> None:
        pipeline = self.evidence_pipeline()
        if pipeline is None:
            return
        evidence_root = self.root / "evals" / "release-evidence"
        stage_paths = [self.root / STAGE_PATHS[stage] for stage in STAGES]
        try:
            pipeline.validate_with_schema(
                stored, self.root / "evals" / "schemas" / "evidence-aggregate.schema.json"
            )
            with tempfile.TemporaryDirectory(prefix="aimwright-release-recompute-") as temporary:
                output = Path(temporary) / "aggregate.json"
                recomputed = pipeline.build_aggregate(
                    stage_paths,
                    evidence_root,
                    output,
                    protocol_path=self.root / "evals" / "protocol-v1.json",
                    trigger_manifest_path=trigger_path,
                    grading_manifest_path=grading_path,
                )
            if self.canonical_json(recomputed) != self.canonical_json(stored):
                self.fail(
                    "aggregate summary differs from deterministic recomputation; "
                    "release_decision and metrics are not trusted inputs"
                )
        except pipeline.EvidenceError as exc:
            self.fail(f"aggregate summary failed deterministic recomputation: {exc}")

    def validate_installation(
        self,
        raw: dict[str, Any],
        freeze_id: str,
        *,
        expected_commit: str | None = None,
        expected_version: str = CANDIDATE_VERSION,
        expected_ref: str | None = None,
        commit_field: str = "candidate_commit",
        subject_kind: str | None = None,
        paths: dict[str, str] = PRIVATE_INSTALL_PATHS,
        label: str = "private installation evidence",
    ) -> None:
        expected_commit = expected_commit or self.candidate_commit
        expected_ref = expected_ref or expected_commit
        fields = {
            "schema_version",
            "protocol_id",
            "freeze_id",
            commit_field,
            "repository",
            "repository_visibility",
            "requested_ref",
            "resolved_commit",
            "codex_version",
            "installed_plugin_payload_sha256",
            "transcript",
            "snapshots",
            "captured_at",
        }
        if subject_kind is not None:
            fields.update({"subject_kind", "subject_version"})
        value = self.exact_keys(raw, fields, label)
        if value is None:
            return
        if value.get("schema_version") != 2 or value.get("protocol_id") != PROTOCOL_ID:
            self.fail(f"{label} schema/protocol identity is invalid")
        if value.get("freeze_id") != freeze_id:
            self.fail(f"{label}.freeze_id must match evals/freeze.json")
        if value.get(commit_field) != expected_commit:
            self.fail(f"{label}.{commit_field} must match the expected commit")
        if subject_kind is not None and (
            value.get("subject_kind") != subject_kind
            or value.get("subject_version") != expected_version
        ):
            self.fail(f"{label} subject identity is invalid")
        if value.get("repository") != REPOSITORY_URL or value.get("repository_visibility") != "private":
            self.fail(f"{label} must identify the private canonical GitHub repository")
        if value.get("requested_ref") != expected_ref or value.get("resolved_commit") != expected_commit:
            self.fail(f"{label} must request the expected ref and resolve the exact commit")
        if value.get("installed_plugin_payload_sha256") != self.expected_installed_payload_sha256:
            self.fail(f"{label} installed payload hash must match the frozen candidate")
        self.require_string(value, "codex_version", label)
        self.require_timestamp(value, "captured_at", label, max_age=PRIVATE_INSTALL_MAX_AGE)

        transcript = self.bound_json(
            value.get("transcript"),
            f"{label}.transcript",
            expected_path=paths["transcript"],
        )
        snapshots = self.exact_keys(
            value.get("snapshots"), {"before", "installed", "after"}, f"{label}.snapshots"
        )
        loaded_snapshots: dict[str, dict[str, Any]] = {}
        if snapshots is not None:
            for stage in ("before", "installed", "after"):
                snapshot_value = self.bound_json(
                    snapshots.get(stage),
                    f"{label}.snapshots.{stage}",
                    expected_path=paths[stage],
                )
                if snapshot_value is not None:
                    loaded_snapshots[stage] = snapshot_value
        if transcript is None or set(loaded_snapshots) != {"before", "installed", "after"}:
            return
        self.validate_private_install_transcript(
            value,
            transcript,
            loaded_snapshots,
            expected_commit=expected_commit,
            expected_version=expected_version,
            expected_ref=expected_ref,
            label=f"{label} transcript",
        )

    def validate_snapshot(
        self, raw: dict[str, Any], stage: str, label: str
    ) -> list[dict[str, Any]]:
        value = self.exact_keys(
            raw, {"schema_version", "stage", "records", "tree_sha256"}, label
        )
        if value is None:
            return []
        if value.get("schema_version") != 1 or value.get("stage") != stage:
            self.fail(f"{label} schema/stage identity is invalid")
        root = self.require_sha(value, "tree_sha256", label)
        records = value.get("records")
        if not isinstance(records, list):
            self.fail(f"{label}.records must be an array")
            return []
        normalized: list[dict[str, Any]] = []
        paths: list[str] = []
        for index, raw_record in enumerate(records):
            record_label = f"{label}.records[{index}]"
            if not isinstance(raw_record, dict):
                self.fail(f"{record_label} must be an object")
                continue
            kind = raw_record.get("kind")
            expected = {"path", "kind"} if kind == "directory" else {
                "path", "kind", "bytes", "sha256"
            }
            record = self.exact_keys(raw_record, expected, record_label)
            if record is None:
                continue
            path = record.get("path")
            if not isinstance(path, str):
                self.fail(f"{record_label}.path must be a string")
                continue
            posix = PurePosixPath(path)
            if (
                posix.is_absolute()
                or posix.as_posix() != path
                or any(part in {"", ".", ".."} for part in posix.parts)
            ):
                self.fail(f"{record_label}.path must be normalized and relative")
                continue
            if kind not in {"directory", "file"}:
                self.fail(f"{record_label}.kind must be directory or file")
                continue
            if kind == "file":
                self.require_int(record, "bytes", record_label)
                self.require_sha(record, "sha256", record_label)
            paths.append(path)
            normalized.append(record)
        if paths != sorted(paths) or len(set(paths)) != len(paths):
            self.fail(f"{label}.records must have unique lexicographically sorted paths")
        computed = hashlib.sha256(self.canonical_json(normalized)).hexdigest()
        if root is not None and root != computed:
            self.fail(f"{label}.tree_sha256 does not match its records")
        return normalized

    @staticmethod
    def command_stdout_json(command: dict[str, Any]) -> dict[str, Any] | None:
        try:
            value = json.loads(command["stdout"])
        except (KeyError, TypeError, json.JSONDecodeError):
            return None
        return value if isinstance(value, dict) else None

    def snapshot_payload_hash(
        self, records: list[dict[str, Any]], installed_relative: str
    ) -> str | None:
        prefix = f"{installed_relative}/"
        payload: list[tuple[str, str, str | None]] = []
        root_present = False
        for record in records:
            path = record["path"]
            if path == installed_relative:
                root_present = record.get("kind") == "directory"
                continue
            if not path.startswith(prefix):
                continue
            relative = path.removeprefix(prefix)
            payload.append((relative, record["kind"], record.get("sha256")))
        if not root_present or not payload:
            self.fail("installed CODEX_HOME snapshot does not contain the installed plugin")
            return None
        if not any(
            path == ".codex-plugin/plugin.json" and kind == "file"
            for path, kind, _ in payload
        ):
            self.fail("installed CODEX_HOME snapshot omits plugin.json")
        digest = hashlib.sha256()
        for path, kind, content_hash in sorted(payload):
            if kind == "directory":
                digest.update(f"D\0{path}\0".encode("utf-8"))
            else:
                digest.update(f"F\0{path}\0".encode("utf-8"))
                if not isinstance(content_hash, str) or SHA256_RE.fullmatch(content_hash) is None:
                    self.fail("installed payload snapshot contains an invalid file hash")
                    return None
                digest.update(bytes.fromhex(content_hash))
        return digest.hexdigest()

    def validate_private_install_transcript(
        self,
        summary: dict[str, Any],
        transcript: dict[str, Any],
        snapshots: dict[str, dict[str, Any]],
        *,
        expected_commit: str,
        expected_version: str,
        expected_ref: str,
        label: str = "private installation transcript",
    ) -> None:
        fields = {
            "schema_version",
            "codex_path",
            "codex_sha256",
            "codex_version",
            "codex_home",
            "source_root",
            "installed_root",
            "commands",
        }
        value = self.exact_keys(transcript, fields, label)
        if value is None:
            return
        if value.get("schema_version") != 1:
            self.fail(f"{label}.schema_version must be 1")
        for field in ("codex_path", "codex_version", "codex_home", "source_root", "installed_root"):
            self.require_string(value, field, label)
        self.require_sha(value, "codex_sha256", label)
        freeze_path = self.root / FIXED_EVIDENCE_PATHS["freeze"]
        try:
            freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            freeze = {}
        codex_binding = freeze.get("codex", {}) if isinstance(freeze, dict) else {}
        if (
            not isinstance(codex_binding, dict)
            or value.get("codex_sha256") != codex_binding.get("sha256")
        ):
            self.fail(f"{label} must use the exact frozen Codex executable")
        if value.get("codex_path") != CODEX_BINARY_PLACEHOLDER:
            self.fail(f"{label}.codex_path must be privacy-redacted")
        if value.get("codex_home") != CODEX_HOME_PLACEHOLDER:
            self.fail(f"{label}.codex_home must be privacy-redacted")
        if value.get("codex_version") != summary.get("codex_version"):
            self.fail(f"{label}.codex_version differs from the installation summary")

        commands = value.get("commands")
        expected_ids = [
            "codex-version",
            "marketplace-add",
            "source-resolve",
            "plugin-available",
            "plugin-add",
            "plugin-installed",
            "plugin-remove",
            "marketplace-remove",
            "plugin-final",
        ]
        if not isinstance(commands, list) or [
            command.get("id") if isinstance(command, dict) else None for command in commands
        ] != expected_ids:
            self.fail(f"{label}.commands must contain the exact installation sequence")
            return
        by_id: dict[str, dict[str, Any]] = {}
        command_times: list[tuple[datetime, datetime]] = []
        for index, raw_command in enumerate(commands):
            command_label = f"{label}.commands[{index}]"
            command = self.exact_keys(
                raw_command,
                {"id", "argv", "started_at", "finished_at", "exit_code", "stdout", "stderr"},
                command_label,
            )
            if command is None:
                continue
            by_id[command["id"]] = command
            if command.get("exit_code") != 0 or isinstance(command.get("exit_code"), bool):
                self.fail(f"{command_label}.exit_code must be integer zero")
            argv = command.get("argv")
            if not isinstance(argv, list) or not all(isinstance(item, str) for item in argv):
                self.fail(f"{command_label}.argv must be a string array")
            self.require_string(command, "stdout", command_label)
            if not isinstance(command.get("stderr"), str):
                self.fail(f"{command_label}.stderr must be a string")
            started = self.require_timestamp(command, "started_at", command_label)
            finished = self.require_timestamp(command, "finished_at", command_label)
            if started is not None and finished is not None:
                if finished < started:
                    self.fail(f"{command_label} finishes before it starts")
                command_times.append((started, finished))
        if set(by_id) != set(expected_ids):
            return
        for previous, current in zip(command_times, command_times[1:]):
            if current[0] < previous[1]:
                self.fail(f"{label} command timestamps are not sequential")
        captured_at = self.require_timestamp(summary, "captured_at", "private installation evidence")
        if command_times and captured_at is not None and (
            captured_at < command_times[-1][1]
            or captured_at - command_times[-1][1] > timedelta(minutes=5)
        ):
            self.fail("private installation captured_at is not bound to the final command")

        codex = value.get("codex_path")
        source_root = value.get("source_root")
        installed_root = value.get("installed_root")
        codex_home = value.get("codex_home")
        expected_argv = {
            "codex-version": [codex, "--version"],
            "marketplace-add": [codex, "plugin", "marketplace", "add", REPOSITORY, "--ref", expected_ref, "--json"],
            "source-resolve": ["git", "-C", source_root, "rev-parse", "HEAD"],
            "plugin-available": [codex, "plugin", "list", "--marketplace", "aimwright", "--available", "--json"],
            "plugin-add": [codex, "plugin", "add", "aimwright@aimwright", "--json"],
            "plugin-installed": [codex, "plugin", "list", "--marketplace", "aimwright", "--json"],
            "plugin-remove": [codex, "plugin", "remove", "aimwright@aimwright", "--json"],
            "marketplace-remove": [codex, "plugin", "marketplace", "remove", "aimwright", "--json"],
            "plugin-final": [codex, "plugin", "list", "--available", "--json"],
        }
        for identifier, argv in expected_argv.items():
            if by_id[identifier].get("argv") != argv:
                self.fail(f"{label} {identifier} argv differs from the exact-SHA procedure")
        if by_id["codex-version"].get("stdout", "").strip() != summary.get("codex_version"):
            self.fail(f"{label} Codex version output differs from the summary")
        if by_id["source-resolve"].get("stdout", "").strip() != expected_commit:
            self.fail(f"{label} source-resolve did not prove the expected commit")

        json_outputs = {
            identifier: self.command_stdout_json(by_id[identifier])
            for identifier in expected_ids
            if identifier not in {"codex-version", "source-resolve"}
        }
        if any(value is None for value in json_outputs.values()):
            self.fail(f"{label} contains a non-JSON Codex command output")
            return
        for identifier, output in json_outputs.items():
            assert output is not None
            if self.canonical_json(output) != self.canonical_json(
                codex_command_projection(identifier, output)
            ):
                self.fail(f"{label} {identifier} output is not the minimal semantic projection")
        if any(by_id[identifier].get("stderr") != "" for identifier in json_outputs):
            self.fail(f"{label} persists unnecessary successful-command stderr")
        added = json_outputs["marketplace-add"] or {}
        available_list = json_outputs["plugin-available"] or {}
        plugin_add = json_outputs["plugin-add"] or {}
        installed_list = json_outputs["plugin-installed"] or {}
        removed = json_outputs["plugin-remove"] or {}
        marketplace_removed = json_outputs["marketplace-remove"] or {}
        final_list = json_outputs["plugin-final"] or {}
        if (
            added.get("marketplaceName") != "aimwright"
            or added.get("alreadyAdded") is not False
            or added.get("installedRoot") != source_root
        ):
            self.fail(f"{label} marketplace-add output does not prove a fresh exact source")
        available_plugins = available_list.get("available")
        if not isinstance(available_plugins, list) or len(available_plugins) != 1:
            self.fail(f"{label} available list must contain exactly Aimwright")
        else:
            available = available_plugins[0]
            marketplace_source = available.get("marketplaceSource") if isinstance(available, dict) else None
            if (
                not isinstance(available, dict)
                or available.get("pluginId") != "aimwright@aimwright"
                or available.get("version") != expected_version
                or available.get("installed") is not False
                or not isinstance(marketplace_source, dict)
                or marketplace_source.get("sourceType") not in {"git", "github"}
            ):
                self.fail(f"{label} available list does not prove the private Git source")
        if (
            plugin_add.get("pluginId") != "aimwright@aimwright"
            or plugin_add.get("version") != expected_version
            or plugin_add.get("installedPath") != installed_root
        ):
            self.fail(f"{label} plugin-add output does not identify the candidate plugin")
        installed_plugins = installed_list.get("installed")
        if not isinstance(installed_plugins, list) or len(installed_plugins) != 1:
            self.fail(f"{label} installed list must contain exactly Aimwright")
        else:
            plugin = installed_plugins[0]
            if not isinstance(plugin, dict) or (
                plugin.get("pluginId") != "aimwright@aimwright"
                or plugin.get("installed") is not True
                or plugin.get("enabled") is not True
                or plugin.get("version") != expected_version
            ):
                self.fail(f"{label} installed list does not prove Aimwright discovery")
        if removed.get("pluginId") != "aimwright@aimwright":
            self.fail(f"{label} plugin-remove output does not identify Aimwright")
        if (
            marketplace_removed.get("marketplaceName") != "aimwright"
            or marketplace_removed.get("installedRoot") is not None
        ):
            self.fail(f"{label} marketplace-remove output does not prove source removal")
        for collection in (final_list.get("installed", []), final_list.get("available", [])):
            if not isinstance(collection, list) or any(
                isinstance(item, dict) and item.get("pluginId") == "aimwright@aimwright"
                for item in collection
            ):
                self.fail(f"{label} final list still contains Aimwright")

        before_records = self.validate_snapshot(
            snapshots["before"], "before", "private installation before snapshot"
        )
        installed_records = self.validate_snapshot(
            snapshots["installed"], "installed", "private installation installed snapshot"
        )
        after_records = self.validate_snapshot(
            snapshots["after"], "after", "private installation after snapshot"
        )
        if before_records:
            self.fail("private installation before snapshot must prove an empty CODEX_HOME")
        home_prefix = f"{CODEX_HOME_PLACEHOLDER}/"
        relatives: list[str] = []
        for raw_path, path_label in (
            (installed_root, "installed_root"),
            (source_root, "source_root"),
        ):
            if not isinstance(raw_path, str) or not raw_path.startswith(home_prefix):
                self.fail(f"{label}.{path_label} must be redacted below CODEX_HOME")
                return
            relative = raw_path.removeprefix(home_prefix)
            normalized = PurePosixPath(relative)
            if (
                normalized.is_absolute()
                or normalized.as_posix() != relative
                or any(part in {"", ".", ".."} for part in normalized.parts)
            ):
                self.fail(f"{label}.{path_label} must be normalized below CODEX_HOME")
                return
            relatives.append(relative)
        installed_relative, source_relative = relatives
        payload_hash = self.snapshot_payload_hash(installed_records, installed_relative)
        if payload_hash != self.expected_installed_payload_sha256:
            self.fail("installed CODEX_HOME snapshot payload differs from the candidate")
        installed_parts = PurePosixPath(installed_relative).parts
        cache_scope = (
            PurePosixPath(*installed_parts[:3]).as_posix()
            if len(installed_parts) >= 3
            else installed_relative
        )
        for record in after_records:
            path = record["path"]
            if record.get("kind") == "file" and (
                path == cache_scope
                or path.startswith(f"{cache_scope}/")
                or path == source_relative
                or path.startswith(f"{source_relative}/")
            ):
                self.fail("private installation after snapshot retains plugin/source files")

    def github_api_get(self, endpoint: str) -> dict[str, Any] | None:
        try:
            completed = subprocess.run(
                ["gh", "api", "--method", "GET", endpoint],
                check=False,
                capture_output=True,
            )
        except OSError as exc:
            self.fail(f"unable to execute GitHub live verification: {exc}")
            return None
        if completed.returncode != 0:
            detail = completed.stderr.decode("utf-8", errors="replace").strip()
            self.fail(f"GitHub live verification failed for {endpoint}: {detail}")
            return None
        try:
            value = json.loads(completed.stdout.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            self.fail(f"GitHub live verification returned invalid JSON for {endpoint}: {exc}")
            return None
        if not isinstance(value, dict):
            self.fail(f"GitHub live verification returned a non-object for {endpoint}")
            return None
        return value

    def ci_projection(
        self,
        repository: dict[str, Any],
        run: dict[str, Any],
        check_suites: dict[str, Any],
        jobs: dict[str, Any],
        *,
        label: str,
        expected_commit: str | None = None,
        required_checks: set[str] | None = None,
    ) -> dict[str, Any]:
        expected_commit = expected_commit or self.candidate_commit
        required_checks = required_checks or REQUIRED_CI_CHECKS
        if repository.get("full_name") != REPOSITORY or repository.get("private") is not True:
            self.fail(f"{label} repository payload does not identify the private repository")
        run_path = run.get("path")
        workflow_file = run_path.split("@", 1)[0] if isinstance(run_path, str) else None
        if (
            run.get("id") is None
            or run.get("head_sha") != expected_commit
            or run.get("status") != "completed"
            or run.get("conclusion") != "success"
            or workflow_file != ".github/workflows/validate.yml"
        ):
            self.fail(f"{label} run payload is not a successful candidate workflow")
        run_repository = run.get("repository")
        if not isinstance(run_repository, dict) or run_repository.get("full_name") != REPOSITORY:
            self.fail(f"{label} run repository identity is invalid")
        suites = check_suites.get("check_suites")
        if not isinstance(suites, list):
            self.fail(f"{label} check_suites payload has no check_suites array")
            suites = []
        suite_total = check_suites.get("total_count")
        if (
            isinstance(suite_total, bool)
            or not isinstance(suite_total, int)
            or suite_total != len(suites)
        ):
            self.fail(f"{label} check_suites payload is incomplete or has an invalid total_count")
        suite_url = run.get("check_suite_url")
        matching_suites = [
            suite
            for suite in suites
            if isinstance(suite, dict)
            and suite.get("url") == suite_url
            and suite.get("head_sha") == expected_commit
        ]
        if len(matching_suites) != 1:
            self.fail(f"{label} cannot bind the run to exactly one check suite")
            suite: dict[str, Any] = {}
        else:
            suite = matching_suites[0]
            app = suite.get("app")
            if (
                suite.get("status") != "completed"
                or suite.get("conclusion") != "success"
                or not isinstance(app, dict)
                or app.get("slug") != "github-actions"
            ):
                self.fail(f"{label} check suite is not a successful GitHub Actions suite")
        raw_jobs = jobs.get("jobs")
        if not isinstance(raw_jobs, list) or not raw_jobs:
            self.fail(f"{label} jobs payload has no jobs")
            raw_jobs = []
        jobs_total = jobs.get("total_count")
        if (
            isinstance(jobs_total, bool)
            or not isinstance(jobs_total, int)
            or jobs_total != len(raw_jobs)
        ):
            self.fail(f"{label} jobs payload is incomplete or has an invalid total_count")
        projected_jobs: list[dict[str, Any]] = []
        observed_steps: dict[str, str] = {}
        for raw_job in raw_jobs:
            if not isinstance(raw_job, dict):
                self.fail(f"{label} jobs payload contains a malformed job")
                continue
            if (
                raw_job.get("run_id") != run.get("id")
                or raw_job.get("head_sha") != expected_commit
                or raw_job.get("status") != "completed"
                or raw_job.get("conclusion") != "success"
            ):
                self.fail(f"{label} contains a non-successful or mismatched job")
            selected_steps: list[dict[str, str]] = []
            for step in raw_job.get("steps", []):
                if not isinstance(step, dict) or step.get("name") not in required_checks:
                    continue
                name = step["name"]
                conclusion = step.get("conclusion")
                if name in observed_steps:
                    self.fail(f"{label} repeats required CI step {name!r}")
                observed_steps[name] = conclusion
                selected_steps.append({"name": name, "conclusion": conclusion})
            projected_jobs.append(
                {
                    "id": raw_job.get("id"),
                    "run_id": raw_job.get("run_id"),
                    "head_sha": raw_job.get("head_sha"),
                    "name": raw_job.get("name"),
                    "status": raw_job.get("status"),
                    "conclusion": raw_job.get("conclusion"),
                    "steps": sorted(selected_steps, key=lambda item: item["name"]),
                }
            )
        if set(observed_steps) != required_checks or any(
            conclusion != "success" for conclusion in observed_steps.values()
        ):
            self.fail(f"{label} does not prove all required CI steps succeeded")
        return {
            "repository": {
                "id": repository.get("id"),
                "full_name": repository.get("full_name"),
                "private": repository.get("private"),
            },
            "run": {
                key: run.get(key)
                for key in (
                    "id", "run_attempt", "head_sha", "status", "conclusion", "path",
                    "event", "html_url", "check_suite_url", "created_at", "updated_at",
                )
            },
            "check_suite": {
                "id": suite.get("id"),
                "url": suite.get("url"),
                "head_sha": suite.get("head_sha"),
                "status": suite.get("status"),
                "conclusion": suite.get("conclusion"),
                "app_slug": suite.get("app", {}).get("slug") if isinstance(suite.get("app"), dict) else None,
            },
            "jobs": sorted(
                projected_jobs,
                key=lambda item: (
                    item["id"] is None,
                    str(item["id"]),
                ),
            ),
            "required_steps": [
                {"name": name, "conclusion": observed_steps.get(name)}
                for name in sorted(required_checks)
            ],
        }

    def validate_ci(
        self,
        raw: dict[str, Any],
        freeze_id: str,
        *,
        expected_commit: str | None = None,
        commit_field: str = "candidate_commit",
        subject_kind: str | None = None,
        expected_version: str | None = None,
        api_paths: dict[str, str] = CI_API_PATHS,
        label: str = "CI evidence",
        required_checks: set[str] | None = None,
    ) -> None:
        expected_commit = expected_commit or self.candidate_commit
        required_checks = required_checks or REQUIRED_CI_CHECKS
        fields = {
            "schema_version",
            "protocol_id",
            "freeze_id",
            commit_field,
            "provider",
            "repository",
            "repository_visibility",
            "workflow_path",
            "workflow_sha256",
            "run_id",
            "run_attempt",
            "head_sha",
            "conclusion",
            "checks",
            "github_api",
            "run_url",
            "captured_at",
        }
        if subject_kind is not None:
            fields.update({"subject_kind", "subject_version"})
        value = self.exact_keys(raw, fields, label)
        if value is None:
            return
        if value.get("schema_version") != 2 or value.get("protocol_id") != PROTOCOL_ID:
            self.fail(f"{label} schema/protocol identity is invalid")
        if value.get("freeze_id") != freeze_id or value.get(commit_field) != expected_commit:
            self.fail(f"{label} must bind the frozen candidate")
        if subject_kind is not None and (
            value.get("subject_kind") != subject_kind
            or value.get("subject_version") != expected_version
        ):
            self.fail(f"{label} subject identity is invalid")
        if value.get("provider") != "github-actions" or value.get("repository") != REPOSITORY:
            self.fail(f"{label} must identify GitHub Actions for {REPOSITORY}")
        if value.get("repository_visibility") != "private":
            self.fail(f"{label} must attest the private repository")
        workflow_path = ".github/workflows/validate.yml"
        if value.get("workflow_path") != workflow_path:
            self.fail(f"{label}.workflow_path must be {workflow_path}")
        workflow_bytes = self.git_bytes("show", f"{expected_commit}:{workflow_path}")
        if workflow_bytes is not None:
            expected_workflow_hash = hashlib.sha256(workflow_bytes).hexdigest()
            if value.get("workflow_sha256") != expected_workflow_hash:
                self.fail(f"{label}.workflow_sha256 must match the candidate workflow")
        if value.get("head_sha") != expected_commit:
            self.fail(f"{label}.head_sha must be the exact candidate commit")
        if value.get("conclusion") != "success":
            self.fail(f"{label}.conclusion must be success")
        run_id = self.require_int(value, "run_id", label, minimum=1)
        self.require_int(value, "run_attempt", label, minimum=1)
        checks = value.get("checks")
        if not isinstance(checks, list):
            self.fail(f"{label}.checks must be an array")
        else:
            observed: dict[str, str] = {}
            for index, raw_check in enumerate(checks):
                check = self.exact_keys(raw_check, {"name", "conclusion"}, f"{label}.checks[{index}]")
                if check is None:
                    continue
                name = self.require_string(check, "name", f"{label}.checks[{index}]")
                conclusion = self.require_string(check, "conclusion", f"{label}.checks[{index}]")
                if name is not None and conclusion is not None:
                    if name in observed:
                        self.fail(f"{label}.checks contains duplicate {name!r}")
                    observed[name] = conclusion
            if set(observed) != required_checks:
                self.fail(f"{label}.checks must contain exactly {sorted(required_checks)}")
            for name, conclusion in observed.items():
                if conclusion != "success":
                    self.fail(f"{label}.checks {name!r} did not succeed")
        self.require_string(value, "run_url", label)
        captured_at = self.require_timestamp(value, "captured_at", label, max_age=CI_MAX_AGE)

        api_refs = self.exact_keys(
            value.get("github_api"), set(api_paths), f"{label}.github_api"
        )
        if api_refs is None or run_id is None:
            return
        captured: dict[str, dict[str, Any]] = {}
        for name, expected_path in api_paths.items():
            payload = self.bound_json(
                api_refs.get(name), f"{label}.github_api.{name}", expected_path=expected_path
            )
            if payload is not None:
                captured[name] = payload
        if set(captured) != set(api_paths):
            return
        for name, payload in captured.items():
            if self.canonical_json(payload) != self.canonical_json(
                github_evidence_projection(name, payload)
            ):
                self.fail(f"{label}.github_api.{name} is not the minimal semantic projection")
        captured_projection = self.ci_projection(
            captured["repository"],
            captured["run"],
            captured["check_suites"],
            captured["jobs"],
            label="captured GitHub API evidence",
            expected_commit=expected_commit,
            required_checks=required_checks,
        )
        if captured_projection["run"].get("id") != run_id:
            self.fail(f"{label}.run_id differs from captured GitHub API bytes")
        if captured_projection["run"].get("run_attempt") != value.get("run_attempt"):
            self.fail(f"{label}.run_attempt differs from captured GitHub API bytes")
        if captured_projection["run"].get("html_url") != value.get("run_url"):
            self.fail(f"{label}.run_url differs from captured GitHub API bytes")
        summary_checks = sorted(
            [item for item in checks if isinstance(item, dict)]
            if isinstance(checks, list)
            else [],
            key=lambda item: str(item.get("name")),
        )
        if summary_checks != captured_projection["required_steps"]:
            self.fail(f"{label}.checks differs from captured GitHub job steps")
        run_updated = self.require_timestamp(
            captured_projection["run"], "updated_at", "captured GitHub run", max_age=CI_MAX_AGE
        )
        if captured_at is not None and run_updated is not None and captured_at < run_updated:
            self.fail(f"{label}.captured_at predates the completed GitHub run")

        endpoints = {
            "repository": f"repos/{REPOSITORY}",
            "run": f"repos/{REPOSITORY}/actions/runs/{run_id}",
            "check_suites": f"repos/{REPOSITORY}/commits/{expected_commit}/check-suites?per_page=100",
            "jobs": f"repos/{REPOSITORY}/actions/runs/{run_id}/jobs?filter=latest&per_page=100",
        }
        live = {name: self.github_api_get(endpoint) for name, endpoint in endpoints.items()}
        if any(payload is None for payload in live.values()):
            self.fail("CI release evidence requires a successful live GitHub API re-query")
            return
        live_projection = self.ci_projection(
            live["repository"],  # type: ignore[arg-type]
            live["run"],  # type: ignore[arg-type]
            live["check_suites"],  # type: ignore[arg-type]
            live["jobs"],  # type: ignore[arg-type]
            label="live GitHub API evidence",
            expected_commit=expected_commit,
            required_checks=required_checks,
        )
        if self.canonical_json(live_projection) != self.canonical_json(captured_projection):
            self.fail("captured GitHub API evidence differs from the live promotion-time query")


def validate_release_evidence(
    root: Path,
    evidence: Any,
    *,
    promotion_commit: str,
    candidate_commit: str,
    expected_installed_payload_sha256: str,
    evidence_commit: str | None = None,
) -> list[str]:
    """Return every release-evidence error without mutating the repository."""

    return ReleaseEvidenceValidator(
        root,
        promotion_commit=promotion_commit,
        candidate_commit=candidate_commit,
        expected_installed_payload_sha256=expected_installed_payload_sha256,
        evidence_commit=evidence_commit,
    ).validate(evidence)
