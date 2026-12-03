"""Read-only AMap place search for chat and its existing Guiyang map workbench."""
import time

import httpx2

from backend.dispatch_budget import bounded_timeout, dispatch
from backend.map_sdk import AUTH_CODES, POI_PATH, admit_search, remember_places
from backend.tools.registry import MCPRegistryError, PROVIDER_TRACE


NAME = "search_map_places"
SERVICE = "amap-place"
DESCRIPTION = "在贵阳市的真实高德地图上按名称查找地点，返回地点名称、地址和可供游客选点的地图入口。"
TOOL = {"alias": NAME, "original_name": NAME, "service_id": SERVICE, "description": DESCRIPTION,
        "input_schema": {"type": "object", "required": ["query"], "additionalProperties": False,
                         "properties": {"query": {"type": "string", "minLength": 1, "maxLength": 64,
                                                  "description": "要查找的一处地点名称。"}}}}


async def search_places(key, query):
    query = query.strip()
    if not query:
        raise MCPRegistryError("invalid_arguments")
    params = {"keywords": query, "city": "贵阳", "citylimit": "true", "page": "1",
              "offset": "10", "extensions": "base"}
    if not admit_search(params):
        raise MCPRegistryError("rate_limit")
    attempt = {"service": SERVICE, "tool": NAME, "attempt": 1, "dispatched": False}
    started = time.monotonic()
    try:
        async with httpx2.AsyncClient(timeout=bounded_timeout(10), follow_redirects=False) as client:
            with dispatch("amap_place_http"):
                attempt["dispatched"] = True
                response = await client.get("https://restapi.amap.com/" + POI_PATH, params={**params, "key": key})
                attempt["http_status"] = response.status_code
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict) or str(payload.get("status")) != "1":
                    code = str(payload.get("infocode")) if isinstance(payload, dict) else None
                    raise MCPRegistryError("auth_failed" if code in AUTH_CODES else "provider_error")
                if not isinstance(payload.get("pois"), list):
                    raise MCPRegistryError("invalid_response")
                places = remember_places(payload)
                if payload["pois"] and not places:
                    raise MCPRegistryError("invalid_response")
        attempt.update(transport_status="returned", count=len(places))
        return {"query": query, "provider": "高德地图", "places": places}
    except MCPRegistryError as error:
        attempt.update(transport_status="error", error=error.code)
        raise
    except (httpx2.HTTPError, ValueError) as error:
        code = "timeout" if isinstance(error, httpx2.TimeoutException) else "provider_error"
        attempt.update(transport_status="error", error=code)
        raise MCPRegistryError(code) from None
    finally:
        attempt["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        if (log := PROVIDER_TRACE.get()) is not None and attempt["dispatched"]:
            log.append(attempt)


def chat_map_search(rows):
    """Keep each returned POI selectable when the model searched several names."""
    searches = [row["observed"] for row in rows if row.get("name") == NAME and row.get("status") == "PASS"]
    if not searches:
        return None
    places = {place["point_id"]: place for search in searches for place in search["places"]}
    return {"query": "、".join(dict.fromkeys(search["query"] for search in searches)),
            "places": list(places.values())}
