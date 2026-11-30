import argparse
import base64
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sqlite3
import subprocess
import sys

from backend.skills.registry import RegistryError, SKILL_IDS, load_registry

ROOT = Path(__file__).resolve().parents[2]
BASELINE_COMMIT = "346660dfac8e48796493121f43ae9ec463d6420a"
RADEON_ADAPTER_MODEL = "Radeon"
REQUIRED_FIELDS = ("MAAS_API_KEY", "TRAVEL_DATA_DIR")
PATH_FIELDS = {
    "TRAVEL_DATA_DIR": ("directory", None),
    "TRAVEL_M07_WEATHER_ENTRY": ("file", ("dist", "index.js")),
    "TRAVEL_M07_RAIL_ENTRY": ("file", ("build", "index.js")),
    "TRAVEL_M07_OSM_ENTRY": ("file", ("dist", "index.js")),
    "TRAVEL_M07_FLI": ("command", None),
    "TRAVEL_M08_OSM_ENTRY": ("file", ("osm-mcp", "dist", "index.js")),
    "TRAVEL_M11_PDF_BROWSER": ("file", None),
}
KNOWN_FIELDS = frozenset({
    "MAAS_API_KEY", "RADEON_API_KEY", "TRAVEL_MODEL_PROVIDER",
    "TRAVEL_MODEL_REASONING_EFFORT", "TRAVEL_DATA_DIR", "TRAVEL_M07_NETWORK",
    "TRAVEL_M07_WEATHER_ENTRY", "TRAVEL_M07_RAIL_ENTRY",
    "TRAVEL_M07_OSM_ENTRY", "TRAVEL_M07_FLIGHTS", "TRAVEL_M07_FLI",
    "TRAVEL_M08_NETWORK", "TRAVEL_M08_AMAP", "AMAP_KEY",
    "TRAVEL_M08_HOTEL", "ROLLINGGO_HOTEL_API_KEY", "TRAVEL_M08_FOOD",
    "TRAVEL_M08_OSM_ENTRY", "ANYSEARCH_API_KEY", "ANYSEARCH_AUTH_MODE",
    "EXA_API_KEY", "TRAVEL_M10_NETWORK", "TRAVEL_M10_NOTICES",
    "TRAVEL_M10_HOTEL", "TRAVEL_M10_AUTO_OPEN", "TRAVEL_M11_PDF_BROWSER",
})
REQUIREMENT_FILES = ("requirements-flight.txt", "requirements-search.txt")
LOCK_FILE = "requirements-lock-windows-py313.json"
SOURCE_FILES = (
    "travel_agent.py", "travel_radeon.py", "travel_state_app.py", "travel_state.py",
    "travel_guidebook.py", "travel_transport_live.py", "travel_candidates_live.py",
    "contracts/travel_agent/v1/state.sql", ".env.example",
    "docs/phase2/baseline.json", "docs/phase2/path_map.json",
)
MCP_SERVICES = ("flights", "travel-search", "parallel-search")
BROWSER_VERSION_SCRIPT = (
    "$ErrorActionPreference=\"Stop\";$ProgressPreference=\"SilentlyContinue\";$paths=ConvertFrom-Json -InputObject $env:DOCTOR_BROWSER_PATHS_JSON;"
    "$results = for ($i = 0; $i -lt $paths.Count; $i++) {"
    "$info = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($paths[$i]);"
    "[PSCustomObject]@{index=$i;version=$info.FileVersion}"
    "};ConvertTo-Json -Compress -InputObject @($results)"
)


def add_issue(report, code, item, impact):
    report["blockers"].append({"code": code, "item": item, "impact": impact})


def parse_config(path):
    result = {"present": path.is_file(), "values": {}, "invalid_lines": [], "readable": True}
    if not result["present"]:
        return result
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        result["readable"] = False
        return result
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)", line)
        if match is None:
            result["invalid_lines"].append(number)
            continue
        name, value = match.groups()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        result["values"].setdefault(name, value.strip())
    return result


def unsafe_local_path(raw):
    normalized = raw.replace("/", "\\")
    return "\0" in raw or normalized.startswith(("\\\\", "\\??\\", "\\?\\", "\\.\\"))


def configured_path(raw, base):
    if unsafe_local_path(raw):
        return None
    path = Path(raw)
    return path if path.is_absolute() else base / path


def path_binding(name, raw, base):
    kind, suffix = PATH_FIELDS[name]
    path = configured_path(raw, base)
    bound = False
    if path is not None:
        if kind == "directory":
            bound = path.is_dir()
        elif kind == "file":
            bound = path.is_file() and (suffix is None or path.parts[-len(suffix):] == suffix)
        else:
            bound = path.name.lower() in {"fli-mcp", "fli-mcp.exe"} and (
                shutil.which(raw) is not None or path.is_file()
            )
    result = {
        "configured": True,
        "kind": kind,
        "bound": bound,
        "expected_suffix": list(suffix) if suffix else None,
    }
    if kind == "directory":
        result["writable"] = os.access(path, os.W_OK) if bound else None
    return result


def check_config(report, path, explicit):
    if unsafe_local_path(str(path)):
        section = {
            "source": "explicit_file" if explicit else "default_file",
            "file_present": False,
            "readable": True,
            "environment_values_read": False,
            "invalid_lines": [],
            "required_fields": list(REQUIRED_FIELDS),
            "fields": {
                name: {"configured": False, "source": "missing"}
                for name in sorted(KNOWN_FIELDS)
            },
            "path_bindings": {
                name: {
                    "configured": False, "kind": PATH_FIELDS[name][0], "bound": None,
                    "expected_suffix": list(PATH_FIELDS[name][1]) if PATH_FIELDS[name][1] else None,
                }
                for name in PATH_FIELDS
            },
        }
        add_issue(report, "config.path_unsafe", "config", "配置路径不安全，未访问该路径")
        return section, {}, report["root"]
    parsed = parse_config(path)
    values = parsed["values"]
    provider = values.get("TRAVEL_MODEL_PROVIDER") or "modelarts"
    required_fields = ("RADEON_API_KEY", "TRAVEL_DATA_DIR") if provider == "radeon" else REQUIRED_FIELDS
    base = path.parent if explicit else report["root"]
    fields = {
        name: {"configured": bool(values.get(name)), "source": "file" if name in values else "missing"}
        for name in sorted(KNOWN_FIELDS)
    }
    section = {
        "source": "explicit_file" if explicit else "default_file",
        "file_present": parsed["present"],
        "readable": parsed["readable"],
        "environment_values_read": False,
        "invalid_lines": parsed["invalid_lines"],
        "required_fields": list(required_fields),
        "fields": fields,
        "path_bindings": {},
    }
    if not parsed["present"]:
        add_issue(report, "config.file_missing", "config", "指定配置文件不存在或不是普通文件")
    elif not parsed["readable"]:
        add_issue(report, "config.unreadable", "config", "配置文件无法按 UTF-8 读取")
    for number in parsed["invalid_lines"]:
        add_issue(report, "config.invalid_line", f"line_{number}", "配置行无法解析；未输出该行内容")
    if provider not in {"modelarts", "radeon"}:
        add_issue(report, "config.invalid_model_provider", "TRAVEL_MODEL_PROVIDER", "模型供应商配置不受支持")
    for name in required_fields:
        if not values.get(name):
            add_issue(report, "config.missing_field", name, "必要配置字段未设置")
    for name in PATH_FIELDS:
        if not values.get(name):
            section["path_bindings"][name] = {
                "configured": False, "kind": PATH_FIELDS[name][0], "bound": None,
                "expected_suffix": list(PATH_FIELDS[name][1]) if PATH_FIELDS[name][1] else None,
            }
            continue
        binding = path_binding(name, values[name], base)
        section["path_bindings"][name] = binding
        if not binding["bound"]:
            add_issue(report, "config.path_unbound", name, "配置路径不存在、类型错误或不符合现有源码约定")
        elif binding.get("writable") is False:
            add_issue(report, "config.path_not_writable", name, "数据目录当前不可写")
    feature_requirements = []
    if values.get("TRAVEL_M07_NETWORK") == "1":
        feature_requirements.extend((
            "TRAVEL_M07_WEATHER_ENTRY", "TRAVEL_M07_RAIL_ENTRY", "TRAVEL_M07_OSM_ENTRY",
        ))
    if values.get("TRAVEL_M08_AMAP") == "1":
        feature_requirements.append("AMAP_KEY")
    if values.get("TRAVEL_M08_HOTEL") == "1":
        feature_requirements.append("ROLLINGGO_HOTEL_API_KEY")
    if values.get("TRAVEL_M08_FOOD") == "1":
        feature_requirements.append("TRAVEL_M08_OSM_ENTRY")
    if values.get("TRAVEL_M10_NETWORK") == "1":
        feature_requirements.append("TRAVEL_M07_WEATHER_ENTRY")
    if values.get("TRAVEL_M10_HOTEL") == "1":
        feature_requirements.append("ROLLINGGO_HOTEL_API_KEY")
    if values.get("ANYSEARCH_AUTH_MODE", "").casefold() == "key":
        feature_requirements.append("ANYSEARCH_API_KEY")
    for name in sorted(set(feature_requirements)):
        if not values.get(name):
            add_issue(report, "config.missing_feature_field", name, "已启用功能缺少必要配置")
    return section, values, base


def version_from(output):
    match = re.search(r"(?<!\d)(\d+(?:\.\d+){1,3})(?!\d)", output)
    return match.group(1) if match else None


def run_version(command, args, label):
    try:
        completed = subprocess.run(
            [command, *args], stdin=subprocess.DEVNULL, capture_output=True,
            text=True, errors="replace", timeout=6, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return {"detected": True, "installed": False, "version": None,
                "command": label, "exit_code": None}
    output = completed.stdout + "\n" + completed.stderr
    return {
        "detected": True, "installed": completed.returncode == 0,
        "version": version_from(output) if completed.returncode == 0 else None,
        "command": label, "exit_code": completed.returncode,
    }


def executable_probe(names, label):
    executable = None
    for name in names:
        executable = shutil.which(name)
        if executable:
            break
    if executable is None:
        return {"detected": False, "installed": False, "version": None,
                "command": label, "exit_code": None}
    return run_version(executable, ["--version"], label)


def browser_probe():
    result = {
        "detected": False, "installed": False, "version": None,
        "command": "fixed PowerShell FileVersionInfo", "exit_code": None,
        "chrome": {"detected": False, "installed": False, "version": None},
        "edge": {"detected": False, "installed": False, "version": None},
    }
    if sys.platform != "win32":
        return result
    roots = []
    for name in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
        raw = os.environ.get(name)
        if raw and not unsafe_local_path(raw) and Path(raw).is_absolute() and raw not in roots:
            roots.append(raw)
    existing = []
    owners = []
    seen = set()
    for name, relative in (
        ("chrome", "Google/Chrome/Application/chrome.exe"),
        ("edge", "Microsoft/Edge/Application/msedge.exe"),
    ):
        for raw in roots:
            candidate = Path(raw) / relative
            if candidate in seen:
                continue
            seen.add(candidate)
            try:
                present = candidate.is_file()
            except (OSError, ValueError):
                present = False
            if present:
                existing.append(str(candidate))
                owners.append(name)
                result[name]["detected"] = True
                result[name]["installed"] = True
    if existing:
        system_root = os.environ.get("SystemRoot", r"C:\Windows")
        if unsafe_local_path(system_root) or not Path(system_root).is_absolute():
            system_root = r"C:\Windows"
        powershell = Path(system_root) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        child_env = os.environ.copy()
        child_env["DOCTOR_BROWSER_PATHS_JSON"] = json.dumps(existing)
        encoded_script = base64.b64encode(
            BROWSER_VERSION_SCRIPT.encode("utf-16-le")
        ).decode("ascii")
        try:
            completed = subprocess.run(
                [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive",
                 "-EncodedCommand", encoded_script],
                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                errors="replace", timeout=6, check=False, env=child_env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError):
            pass
        else:
            result["exit_code"] = completed.returncode
            if completed.returncode == 0:
                try:
                    payload = json.loads(completed.stdout)
                except json.JSONDecodeError:
                    payload = []
                if isinstance(payload, dict):
                    payload = [payload]
                if isinstance(payload, list):
                    for item in payload:
                        if not isinstance(item, dict):
                            continue
                        index = item.get("index")
                        version = item.get("version")
                        if (isinstance(index, int) and 0 <= index < len(owners)
                                and isinstance(version, str) and version):
                            name = owners[index]
                            if result[name]["version"] is None:
                                result[name]["version"] = version
    result["detected"] = any(result[name]["detected"] for name in ("chrome", "edge"))
    result["installed"] = any(result[name]["installed"] for name in ("chrome", "edge"))
    result["version"] = next(
        (result[name]["version"] for name in ("chrome", "edge") if result[name]["version"]),
        None,
    )
    return result


def check_programs(report, config, values, base):
    configured_browser = config["path_bindings"]["TRAVEL_M11_PDF_BROWSER"]
    browser_path_bound = configured_browser["configured"] and configured_browser["bound"]
    programs = {
        "python": {
            "detected": True, "installed": True, "version": platform.python_version(),
            "implementation": platform.python_implementation(), "command": "current interpreter",
            "exit_code": 0,
        },
        "sqlite": {
            "detected": True, "installed": True, "version": sqlite3.sqlite_version,
            "command": "sqlite3.sqlite_version", "exit_code": 0,
        },
        "node": executable_probe(("node",), "node --version"),
        "browser": browser_probe(),
        "git": executable_probe(("git",), "git --version"),
    }
    programs["browser"]["configured_path_bound"] = browser_path_bound
    for name in ("node", "browser", "git"):
        probe = programs[name]
        if not probe["detected"]:
            impact = "已知安装位置未找到 Chrome 或 Edge" if name == "browser" else "PATH 中未找到必要程序"
            add_issue(report, "program.missing", name, impact)
        elif not probe["installed"]:
            add_issue(report, "program.unusable", name, "程序版本检查失败")
        elif name == "browser" and not probe["version"]:
            add_issue(report, "program.browser_probe_failed", name,
                      "已安装 Chrome 或 Edge，但未采集到浏览器版本")
    return programs


def canonical_name(name):
    return re.sub(r"[-_.]+", "-", name).casefold()


def check_dependencies(report, root):
    declarations = {}
    declaration_presence = {}
    for filename in REQUIREMENT_FILES:
        path = root / filename
        declaration_presence[filename] = path.is_file()
        if not path.is_file():
            add_issue(report, "dependencies.declaration_missing", filename, "依赖声明文件缺失")
            continue
        try:
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeError):
            add_issue(report, "dependencies.declaration_unreadable", filename, "依赖声明无法读取")
            continue
        for raw in lines:
            match = re.match(r"\s*([A-Za-z0-9_.-]+)", raw)
            if match:
                declarations[canonical_name(match.group(1))] = filename
    lock_path = root / LOCK_FILE
    lock = None
    if not lock_path.is_file():
        add_issue(report, "dependencies.lock_missing", LOCK_FILE, "依赖锁文件缺失")
    else:
        try:
            candidate = json.loads(lock_path.read_text(encoding="utf-8-sig"))
            if isinstance(candidate, dict) and isinstance(candidate.get("packages"), dict):
                lock = candidate
            else:
                add_issue(report, "dependencies.lock_invalid", LOCK_FILE, "锁文件缺少 packages 对象")
        except (OSError, UnicodeError, json.JSONDecodeError):
            add_issue(report, "dependencies.lock_invalid", LOCK_FILE, "锁文件无法解析")
    locked = lock.get("packages", {}) if lock else {}
    packages = []
    names = set(declarations) | {canonical_name(name) for name in locked}
    locked_by_name = {canonical_name(name): version for name, version in locked.items()}
    for name in sorted(names):
        declared = name in declarations
        locked_version = locked_by_name.get(name)
        try:
            installed_version = metadata.version(name)
        except (metadata.PackageNotFoundError, OSError, ValueError):
            installed_version = None
        if locked_version is None:
            status = "FAIL"
            add_issue(report, "dependencies.not_locked", name, "已声明依赖未进入锁文件")
        elif installed_version is None:
            status = "FAIL"
            add_issue(report, "dependencies.not_installed", name, "锁内依赖未安装于当前解释器")
        elif installed_version != locked_version:
            status = "FAIL"
            add_issue(report, "dependencies.version_mismatch", name, "已安装版本与锁文件不一致")
        else:
            status = "PASS"
        packages.append({
            "name": name, "declared": declared,
            "declaration_file": declarations.get(name),
            "locked": locked_version is not None, "locked_version": locked_version,
            "installed": installed_version is not None, "installed_version": installed_version,
            "status": status,
        })
    if lock:
        if lock.get("python") != platform.python_version():
            add_issue(report, "dependencies.lock_python_mismatch", LOCK_FILE, "当前 Python 与锁文件目标版本不同")
        if lock.get("platform") != sys.platform:
            add_issue(report, "dependencies.lock_platform_mismatch", LOCK_FILE, "当前平台与锁文件目标平台不同")
    return {
        "declaration_files": declaration_presence,
        "lock_file": LOCK_FILE,
        "lock_present": lock is not None,
        "lock_target_python": lock.get("python") if lock else None,
        "lock_target_platform": lock.get("platform") if lock else None,
        "packages": packages,
    }


def git_repository(report, root, git_probe):
    result = {
        "metadata_present": (root / ".git").exists(),
        "authorized_reference_commit": BASELINE_COMMIT,
        "commit": None,
        "branch": None,
        "uncommitted_changes": None,
        "tracked_changes": None,
        "untracked_changes": None,
        "commands": [],
    }
    if not result["metadata_present"]:
        add_issue(report, "git.metadata_missing", ".git", "无法核实当前 commit 和未提交变更")
        return result
    if not git_probe["installed"]:
        add_issue(report, "git.repository_unreadable", ".git", "Git 不可用，无法读取仓库状态")
        return result
    for args, label in (
        (("rev-parse", "HEAD"), "git rev-parse HEAD"),
        (("symbolic-ref", "--short", "HEAD"), "git symbolic-ref --short HEAD"),
        (("status", "--porcelain", "--untracked-files=normal"), "git status --porcelain"),
    ):
        try:
            completed = subprocess.run(
                [shutil.which("git") or "git", *args], cwd=root, stdin=subprocess.DEVNULL,
                capture_output=True, text=True, errors="replace", timeout=8, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError):
            result["commands"].append({"command": label, "exit_code": None})
            add_issue(report, "git.repository_unreadable", label, "本地 Git 命令执行失败")
            continue
        result["commands"].append({"command": label, "exit_code": completed.returncode})
        if completed.returncode != 0:
            if args[0] != "symbolic-ref":
                add_issue(report, "git.repository_unreadable", label, "本地 Git 命令返回非零")
        elif args[0] == "rev-parse":
            commit = completed.stdout.strip()
            if re.fullmatch(r"[0-9a-fA-F]{40}", commit):
                result["commit"] = commit.casefold()
            else:
                add_issue(report, "git.invalid_commit", label, "Git 未返回有效 commit")
        elif args[0] == "symbolic-ref":
            result["branch"] = completed.stdout.strip() or None
        else:
            lines = [line for line in completed.stdout.splitlines() if line.strip()]
            result["uncommitted_changes"] = bool(lines)
            result["untracked_changes"] = any(line.startswith("??") for line in lines)
            result["tracked_changes"] = any(not line.startswith("??") for line in lines)
    return result


def looks_like_path(value):
    if unsafe_local_path(value):
        return True
    return (
        Path(value).is_absolute() or value.startswith((".", "~"))
        or "/" in value or "\\" in value
        or value.casefold().endswith((".py", ".js", ".exe"))
    )


def check_mcp(report, root):
    path = root / ".mcp.json"
    declarations = {}
    valid = False
    if not path.is_file():
        add_issue(report, "mcp.declaration_missing", ".mcp.json", "MCP 声明文件缺失")
    else:
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(payload, dict):
                add_issue(report, "mcp.declaration_invalid", ".mcp.json", "MCP 声明顶层不是对象")
            else:
                servers = payload.get("mcpServers")
                if isinstance(servers, dict):
                    declarations = servers
                    valid = True
                else:
                    add_issue(report, "mcp.declaration_invalid", ".mcp.json", "mcpServers 不是对象")
        except (OSError, UnicodeError, json.JSONDecodeError):
            add_issue(report, "mcp.declaration_invalid", ".mcp.json", "MCP 声明无法解析")
    services = []
    for name in MCP_SERVICES:
        spec = declarations.get(name)
        declared = isinstance(spec, dict)
        service = {
            "name": name, "declared": declared, "installed": None,
            "installation_status": "NOT_RUN", "discovery_status": "NOT_RUN",
            "handshake_status": "NOT_RUN", "business_status": "NOT_RUN",
            "transport": None, "command_available": None, "path_arguments": None,
            "statically_bound": False,
        }
        if not declared:
            add_issue(report, "mcp.service_undeclared", name, "预期 MCP 服务未声明")
            services.append(service)
            continue
        url = spec.get("url") or spec.get("serverUrl")
        command = spec.get("command")
        if isinstance(url, str) and url:
            service["transport"] = "http"
            service["statically_bound"] = True
        elif isinstance(command, str) and command:
            service["transport"] = "stdio"
            available = False
            if not unsafe_local_path(command):
                command_path = Path(command)
                available = shutil.which(command) is not None or command_path.is_file()
            service["command_available"] = available
            args = spec.get("args", [])
            path_args = [arg for arg in args if isinstance(arg, str) and looks_like_path(arg)] if isinstance(args, list) else []
            path_results = []
            for raw in path_args:
                candidate = configured_path(raw, root)
                path_results.append(candidate is not None and candidate.is_file())
            service["path_arguments"] = {
                "declared": len(path_args), "existing": sum(path_results),
                "all_exist": all(path_results),
            }
            service["statically_bound"] = available and all(path_results)
            if not available:
                add_issue(report, "mcp.command_missing", name, "stdio 命令未找到或本地路径不安全")
            if not all(path_results):
                add_issue(report, "mcp.path_unbound", name, "stdio 路径参数未绑定到现有文件")
        else:
            service["transport"] = "unknown"
            add_issue(report, "mcp.transport_unbound", name, "声明缺少可用 stdio 命令或远程端点")
        services.append(service)
    return {
        "declaration_file_present": path.is_file(),
        "declaration_valid": valid,
        "additional_declaration_count": len(set(declarations) - set(MCP_SERVICES)),
        "services": services,
        "network_probes": 0,
    }


def check_sources(report, root):
    files = {name: (root / name).is_file() for name in SOURCE_FILES}
    for name, present in files.items():
        if not present:
            add_issue(report, "source.missing", name, "基线所需源码或交付文件缺失")
    return {
        "required_files": files,
        "samples_1124": {
            "present": (root.parent / "samples-1124").exists(),
            "required_runtime_dependency": False,
            "access": "read_only",
            "write_probe": "NOT_RUN",
        },
    }


def check_skills(report, root):
    section = {
        "manifest": "skills/manifest.json",
        "scope": "M15A_registration_only",
        "registration_status": "NOT_RUN",
        "current_gate_ready": False,
        "phase2_complete": False,
        "phase2_acceptance_status": "NOT_RUN",
        "expected_count": len(SKILL_IDS),
        "registered_count": 0,
        "bound_count": 0,
        "pending_count": 0,
        "pending_skill_ids": [],
        "items": [],
    }
    try:
        registry = load_registry(root)
    except RegistryError as exc:
        section["registration_status"] = "FAIL"
        section["error"] = exc.as_dict()
        add_issue(report, exc.code, exc.item, str(exc))
        return section
    items = []
    for skill_id in SKILL_IDS:
        entry = registry[skill_id]
        items.append({
            "id": skill_id,
            "name": entry["name"],
            "due_module": entry["due_module"],
            "required_for_phase2": entry["required_for_phase2"],
            "status": entry["status"],
            "binding_status": entry["binding_status"],
            "handler": entry["handler"],
            "doc": entry["doc"],
            "input_schema": Path(entry["input_schema_path"]).relative_to(root).as_posix(),
            "output_schema": Path(entry["output_schema_path"]).relative_to(root).as_posix(),
            "content_hash": entry["content_hash"],
            "test_ids": entry["test_ids"],
        })
    pending = [skill_id for skill_id in SKILL_IDS if registry[skill_id]["status"] == "pending"]
    section.update({
        "registration_status": "PASS",
        "current_gate_ready": True,
        "registered_count": len(registry),
        "bound_count": sum(registry[skill_id]["binding_status"] == "bound" for skill_id in SKILL_IDS),
        "pending_count": len(pending),
        "pending_skill_ids": pending,
        "items": items,
    })
    return section


def build_report(config_path=None, root=ROOT):
    root = Path(root).resolve()
    explicit = config_path is not None
    path = Path(config_path) if explicit else root / ".env"
    report = {
        "schema_version": "1.0", "gate": "M13A", "root": root,
        "radeon_adapter_model": RADEON_ADAPTER_MODEL,
        "ready": False, "ready_scope": "local_static_configuration_only",
        "status": "FAIL", "acceptance_status": "NOT_RUN",
        "service": {
            "registration_status": "NOT_RUN", "live_status": "NOT_RUN",
            "ready_status": "NOT_RUN", "external_verified": False,
        },
        "blockers": [],
    }
    config, values, base = check_config(report, path, explicit)
    report["config"] = config
    report["programs"] = check_programs(report, config, values, base)
    report["dependencies"] = check_dependencies(report, root)
    report["git"] = git_repository(report, root, report["programs"]["git"])
    report["mcp"] = check_mcp(report, root)
    report["sources"] = check_sources(report, root)
    report["skills"] = check_skills(report, root)
    report["calls"] = {"network": 0, "model": 0, "supplier": 0, "mcp_handshake": 0}
    report["ready"] = not report["blockers"]
    report["status"] = "PASS" if report["ready"] else "FAIL"
    return report


def public_report(report):
    result = dict(report)
    result.pop("root", None)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -B -m scripts.phase2.doctor")
    parser.add_argument("--config", type=Path)
    args = parser.parse_args(argv)
    try:
        report = build_report(args.config)
        ready = report["ready"]
        output = public_report(report)
    except Exception:
        ready = False
        output = {
            "schema_version": "1.0", "gate": "M13A", "ready": False,
            "ready_scope": "local_static_configuration_only", "status": "FAIL",
            "acceptance_status": "NOT_RUN",
            "blockers": [{"code": "doctor.internal_error", "item": "doctor",
                          "impact": "静态检查未完成；异常详情已抑制以避免泄露配置值"}],
        }
    json.dump(output, sys.stdout, ensure_ascii=False, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
