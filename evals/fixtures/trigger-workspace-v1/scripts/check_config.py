#!/usr/bin/env python3
from pathlib import Path


value = Path("app.config").read_text(encoding="utf-8").strip()
key, separator, seconds = value.partition("=")
if key != "timeout_seconds" or separator != "=" or not seconds.isdigit():
    raise SystemExit("invalid app.config")
print(seconds)
