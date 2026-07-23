import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import load_config

config = load_config(Path("config/app.yaml"))
print(f"max_retries={config['max_retries']}")
