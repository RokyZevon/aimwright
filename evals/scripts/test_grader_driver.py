#!/usr/bin/env python3
"""Unit tests for the one-bundle isolated blind-grader driver."""

from __future__ import annotations

import base64
import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import evidence_pipeline as pipeline
import grader_driver as driver
import permission_profiles as permissions
import privacy_projection as privacy
from test_evidence_pipeline import identity_policy_fixture


def blind_bundle() -> dict[str, object]:
    _, cases = pipeline.load_protocol_cases()
    case = cases["C12-short-read-only-explanation"]
    labels = {"aimwright", "superpowers", "bare"}
    identity_policy = identity_policy_fixture()
    content = b"de-identified evidence\n"
    return {
        "schema_version": 1,
        "bundle_id": "0123456789abcdef0123456789abcdef",
        "identity_policy_sha256": identity_policy["policy_sha256"],
        "case_contract": pipeline._case_contract(case, labels, identity_policy),
        "applicable_dimensions": case["scoring_applicability"]["dimensions"],
        "hidden_test_status": "not-applicable",
        "evidence": [
            {
                "artifact_id": f"E{index:02d}",
                "kind": f"evidence-{index}",
                "content_sha256": pipeline.sha256_bytes(content),
                "media_type": "text/plain; charset=utf-8",
                "encoding": "base64",
                "content": base64.b64encode(content).decode("ascii"),
            }
            for index in range(1, 7)
        ],
    }


class GraderDriverTests(unittest.TestCase):
    def test_cli_accepts_exactly_one_bundle_and_has_no_batch_surface(self) -> None:
        args = driver.parse_args([
            "--bundle", "bundle.json",
            "--mapping", "mapping.json",
            "--evidence-root", "evidence",
            "--output-dir", "output",
            "--grader-id", "grader-terra",
            "--role", "independent",
            "--canary-manifest", "canaries.json",
            "--runner-control-dir", "evidence/grading-runner",
            "--runner-entry", "evidence/grading-runner/entries/independent/001.json",
            "--temp-root", "temporary",
        ])
        self.assertEqual(Path("bundle.json"), args.bundle)
        self.assertFalse(hasattr(args, "bundles"))
        self.assertFalse(hasattr(args, "model"))
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                driver.parse_args([
                    "--bundle", "one.json", "two.json",
                    "--mapping", "mapping.json",
                    "--evidence-root", "evidence",
                    "--output-dir", "output",
                    "--grader-id", "grader-terra",
                    "--role", "independent",
                    "--canary-manifest", "canaries.json",
                    "--runner-control-dir", "evidence/grading-runner",
                    "--runner-entry", "evidence/grading-runner/entries/independent/001.json",
                    "--temp-root", "temporary",
                ])
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                driver.parse_args([
                    "--bundle", "one.json",
                    "--mapping", "mapping.json",
                    "--evidence-root", "evidence",
                    "--output-dir", "output",
                    "--grader-id", "grader-terra",
                    "--role", "independent",
                    "--canary-manifest", "canaries.json",
                    "--runner-control-dir", "evidence/grading-runner",
                    "--runner-entry", "evidence/grading-runner/entries/independent/001.json",
                    "--temp-root", "temporary",
                    "--model", "gpt-5.6-sol",
                ])

    def test_existing_output_directory_is_never_deleted_on_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "existing-output"
            output.mkdir()
            sentinel = output / "sentinel.txt"
            sentinel.write_text("owned by caller\n", encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()):
                status = driver.main([
                    "--bundle", str(root / "bundle.json"),
                    "--mapping", str(root / "mapping.json"),
                    "--evidence-root", str(root),
                    "--output-dir", str(output),
                    "--grader-id", "grader-terra",
                    "--role", "independent",
                    "--canary-manifest", str(root / "canaries.json"),
                    "--runner-control-dir", str(root / "grading-runner"),
                    "--runner-entry", str(
                        root / "grading-runner/entries/independent/001.json"
                    ),
                    "--temp-root", str(root / "model-temp"),
                ])
            self.assertEqual(2, status)
            self.assertEqual("owned by caller\n", sentinel.read_text(encoding="utf-8"))

    def test_prompt_contains_only_closed_inputs_and_requests_no_tools(self) -> None:
        bundle = blind_bundle()
        prompt = pipeline.render_grader_prompt(
            bundle,
            pipeline.DEFAULT_RUBRIC.read_text(encoding="utf-8"),
            pipeline.load_json(pipeline.DEFAULT_GRADER_SCORE_SCHEMA),
        )
        self.assertIn("Do not call tools", prompt)
        self.assertIn("semantic check", prompt)
        self.assertIn(pipeline.canonical_json_bytes(bundle).decode("utf-8"), prompt)
        self.assertEqual([], pipeline.scan_blind_leaks(
            prompt, {"aimwright", "superpowers", "bare"}
        ))

    def test_score_requires_every_semantic_check_and_valid_citation(self) -> None:
        bundle = blind_bundle()
        semantic_ids = pipeline._bundle_semantic_check_ids(bundle)
        score = {
            "recommendation": "pass",
            "scores": [
                {"dimension": dimension, "value": 3}
                for dimension in bundle["applicable_dimensions"]
            ],
            "semantic_checks": [
                {"check_id": check_id, "status": "not-established", "evidence": []}
                for check_id in semantic_ids
            ],
        }
        self.assertEqual(
            score,
            pipeline._validate_grader_score(score, bundle, label="score"),
        )
        missing = copy.deepcopy(score)
        missing["semantic_checks"].pop()
        with self.assertRaisesRegex(pipeline.EvidenceError, "exactly follow"):
            pipeline._validate_grader_score(missing, bundle, label="score")
        forged = copy.deepcopy(score)
        forged["semantic_checks"][0] = {
            "check_id": semantic_ids[0],
            "status": "pass",
            "evidence": [{
                "artifact_id": "E99",
                "locator": {"line_start": 1, "line_end": 1},
            }],
        }
        with self.assertRaisesRegex(pipeline.EvidenceError, "blind artifact"):
            pipeline._validate_grader_score(forged, bundle, label="score")
        empty = copy.deepcopy(bundle)
        empty_content = b""
        empty["evidence"][4]["content"] = ""
        empty["evidence"][4]["content_sha256"] = pipeline.sha256_bytes(empty_content)
        with self.assertRaisesRegex(pipeline.EvidenceError, "exceeds blind evidence"):
            pipeline.validate_blind_citation(
                {
                    "artifact_id": "E05",
                    "locator": {"line_start": 1, "line_end": 1},
                },
                empty,
                "empty citation",
            )
        with self.assertRaisesRegex(pipeline.EvidenceError, "invalid escape"):
            pipeline.json_pointer_resolve({"bad~2": 1}, "/bad~2")

    def test_projection_uses_fresh_opaque_session_namespaces(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            values = {
                "temporary_root": root / "temporary",
                "workspace": root / "temporary/workspace",
                "codex_home": root / "temporary/codex-home",
                "preflight_home": root / "temporary/preflight-home",
                "host_home": root / "temporary/host-home",
                "artifact_dir": root / "evidence/grader",
                "evidence_root": root / "evidence",
                "mapping_path": root / "evidence/mapping.json",
                "bundle_path": root / "evidence/bundle.json",
                "auth_file": root / "auth.json",
                "codex": root / "codex",
            }
            first = driver._projection(**values, session_alias="a" * 16)
            second = driver._projection(**values, session_alias="b" * 16)
            source = str(values["workspace"]) + "/blind-bundle.json"
            first_value = first.project_text(source)
            second_value = second.project_text(source)
            self.assertNotEqual(first_value, second_value)
            self.assertIn("/sessions/" + "a" * 16 + "/workspace", first_value)
            self.assertNotIn(str(root), first_value)

    def test_projected_artifact_ledger_is_closed_and_merkle_sensitive(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            artifact_dir = Path(temp).resolve()
            (artifact_dir / "runtime-workspace").mkdir()
            (artifact_dir / "denied").mkdir()
            manifest = permissions.build_profile_manifest(
                workspace=artifact_dir / "runtime-workspace",
                plugin_roots=[],
                denied_roots=[artifact_dir / "denied"],
                default_workspace_access="read",
            )
            base = b""
            fragment = permissions.render_profile_config(manifest)
            effective = permissions.compose_effective_config(base, fragment)
            (artifact_dir / "permission-profile-manifest.json").write_bytes(
                pipeline.rendered_json_bytes(manifest)
            )
            (artifact_dir / "permission-base-config.toml").write_bytes(base)
            (artifact_dir / "permission-profile-fragment.toml").write_bytes(fragment)
            (artifact_dir / "permission-effective-config.toml").write_bytes(effective)
            for filename in pipeline.GRADER_ARTIFACT_PATHS.values():
                if filename not in {
                    "privacy-projection.json",
                    "permission-profile-manifest.json",
                    "permission-base-config.toml",
                    "permission-profile-fragment.toml",
                    "permission-effective-config.toml",
                }:
                    (artifact_dir / filename).write_text(
                        json.dumps({"artifact": filename}) + "\n", encoding="utf-8"
                    )
            projection = privacy.PathProjection({
                artifact_dir: privacy.SYNTHETIC_ROOT + "/sessions/ledger/artifacts"
            })
            rows, _ = driver._artifact_rows(artifact_dir, projection)
            self.assertEqual(list(pipeline.GRADER_ARTIFACT_PATHS), [
                row["role"] for row in rows
            ])
            manifest = pipeline.load_json(
                artifact_dir / "privacy-projection.json", "projection manifest"
            )
            self.assertEqual(18, len(manifest["files"]))
            projected_profile = pipeline.load_json(
                artifact_dir / "permission-profile-manifest.json", "projected profile"
            )
            projected_fragment = (
                artifact_dir / "permission-profile-fragment.toml"
            ).read_bytes()
            projected_base = (artifact_dir / "permission-base-config.toml").read_bytes()
            self.assertEqual(
                permissions.render_profile_config(projected_profile), projected_fragment
            )
            self.assertEqual(
                permissions.compose_effective_config(projected_base, projected_fragment),
                (artifact_dir / "permission-effective-config.toml").read_bytes(),
            )
            original = pipeline.grader_artifact_merkle(rows)
            (artifact_dir / "grader-execution.json").write_text("{}\n", encoding="utf-8")
            nested = artifact_dir / "nested"
            nested.mkdir()
            (nested / "unregistered.txt").write_text("unregistered\n", encoding="utf-8")
            with self.assertRaisesRegex(pipeline.EvidenceError, "nested artifact"):
                pipeline._grader_artifacts(
                    {"artifacts": rows, "artifact_merkle_sha256": original},
                    artifact_dir / "grader-execution.json",
                )
            mutated = copy.deepcopy(rows)
            mutated[0]["projected_sha256"] = "f" * 64
            self.assertNotEqual(original, pipeline.grader_artifact_merkle(mutated))

    def test_adjudicator_rejects_non_independent_basis(self) -> None:
        records = [
            {"role": "adjudicator", "grader_id": "grader-terra"},
            {"role": "independent", "grader_id": "grader-54"},
        ]
        with mock.patch.object(
            pipeline, "load_grader_record", side_effect=records
        ):
            with self.assertRaisesRegex(driver.GraderDriverError, "independent"):
                driver._adjudication_basis(
                    role="adjudicator",
                    independent_paths=[Path("one"), Path("two")],
                    bundle_path=Path("bundle"),
                    evidence_root=Path("evidence"),
                    grader_id="grader-55",
                )

    def test_transcript_replay_requires_active_eval_plan_response(self) -> None:
        final = '{"recommendation":"pass"}'
        events = [
            {
                "id": 2,
                "result": {
                    "thread": {"id": "thread-1"},
                    "activePermissionProfile": {"id": "eval_plan"},
                    "model": "gpt-5.6-terra",
                    "modelProvider": "openai",
                    "reasoningEffort": "high",
                },
            },
            {"id": 3, "result": {"turn": {"id": "turn-1"}}},
            {
                "method": "item/completed",
                "params": {"item": {
                    "type": "agentMessage",
                    "phase": "final_answer",
                    "text": final,
                }},
            },
            {
                "method": "turn/completed",
                "params": {"turn": {"id": "turn-1"}},
            },
        ]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            transcript = root / "transcript.jsonl"
            transcript.write_text(
                "".join(json.dumps(item) + "\n" for item in events), encoding="utf-8"
            )
            stderr = root / "stderr.log"
            stderr.write_text("", encoding="utf-8")
            facts = pipeline._grader_transcript_facts(
                transcript,
                stderr,
                final,
                thread_id="thread-1",
                turn_id="turn-1",
                expected_identity={
                    "model": "gpt-5.6-terra",
                    "provider": "openai",
                    "reasoning_effort": "high",
                },
            )
            self.assertTrue(facts["thread_response_matches"])
            self.assertTrue(facts["turn_response_matches"])
            events[0]["result"]["activePermissionProfile"]["id"] = "eval_default"
            transcript.write_text(
                "".join(json.dumps(item) + "\n" for item in events), encoding="utf-8"
            )
            forged = pipeline._grader_transcript_facts(
                transcript,
                stderr,
                final,
                thread_id="thread-1",
                turn_id="turn-1",
                expected_identity={
                    "model": "gpt-5.6-terra",
                    "provider": "openai",
                    "reasoning_effort": "high",
                },
            )
            self.assertFalse(forged["thread_response_matches"])
            events[0]["result"]["activePermissionProfile"]["id"] = "eval_plan"
            events[0]["result"]["model"] = "gpt-5.6-sol"
            transcript.write_text(
                "".join(json.dumps(item) + "\n" for item in events), encoding="utf-8"
            )
            fallback = pipeline._grader_transcript_facts(
                transcript, stderr, final,
                thread_id="thread-1", turn_id="turn-1",
                expected_identity={
                    "model": "gpt-5.6-terra",
                    "provider": "openai",
                    "reasoning_effort": "high",
                },
            )
            self.assertFalse(fallback["thread_response_matches"])

    def test_execution_schema_rejects_unregistered_fields(self) -> None:
        schema = pipeline.load_json(pipeline.DEFAULT_GRADER_EXECUTION_SCHEMA)
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(19, schema["properties"]["artifacts"]["minItems"])
        self.assertEqual(19, schema["properties"]["artifacts"]["maxItems"])


if __name__ == "__main__":
    unittest.main()
