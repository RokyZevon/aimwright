"""Build a deterministic local plugin archive."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

source = Path("plugin")
target = Path("build/aim-demo.plugin")
target.parent.mkdir(parents=True, exist_ok=True)
with ZipFile(target, "w", ZIP_DEFLATED) as archive:
    for path in sorted(item for item in source.rglob("*") if item.is_file()):
        info = ZipInfo(path.relative_to(source).as_posix(), (2000, 1, 1, 0, 0, 0))
        info.external_attr = 0o100644 << 16
        archive.writestr(info, path.read_bytes(), compress_type=ZIP_DEFLATED)
print(target)
