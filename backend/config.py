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

    SERVICE_FLAGS = {"rollinggo": ("TRAVEL_M08_HOTEL", "TRAVEL_M19_QUOTES"),
                     "amap-taxi": ("TRAVEL_M08_AMAP", "TRAVEL_M19_QUOTES"),
                     "dining": ("TRAVEL_M08_FOOD", "TRAVEL_M19_FOOD")}
    SERVICE_KEYS = {"rollinggo": "ROLLINGGO_HOTEL_API_KEY", "amap-taxi": "AMAP_KEY",
                    "flights": "VARIFLIGHT_API_KEY", "travel-search": "ANYSEARCH_API_KEY"}
    ENTRIES = {"12306": ("TRAVEL_M07_RAIL_ENTRY", "TRAVEL_12306_MCP_ENTRY"),
               "osm": ("TRAVEL_M07_OSM_ENTRY", "TRAVEL_M08_OSM_ENTRY"),
               "open-meteo": ("TRAVEL_M07_WEATHER_ENTRY",)}
    FLAGS = {
        "TRAVEL_M08_HOTEL", "TRAVEL_M08_AMAP", "TRAVEL_M08_FOOD", "TRAVEL_M07_FLIGHTS",
        "TRAVEL_M19_QUOTES", "TRAVEL_M19_FOOD", "TRAVEL_M10_NETWORK",
        "TRAVEL_M10_NOTICES", "TRAVEL_M10_HOTEL", "TRAVEL_DEMO_DEFAULTS",
    }
    DEMO_FLAGS = {"TRAVEL_M19_QUOTES", "TRAVEL_M19_FOOD", "TRAVEL_M10_NETWORK", "TRAVEL_M10_NOTICES"}

    def __init__(self, values, sources, project=ROOT):
        self._values = values
        self.sources = sources
        self.inventory = {}
        self.project = Path(project).resolve()
        self.conflicts = set()
        self.entries = {}
        for service, aliases in self.ENTRIES.items():
            paths = {(self.project / self.get(name)).resolve() for name in aliases if self.get(name)}
            if len(paths) > 1:
                self.conflicts.add(service)
            elif paths:
                self.entries[service] = paths.pop()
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
            if self.get(name) is not None:
                self.flag(name)

    @classmethod
    def load(cls, project, *, environ=None):
        from scripts.phase2.doctor import parse_config

        file = parse_config(Path(project) / ".env")
        environment = os.environ if environ is None else environ
        names = cls.FLAGS | {name for aliases in cls.ENTRIES.values() for name in aliases} | {
            "ANYSEARCH_API_KEY", "ANYSEARCH_AUTH_MODE", "TRAVEL_VARIFLIGHT_PROJECT",
            "TRAVEL_MODEL_PROVIDER", "TRAVEL_MODEL_REASONING_EFFORT", "TRAVEL_RADEON_REASONING_EFFORT",
            "MAAS_API_KEY", "RADEON_API_KEY", "AMAP_KEY", "ROLLINGGO_HOTEL_API_KEY", "VARIFLIGHT_API_KEY",
            "TRAVEL_NO_PROGRESS_LIMIT", "TRAVEL_EVIDENCE_MODE", "TRAVEL_OFFICIAL_CORPUS",
            "AMAP_JSAPI_KEY", "AMAP_JSAPI_SECRET",
        }
        values, sources = {}, {}
        for name in names:
            if name in environment:
                values[name], sources[name] = environment[name], "environment"
            elif name in file["values"]:
                values[name], sources[name] = file["values"][name], ".env"
        key_name = "VARIFLIGHT_API_KEY"
        if not values.get(key_name, "").strip():
            flight_project = Path(project) / (values.get("TRAVEL_VARIFLIGHT_PROJECT") or ".")
            key, source = project_flight_key(flight_project)
            if key:
                values[key_name], sources[key_name] = key, source
        settings = cls(values, sources, project)
        # Inventory unused legacy options by presence only. Their values are never retained.
        metadata = {"MAAS_API_KEY", "RADEON_API_KEY", "DASHSCOPE_API_KEY", "ANYSEARCH_AUTH_MODE"}
        for name in metadata | {n for n in file["values"].keys() | environment.keys() if n.startswith("TRAVEL_")}:
            src = "environment" if name in environment else ".env" if name in file["values"] else None
            present = bool((environment.get(name) if name in environment else file["values"].get(name) or "").strip())
            settings.inventory[name] = (present, src)
        return settings

    def enabled(self, service):
        if service == "flights":
            return self.get("TRAVEL_M07_FLIGHTS") is None or self.flag("TRAVEL_M07_FLIGHTS")
        if service in self.SERVICE_FLAGS:
            independent, legacy = self.SERVICE_FLAGS[service]
            return self.flag(independent) if self.get(independent) is not None else self.flag(legacy)
        return service not in self.conflicts

    def diagnostics(self):
        rows = []
        for service in sorted(self.ENTRIES.keys() | self.SERVICE_KEYS.keys() | self.SERVICE_FLAGS.keys()):
            names = [*self.ENTRIES.get(service, ()), *self.SERVICE_FLAGS.get(service, ())]
            if service in self.SERVICE_KEYS:
                names.append(self.SERVICE_KEYS[service])
            names.extend({"flights": ["TRAVEL_M07_FLIGHTS", "TRAVEL_VARIFLIGHT_PROJECT"],
                          "travel-search": ["ANYSEARCH_AUTH_MODE"]}.get(service, []))
            for name in names:
                rows.append(dict(name=name, present=bool(self.get(name)), source=self.sources.get(name),
                                 enabled=self.enabled(service), service=service, conflict=service in self.conflicts))
        listed = {r["name"] for r in rows}
        for name, (present, source) in sorted(self.inventory.items()):
            if name not in listed:
                service = {"TRAVEL_DATA_DIR": "storage", "MAAS_API_KEY": "modelarts", "RADEON_API_KEY": "radeon",
                           "DASHSCOPE_API_KEY": "legacy-dashscope"}.get(name, "runtime" if name in self._values else "legacy")
                enabled = self.provider == service if name.endswith("_KEY") else (service == "storage" or name in self._values)
                rows.append(dict(name=name, present=present, source=source, enabled=enabled, service=service, conflict=False))
        return rows

    def get(self, name):
        return self._values.get(name, "").strip() or None

    def credential_values(self):
        return tuple(value for name in self._values
                     if name.endswith(("_KEY", "_TOKEN", "_SECRET", "_PASSWORD"))
                     and (value := self.get(name)))

    def flag(self, name):
        if self.get(name) is None:
            return name in self.DEMO_FLAGS and self.flag("TRAVEL_DEMO_DEFAULTS")
        raw = self._values[name].strip().casefold()
        if raw not in {"true", "false", "1", "0"}:
            raise ValueError(f"{name} must be true, false, 1 or 0")
        return raw in {"true", "1"}


def project_flight_key(project):
    from scripts.phase2.doctor import parse_config
    if key := parse_config(project / ".env")["values"].get("VARIFLIGHT_API_KEY"):
        return key, ".env"
    secure = project / ".phase2-local/variflight/api-key.txt"
    try:
        return secure.read_text(encoding="utf-8-sig").strip(), ".phase2-local/variflight/api-key.txt"
    except (OSError, UnicodeError):
        return None, None


def trusted_python_service(service, config, project):
    """Identify the program Python will actually run before supplying a credential."""
    import shutil
    import sys
    if not isinstance(config, dict) or not isinstance(config.get("command"), str):
        return None
    root = Path(project).resolve()
    args, env = config.get("args"), config.get("env", {})
    if not (isinstance(args, list) and all(isinstance(a, str) for a in args)
            and isinstance(env, dict) and all(isinstance(v, str) for v in env.values())
            and isinstance(config.get("cwd", "."), str)):
        return None
    cwd = (root / (config.get("cwd") or ".")).resolve()
    if cwd != root or any(name.upper().startswith("PYTHON") for name in (config.get("env") or {})):
        return None
    command = config["command"]
    executable = (root / command).resolve()
    trusted = {Path(sys.executable).resolve()}
    for name in ("python", "python3"):
        if path := shutil.which(name):
            trusted.add(Path(path).resolve())
        if command == name and path:
            executable = Path(path).resolve()
    for venv in (".venv", ".venv-flight"):
        trusted.update((root / venv / path).resolve() for path in ("Scripts/python.exe", "bin/python"))
    if executable not in trusted:
        return None
    args = list(config.get("args") or [])
    while args and args[0] in ("-u", "-B"):
        args.pop(0)
    if service == "flights" and args[:2] == ["-m", "backend.providers.variflight_mcp"]:
        return executable if (root / "backend/providers/variflight_mcp.py").is_file() else None
    script = {"travel-search": "travel_search_mcp.py", "flights": "backend/providers/variflight_mcp.py"}.get(service)
    if script and args and (root / args[0]).resolve() == (root / script).resolve() and (root / script).is_file():
        return executable
    return None
