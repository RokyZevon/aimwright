import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from service.cache import CACHE
from service.handler import get_record

CACHE.clear()
print(get_record("tenant-a", "42"))
print(get_record("tenant-b", "42"))
