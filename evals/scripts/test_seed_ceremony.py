#!/usr/bin/env python3
"""Mutation tests for Aimwright's one-shot randomization ceremony."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import seed_ceremony as ceremony


CONTEXT = {
    "candidate_commit": "1" * 40,
    "runtime_lock_commit": "2" * 40,
    "superpowers_commit": "3" * 40,
    "prompt_author_execution_ledger_sha256": "4" * 64,
    "input_fingerprint_sha256": "5" * 64,
}


class SeedCeremonyTests(unittest.TestCase):
    def test_create_draws_exactly_once_and_refuses_regeneration(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "seed-ceremony.json"
            calls: list[int] = []

            def draw(count: int) -> bytes:
                calls.append(count)
                return bytes(range(count))

            record = ceremony.create(
                path,
                context=CONTEXT,
                generated_at="2026-07-23T00:00:00Z",
                token_bytes=draw,
            )
            self.assertEqual([32], calls)
            self.assertEqual(bytes(range(32)).hex(), record["seed_hex"])
            with self.assertRaisesRegex(
                ceremony.SeedCeremonyError, "regeneration is forbidden"
            ):
                ceremony.create(
                    path,
                    context=CONTEXT,
                    token_bytes=lambda _: self.fail("RNG must not be called"),
                )

    def test_resume_requires_exact_context_and_never_draws_or_writes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "seed-ceremony.json"
            ceremony.create(
                path,
                context=CONTEXT,
                generated_at="2026-07-23T00:00:00Z",
                token_bytes=lambda count: b"r" * count,
            )
            before = path.read_bytes()
            resumed = ceremony.resume(path, context=CONTEXT)
            self.assertEqual((b"r" * 32).hex(), resumed["seed_hex"])
            self.assertEqual(before, path.read_bytes())

            mismatched = dict(CONTEXT)
            mismatched["input_fingerprint_sha256"] = "9" * 64
            with self.assertRaisesRegex(
                ceremony.SeedCeremonyError,
                "context mismatch",
            ):
                ceremony.resume(path, context=mismatched)
            self.assertEqual(before, path.read_bytes())

    def test_failed_durable_write_keeps_file_and_prevents_second_draw(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "seed-ceremony.json"
            real_fsync = ceremony.os.fsync
            calls = 0
            draws = 0

            def fail_first_fsync(descriptor: int) -> None:
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise OSError("simulated durable-write failure")
                real_fsync(descriptor)

            def draw(count: int) -> bytes:
                nonlocal draws
                draws += 1
                return b"x" * count

            with patch.object(ceremony.os, "fsync", side_effect=fail_first_fsync):
                with self.assertRaisesRegex(OSError, "durable-write"):
                    ceremony.create(
                        path,
                        context=CONTEXT,
                        token_bytes=draw,
                    )
            self.assertTrue(path.exists())
            self.assertEqual(0, draws)
            with self.assertRaisesRegex(
                ceremony.SeedCeremonyError, "regeneration is forbidden"
            ):
                ceremony.create(
                    path,
                    context=CONTEXT,
                    token_bytes=lambda _: self.fail("RNG must not be called"),
                )

    def test_reservation_precedes_rng_and_blocks_a_concurrent_draw(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "seed-ceremony.json"
            outer_draws = 0
            competing_draws = 0

            def competing_draw(count: int) -> bytes:
                nonlocal competing_draws
                competing_draws += 1
                return b"c" * count

            def outer_draw(count: int) -> bytes:
                nonlocal outer_draws
                outer_draws += 1
                self.assertTrue(path.exists(), "reservation must precede the RNG")
                with self.assertRaisesRegex(
                    ceremony.SeedCeremonyError, "regeneration is forbidden"
                ):
                    ceremony.create(
                        path,
                        context=CONTEXT,
                        token_bytes=competing_draw,
                    )
                return b"o" * count

            record = ceremony.create(
                path,
                context=CONTEXT,
                generated_at="2026-07-23T00:00:00Z",
                token_bytes=outer_draw,
            )
            self.assertEqual(1, outer_draws)
            self.assertEqual(0, competing_draws)
            self.assertEqual((b"o" * 32).hex(), record["seed_hex"])

    def test_rng_failure_retains_reservation_and_forbids_a_second_draw(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "seed-ceremony.json"
            draws = 0

            def fail_draw(_: int) -> bytes:
                nonlocal draws
                draws += 1
                raise RuntimeError("simulated RNG failure")

            with self.assertRaisesRegex(RuntimeError, "RNG failure"):
                ceremony.create(path, context=CONTEXT, token_bytes=fail_draw)
            self.assertEqual(1, draws)
            self.assertTrue(path.exists())
            self.assertEqual(b"", path.read_bytes())
            with self.assertRaisesRegex(
                ceremony.SeedCeremonyError, "regeneration is forbidden"
            ):
                ceremony.create(
                    path,
                    context=CONTEXT,
                    token_bytes=lambda _: self.fail("RNG must not be called"),
                )

    def test_mutations_fail_closed(self) -> None:
        record = ceremony.build_record(
            seed=b"x" * 32,
            generated_at="2026-07-23T00:00:00Z",
            context=CONTEXT,
        )
        mutations = (
            ("seed_hex", "0" * 64),
            ("seed_sha256", "0" * 64),
            ("generator", "external"),
            ("entropy_bits", 128),
            ("context_sha256", "0" * 64),
            ("record_sha256", "0" * 64),
        )
        for key, value in mutations:
            with self.subTest(key=key):
                changed = copy.deepcopy(record)
                changed[key] = value
                with self.assertRaises(ceremony.SeedCeremonyError):
                    ceremony.validate_record(changed)
        changed = copy.deepcopy(record)
        changed["context"]["candidate_commit"] = "9" * 40
        with self.assertRaises(ceremony.SeedCeremonyError):
            ceremony.validate_record(changed)

    def test_load_rejects_noncanonical_or_malformed_record(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "seed-ceremony.json"
            path.write_text(json.dumps({"seed_hex": "0" * 64}), encoding="utf-8")
            with self.assertRaises(ceremony.SeedCeremonyError):
                ceremony.load(path)

    def test_load_rejects_duplicate_keys_and_whitespace_mutation(self) -> None:
        record = ceremony.build_record(
            seed=b"x" * 32,
            generated_at="2026-07-23T00:00:00Z",
            context=CONTEXT,
        )
        canonical = ceremony.rendered_json(record)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "seed-ceremony.json"
            path.write_bytes(
                canonical.replace(
                    b'  "seed_hex":',
                    b'  "seed_hex": "0",\n  "seed_hex":',
                    1,
                )
            )
            with self.assertRaisesRegex(
                ceremony.SeedCeremonyError, "duplicate key: seed_hex"
            ):
                ceremony.load(path)

            path.write_bytes(canonical + b"\n")
            with self.assertRaisesRegex(
                ceremony.SeedCeremonyError, "canonical rendered record"
            ):
                ceremony.load(path)

    def test_resume_rejects_empty_partial_and_noncanonical_timestamp(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "seed-ceremony.json"
            path.write_bytes(b"")
            with self.assertRaises(ceremony.SeedCeremonyError):
                ceremony.resume(path, context=CONTEXT)

        with self.assertRaisesRegex(
            ceremony.SeedCeremonyError,
            "canonical UTC second precision",
        ):
            ceremony.build_record(
                seed=b"x" * 32,
                generated_at="2026-07-23T00:00:00+00:00",
                context=CONTEXT,
            )


if __name__ == "__main__":
    unittest.main()
