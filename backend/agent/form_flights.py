"""Typed flight requests resolved against the discovered domestic flight service."""
import re

from jsonschema import Draft202012Validator

from backend.agent.airport_arguments import CITY_NAMES, normalize_airport
from backend.tools.registry import MCPRegistryError
from travel_catalog import public_catalog
from travel_transport import flight_option


async def call_registered(registry, tool, arguments):
    if not Draft202012Validator(tool["input_schema"]).is_valid(arguments):
        raise MCPRegistryError("schema_invalid")
    response = await registry.call(tool["alias"], arguments)
    data = response.get("result", response) if isinstance(response, dict) else None
    if not isinstance(data, dict):
        raise MCPRegistryError("invalid_response")
    return data


async def airport(registry, resolver, text):
    query = CITY_NAMES.get(text) or normalize_airport(text, public_catalog())
    data = await call_registered(registry, resolver, {"query": query, "limit": 20})
    matches = [item for item in data.get("airports", ()) if isinstance(item, dict)
               and item.get("country") == "CN" and item.get("kind") in {"metro", "airport"}
               and re.fullmatch(r"[A-Z]{3}", str(item.get("iata", "")))]
    exact = [m for m in matches if query.casefold() in {
        str(m.get(key, "")).casefold() for key in ("iata", "name", "city")}]
    # An explicit IATA code uses the index's exact-code ordering (SHA is also a metro).
    if re.fullmatch(r"[A-Za-z]{3}", query):
        selected = next((m for m in exact if m["iata"] == query.upper()), None)
    else:
        candidates = [m for m in exact if m["kind"] == "metro"] or exact
        selected = candidates[0] if len(candidates) == 1 else None
    if selected is None:
        raise MCPRegistryError("unresolved_airport")
    codes = {selected["iata"]}
    if selected["kind"] == "metro":
        codes.update(m["iata"] for m in matches if m["kind"] == "airport"
                     and m.get("city") and m["city"].casefold() == selected["city"].casefold())
    return selected["iata"], query if selected["kind"] == "metro" else selected["iata"], codes


async def search_flights(registry, search, resolver, params):
    start, start_query, departures = await airport(registry, resolver, params["origin"])
    end, end_query, arrivals = await airport(registry, resolver, params["destination"])
    if start == end:
        raise MCPRegistryError("invalid_arguments")
    arguments = dict(params, origin=start_query, destination=end_query)
    data = await call_registered(registry, search, arguments)
    day = params["depart_date"]
    if ((data.get("origin"), data.get("destination"), data.get("depart_date")) != (start, end, day)
            or data.get("currency") != "CNY" or data.get("price_scope") != "per_traveler_base_fare"
            or data.get("source") != "variflight" or data.get("requested_adults") != params["adults"]
            or not isinstance(data.get("flights"), list)):
        raise MCPRegistryError("invalid_response")
    if not data["flights"]:
        raise MCPRegistryError("no_results")
    options = []
    for row in data["flights"][:params["max_results"]]:
        if not isinstance(row, dict) or not isinstance(row.get("legs"), list) or len(row["legs"]) != 1:
            continue
        leg = row["legs"][0]
        if not isinstance(leg, dict) or leg.get("origin") not in departures or leg.get("destination") not in arrivals:
            continue
        try:
            option = flight_option(row, day, leg["origin"], leg["destination"], "CNY", False, False,
                                   airports=departures | arrivals)
        except (KeyError, TypeError, ValueError):
            continue
        if not option or option["observed_fen"] is None or not option["legs"][0]["flight_number"]:
            continue
        if row.get("cabin") is not None and row["cabin"] != params["cabin"]:
            continue
        option.update(per_traveler_base_fen=option["observed_fen"], cabin=row.get("cabin"))
        options.append(option)
    if not options:
        raise MCPRegistryError("invalid_response")
    return {"origin": start, "destination": end, "date": day, "adults": params["adults"], "options": options,
            "price_scope": "per_traveler_base_fare", "currency": "CNY", "tax_status": "unknown",
            "publisher": "飞常准", "source_url": data.get("source_url"), "party_status": "unknown"}
