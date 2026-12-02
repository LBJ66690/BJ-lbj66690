"""Stable, read-only names for discovered tools in the current run."""
import re

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from backend.tools.registry import MCPRegistryError

# Each capability names an approved service and native tool, independent of its alias.
TOOL_BINDINGS = {
    "weather.forecast": ("open-meteo", "weather_forecast"),
    "map.route": ("osm", "route"),
    "map.nearby": ("osm", "find_nearby_pois"),
    "rail.tickets": ("12306", "get-tickets"),
    "flight.search": ("flights", "search_flights"),
    "flight.airports": ("flights", "resolve_airports"),
    "hotel.search": ("quote-catalog", "hotel_search"),
    "fare.family": ("quote-catalog", "family_fare"),
    "taxi.points": ("quote-catalog", "taxi_points"),
    "dining.search": ("quote-catalog", "dining_search"),
    "fare.summary": ("quote-catalog", "cost_summary"),
    "notice.verify": ("travel-evidence", "verify_travel_notice"),
    "knowledge.search": ("guizhou-knowledge", "search_guizhou_knowledge"),
    "place.resolve": ("guizhou-knowledge", "resolve_guizhou_place"),
    "web.search": ("parallel-search", "web_search"),
    "web.fetch": ("local-web", "web_fetch"),
    "travel.search": ("travel-search", "search_travel_sources"),
}
_BY_TOOL = {binding: capability for capability, binding in TOOL_BINDINGS.items()}
_BY_TOOL[("flights", "get-tickets")] = "rail.tickets"
DISCOVER = "discover_capabilities"
DISCOVERY_SPEC = {
    "alias": DISCOVER, "original_name": DISCOVER, "service_id": "local-task",
    "description": "从本轮已授权的能力目录找工具。传能力 ID 数组；省略时返回本轮可用的能力。",
    "input_schema": {"type": "object", "additionalProperties": False, "properties": {
        "capability_ids": {"type": "array", "uniqueItems": True, "minItems": 1, "maxItems": 10,
                           "items": {"type": "string", "maxLength": 60}},
    }},
}


def valid_tool(entry):
    alias = entry.get("alias")
    schema = entry.get("input_schema")
    if (not isinstance(alias, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", alias)
            or not isinstance(schema, dict)):
        return False
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError:
        return False
    return True


class CapabilityDirectory:
    def __init__(self, tools):
        self.entries = {}
        for tool in tools:
            capability = _BY_TOOL.get((tool.get("service_id"), tool.get("original_name")))
            if capability and valid_tool(tool):
                self.entries.setdefault(capability, tool)

    @property
    def goal_entries(self):
        # A fare goal starts with discovery of pickup points; only the user's choice triggers pricing.
        return {("taxi.quote" if name == "taxi.points" else name): tool for name, tool in self.entries.items()}

    def discover(self, requested=None):
        keys = sorted(self.entries) if requested is None else requested
        if any(key not in self.entries for key in keys):
            raise MCPRegistryError("capability_not_allowed")
        return {key: self.entries[key]["alias"] for key in keys}
