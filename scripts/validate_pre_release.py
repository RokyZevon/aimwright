#!/usr/bin/env python3
"""Fail closed unless the private v0.1.0 pre-release attestation is complete.

Run this only from the persisted ``release-evidence/v0.1.0`` branch after the
version-only promotion commit has passed exact-SHA CI and install checks.  The
normal pre-release decision requires the final ``v0.1.0`` tag to remain absent.
The final-tag CI reuses the same validator in ``matching`` mode from the trusted
promotion checkout, points it at a separate evidence-branch checkout, and also
requires a successful prior readiness run for that exact evidence HEAD.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any, Sequence

from capture_pre_release_evidence import (
    ATTESTATION_INPUTS,
    PROMOTION_CI_PATHS,
    PROMOTION_INSTALL_PATHS,
    RELEASE_VERSION,
    VALIDATION_INSTALL_PATHS,
    VALIDATION_REF_PATHS,
)
from capture_release_evidence import evidence_privacy_errors, github_evidence_projection
from release_evidence import (
    PROTOCOL_ID,
    REPOSITORY,
    ReleaseEvidenceValidator,
)
from validate import Validator, validate_repository


ATTESTATION_PATH = "evals/pre-release-evidence/attestation.json"
EVIDENCE_PREFIX = "evals/pre-release-evidence/"
EVIDENCE_BRANCH = "release-evidence/v0.1.0"
FINAL_TAG = "v0.1.0"
VALIDATION_REF_RE = re.compile(r"^validation-v0\.1\.0-([0-9a-f]{12})$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
FINAL_TAG_POLICIES = frozenset({"absent", "matching"})
READINESS_STEP = "private-pre-release-readiness"
PRIVATE_FROZEN_EVIDENCE_PATHS = frozenset(
    {
        "evals/seed-ceremony.json",
        "evals/freeze.json",
        "evals/run-order.json",
    }
)


def evidence_branch_path_allowed(relative: str, *prefixes: str) -> bool:
    """Return true only for an exact frozen artifact or approved evidence tree."""

    return relative in PRIVATE_FROZEN_EVIDENCE_PATHS or relative.startswith(
        prefixes
    )


class PreReleaseValidator:
    def __init__(
        self,
        root: Path,
        *,
        final_tag_policy: str = "absent",
        expected_promotion: str | None = None,
    ) -> None:
        self.root = root.resolve()
        self.errors: list[str] = []
        self.final_tag_policy = final_tag_policy
        self.expected_promotion = expected_promotion
        if final_tag_policy not in FINAL_TAG_POLICIES:
            self.fail(
                "final_tag_policy must be one of "
                f"{sorted(FINAL_TAG_POLICIES)}"
            )
        if (
            expected_promotion is not None
            and COMMIT_RE.fullmatch(expected_promotion) is None
        ):
            self.fail("expected_promotion must be a full Git SHA")

    def fail(self, message: str) -> None:
        self.errors.append(message)

    def git(self, *arguments: str, accepted: set[int] | None = None) -> subprocess.CompletedProcess[bytes]:
        accepted = accepted or {0}
        try:
            completed = subprocess.run(
                ["git", "-C", str(self.root), *arguments],
                check=False,
                capture_output=True,
            )
        except OSError as exc:
            self.fail(f"unable to execute Git: {exc}")
            return subprocess.CompletedProcess([], 127, b"", str(exc).encode())
        if completed.returncode not in accepted:
            self.fail(
                f"Git pre-release check failed: {' '.join(arguments)}: "
                f"{completed.stderr.decode('utf-8', errors='replace').strip()}"
            )
        return completed

    def git_text(self, *arguments: str) -> str | None:
        completed = self.git(*arguments)
        if completed.returncode != 0:
            return None
        try:
            return completed.stdout.decode("utf-8", errors="strict").strip()
        except UnicodeError as exc:
            self.fail(f"Git returned non-UTF-8 output: {exc}")
            return None

    def pipeline(self) -> Any | None:
        path = self.root / "evals" / "scripts" / "evidence_pipeline.py"
        scripts = str(path.parent)
        restore = list(sys.path)
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        try:
            spec = importlib.util.spec_from_file_location(
                "aimwright_pre_release_pipeline", path
            )
            if spec is None or spec.loader is None:
                raise ImportError("unable to construct import specification")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
        except (OSError, ImportError, AttributeError) as exc:
            self.fail(f"unable to load schema validator: {exc}")
            return None
        finally:
            sys.path[:] = restore

    def load_json(self, path: Path, label: str) -> dict[str, Any] | None:
        try:
            content = path.read_bytes()
            value = json.loads(content.decode("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            self.fail(f"unable to load {label}: {exc}")
            return None
        for privacy_error in evidence_privacy_errors(content):
            self.fail(f"{label} {privacy_error}")
        if not isinstance(value, dict):
            self.fail(f"{label} must be a JSON object")
            return None
        return value

    def validate_schema(self, value: dict[str, Any], schema: str, label: str) -> None:
        pipeline = self.pipeline()
        if pipeline is None:
            return
        try:
            pipeline.validate_with_schema(value, self.root / "evals" / "schemas" / schema)
        except pipeline.EvidenceError as exc:
            self.fail(f"{label} failed strict schema validation: {exc}")

    def committed_head(self, relative: str, live: bytes) -> None:
        head = self.git_text("rev-parse", "HEAD")
        if head is None:
            return
        committed = self.git("show", f"{head}:{relative}")
        if committed.returncode == 0 and committed.stdout != live:
            self.fail(f"{relative} differs from bytes committed on the evidence branch")

    @staticmethod
    def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for key, item in pairs:
            if key in value:
                raise ValueError(f"duplicate key: {key}")
            value[key] = item
        return value

    def validate_private_frozen_bundle(
        self,
        *,
        promotion_commit: str,
        evidence_head: str,
    ) -> None:
        """Keep ceremony/freeze/order private, committed, canonical, and bound."""

        raw: dict[str, bytes] = {}
        values: dict[str, dict[str, Any]] = {}
        for relative in sorted(PRIVATE_FROZEN_EVIDENCE_PATHS):
            promotion_probe = self.git(
                "cat-file",
                "-e",
                f"{promotion_commit}:{relative}",
                accepted={0, 1},
            )
            if promotion_probe.returncode == 0:
                self.fail(
                    f"promotion/main/tag tree must not contain private artifact {relative}"
                )
            head_probe = self.git(
                "cat-file",
                "-e",
                f"{evidence_head}:{relative}",
                accepted={0, 1},
            )
            if head_probe.returncode != 0:
                self.fail(f"evidence branch is missing private artifact {relative}")
                continue
            path = self.root / relative
            try:
                content = path.read_bytes()
                value = json.loads(
                    content.decode("utf-8"),
                    object_pairs_hook=self._no_duplicate_keys,
                )
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
                self.fail(f"cannot load private frozen artifact {relative}: {exc}")
                continue
            if not isinstance(value, dict):
                self.fail(f"private frozen artifact {relative} must be a JSON object")
                continue
            try:
                canonical = (
                    json.dumps(
                        value,
                        ensure_ascii=False,
                        indent=2,
                        sort_keys=True,
                        allow_nan=False,
                    ).encode("utf-8")
                    + b"\n"
                )
            except (TypeError, ValueError) as exc:
                self.fail(
                    f"private frozen artifact {relative} is not canonical JSON: {exc}"
                )
                continue
            if content != canonical:
                self.fail(f"private frozen artifact {relative} is not canonical JSON")
            committed = self.git("show", f"{evidence_head}:{relative}")
            if committed.returncode == 0 and committed.stdout != content:
                self.fail(
                    f"private frozen artifact {relative} differs from evidence HEAD"
                )
            raw[relative] = content
            values[relative] = value

        if set(values) != set(PRIVATE_FROZEN_EVIDENCE_PATHS):
            return
        ceremony = values["evals/seed-ceremony.json"]
        freeze = values["evals/freeze.json"]
        order = values["evals/run-order.json"]
        ceremony_sha = hashlib.sha256(
            raw["evals/seed-ceremony.json"]
        ).hexdigest()
        binding = freeze.get("seed_ceremony")
        expected_binding = {
            "path": "evals/seed-ceremony.json",
            "file_sha256": ceremony_sha,
            "record": ceremony,
        }
        if binding != expected_binding or order.get("seed_ceremony") != expected_binding:
            self.fail(
                "private ceremony bytes/record are not identically bound by freeze and run-order"
            )
        for field in (
            "freeze_id",
            "protocol_id",
            "candidate_version",
            "input_fingerprint_sha256",
            "randomization",
            "execution_bindings",
        ):
            if freeze.get(field) != order.get(field):
                self.fail(f"private freeze and run-order disagree on {field}")
        run_binding = freeze.get("run_order")
        if (
            not isinstance(run_binding, dict)
            or run_binding.get("path") != "evals/run-order.json"
            or run_binding.get("sha256")
            != hashlib.sha256(raw["evals/run-order.json"]).hexdigest()
        ):
            self.fail("private freeze does not bind the exact canonical run-order bytes")

    def github_ref_absent(self, ref: str, label: str) -> None:
        endpoint = f"repos/{REPOSITORY}/git/ref/{ref}"
        try:
            completed = subprocess.run(
                ["gh", "api", "--method", "GET", endpoint],
                check=False,
                capture_output=True,
            )
        except OSError as exc:
            self.fail(f"unable to query {label}: {exc}")
            return
        detail = completed.stderr.decode("utf-8", errors="replace")
        if completed.returncode == 0 or "HTTP 404" not in detail:
            self.fail(f"{label} must be absent remotely; GitHub did not return HTTP 404")

    def validate_final_tag_binding(
        self,
        gate: ReleaseEvidenceValidator,
        *,
        evidence_head: str,
        promotion_commit: str,
    ) -> None:
        """Bind a tag run to prior green evidence for the same promotion SHA."""

        if self.expected_promotion != promotion_commit:
            self.fail(
                "final-tag CI promotion SHA differs from the pre-release attestation"
            )
        ref = gate.github_api_get(
            f"repos/{REPOSITORY}/git/ref/tags/{FINAL_TAG}"
        )
        ref_object = ref.get("object") if isinstance(ref, dict) else None
        tag_object_sha = (
            ref_object.get("sha") if isinstance(ref_object, dict) else None
        )
        if (
            not isinstance(ref, dict)
            or ref.get("ref") != f"refs/tags/{FINAL_TAG}"
            or not isinstance(ref_object, dict)
            or ref_object.get("type") != "tag"
            or not isinstance(tag_object_sha, str)
            or COMMIT_RE.fullmatch(tag_object_sha) is None
        ):
            self.fail("final v0.1.0 ref is not a live annotated tag")
            return
        tag = gate.github_api_get(
            f"repos/{REPOSITORY}/git/tags/{tag_object_sha}"
        )
        target = tag.get("object") if isinstance(tag, dict) else None
        if (
            not isinstance(tag, dict)
            or tag.get("tag") != FINAL_TAG
            or tag.get("sha") != tag_object_sha
            or tag.get("message") != "Aimwright v0.1.0"
            or not isinstance(target, dict)
            or target.get("type") != "commit"
            or target.get("sha") != promotion_commit
        ):
            self.fail(
                "annotated v0.1.0 does not bind the exact verified promotion commit"
            )
        tagger = tag.get("tagger") if isinstance(tag, dict) else None
        tag_date = (
            gate.require_timestamp(tagger, "date", "annotated v0.1.0 tagger")
            if isinstance(tagger, dict)
            else None
        )
        if not isinstance(tagger, dict):
            self.fail("annotated v0.1.0 has no tagger timestamp")

        runs = gate.github_api_get(
            f"repos/{REPOSITORY}/actions/workflows/validate.yml/runs"
            f"?head_sha={evidence_head}&event=push&status=success&per_page=100"
        )
        raw_runs = runs.get("workflow_runs") if isinstance(runs, dict) else None
        if not isinstance(raw_runs, list):
            self.fail("unable to enumerate successful evidence-branch workflow runs")
            return
        eligible = [
            run
            for run in raw_runs
            if isinstance(run, dict)
            and run.get("head_sha") == evidence_head
            and run.get("head_branch") == EVIDENCE_BRANCH
            and run.get("event") == "push"
            and run.get("status") == "completed"
            and run.get("conclusion") == "success"
            and isinstance(run.get("id"), int)
            and not isinstance(run.get("id"), bool)
            and isinstance(run.get("path"), str)
            and run["path"].split("@", 1)[0] == ".github/workflows/validate.yml"
        ]
        readiness_runs: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for run in eligible:
            jobs = gate.github_api_get(
                f"repos/{REPOSITORY}/actions/runs/{run['id']}"
                "/jobs?filter=latest&per_page=100"
            )
            raw_jobs = jobs.get("jobs") if isinstance(jobs, dict) else None
            total = jobs.get("total_count") if isinstance(jobs, dict) else None
            if (
                not isinstance(raw_jobs, list)
                or isinstance(total, bool)
                or not isinstance(total, int)
                or total != len(raw_jobs)
            ):
                continue
            matching_steps = [
                step
                for job in raw_jobs
                if isinstance(job, dict)
                and job.get("run_id") == run["id"]
                and job.get("head_sha") == evidence_head
                and job.get("status") == "completed"
                and job.get("conclusion") == "success"
                for step in job.get("steps", [])
                if isinstance(step, dict)
                and step.get("name") == READINESS_STEP
                and step.get("status") == "completed"
                and step.get("conclusion") == "success"
            ]
            if len(matching_steps) == 1:
                readiness_runs.append((run, matching_steps[0]))
        if not readiness_runs:
            self.fail(
                "no successful prior evidence-branch workflow contains exactly one "
                f"{READINESS_STEP} step for the current evidence HEAD"
            )
            return
        readiness_runs.sort(
            key=lambda pair: (
                str(pair[0].get("updated_at", "")),
                int(pair[0]["id"]),
            )
        )
        selected_run = readiness_runs[-1][0]
        run_updated = gate.require_timestamp(
            selected_run,
            "updated_at",
            "pre-release evidence workflow",
            max_age=timedelta(days=7),
        )
        if (
            tag_date is not None
            and run_updated is not None
            and tag_date < run_updated
        ):
            self.fail(
                "v0.1.0 was annotated before private pre-release readiness succeeded"
            )

    def validate_lifecycle(
        self,
        gate: ReleaseEvidenceValidator,
        raw: dict[str, Any],
        *,
        freeze_id: str,
        promotion_commit: str,
    ) -> str | None:
        self.validate_schema(raw, "validation-ref-lifecycle.schema.json", "validation ref lifecycle")
        if (
            raw.get("protocol_id") != PROTOCOL_ID
            or raw.get("freeze_id") != freeze_id
            or raw.get("promotion_commit") != promotion_commit
            or raw.get("repository") != REPOSITORY
        ):
            self.fail("validation ref lifecycle identity is invalid")
        validation_ref = raw.get("validation_ref")
        match = VALIDATION_REF_RE.fullmatch(validation_ref) if isinstance(validation_ref, str) else None
        if match is None or match.group(1) != promotion_commit[:12]:
            self.fail("validation ref must be a non-release name derived from the promotion SHA")
            return None
        artifacts = raw.get("artifacts")
        if not isinstance(artifacts, dict):
            self.fail("validation ref lifecycle artifacts are missing")
            return validation_ref
        loaded: dict[str, dict[str, Any]] = {}
        for name, path in VALIDATION_REF_PATHS.items():
            value = gate.bound_json(
                artifacts.get(name),
                f"validation ref lifecycle {name}",
                expected_path=path,
            )
            if value is not None:
                loaded[name] = value
        if set(loaded) != set(VALIDATION_REF_PATHS):
            return validation_ref
        for name, payload in loaded.items():
            if name == "deletion":
                continue
            if gate.canonical_json(payload) != gate.canonical_json(
                github_evidence_projection(name, payload)
            ):
                self.fail(
                    f"validation ref lifecycle {name} is not the minimal semantic projection"
                )
        tag = loaded["tag_object"]
        created = loaded["created_ref"]
        fetched_ref = loaded["fetched_ref"]
        fetched_tag = loaded["fetched_tag"]
        deletion = loaded["deletion"]
        tag_sha = raw.get("tag_object_sha")
        expected_object = {"sha": promotion_commit, "type": "commit"}
        if (
            tag.get("tag") != validation_ref
            or tag.get("sha") != tag_sha
            or tag.get("message") != "Aimwright private pre-release validation ref"
            or not isinstance(tag.get("object"), dict)
            or {key: tag["object"].get(key) for key in expected_object} != expected_object
        ):
            self.fail("created annotated tag object does not bind the promotion commit")
        for label, ref_value in (("created", created), ("fetched", fetched_ref)):
            obj = ref_value.get("object")
            if (
                ref_value.get("ref") != f"refs/tags/{validation_ref}"
                or not isinstance(obj, dict)
                or obj.get("sha") != tag_sha
                or obj.get("type") != "tag"
            ):
                self.fail(f"{label} validation ref does not bind the annotated tag object")
        if fetched_tag != tag:
            self.fail("fetched annotated tag differs from the created tag object")
        expected_delete = [
            "gh", "api", "--method", "DELETE",
            f"repos/{REPOSITORY}/git/ref/tags/{validation_ref}",
        ]
        expected_delete_fields = {
            "argv", "started_at", "finished_at", "exit_code", "stdout", "stderr"
        }
        if set(deletion) != expected_delete_fields or deletion.get("argv") != expected_delete:
            self.fail("validation ref deletion transcript does not use the exact remote ref")
        if deletion.get("exit_code") != 0 or isinstance(deletion.get("exit_code"), bool):
            self.fail("validation ref deletion command did not succeed")
        if deletion.get("stdout") != "" or deletion.get("stderr") != "":
            self.fail("validation ref deletion persists unnecessary command output")
        finished = gate.require_timestamp(deletion, "finished_at", "validation ref deletion")
        deleted = gate.require_timestamp(
            raw, "deleted_at", "validation ref lifecycle", max_age=timedelta(hours=24)
        )
        if finished is not None and deleted is not None and (
            deleted < finished or deleted - finished > timedelta(minutes=5)
        ):
            self.fail("validation ref deleted_at is not bound to the deletion command")
        self.github_ref_absent(f"tags/{validation_ref}", "temporary validation ref")
        return validation_ref

    def validate(self) -> list[str]:
        root_validator_errors = validate_repository(self.root)
        self.errors.extend(
            f"repository/promotion gate: {error}" for error in root_validator_errors
        )
        if root_validator_errors:
            # In final-tag CI this validator is trusted code from the promotion
            # checkout pointed at a separate evidence-branch checkout.  Do not
            # import schemas or Python from that checkout until the trusted
            # repository/DAG allowlist proves those bytes are permitted.
            return self.errors
        attestation_path = self.root / ATTESTATION_PATH
        attestation = self.load_json(attestation_path, "pre-release attestation")
        if attestation is None:
            return self.errors
        self.committed_head(ATTESTATION_PATH, attestation_path.read_bytes())
        self.validate_schema(
            attestation, "pre-release-attestation.schema.json", "pre-release attestation"
        )
        promotion_commit = attestation.get("promotion_commit")
        candidate_commit = attestation.get("candidate_commit")
        freeze_id = attestation.get("freeze_id")
        if not isinstance(promotion_commit, str) or COMMIT_RE.fullmatch(promotion_commit) is None:
            self.fail("attestation promotion_commit must be a full Git SHA")
            return self.errors
        if not isinstance(candidate_commit, str) or COMMIT_RE.fullmatch(candidate_commit) is None:
            self.fail("attestation candidate_commit must be a full Git SHA")
        if not isinstance(freeze_id, str) or SHA256_RE.fullmatch(freeze_id) is None:
            self.fail("attestation freeze_id must be a SHA-256")
            return self.errors
        head = self.git_text("rev-parse", "HEAD")
        if head is None or COMMIT_RE.fullmatch(head) is None:
            return self.errors
        self.validate_private_frozen_bundle(
            promotion_commit=promotion_commit,
            evidence_head=head,
        )
        ancestry = self.git("merge-base", "--is-ancestor", promotion_commit, head, accepted={0, 1})
        if ancestry.returncode != 0:
            self.fail("promotion commit must be an ancestor of the evidence-branch HEAD")
        changed = self.git_text("diff", "--name-only", promotion_commit, head)
        if changed is not None:
            forbidden = [
                path
                for path in changed.splitlines()
                if not evidence_branch_path_allowed(
                    path,
                    "evals/release-evidence/",
                    EVIDENCE_PREFIX,
                )
            ]
            if forbidden:
                self.fail(f"pre-release evidence branch changed forbidden paths: {forbidden}")
        promotion_record_raw = self.git("show", f"{promotion_commit}:evals/promotion.json")
        try:
            promotion_record = json.loads(promotion_record_raw.stdout.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            self.fail(f"cannot parse committed promotion record: {exc}")
            promotion_record = {}
        if (
            not isinstance(promotion_record, dict)
            or promotion_record.get("candidate_commit") != candidate_commit
            or promotion_record.get("release_version") != RELEASE_VERSION
        ):
            self.fail("attestation does not bind the committed promotion record")
        try:
            freeze = json.loads((self.root / "evals/freeze.json").read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            self.fail(f"cannot read frozen candidate identity: {exc}")
            freeze = {}
        if not isinstance(freeze, dict) or freeze.get("freeze_id") != freeze_id:
            self.fail("attestation freeze_id differs from evals/freeze.json")

        validator = Validator(self.root)
        promotion_entries = validator.git_runtime_entries(promotion_commit)
        current_entries = validator.filesystem_runtime_entries()
        if promotion_entries is None or current_entries is None:
            self.errors.extend(validator.errors)
            return self.errors
        promotion_runtime = validator.hash_runtime_entries(promotion_entries)
        if attestation.get("promotion_runtime_sha256") != promotion_runtime:
            self.fail("attestation promotion runtime hash is invalid")
        if validator.hash_runtime_entries(current_entries) != promotion_runtime:
            self.fail("evidence branch runtime differs from the promotion commit")
        installed_payload = validator.hash_installed_plugin_entries(promotion_entries)
        gate = ReleaseEvidenceValidator(
            self.root,
            promotion_commit=promotion_commit,
            candidate_commit=promotion_commit,
            expected_installed_payload_sha256=installed_payload,
            evidence_commit=head,
        )
        evidence = attestation.get("evidence")
        if not isinstance(evidence, dict):
            self.fail("attestation evidence references are missing")
            return self.errors
        loaded: dict[str, dict[str, Any]] = {}
        for name, expected_path in ATTESTATION_INPUTS.items():
            value = gate.bound_json(
                evidence.get(name), f"pre-release {name}", expected_path=expected_path
            )
            if value is not None:
                loaded[name] = value
        if set(loaded) != set(ATTESTATION_INPUTS):
            self.errors.extend(gate.errors)
            return self.errors
        self.validate_schema(
            loaded["promotion_installation"],
            "pre-release-installation.schema.json",
            "promotion installation evidence",
        )
        self.validate_schema(
            loaded["validation_ref_installation"],
            "pre-release-installation.schema.json",
            "validation-ref installation evidence",
        )
        self.validate_schema(
            loaded["promotion_ci"],
            "pre-release-ci.schema.json",
            "promotion CI evidence",
        )
        gate.validate_installation(
            loaded["promotion_installation"],
            freeze_id,
            expected_commit=promotion_commit,
            expected_version=RELEASE_VERSION,
            expected_ref=promotion_commit,
            commit_field="promotion_commit",
            subject_kind="promotion",
            paths=PROMOTION_INSTALL_PATHS,
            label="promotion exact-SHA installation evidence",
        )
        gate.validate_ci(
            loaded["promotion_ci"],
            freeze_id,
            expected_commit=promotion_commit,
            commit_field="promotion_commit",
            subject_kind="promotion",
            expected_version=RELEASE_VERSION,
            api_paths=PROMOTION_CI_PATHS,
            label="promotion exact-SHA CI evidence",
        )
        lifecycle_ref = self.validate_lifecycle(
            gate,
            loaded["validation_ref_lifecycle"],
            freeze_id=freeze_id,
            promotion_commit=promotion_commit,
        )
        if lifecycle_ref is not None:
            gate.validate_installation(
                loaded["validation_ref_installation"],
                freeze_id,
                expected_commit=promotion_commit,
                expected_version=RELEASE_VERSION,
                expected_ref=lifecycle_ref,
                commit_field="promotion_commit",
                subject_kind="validation-ref",
                paths=VALIDATION_INSTALL_PATHS,
                label="validation-ref installation evidence",
            )
        self.errors.extend(gate.errors)

        repository = gate.github_api_get(f"repos/{REPOSITORY}")
        if repository is None or repository.get("private") is not True:
            self.fail("pre-release validation requires the live private repository")
        branch = gate.github_api_get(
            f"repos/{REPOSITORY}/git/ref/heads/{EVIDENCE_BRANCH}"
        )
        branch_object = branch.get("object") if isinstance(branch, dict) else None
        if not isinstance(branch_object, dict) or branch_object.get("sha") != head:
            self.fail(f"private {EVIDENCE_BRANCH} must persist the exact attestation HEAD")
        if self.final_tag_policy == "absent":
            self.github_ref_absent(f"tags/{FINAL_TAG}", "final v0.1.0 tag")
        elif self.final_tag_policy == "matching":
            self.validate_final_tag_binding(
                gate,
                evidence_head=head,
                promotion_commit=promotion_commit,
            )
        return self.errors


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument(
        "--final-tag-policy",
        choices=sorted(FINAL_TAG_POLICIES),
        default="absent",
        help="require v0.1.0 to be absent, or bind it to prior green evidence",
    )
    parser.add_argument(
        "--expected-promotion",
        help="exact promotion SHA supplied by the trusted final-tag checkout",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.final_tag_policy == "matching" and args.expected_promotion is None:
        print(
            "ERROR: --expected-promotion is required with matching tag policy",
            file=sys.stderr,
        )
        return 2
    if args.final_tag_policy == "absent" and args.expected_promotion is not None:
        print(
            "ERROR: --expected-promotion is accepted only with matching tag policy",
            file=sys.stderr,
        )
        return 2
    errors = PreReleaseValidator(
        args.root,
        final_tag_policy=args.final_tag_policy,
        expected_promotion=args.expected_promotion,
    ).validate()
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    if args.final_tag_policy == "matching":
        print(
            "OK: v0.1.0 is bound to the exact promotion and prior green "
            "private pre-release evidence"
        )
    else:
        print("OK: private pre-release evidence is complete and v0.1.0 is still absent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
