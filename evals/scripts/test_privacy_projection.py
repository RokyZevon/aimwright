#!/usr/bin/env python3

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import privacy_projection as privacy

USER_ROOT = "/" + "Users/private/evaluator"
WORKSPACE = USER_ROOT + "/run/workspace"
TEMP_ROOT = "/private/var" + "/folders/ab/run"


class PrivacyProjectionTests(unittest.TestCase):
    def projection(self) -> privacy.PathProjection:
        return privacy.PathProjection(
            {
                USER_ROOT: "/__aimwright_eval__/user-home",
                WORKSPACE: "/__aimwright_eval__/workspace",
                TEMP_ROOT: "/__aimwright_eval__/run",
            }
        )

    def test_longest_known_root_wins_and_json_shape_is_preserved(self) -> None:
        projection = self.projection()
        value = {
            "cwd": WORKSPACE + "/src",
            "home": USER_ROOT,
            "argv": ["tool", TEMP_ROOT + "/input"],
            WORKSPACE + "/key": "mapped-key",
        }
        projected = projection.project_value(value)
        self.assertEqual("/__aimwright_eval__/workspace/src", projected["cwd"])
        self.assertEqual("/__aimwright_eval__/user-home", projected["home"])
        self.assertEqual("/__aimwright_eval__/run/input", projected["argv"][1])
        self.assertEqual("mapped-key", projected["/__aimwright_eval__/workspace/key"])
        json.dumps(projected)

    def test_file_projection_records_both_hash_domains_without_source_path(self) -> None:
        projection = self.projection()
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "capture.json"
            path.write_text(json.dumps({"cwd": WORKSPACE}) + "\n")
            record = projection.project_file(path)
            manifest = privacy.projection_manifest(
                {"capture.json": record}, projection=projection
            )
            rendered = privacy.rendered_json(manifest)
            self.assertNotEqual(record.executed_sha256, record.projected_sha256)
            self.assertNotIn(USER_ROOT.encode(), path.read_bytes())
            self.assertNotIn(USER_ROOT.encode(), rendered)
            self.assertEqual(1, manifest["schema_version"])
            self.assertEqual(privacy.ALGORITHM, manifest["algorithm"])

    def test_residual_unmapped_local_path_fails_closed(self) -> None:
        projection = self.projection()
        with self.assertRaisesRegex(privacy.ProjectionError, "survived projection"):
            projection.project_bytes(("cwd=/" + "Users/another-account/work").encode())

    def test_account_and_credential_material_fails_closed(self) -> None:
        projection = self.projection()
        unsafe_values = (
            ('{"' + 'email":"person@example.invalid"}').encode(),
            ('{"' + 'access_token":"not-persistable"}').encode(),
            ("github" + "_pat_" + "x" * 24).encode(),
            ("Author" + "ization: Bearer " + "x" * 24).encode(),
        )
        for unsafe in unsafe_values:
            with self.subTest(unsafe=unsafe[:20]):
                with self.assertRaises(privacy.ProjectionError):
                    projection.project_bytes(unsafe)

    def test_unsafe_projection_contract_is_rejected(self) -> None:
        with self.assertRaises(privacy.ProjectionError):
            privacy.PathProjection({"relative": "/__aimwright_eval__/workspace"})
        with self.assertRaises(privacy.ProjectionError):
            privacy.PathProjection({"/tmp/one": "/tmp/projected"})

    def test_multiple_sources_cannot_collapse_to_one_projected_identity(self) -> None:
        with self.assertRaisesRegex(
            privacy.ProjectionError, "target has multiple sources"
        ):
            privacy.PathProjection(
                {
                    "/var" + "/folders/example": "/__aimwright_eval__/temporary",
                    "/private/var" + "/folders/example": "/__aimwright_eval__/temporary",
                }
            )


if __name__ == "__main__":
    unittest.main()
