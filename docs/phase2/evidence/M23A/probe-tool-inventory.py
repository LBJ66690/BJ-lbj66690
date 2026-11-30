"""M23A 只读工具清单审计：正式应用 registry 的真实 tools/list 与允许范围核对。

不调用任何业务工具、不请求模型、不写正式数据；只做 MCP 握手与 tools/list。
用法：项目根目录执行 .venv-flight\\Scripts\\python.exe -B -X utf8 docs/phase2/evidence/M23A/probe-tool-inventory.py
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import time
from urllib.parse import urlsplit

from mcp.types import PaginatedRequestParams

ROOT = Path.cwd()
OUT = ROOT / "docs/phase2/evidence/M23A"
DATA = ROOT / ".phase2-local/m23/audit-db"
RAIL_ENTRY = Path(os.environ.get("TEMP", "")) / "ict-mcp-probe-b690650443bf4d6395e11204935de4e6/node_modules/12306-mcp/build/index.js"
DEMO_ENV = {
    "TRAVEL_M19_QUOTES": "1",
    "TRAVEL_M19_FOOD": "1",
    "TRAVEL_12306_MCP_ENTRY": str(RAIL_ENTRY),
}
SECRET_KEYS = {"env", "headers"}


def digest(data):
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def service_summary(config):
    if not isinstance(config, dict):
        return {"shape": type(config).__name__}
    summary = {}
    if "command" in config:
        summary["transport"] = "stdio"
        summary["command_basename"] = Path(str(config["command"])).name
        summary["args_count"] = len(config.get("args", []))
    if "url" in config:
        parsed = urlsplit(str(config["url"]))
        summary["transport"] = "http"
        summary["url"] = f"{parsed.scheme}://{parsed.hostname}{parsed.path}"
        summary["query_redacted"] = bool(parsed.query)
    for key in SECRET_KEYS:
        if key in config:
            value = config[key]
            summary[key] = sorted(value) if isinstance(value, dict) else "<redacted>"
    return summary


async def raw_list(registry, service):
    names = []
    pages = 0
    cursor = None
    seen = set()
    with anyio_fail_after(60):
        async with registry._session(service) as session:
            for _ in range(100):
                page = await session.list_tools(params=PaginatedRequestParams(cursor=cursor))
                pages += 1
                for item in page.tools:
                    schema = item.input_schema if isinstance(item.input_schema, dict) else {}
                    names.append({
                        "name": item.name,
                        "description": (item.description or "")[:200],
                        "input_schema_sha256": digest(schema),
                        "input_required": schema.get("required", []),
                        "input_properties": sorted(schema.get("properties", {})),
                        "has_output_schema": getattr(item, "output_schema", None) is not None,
                    })
                cursor = page.next_cursor
                if cursor is None:
                    break
                if cursor in seen:
                    raise RuntimeError("cursor_repeated")
                seen.add(cursor)
    return names, pages


def anyio_fail_after(seconds):
    import anyio
    return anyio.fail_after(seconds)


async def audit(mode):
    for key in ("TRAVEL_M19_QUOTES", "TRAVEL_M19_FOOD", "TRAVEL_12306_MCP_ENTRY"):
        os.environ.pop(key, None)
    if mode == "demo":
        os.environ.update(DEMO_ENV)
    from backend.agent_service import ChatService
    from backend.app import _open_application
    from backend.agent.context import context
    from backend.agent.knowledge import NAME as KB_NAME, PLACE_NAME as PLACE_TOOL
    from backend.agent.notice_verification import NAME as NOTICE_NAME
    from backend.agent.quotes import build_quote_tools
    from backend.skills.registry import load_registry

    data_dir = DATA / mode
    data_dir.mkdir(parents=True, exist_ok=True)
    application = _open_application(data_dir)
    started = time.monotonic()
    result = {
        "mode": mode,
        "scope": "read_only_discovery",
        "business_calls": 0,
        "model_calls": 0,
        "supplier_calls": 0,
        "environment_overrides": DEMO_ENV if mode == "demo" else {},
        "services": {},
    }
    async with ChatService(application.repository, ROOT, application) as chat:
        result["enabled_services"] = sorted(chat.registry.services)
        result["allowed"] = {name: sorted(names) for name, names in sorted(chat.registry.allowed.items())}
        result["configured"] = {name: service_summary(config)
                                for name, config in sorted(chat.registry.services.items())}
        for service in sorted(chat.registry.services):
            row = {"status": "NOT_RUN"}
            before = time.monotonic()
            try:
                raw, pages = await raw_list(chat.registry, service)
                row.update(status="PASS", pages=pages, raw_tools=raw)
            except Exception as error:  # noqa: BLE001 - audit records the failure
                row.update(status="BLOCKED", error=type(error).__name__,
                           reason=str(error)[:200])
            row["raw_elapsed_s"] = round(time.monotonic() - before, 3)

            before = time.monotonic()
            try:
                filtered = await chat.registry.discover(service)
                row["filtered_tools"] = sorted(tool["original_name"] for tool in filtered)
                row["filtered_status"] = "PASS"
            except Exception as error:  # noqa: BLE001
                row["filtered_status"] = "BLOCKED"
                row["filtered_error"] = getattr(error, "code", type(error).__name__)
            row["filtered_elapsed_s"] = round(time.monotonic() - before, 3)

            raw_names = {item["name"] for item in row.get("raw_tools", [])}
            allowed = set(chat.registry.allowed.get(service, set()))
            row["allowed"] = sorted(allowed)
            row["allowed_missing_from_raw"] = sorted(allowed - raw_names)
            row["unbound_extra_in_raw"] = sorted(raw_names - allowed)
            result["services"][service] = row

        before = time.monotonic()
        catalog = await chat.catalog()
        result["catalog_elapsed_s"] = round(time.monotonic() - before, 3)
        result["model_catalog_all"] = [
            {
                "service_id": entry["service_id"],
                "original_name": entry["original_name"],
                "alias": entry["alias"],
                "input_schema_sha256": digest(entry["input_schema"]),
                "has_provider_schema": "provider_schema" in entry,
            }
            for entry in sorted(catalog, key=lambda item: (item["service_id"], item["original_name"]))
        ]
        result["synthetic_tools"] = {
            "quote-catalog": sorted(tool["original_name"]
                                    for tool in build_quote_tools(
                                        catalog, food=os.environ.get("TRAVEL_M19_FOOD") == "1")),
            "guizhou-knowledge": sorted([KB_NAME, PLACE_TOOL]) if chat.knowledge is not None else [],
            "travel-evidence": [NOTICE_NAME],
        }

    skills = load_registry()
    result["skills"] = {
        "count": len(skills),
        "bound": sorted(key for key, row in skills.items() if row["binding_status"] == "bound"),
        "executable": sorted(key for key, row in skills.items() if row.get("executable")),
        "items": [
            {"id": key, "name": row["name"], "binding_status": row["binding_status"],
             "handler": row["handler"], "entrypoint": row["entrypoint"],
             "due_module": row["due_module"], "content_hash": row["content_hash"]}
            for key, row in skills.items()
        ],
    }
    sample_contexts = {}
    for question in ("帮我安排贵阳三天行程", "黄果树门票多少钱", "明天贵阳天气"):
        _, prompt_hash, skill_ids = context(question, ())
        sample_contexts[question] = {"prompt_sha256": prompt_hash,
                                     "skill_ids_count": len(skill_ids),
                                     "skill_ids": skill_ids}
    result["skill_index_in_prompt"] = sample_contexts
    result["elapsed_s"] = round(time.monotonic() - started, 3)
    result["counts"] = {
        "enabled_services": len(result["enabled_services"]),
        "allowed_pairs": sum(len(names) for names in result["allowed"].values()),
        "raw_tools": sum(len(row.get("raw_tools", [])) for row in result["services"].values()),
        "filtered_tools": sum(len(row.get("filtered_tools", [])) for row in result["services"].values()),
        "model_catalog_entries": len(result["model_catalog_all"]),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"tool-inventory-{mode}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(mode, json.dumps(result["counts"], ensure_ascii=False),
          {name: (row["status"], len(row.get("raw_tools", [])), row["unbound_extra_in_raw"])
           for name, row in result["services"].items()})
    return result


async def main():
    await audit("default")
    await audit("demo")


asyncio.run(main())
