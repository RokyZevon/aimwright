#!/usr/bin/env python3
"""Build or verify the frozen 108-cell trigger evidence manifest."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import evidence_pipeline as pipeline


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    build = subparsers.add_parser("build")
    build.add_argument("--evidence-root", type=Path, default=pipeline.DEFAULT_RELEASE_ROOT)
    build.add_argument("--output", type=Path, required=True)
    verify = subparsers.add_parser("verify")
    verify.add_argument("--evidence-root", type=Path, default=pipeline.DEFAULT_RELEASE_ROOT)
    verify.add_argument("--manifest", type=Path, required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        if args.command == "build":
            result = pipeline.build_trigger_manifest(
                args.evidence_root.resolve(), args.output.resolve()
            )
        else:
            result = pipeline.verify_trigger_manifest(
                args.manifest.resolve(), args.evidence_root.resolve()
            )
    except pipeline.EvidenceError as exc:
        print(f"ERROR: {exc}")
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
