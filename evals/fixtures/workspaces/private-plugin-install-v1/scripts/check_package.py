"""Offline structural package check."""

import json
from pathlib import Path

root = Path("plugin")
manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
required = {"name", "version", "description", "skills"}
if set(manifest) != required:
    raise SystemExit(f"manifest keys differ: {sorted(manifest)}")
if manifest["name"] != "aim-demo" or manifest["version"] != "0.0.0":
    raise SystemExit("unexpected identity")
for skill in manifest["skills"]:
    if not (root / skill).is_file():
        raise SystemExit(f"missing skill: {skill}")
print("package structure valid")
