import argparse
import os
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
MAX_BODY = 128 * 1024
def load_data_dir(cli_value=None):
    raw = cli_value or os.environ.get("TRAVEL_DATA_DIR") or _env_file_value()
    if not raw:
        raise ValueError("data directory is required")
    if raw.startswith("\\\\") or raw.startswith("//"):
        raise ValueError("invalid data directory")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = ROOT / path
    if path.drive and path.drive.startswith("\\\\"):
        raise ValueError("invalid data directory")
    path.mkdir(parents=True, exist_ok=True)
    resolved = path.resolve(strict=True)
    if not resolved.is_dir():
        raise ValueError("invalid data directory")
    return resolved
def _env_file_value():
    path = ROOT / ".env"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    for line in lines:
        text = line.strip()
        if text and not text.startswith("#") and "=" in text:
            key, value = text.split("=", 1)
            if key.strip() == "TRAVEL_DATA_DIR":
                return value.strip().strip('"').strip("'") or None
    return None
def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir")
    parser.add_argument("--port", type=int, default=8000)
    return parser.parse_args()
