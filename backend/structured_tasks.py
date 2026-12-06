"""Visitor-facing task contracts. Only adapter-supported fields cross this boundary."""
from datetime import date
from functools import lru_cache
import re
from math import isfinite

from jsonschema import Draft202012Validator

from travel_catalog import public_catalog
from backend.map_sdk import known_place
from backend.agent.quotes import SCHEMAS
from backend.agent.transport import RAIL_SERVICE, RAIL_TICKETS, TOOL_SCHEMAS
from backend.tools.registry import MCPRegistryError


def object_schema(properties, required=None):
    return {"type": "object", "additionalProperties": False, "properties": properties,
            "required": list(properties) if required is None else required}


NAME = {"type": "string", "minLength": 1, "maxLength": 120}
ADULTS = {"type": "integer", "minimum": 1, "maximum": 9}
TIME_OF_DAY = {"type": "string", "pattern": r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$"}
TASK_SCHEMAS = {
    "rail_search": object_schema({
        **TOOL_SCHEMAS[RAIL_TICKETS], "origin_city": NAME, "destination_city": NAME,
        "adults": ADULTS, "children": {"type": "integer", "minimum": 0, "maximum": 5},
        "arrival_from": TIME_OF_DAY, "arrival_to": TIME_OF_DAY,
        "max_results": {"type": "integer", "minimum": 1, "maximum": 8},
    }, ["origin", "destination", "date", "origin_city", "destination_city", "adults", "children"]),
    "flight_search": object_schema({
        "origin": NAME, "destination": NAME, "depart_date": TOOL_SCHEMAS[RAIL_TICKETS]["date"],
        "adults": ADULTS, "cabin": {"enum": ["economy", "premium_economy", "business", "first"]},
        "currency": {"const": "CNY"}, "max_results": {"type": "integer", "minimum": 1, "maximum": 12},
        "nonstop": {"const": True},
    }),
    "hotel_search": object_schema({
        **SCHEMAS["hotel_search"]["properties"],
        "max_nightly_yuan": {"type": "integer", "minimum": 1, "maximum": 1000000},
    }, SCHEMAS["hotel_search"]["required"]),
    "map_route": object_schema(TOOL_SCHEMAS["route"]),
}
ENTRY_POINTS = frozenset({"chat", "frontend_form", "controlled_action"})
INTERCITY_TASKS = frozenset({"rail_search", "flight_search"})
CONFIRMED_QUERY_TASKS = INTERCITY_TASKS | {"hotel_search"}
TASK_SCHEMA_VERSION = 1


def validate_entry_point(body):
    """Infer the source for older envelopes, while requiring proof for every new form."""
    expected = ("frontend_form" if "task_request" in body else
                "controlled_action" if "result_action" in body or "choice_action" in body else "chat")
    value = body.get("entry_point", expected)
    if not isinstance(value, str) or value not in ENTRY_POINTS or value != expected:
        raise ValueError("invalid entry point")
    return value


def build_task_snapshot(task, reference_version, confirmed_at, trip_context_id):
    # These values are assigned inside the authenticated storage transaction.
    return {
        "entry_point": "frontend_form", "schema_version": TASK_SCHEMA_VERSION,
        "task_type": task["task_type"], "parameters": task["parameters"],
        "confirmation": {"confirmed": True, "confirmed_at": confirmed_at, "source": "frontend_form"},
        "reference_version": reference_version, "trip_context_id": trip_context_id,
    }


MAP_POINT = object_schema({
    "provider_id": {"type":"string","pattern":"^[A-Za-z0-9]{1,64}$"},
    "point_id": NAME, "label": NAME, "address": {"type": "string", "minLength": 0, "maxLength": 300},
    "longitude": {"type": "number", "minimum": -180, "maximum": 180},
    "latitude": {"type": "number", "minimum": -90, "maximum": 90},
    "coordinate_system": {"enum": ["WGS84", "GCJ02"]},
    "source": {"enum": ["catalog", "amap_poi", "amap_click"]},
}, ["label", "address", "longitude", "latitude", "coordinate_system", "source"])
MAP_ENDPOINT = {"anyOf": [{"type": "null"}, MAP_POINT]}
MAP_SELECTION = Draft202012Validator(object_schema({
    "origin": MAP_ENDPOINT, "destination": MAP_ENDPOINT,
    "active_point_id": {"anyOf": [{"type": "null"}, NAME]},
}, ["origin", "destination"]))


def validate_map_selection(selection, saved=None):
    if not MAP_SELECTION.is_valid(selection):
        raise ValueError("invalid map selection")
    directory = {row["id"]: row for row in task_options()["places"]}
    origin, destination = selection["origin"], selection["destination"]
    sides = [point for point in (origin, destination) if point is not None]
    for point in sides:
        if point["source"] in ("amap_poi", "amap_click"):
            provider_id = point.get("provider_id")
            if point["source"] == "amap_click":
                expected = f"amap:click:{round(point['longitude'] * 1e6)}_{round(point['latitude'] * 1e6)}"
                if provider_id or not point["address"].strip() or point.get("point_id") != expected:
                    raise ValueError("invalid map click")
            elif not provider_id or point.get("point_id") != "amap:" + provider_id:
                raise ValueError("invalid provider ID")
            if point["coordinate_system"] != "GCJ02" or not all(isfinite(point[k]) for k in ("longitude", "latitude")):
                raise ValueError("invalid provider point")
            previous = [(saved or {}).get(side) for side in ("origin", "destination")]
            if not known_place(point) and not any(
                old and point == {k: v for k, v in old.items() if k != "confirmed_at"} for old in previous
            ):
                raise ValueError("unverified provider point")
            continue
        if "provider_id" in point:
            raise ValueError("invalid catalog metadata")
        row = directory.get(point.get("point_id")) if point["source"] == "catalog" else None
        if (not row or point["label"] != row["label"] or point["address"] != row["address"]
                or not all(isfinite(point[key]) for key in ("longitude", "latitude"))):
            raise ValueError("unverified map point")
        coords = row["coordinates"]
        if not any(point["coordinate_system"] == candidate.get("system")
                   and all(point[key] == candidate.get(key) for key in ("longitude", "latitude"))
                   for candidate in (coords, coords.get("cross_check") or {})):
            raise ValueError("unverified map coordinates")
    ids = {point["point_id"] for point in sides}
    locations = {(point["coordinate_system"], point["longitude"], point["latitude"]) for point in sides}
    if len(ids) != len(sides) or len(locations) != len(sides):
        raise ValueError("map endpoints must differ")
    active = selection.get("active_point_id")
    if active is not None and active not in ids:
        raise ValueError("invalid active map point")
    return {"origin": origin, "destination": destination,
            "active_point_id": active or (sides[0]["point_id"] if sides else None)}


VALIDATORS = {key: Draft202012Validator(schema) for key, schema in TASK_SCHEMAS.items()}


@lru_cache(maxsize=1)
def task_options():
    catalog = public_catalog()
    cities = {city.station_id: city.label.removesuffix("市") for city in catalog.entities.values()
              if city.kind == "city" and city.station_id}
    stations, places, map_places = [], [], []
    for point in catalog.entities.values():
        parent = catalog.get(point.parent_id)
        region = point.region or cities.get(point.id) or (parent.region if parent else None)
        if point.kind == "station":
            city = region or point.label.removesuffix("站")
            stations.append({"id": point.id, "label": point.label, "city": city})
            region = city
        if not region:
            region = next((city.label for city in catalog.entities.values()
                           if city.kind == "city" and point.label.startswith(city.label)), None)
        locality = " · ".join(filter(None, [region, point.county, parent.label if parent else None]))
        label = point.label
        if point.coordinates and point.kind == "poi":
            label += "（景区参考点）"
        if parent and parent.label not in label:
            label = parent.label + " · " + label
        row = {"id": point.id, "label": label, "kind": point.kind, "region": region,
               "parent_id": point.parent_id, "coordinates": point.coordinates, "aliases": point.aliases,
               "source_url": point.source_url or (point.coordinates or {}).get("source_url"),
               "collected_at": point.collected_at,
               "address": point.address or ((locality + " · " if locality else "") + "目录未收录街道门牌")}
        if point.kind != "line_direction":
            map_places.append(row)
        if point.coordinates and point.kind != "city":
            places.append(row)
    areas = SCHEMAS["hotel_search"]["properties"]["place_id"]["enum"]
    return {"stations": stations, "places": places, "map_places": map_places,
            "hotel_areas": [{"id": key, "label": catalog.get(key).label} for key in areas]}


async def station_options(chat, city, *, catalog_only=False):
    stations = [row for row in task_options()["stations"] if row["city"] == city]
    if not stations:
        raise ValueError("unknown station city")
    fallback = {"stations": stations, "source": "catalog"}
    if catalog_only:
        return fallback
    catalog = await chat.catalog({RAIL_SERVICE})
    tickets = next((tool for tool in catalog if tool["service_id"] == RAIL_SERVICE
                    and tool["original_name"] == RAIL_TICKETS and tool.get("station_alias")), None)
    if not tickets:
        return fallback
    names = [row["label"].removesuffix("站") for row in stations]
    try:
        async with chat.limits[RAIL_SERVICE]:
            raw = await chat.registry.call(tickets["station_alias"], {"stationNames": "|".join(names)})
    except MCPRegistryError:
        return fallback
    if isinstance(raw, dict):
        raw = raw.get("result", raw)
    if not isinstance(raw, dict):
        return fallback
    confirmed = [row for row, name in zip(stations, names) if isinstance(raw.get(name), dict)
                 and re.fullmatch("[A-Z]{3}", str(raw[name].get("station_code", "")))]
    return {"stations": confirmed, "source": "provider"} if confirmed else fallback


def validate_request(task):
    if not isinstance(task, dict) or set(task) != {"task_type", "parameters"}:
        raise ValueError("invalid task envelope")
    kind, fields = task["task_type"], task["parameters"]
    if not isinstance(kind, str) or kind not in VALIDATORS or not VALIDATORS[kind].is_valid(fields):
        raise ValueError("invalid task fields")
    for key, value in fields.items():
        if isinstance(value, str) and (not value.strip() or value.strip() != value or any(ord(ch) < 32 for ch in value)):
            raise ValueError("invalid text")
        if key in {"date", "check_in", "depart_date"} and date.fromisoformat(value).isoformat() != value:
            raise ValueError("invalid date")
        if isinstance(value, float) or isinstance(value, list) and any(type(item) is not int for item in value):
            raise ValueError("invalid integer")
    options = task_options()
    places = {row["id"]: row["label"] for row in options["places"]}
    if kind != "hotel_search" and fields["origin"].casefold() == fields["destination"].casefold():
        raise ValueError("endpoints must differ")
    if kind == "rail_search":
        stations = {row["id"]: row for row in options["stations"]}
        for side in ("origin", "destination"):
            station = stations.get(fields[side])
            if not station or station["city"] != fields[side + "_city"]:
                raise ValueError("station and city mismatch")
        start, end = (stations[fields[side]]["label"] for side in ("origin", "destination"))
        arrival_from, arrival_to = fields.get("arrival_from", ""), fields.get("arrival_to", "")
        if bool(arrival_from) != bool(arrival_to) or (arrival_from and arrival_from > arrival_to):
            raise ValueError("invalid arrival window")
        arrival = f"，优先{arrival_from}至{arrival_to}到达" if arrival_from else ""
        limit = f"，最多比较{fields['max_results']}趟" if "max_results" in fields else ""
        return (f"查询{fields['date']}从{start}到{end}的火车票，{fields['adults']}名成人、"
                f"{fields['children']}名儿童{arrival}{limit}。")
    if kind == "map_route":
        if any(fields[side] not in places for side in ("origin", "destination")):
            raise ValueError("unknown route point")
        mode = {"walk": "步行", "car": "驾车"}[fields["mode"]]
        return f"查询从{places[fields['origin']]}到{places[fields['destination']]}的{mode}路线。"
    if kind == "hotel_search":
        ages = fields.get("child_ages", [])
        if len(ages) != fields.get("children", 0) or ("next_stop_id" in fields and fields["next_stop_id"] not in places):
            raise ValueError("invalid hotel context")
        area = next(row["label"] for row in options["hotel_areas"] if row["id"] == fields["place_id"])
        party = f"{fields['adults']}名成人、{len(ages)}名儿童"
        if ages:
            party += "（" + "、".join(map(str, ages)) + "岁）"
        later = "，下一站" + places[fields["next_stop_id"]] if "next_stop_id" in fields else ""
        ceiling = f"，每晚参考价不超过{fields['max_nightly_yuan']}元" if "max_nightly_yuan" in fields else ""
        return f"查询{area}酒店，{fields['check_in']}入住{fields['nights']}晚，{fields['rooms']}间房，{party}{ceiling}{later}。"
    cabins = {"economy": "经济舱", "premium_economy": "高端经济舱", "business": "商务舱", "first": "头等舱"}
    return (f"查询{fields['depart_date']}从{fields['origin']}到{fields['destination']}的直飞航班，"
            f"{fields['adults']}名成人，{cabins[fields['cabin']]}，最多{fields['max_results']}条。")
