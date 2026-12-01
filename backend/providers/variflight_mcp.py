"""Read-only VariFlight Aviation MCP bridge for the project's flight tools."""
import ast
from datetime import date, datetime
import json
import math
import os
from pathlib import Path
import re
from typing import Annotated
from zoneinfo import ZoneInfo

from flights_mcp.airports import PlaceError, pick_place, resolve_airports as airport_lookup
from flights_mcp.models import ResolveAirportsResult
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field


URL = "https://ai.variflight.com/servers/aviation/mcp"
ROOT = Path(__file__).resolve().parents[2]
BEIJING = ZoneInfo("Asia/Shanghai")
CITY_CODES = {"PEK": "BJS", "PKX": "BJS", "PVG": "SHA", "TFU": "CTU"}
CABINS = {"economy": "Y", "premium_economy": "W", "business": "C", "first": "F"}
FARE_TOOL = "getFlightPriceByCities"
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=True)
mcp = MCPServer("VariFlight flight search")


def configured_key():
    if key := os.getenv("VARIFLIGHT_API_KEY", "").strip():
        return key
    from backend.config import project_flight_key
    project = Path(os.getenv("TRAVEL_VARIFLIGHT_PROJECT") or ROOT)
    return project_flight_key(project)[0] or ""


def provider_payload(result, label):
    data = result.structured_content
    if result.is_error:
        code = data.get("code") if isinstance(data, dict) else None
        raise ValueError({"401": "auth_failed", "403": "forbidden"}.get(str(code), "business_failed"))
    if data is None:
        texts = [item.text for item in result.content if item.type == "text"]
        if len(texts) != 1:
            raise ValueError("invalid_response")
        prefix, sep, payload = texts[0].partition(": ")
        if not sep or prefix != label or len(payload) > 1_000_000:
            raise ValueError("invalid_response")
        # Aviation returns a text block containing a Python dictionary representation.
        data = ast.literal_eval(payload)
    if isinstance(data, dict) and str(data.get("code")) in {"401", "403"}:
        raise ValueError("auth_failed" if str(data["code"]) == "401" else "forbidden")
    if not isinstance(data, dict) or data.get("code") not in (200, "200"):
        raise ValueError("provider_error")
    return data.get("data")


def fare_rows(result):
    rows = provider_payload(result, "Flight prices")
    if isinstance(rows, list) and all(isinstance(row, dict) for row in rows):
        return rows
    if isinstance(rows, dict) and rows.get("error") == "暂无数据":
        return []
    raise ValueError("invalid_response")


async def provider_call(url, tool, arguments):
    key = configured_key()
    if not key:
        raise RuntimeError("credential_missing")
    async with httpx2.AsyncClient(headers={"X-API-Key": key}, timeout=32,
                                  trust_env=False, follow_redirects=False) as http:
        async with streamable_http_client(url, http_client=http) as channel:
            async with ClientSession(*channel[:2]) as session:
                await session.initialize()
                return await session.call_tool(tool, arguments)


async def read_fares(origin, destination, day):
    response = await provider_call(URL, FARE_TOOL, {
        "dep_city": CITY_CODES.get(origin, origin), "arr_city": CITY_CODES.get(destination, destination),
        "dep_date": day,
    })
    return fare_rows(response)


@mcp.tool(name="searchTrainTickets", annotations=READ_ONLY)
async def tripmatch_tickets(from_city: Annotated[str, Field(min_length=1, max_length=60)],
                           to_city: Annotated[str, Field(min_length=1, max_length=60)], date: str) -> dict:
    """飞常准 Tripmatch 指定日期直达列车，只读查询。"""
    datetime.strptime(date, "%Y-%m-%d")
    try:
        response = await provider_call("https://ai.variflight.com/servers/tripmatch/mcp", "searchTrainTickets",
                                       {"from_city": from_city, "to_city": to_city, "date": date})
        payload = provider_payload(response, "Train tickets")
        if not isinstance(payload, dict) or str(payload.get("code")) != "0":
            raise ValueError("business_failed")
        rows = payload.get("data")
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("invalid_response")
        return {"trains": rows}
    except Exception as error:
        raise RuntimeError(json.dumps({"code": flight_error_code(error)})) from None


def flight_options(rows, start, end, day, cabin, maximum):
    options = {}
    missing_price = False
    for row in rows:
        dep = row.get("flightdepcode")
        arr = row.get("flightarrcode")
        if not all(isinstance(v, str) and re.fullmatch(r"[A-Z]{3}", v) for v in (dep, arr)):
            continue
        if start.iata != (row.get("depcitycode") if start.kind == "metro" else dep):
            continue
        if end.iata != (row.get("arrcitycode") if end.kind == "metro" else arr):
            continue
        if row.get("depdate") != day or row.get("stopflag") not in (0, "0"):
            continue
        number = row.get("flightno")
        if not isinstance(number, str) or not re.fullmatch(r"[A-Z0-9]{2,12}", number):
            continue
        try:
            depart = datetime.fromtimestamp(row["flightdeptimeplandate"], BEIJING)
            arrive = datetime.fromtimestamp(row["flightarrtimeplandate"], BEIJING)
        except (KeyError, ValueError, OverflowError, OSError, TypeError):
            continue
        if depart.date().isoformat() != day or arrive <= depart:
            continue
        cabins = row.get("cabins")
        if not isinstance(cabins, list):
            missing_price = True
            continue
        prices = [c["price"] for c in cabins
                  if isinstance(c, dict) and c.get("cabinclass") == CABINS[cabin]
                  and type(c.get("price")) in (int, float) and math.isfinite(c["price"]) and c["price"] > 0]
        if not prices:
            if not cabins or any(isinstance(c, dict) and c.get("cabinclass") == CABINS[cabin] for c in cabins):
                missing_price = True
            continue
        price = min(prices)
        identity = (number, dep, arr, depart)
        if identity in options and options[identity]["price"] <= price:
            continue
        options[identity] = {
            "price": price, "currency": "CNY", "cabin": cabin, "flight_numbers": [number],
            "legs": [{
                "origin": dep, "destination": arr, "depart_local": depart.isoformat(),
                "arrive_local": arrive.isoformat(), "flight_number": number,
            }],
        }
    if missing_price and not options:
        raise ValueError(json.dumps({"code": "unpriced"}))
    return sorted(options.values(), key=lambda row: (row["price"], row["legs"][0]["depart_local"]))[:maximum]


def flight_error_code(error):
    # AnyIO wraps stream failures in task groups. Expose only a stable category.
    if isinstance(error, BaseExceptionGroup):
        codes = [flight_error_code(child) for child in error.exceptions]
        return next((code for code in codes if code != "business_failed"), "business_failed")
    if isinstance(error, (TimeoutError, httpx2.TimeoutException)):
        return "timeout"
    if isinstance(error, httpx2.HTTPStatusError):
        if error.response.status_code in (401, 403):
            return "auth_failed" if error.response.status_code == 401 else "forbidden"
        return "upstream" if error.response.status_code >= 500 else "business_failed"
    if isinstance(error, (ConnectionError, httpx2.TransportError)):
        return "upstream"
    return str(error) if str(error) in {"auth_failed", "forbidden", "credential_missing", "invalid_response"} else "business_failed"


@mcp.tool(annotations=READ_ONLY)
async def search_flights(
    origin: Annotated[str, Field(min_length=1, max_length=120)],
    destination: Annotated[str, Field(min_length=1, max_length=120)],
    depart_date: Annotated[str, Field(description="Single departure date YYYY-MM-DD.")],
    adults: Annotated[int, Field(ge=1, le=9)] = 1,
    cabin: str = "economy",
    currency: str = "CNY",
    max_results: Annotated[int, Field(ge=1, le=12)] = 3,
    nonstop: bool = True,
) -> dict:
    """Query direct mainland China flight fares. Prices are per traveler, before fees."""
    if date.fromisoformat(depart_date).isoformat() != depart_date or cabin not in CABINS or currency != "CNY":
        raise ValueError("Requires a single YYYY-MM-DD departure, supported cabin and CNY")
    try:
        start, end = pick_place(origin), pick_place(destination)
    except PlaceError:
        raise ValueError("Unknown or ambiguous airport") from None
    if start.country != "CN" or end.country != "CN" or start.iata == end.iata:
        raise ValueError("Requires two distinct mainland China endpoints")
    try:
        rows = await read_fares(start.iata, end.iata, depart_date)
    except Exception as error:
        raise RuntimeError(json.dumps({"code": flight_error_code(error)})) from None
    flights = flight_options(rows, start, end, depart_date, cabin, max_results)
    return {
        "origin": start.iata, "destination": end.iata, "currency": currency, "depart_date": depart_date,
        "requested_adults": adults, "price_scope": "per_traveler_base_fare",
        "source": "variflight", "source_url": "https://ai.variflight.com/zh/docs/aviation",
        "flights": flights,
        "days": [{"date": depart_date, "status": "ok" if flights else "no_results"}],
    }


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def resolve_airports(
    query: Annotated[str, Field(min_length=1, max_length=120)],
    limit: Annotated[int, Field(ge=1, le=20)] = 5,
) -> ResolveAirportsResult:
    """Look up airport and metropolitan IATA codes in the local index."""
    matches = airport_lookup(query, limit=limit)
    if not matches:
        raise ValueError("No matching airport")
    return ResolveAirportsResult(query=query, count=len(matches), airports=matches)


if __name__ == "__main__":
    mcp.run(transport="stdio")

