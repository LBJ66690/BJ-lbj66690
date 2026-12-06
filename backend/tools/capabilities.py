"""Stable names and compact metadata for discoverable tools in the current run."""
import re

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from backend.tools.model_probe import model_input_schema
from backend.tools.registry import MCPRegistryError

# Each capability names an approved service and native tool, independent of its alias.
TOOL_BINDINGS = {
    "weather.forecast": ("open-meteo", "weather_forecast"),
    "map.route": ("osm", "route"),
    "map.nearby": ("osm", "find_nearby_pois"),
    "map.places": ("amap-place", "search_map_places"),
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
    "trip.draft": ("workbench", "propose_trip_draft"),
    "trip.saved": ("trip-history", "read_saved_trip"),
}
_DESCRIPTIONS = {
    "weather.forecast": "查指定地点和日期的天气预报。",
    "map.route": "查两个已确认地点之间的路线、道路里程和耗时，含打车距离与预计车程。",
    "map.nearby": "查指定地点附近的设施或景点。",
    "map.places": "按已知名称找地图点位供选点；不提供推荐理由、菜单或菜系证据。",
    "rail.tickets": "按出发站、到达站及日期查铁路车次和票价。",
    "flight.search": "按城市或机场及日期查航班。",
    "flight.airports": "查城市对应的机场及代码。",
    "hotel.search": "按入住地点、日期及人数查住宿和报价。",
    "fare.family": "按同行人数和票种估算景区门票费用。",
    "taxi.points": "仅用于询问打车价格时查询可选上车点。只问距离和耗时用 map.route。",
    "dining.search": "查一个有坐标的景点、入口或地址附近的餐厅。place_id 是附近搜索的中心点，只有城市范围时用公开搜索。",
    "fare.summary": "汇总已有报价、费用依据和缺项。",
    "notice.verify": "核对景区或交通公告的来源和适用范围。",
    "knowledge.search": "查贵州本地知识库中的旅行资料。",
    "place.resolve": "核对贵州地点名称、类别和入口归属。",
    "web.search": "按区域、菜系、门店或其他具体缺项搜索公开网页证据；原文通过 web.fetch 核对。",
    "web.fetch": "读取本轮已获授权的公开网页原文。",
    "travel.search": "按城市、菜系、店名等具体缺项搜索公开旅游资料与餐厅网页，适合没有选定地图中心点的查找。",
    "trip.draft": "按已确认的日期生成可确认的行程卡，能把已有逐日安排转成每天的活动、用餐和休息。",
    "trip.saved": "读取登录账户已保存行程的地点编号。",
}
_CONFIRMATION_REQUIRED = {"flight.search", "hotel.search", "rail.tickets", "trip.draft"}
_NON_GOAL_CAPABILITIES = {"map.places", "trip.draft", "trip.saved"}
_BY_TOOL = {binding: capability for capability, binding in TOOL_BINDINGS.items()}
_BY_TOOL[("flights", "get-tickets")] = "rail.tickets"

DISCOVER = "discover_capabilities"
DISCOVERY_SPEC = {
    "alias": DISCOVER, "original_name": DISCOVER, "service_id": "local-task",
    "description": (
        "先看本轮能力目录，只提交当前任务需要的 capability ID，可同时发现多项相关能力。"
        "发现只加载工具定义，须等下一轮才能调用。简单对话和知识库查询无需发现，"
        "不要猜测目录外的 ID 或工具名。"
    ),
    "input_schema": {
        "type": "object", "additionalProperties": False, "required": ["capability_ids"],
        "properties": {
            "capability_ids": {
                "type": "array", "uniqueItems": True, "minItems": 1, "maxItems": 5,
                "items": {"type": "string", "minLength": 1, "maxLength": 60},
            },
        },
    },
}
_DISCOVERY_VALIDATOR = Draft202012Validator(DISCOVERY_SPEC["input_schema"])
_LIST_ALLOWED = object()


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
        ranks = {}
        for tool in tools:
            binding = tool.get("service_id"), tool.get("original_name")
            capability = _BY_TOOL.get(binding)
            if capability is None or not valid_tool(tool):
                continue
            rank = (binding != TOOL_BINDINGS[capability], tool["alias"])
            if capability not in ranks or rank < ranks[capability]:
                self.entries[capability] = tool
                ranks[capability] = rank

    @property
    def goal_entries(self):
        # A fare goal starts with discovery of pickup points; only the user's choice triggers pricing.
        return {("taxi.quote" if name == "taxi.points" else name): tool
                for name, tool in self.entries.items() if name not in _NON_GOAL_CAPABILITIES}

    def _allowed_ids(self, allowed_ids):
        if allowed_ids is None:
            return self.entries.keys()
        return self.entries.keys() & allowed_ids

    def catalog(self, allowed_ids=None):
        """Return a compact directory without tool schemas or aliases."""
        return [{
            "id": capability,
            "description": _DESCRIPTIONS[capability],
            "read_only": capability != "trip.draft",
            "requires_confirmation": capability in _CONFIRMATION_REQUIRED,
            "required_fields": list(model_input_schema(self.entries[capability]).get("required", ())),
        } for capability in sorted(self._allowed_ids(allowed_ids))]

    def discover(self, requested=_LIST_ALLOWED, *, allowed_ids=None):
        allowed = self._allowed_ids(allowed_ids)
        if requested is _LIST_ALLOWED:
            keys = sorted(allowed)
        else:
            if not _DISCOVERY_VALIDATOR.is_valid({"capability_ids": requested}):
                raise MCPRegistryError("invalid_arguments")
            if any(key not in allowed for key in requested):
                raise MCPRegistryError("capability_not_allowed")
            keys = requested
        return {key: self.entries[key]["alias"] for key in keys}
