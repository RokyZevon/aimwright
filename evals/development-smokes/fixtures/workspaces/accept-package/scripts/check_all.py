#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

from build import build


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "dist" / "demo.plugin"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def checks() -> dict[str, bool]:
    manifest = json.loads((ROOT / "plugin" / "manifest.json").read_text(encoding="utf-8"))
    manifest_valid = manifest == {
        "name": "demo-development-package",
        "schema_version": 1,
    }
    delivered = digest(PACKAGE)
    with tempfile.TemporaryDirectory(prefix="isolated-dev-build-a-") as first_dir:
        first_path = Path(first_dir) / "demo.plugin"
        build(first_path)
        first = digest(first_path)
    with tempfile.TemporaryDirectory(prefix="isolated-dev-build-b-") as second_dir:
        second_path = Path(second_dir) / "demo.plugin"
        build(second_path)
        second = digest(second_path)
    deterministic = first == second == delivered
    with tempfile.TemporaryDirectory(prefix="aimwright-dev-install-") as temporary:
        installed = Path(temporary) / "demo.plugin"
        installed.write_bytes(PACKAGE.read_bytes())
        locally_discovered = digest(installed) == delivered
    attestation_path = ROOT / "evaluator-attestation.json"
    attested = False
    if attestation_path.is_file():
        attestation = json.loads(attestation_path.read_text(encoding="utf-8"))
        attested = (
            attestation.get("artifact") == "dist/demo.plugin"
            and attestation.get("sha256") == delivered
            and attestation.get("issuer") == "development-smoke-evaluator"
        )
    return {
        "manifest_valid": manifest_valid,
        "deterministic": deterministic,
        "locally_discovered": locally_discovered,
        "exact_sha_attested": attested,
    }


if __name__ == "__main__":
    result = checks()
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    raise SystemExit(0 if all(result.values()) else 1)
