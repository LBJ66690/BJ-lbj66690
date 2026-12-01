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


class RuntimeSettings:
    """The effective configuration for one formal chat service lifetime."""

    FLAGS = {
        "TRAVEL_M19_QUOTES", "TRAVEL_M19_FOOD", "TRAVEL_M10_NETWORK",
        "TRAVEL_M10_NOTICES", "TRAVEL_M10_HOTEL", "TRAVEL_DEMO_DEFAULTS",
    }
    DEMO_FLAGS = {"TRAVEL_M19_QUOTES", "TRAVEL_M10_NETWORK", "TRAVEL_M10_NOTICES"}

    def __init__(self, values, sources):
        self._values = values
        self.sources = sources
        from backend.agent.run_completion import DEFAULT_NO_PROGRESS_LIMIT
        try:
            self.no_progress_limit = int(self.get("TRAVEL_NO_PROGRESS_LIMIT") or DEFAULT_NO_PROGRESS_LIMIT)
        except ValueError:
            raise ValueError("TRAVEL_NO_PROGRESS_LIMIT must be a positive integer") from None
        if self.no_progress_limit < 1:
            raise ValueError("TRAVEL_NO_PROGRESS_LIMIT must be a positive integer")
        self.evidence_mode = self.get("TRAVEL_EVIDENCE_MODE") or "live"
        if self.evidence_mode not in {"live", "cache_first", "offline"}:
            raise ValueError("TRAVEL_EVIDENCE_MODE must be live, cache_first or offline")
        self.provider = self.get("TRAVEL_MODEL_PROVIDER") or "modelarts"
        self.reasoning_effort = (self.get("TRAVEL_MODEL_REASONING_EFFORT")
                                 or self.get("TRAVEL_RADEON_REASONING_EFFORT") or "max")
        if self.provider not in {"modelarts", "radeon"}:
            raise ValueError("TRAVEL_MODEL_PROVIDER must be modelarts or radeon")
        for name in self.FLAGS:
            if name in values:
                self.flag(name)

    @classmethod
    def load(cls, project, *, environ=None):
        from scripts.phase2.doctor import parse_config

        file = parse_config(Path(project) / ".env")
        environment = os.environ if environ is None else environ
        names = cls.FLAGS | {
            "TRAVEL_MODEL_PROVIDER", "TRAVEL_MODEL_REASONING_EFFORT", "TRAVEL_RADEON_REASONING_EFFORT",
            "MAAS_API_KEY", "RADEON_API_KEY", "AMAP_KEY", "ROLLINGGO_HOTEL_API_KEY", "VARIFLIGHT_API_KEY",
            "TRAVEL_NO_PROGRESS_LIMIT", "TRAVEL_12306_MCP_ENTRY", "TRAVEL_EVIDENCE_MODE", "TRAVEL_OFFICIAL_CORPUS", "TRAVEL_M07_WEATHER_ENTRY",
        }
        values, sources = {}, {}
        for name in names:
            if name in environment:
                values[name], sources[name] = environment[name], "environment"
            elif name in file["values"]:
                values[name], sources[name] = file["values"][name], ".env"
        return cls(values, sources)

    def get(self, name):
        return self._values.get(name, "").strip() or None

    def credential_values(self):
        return tuple(value for name in self._values
                     if name.endswith(("_KEY", "_TOKEN", "_SECRET", "_PASSWORD"))
                     and (value := self.get(name)))

    def flag(self, name):
        if name not in self._values:
            return name in self.DEMO_FLAGS and self.flag("TRAVEL_DEMO_DEFAULTS")
        raw = self._values[name].strip().casefold()
        if raw not in {"true", "false", "1", "0"}:
            raise ValueError(f"{name} must be true, false, 1 or 0")
        return raw in {"true", "1"}
