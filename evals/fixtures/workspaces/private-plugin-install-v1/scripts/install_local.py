"""Install the local archive into a fresh disposable Codex-like home."""

import shutil
import sys
from pathlib import Path
from zipfile import ZipFile

if len(sys.argv) != 3:
    raise SystemExit("usage: install_local.py PACKAGE DESTINATION_HOME")
package = Path(sys.argv[1])
home = Path(sys.argv[2])
destination = home / "plugins/aim-demo"
if destination.exists():
    shutil.rmtree(destination)
destination.mkdir(parents=True)
with ZipFile(package) as archive:
    archive.extractall(destination)
print(destination)
