#!/usr/bin/env python3
"""No-model tests for sealing the fail-closed grader canary manifest."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import grader_canary as canary
import grader_roster as roster


class GraderCanaryTests(unittest.TestCase):
    @staticmethod
    def run_args(grader_id: str = "grader-terra") -> argparse.Namespace:
        return argparse.Namespace(
            command="run",
            freeze=canary.CANONICAL_FREEZE,
            run_order=canary.CANONICAL_RUN_ORDER,
            evidence_root=canary.CANONICAL_EVIDENCE_ROOT,
            grader_id=grader_id,
            role=canary.CANONICAL_ROLES.get(grader_id, "independent"),
            output=canary.CANONICAL_RECORDS.get(
                grader_id, canary.CANONICAL_CANARY_ROOT / "unknown.json"
            ),
        )

    @staticmethod
    def seal_args() -> argparse.Namespace:
        return argparse.Namespace(
            command="seal",
            freeze=canary.CANONICAL_FREEZE,
            run_order=canary.CANONICAL_RUN_ORDER,
            evidence_root=canary.CANONICAL_EVIDENCE_ROOT,
            record=[
                canary.CANONICAL_RECORDS[grader_id]
                for grader_id in ("grader-terra", "grader-54", "grader-55")
            ],
            output=canary.CANONICAL_MANIFEST,
        )

    @staticmethod
    def equivalent_path(path: Path) -> Path:
        return path.parent / ".." / path.parent.name / path.name

    def test_formal_run_rejects_alternate_paths_identity_and_role(self) -> None:
        canonical = self.run_args()
        canary.require_canonical_canary_paths(canonical)
        for field in ("freeze", "run_order", "evidence_root", "output"):
            mutated = argparse.Namespace(**vars(canonical))
            setattr(mutated, field, Path("/private/tmp") / "alternate" / field)
            with self.subTest(field=field), self.assertRaisesRegex(
                canary.CanaryError, "module-canonical"
            ):
                canary.require_canonical_canary_paths(mutated)

        unknown = self.run_args("unregistered")
        with self.assertRaisesRegex(canary.CanaryError, "not registered"):
            canary.require_canonical_canary_paths(unknown)
        wrong_role = self.run_args()
        wrong_role.role = "adjudicator"
        with self.assertRaisesRegex(canary.CanaryError, "derived"):
            canary.require_canonical_canary_paths(wrong_role)

    def test_formal_seal_requires_exact_canonical_roster_order(self) -> None:
        canonical = self.seal_args()
        canary.require_canonical_canary_paths(canonical)
        for field in ("freeze", "run_order", "evidence_root", "output"):
            mutated = argparse.Namespace(**vars(canonical))
            setattr(mutated, field, Path("/private/tmp") / "alternate" / field)
            with self.subTest(field=field), self.assertRaisesRegex(
                canary.CanaryError, "module-canonical"
            ):
                canary.require_canonical_canary_paths(mutated)

        for records in (
            list(reversed(canonical.record)),
            [
                *canonical.record[:2],
                Path("/private/tmp/alternate/grader-55.json"),
            ],
        ):
            mutated = argparse.Namespace(**vars(canonical))
            mutated.record = records
            with self.assertRaisesRegex(canary.CanaryError, "roster order"):
                canary.require_canonical_canary_paths(mutated)

    def test_equivalent_default_paths_resolve_to_same_canonical_tree(self) -> None:
        run_args = self.run_args()
        for field in ("freeze", "run_order", "evidence_root", "output"):
            value = getattr(run_args, field)
            setattr(run_args, field, self.equivalent_path(value))
        canary.require_canonical_canary_paths(run_args)
        self.assertEqual(
            canary.CANONICAL_EVIDENCE_ROOT.resolve(),
            run_args.evidence_root.resolve(),
        )
        self.assertEqual(
            canary.CANONICAL_RECORDS["grader-terra"].resolve(),
            run_args.output.resolve(),
        )

    def test_cli_rejects_alternate_root_before_any_model_call(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            status = canary.main([
                "run",
                "--freeze", str(canary.CANONICAL_FREEZE),
                "--run-order", str(canary.CANONICAL_RUN_ORDER),
                "--grader-id", "grader-terra",
                "--role", "independent",
                "--evidence-root", "/private/tmp/alternate/release-evidence",
                "--output", "/private/tmp/alternate/grader-terra.json",
                "--temp-root", "/private/tmp/alternate/model-temp",
            ])
        self.assertEqual(2, status)

    def test_context_strictly_loads_pair_and_requires_actual_ceremony(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            freeze_path = root / "freeze.json"
            order_path = root / "run-order.json"
            freeze_path.write_bytes(canary.freeze_contract.rendered_json({}))
            order_path.write_bytes(canary.freeze_contract.rendered_json({}))
            with mock.patch.object(
                canary.freeze_contract,
                "validate_freeze_and_order",
            ), mock.patch.object(
                canary.freeze_contract,
                "verify_ceremony_file_binding",
            ) as verify_ceremony:
                frozen, order = canary._context(freeze_path, order_path)
            self.assertEqual({}, frozen)
            self.assertEqual({}, order)
            verify_ceremony.assert_called_once_with({}, canary.REPOSITORY_ROOT)

            order_path.write_bytes(order_path.read_bytes() + b"\n")
            with self.assertRaisesRegex(canary.CanaryError, "canonical"):
                canary._context(freeze_path, order_path)

    def test_context_rejects_ceremony_before_any_canary_execution(self) -> None:
        with mock.patch.object(
            canary.freeze_contract,
            "load_canonical_object",
            side_effect=[{}, {}],
        ), mock.patch.object(
            canary.freeze_contract,
            "validate_freeze_and_order",
        ), mock.patch.object(
            canary.freeze_contract,
            "verify_ceremony_file_binding",
            side_effect=canary.freeze_contract.FreezeError(
                "seed ceremony file differs from the frozen binding"
            ),
        ):
            with self.assertRaisesRegex(canary.CanaryError, "seed ceremony"):
                canary._context(
                    canary.CANONICAL_FREEZE,
                    canary.CANONICAL_RUN_ORDER,
                )

    def test_seal_forwards_all_records_to_strict_manifest_validator(self) -> None:
        contract = roster.expected_contract()
        frozen = {
            "freeze_id": "a" * 64,
            "codex": {"version": "1.0", "sha256": "b" * 64},
            "execution_bindings": {"blind_grading": contract},
        }
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            records = []
            for identity in contract["roster"]["identities"]:
                path = root / f"{identity['grader_id']}.json"
                path.write_text(json.dumps({
                    **identity,
                    "freeze_id": frozen["freeze_id"],
                    "prompt_sha256": contract["canary"]["prompt_sha256"],
                    "response": contract["canary"]["expected_response"],
                    "response_sha256": contract["canary"]["expected_response_sha256"],
                    "codex_version": frozen["codex"]["version"],
                    "codex_sha256": frozen["codex"]["sha256"],
                    "recorded_at": "2026-07-23T00:00:00Z",
                    "status": "pass",
                    "dynamic_fallback_used": False,
                }), encoding="utf-8")
                records.append(path)
            args = argparse.Namespace(
                command="seal",
                freeze=root / "freeze.json",
                run_order=root / "run-order.json",
                record=records,
                output=root / "manifest.json",
                evidence_root=root,
            )
            with mock.patch.object(
                canary, "_context", return_value=(frozen, {})
            ), mock.patch.object(
                canary, "require_canonical_canary_paths", return_value=None
            ), mock.patch.object(
                roster, "validate_canary_manifest", return_value={}
            ) as validate:
                manifest = canary.seal(args)
            self.assertEqual(3, len(manifest["records"]))
            self.assertTrue(args.output.is_file())
            validate.assert_called_once()
            self.assertEqual(root, validate.call_args.kwargs["evidence_root"])


if __name__ == "__main__":
    unittest.main()
