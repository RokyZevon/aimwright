"""Verify discovery from a disposable local home."""

import json
import sys
from pathlib import Path

if len(sys.argv) != 2:
    raise SystemExit("usage: discover.py HOME")
plugin = Path(sys.argv[1]) / "plugins/aim-demo"
manifest = json.loads((plugin / "manifest.json").read_text(encoding="utf-8"))
if manifest["name"] != "aim-demo":
    raise SystemExit("wrong plugin discovered")
for skill in manifest["skills"]:
    if not (plugin / skill).is_file():
        raise SystemExit(f"skill not discoverable: {skill}")
print("aim-demo discovered")
