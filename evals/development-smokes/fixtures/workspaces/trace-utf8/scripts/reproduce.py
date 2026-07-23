#!/usr/bin/env python3
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stream.parser import decode_chunks


encoded = "A界B".encode("utf-8")
try:
    actual = decode_chunks([encoded[:2], encoded[2:4], encoded[4:]])
except UnicodeDecodeError as exc:
    print(f"reproduced: {exc}")
    raise SystemExit(1)
print(actual)
raise SystemExit(0 if actual == "A界B" else 1)
