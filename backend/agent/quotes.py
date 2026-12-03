"""Read-only taxi, hotel and official fare tools for the single travel agent."""
from contextlib import nullcontext
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import re
import time as clock_time
from urllib.parse import parse_qs, quote as urlquote, urlsplit

import httpx2
from jsonschema import Draft202012Validator

from backend.dispatch_budget import DispatchLimit, bounded_timeout, dispatch
from backend.tools.registry import MCPRegistryError
from .chat_conditions import dining_intent, hotel_intent
from .journey import parse_route

from travel_candidate_context import CandidateScope, ChoiceError
from travel_candidates import HOTEL_REGIONS, HotelAdapter, TaxiAdapter, distance_between, food_evidence
from backend.config import RuntimeSettings
from travel_candidates_live import PUBLIC_MEDIA, material_visit, setting
from travel_transport_skills import gcj02
from travel_catalog import public_catalog
from travel_evidence_reader import PublicOriginalReader
from travel_fares import quote_family, summarize_costs
from travel_rules import format_time
from travel_state import BEIJING
from .dates import clock as travel_clock
from travel_transport import ProviderFailure, hash_payload

ROOT = Path(__file__).resolve().parents[2]
QUOTE_SERVICE = "quote-catalog"
POLICY_PATH = ROOT / "data" / "fare_policy_guizhou_v1.json"
CANDIDATE_PROVIDERS = {
    "amap-taxi": {"get_taxi_service"},
    "rollinggo": {"searchHotels", "getHotelDetail"},
    "osm": {"find_nearby_pois"},
}
QUOTE_INTENT = re.compile(
    r"打车|网约车|出租车|专车|房价|门票|票价|免票|免费|学生票|儿童票|老人票|"
    r"观光车|景交|扶梯|身高|费用|花费|多少钱|合计|预算|上下车点|上车点|整车|预估价|报价|"
    r"吃饭|晚饭|午饭|早饭|餐饮|餐厅|餐馆|小吃|吃什么|吃啥|宵夜|夜宵|饭店|馆子|附近吃|营业时间|打烊|开门|"
    r"上下车(?:位置|地点)")


def quote_intent(question):
    return hotel_intent(question) or dining_intent(question) or bool(QUOTE_INTENT.search(question))


QUOTE_ENDPOINTS = {"rollinggo": "https://mcp.rollinggo.cn/mcp",
                   "amap-taxi": "https://mcp.amap.com/rest/amap_car/dev/mcp"}


def quote_services(settings=None, configured=None):
    """Only send credentials to the existing provider's read-only MCP endpoint."""
    settings = settings or RuntimeSettings.load(ROOT)
    services = {}
    for service, url in QUOTE_ENDPOINTS.items():
        if not settings.enabled(service):
            continue
        config = (configured or {}).get(service, {})
        if not isinstance(config, dict) or "command" in config:
            continue
        target = config.get("url", url)
        if not isinstance(target, str) or target.partition("?")[0] != url:
            continue
        key = settings.get(settings.SERVICE_KEYS[service])
        if service == "rollinggo":
            headers = config.get("headers", {})
            if not isinstance(headers, dict) or not all(isinstance(v, str) for v in headers.values()):
                continue
            auth = next((v for k, v in headers.items() if k.lower() == "authorization"), "")
            bearer = re.fullmatch(r"Bearer\s+(\S+)", auth, re.I) if isinstance(auth, str) else None
            key = bearer.group(1) if bearer else key
            if key:
                headers = {k: v for k, v in headers.items() if k.lower() != "authorization"}
                services[service] = {**config, "url": url, "headers": {**headers, "Authorization": "Bearer " + key}}
        else:
            key = next(iter(parse_qs(urlsplit(target).query).get("key", ())), None) or key
            if key:
                services[service] = {**config, "url": url + "?key=" + urlquote(key, safe="")}
    return services


COST_CATEGORIES = {"taxi": "打车整车估价", "hotel": "整段住宿费", "dining": "全团餐费", "fare": "门票与观光车"}

SCHEMAS = {
    "taxi_points": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "origin": {"type": "string", "minLength": 1, "maxLength": 80},
            "destination": {"type": "string", "minLength": 1, "maxLength": 80},
            "departure_at": {"type": "string", "description": "结合当前北京时间和对话解析的 ISO 8601 出发时刻，立即出发时省略"},
            "vehicle_class": {"type": "string", "minLength": 1, "maxLength": 40},
        },
        "required": ["origin", "destination"],
    },
    "taxi_quote": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "context_id": {"type": "string", "minLength": 1, "maxLength": 80},
            "choice_id": {"type": "string", "minLength": 1, "maxLength": 80},
            "choice_index": {"type": "integer", "minimum": 1, "maximum": 12},
            "departure_at": {"type": "string", "description": "沿用原选点的出发时刻"},
            "vehicle_class": {"type": "string", "minLength": 1, "maxLength": 40},
        },
        "required": [],
    },
    "hotel_search": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "place_id": {"enum": sorted(HOTEL_REGIONS)},
            "check_in": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
            "nights": {"type": "integer", "minimum": 1, "maximum": 14},
            "adults": {"type": "integer", "minimum": 1, "maximum": 9},
            "rooms": {"type": "integer", "minimum": 1, "maximum": 3},
            "children": {"type": "integer", "minimum": 0, "maximum": 3},
            "child_ages": {
                "type": "array", "maxItems": 3,
                "items": {"type": "integer", "minimum": 0, "maximum": 17},
            },
            "next_stop_id": {"type": "string", "minLength": 1, "maxLength": 80},
        },
        "required": ["place_id", "check_in", "nights", "adults", "rooms"],
    },
    "family_fare": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "park_id": {"enum": ["huangguoshu"]},
            "date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
            "adults": {"type": "integer", "minimum": 0, "maximum": 9},
            "child_ages": {
                "type": "array", "maxItems": 4,
                "items": {"type": "integer", "minimum": 0, "maximum": 17},
            },
            "child_heights_mm": {
                "type": "array", "maxItems": 4,
                "items": {"type": "integer", "minimum": 300, "maximum": 2200},
            },
            "children_students": {"type": "array", "maxItems": 4, "items": {"type": "boolean"}},
            "older_ages": {
                "type": "array", "maxItems": 4,
                "items": {"type": "integer", "minimum": 55, "maximum": 110},
            },
        },
        "required": ["park_id", "date"],
    },
    "dining_search": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "place_id": {"type": "string", "minLength": 1, "maxLength": 80},
            "meal_at": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$"},
            "party_size": {"type": "integer", "minimum": 1, "maximum": 12},
            "budget_fen": {"type": "integer", "minimum": 0, "maximum": 1000000},
            "preferences": {"type": "array", "maxItems": 6, "items": {"type": "string", "maxLength": 40}},
        },
        "required": ["place_id", "meal_at"],
    },
    "cost_summary": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "categories": {"type": "array", "items": {"enum": list(COST_CATEGORIES)},
                           "minItems": 1, "uniqueItems": True},
            "selected_hotel": {"type": "string", "minLength": 1, "maxLength": 180,
                               "description": "仅在游客明确选定某个酒店时，填写该候选的完整名称。"},
        },
    },
}
DESCRIPTIONS = {
    "taxi_points": "高德打车只读选点。origin 和 destination 填用户本轮明确给出的起点和终点；起终点不可交换。结合北京时间与原请求填写 departure_at、vehicle_class，未指定则省略。地点歧义请向用户澄清；找到候选后等用户选择。",
    "taxi_quote": "用户选中上下车点后查整车行前预估区间。可传上一步的 context_id 和 choice_id；跨轮时可省略，改传用户选的第 N 个 choice_index（从 1 开始），服务端按本会话最近一次选点解析。金额为整数分，按整车计，不乘人数；5 分钟后过期。只查询，不订车。",
    "hotel_search": "RollingGo 只读住宿查询。place_id 用 guiyang、qingyan 或 jiaxiulou；必须给入住日期、房晚、成人数和房间数，儿童需同时给年龄。服务端先搜索再查房型，并查酒店到 next_stop_id 的次日驾车估时。入住总价只在供应商返回 totalPrice 时给出。",
    "family_fare": "官方票价与观光车确定性计算。park_id 目前为 huangguoshu。按 2026 年贵州国有 A 级景区政策核对儿童、学生和老人资格；缺年龄或证件条件时该项金额保持 null，不按 0 计算。",
    "dining_search": "高德地点只读餐饮候选。place_id 用甲秀楼入口等有坐标的地点；meal_at 用 YYYY-MM-DDTHH:MM。返回直线距离、平台人均参考、营业时间快照和电话，最多 5 家。营业、口味、排队与过敏安全均须另行核实。",
    "cost_summary": "按游客要求传 categories，包括仍未取得报价的项目；fare 表示门票及观光车。餐馆人均参考与全团餐费分列。同币种相加，异币种分列。区间价、缺项或尚未选择的多个住宿候选使单一总额保持 null。",
}


def provider_aliases(catalog):
    return {(entry["service_id"], entry["original_name"]): entry["alias"] for entry in catalog}


def build_quote_tools(catalog, *, food=False):
    """Expose only tools whose provider was discovered and authorized."""
    aliases = provider_aliases(catalog)
    active = set()
    if ("amap-taxi", "get_taxi_service") in aliases:
        active.update({"taxi_points", "taxi_quote"})
    if ("rollinggo", "searchHotels") in aliases and ("rollinggo", "getHotelDetail") in aliases:
        active.add("hotel_search")
    active.add("family_fare")
    if food:  # AMap place search works even when optional review sources are unavailable.
        active.add("dining_search")
    if active - {"cost_summary"}:
        active.add("cost_summary")
    return [{"service_id": QUOTE_SERVICE, "original_name": name, "alias": name,
             "input_schema": SCHEMAS.get(name, {"type": "object", "additionalProperties": False, "properties": {}}),
             "description": DESCRIPTIONS.get(name, "")}
            for name in sorted(active) if name in SCHEMAS]


class QuoteCalls:
    def __init__(self, registry, catalog, *, owner, conversation, store, limits=None, clock=None,
                 food=False, originals=None, state=None, ledger_state=None, settings=None, quote_versions=None):
        self.settings = settings
        self.registry = registry
        self.aliases = provider_aliases(catalog)
        self.owner = owner
        self.conversation = conversation
        self.scope = CandidateScope(owner, conversation)
        self.store = store
        self.state = state if state is not None else {}
        self.state_key = (owner, conversation)
        self.limits = limits or {}
        self.clock = clock or travel_clock
        self.directory = public_catalog()
        self.provider_calls = []
        self.ledger = ledger_state.setdefault(self.state_key, {}) if ledger_state is not None else {}
        self.quote_versions = quote_versions or {}
        self.food = food
        self.originals = originals
        self.question = ""
        self.issued = False
        self.route = {}
        self.party = {}
        self.hotel_fields = {}
        if food and self.originals is None:
            self.originals = PublicOriginalReader(PUBLIC_MEDIA, clock=self.clock, enabled=True)

    def bind_question(self, question, *, route=None, party=None, hotel_fields=None):
        self.question = question
        self.route = parse_route(question, self.directory) if route is None else route
        self.party = party or {}
        self.hotel_fields = hotel_fields or {}

    async def _invoke(self, service, name, arguments):
        alias = self.aliases.get((service, name))
        if alias is None:
            raise ProviderFailure("unbound", service)
        started = clock_time.monotonic()
        try:
            async with self.limits.get(service, nullcontext()):
                data = await self.registry.call(alias, arguments)
        except MCPRegistryError as error:
            self.provider_calls.append({
                "service": service, "tool": name, "transport_status": "error",
                "error": error.reason or error.code, "elapsed_ms": round((clock_time.monotonic() - started) * 1000),
            })
            raise ProviderFailure(_provider_status(error), error.reason or error.code) from None
        raw = data.get("result", data)
        self.provider_calls.append({
            "service": service, "tool": name, "transport_status": "returned",
            **({"parameters": arguments} if name in {"searchHotels", "getHotelDetail"} else {}),
            "response_sha256": hash_payload(raw), "elapsed_ms": round((clock_time.monotonic() - started) * 1000),
        })
        return raw

    def _call(self, service):
        async def call(name, arguments):
            return await self._invoke(service, name, arguments)

        return call

    async def _osm(self, name, arguments):
        return await self._invoke("osm", name, arguments)

    async def _hotel_route(self, _hotel_id, target, row):
        """RollingGo rows carry latitude/longitude at the top level, not a nested coordinate object."""
        destination = self.directory.get(target) if target else None
        nested = row.get("coordinates")
        if isinstance(nested, dict) and nested.get("system") == "WGS84":
            latitude, longitude = nested.get("latitude"), nested.get("longitude")
        else:
            latitude, longitude = row.get("latitude"), row.get("longitude")
        if (not destination or not destination.coordinates
                or not all(type(value) in (int, float) and -180 <= value <= 180 for value in (latitude, longitude))):
            return None
        final = destination.coordinates
        try:
            result = await self._osm("route", {
                "profile": "car",
                "waypoints": [f"{latitude},{longitude}", f"{final['latitude']},{final['longitude']}"],
            })
        except ProviderFailure:
            return None
        seconds = result.get("duration_s") if isinstance(result, dict) and result.get("profile") == "car" else None
        if type(seconds) is int and seconds > 0:
            return {"to_id": target, "travel_min": (seconds + 59) // 60, "status": "estimate",
                    "source_data": result}
        return None

    def _point_choices(self, packet):
        data = packet["result"]
        options = [{key: row[key] for key in ("id", "label", "role")} for row in data["options"]]
        basis = data["basis"]
        card = {"context_id": data["tool_context_id"], "expires_at": data["expires_at"], "options": options}
        self.state[self.state_key] = card
        return {**basis, **card, "kind": "taxi_points", "booking_status": "not_booked",
                "price_status": "not_quoted", "provider_calls": list(self.provider_calls),
                "note": "请用户选择实际上下车候选；服务端将沿用当前条件续查整车估价。"}

    async def taxi_points(self, arguments):
        if self.issued:
            raise MCPRegistryError("user_choice_required")
        matches = {}
        for side in ("origin", "destination"):
            rows = self.directory.taxi_matches(arguments[side])
            stated = self.route.get(side, {})
            original = self.directory.taxi_matches(stated.get("text", "")) if stated else []
            # Preserve ambiguous user names even when the model guessed one of their IDs.
            if len(original) > 1 and any(row in original for row in rows):
                rows = original
            elif len(rows) == 1 and len(stated.get("ids", ())) == 1:
                other = self.route.get("destination" if side == "origin" else "origin", {})
                if rows[0].id in other.get("ids", ()) and rows[0].id not in stated["ids"]:
                    raise MCPRegistryError("origin_mismatch")
            matches[side] = rows
        if any(len(rows) != 1 for rows in matches.values()):
            return {"kind": "taxi_clarification", "price_status": "not_quoted",
                    "matches": {side: [{"id": r.id, "label": r.label, "city": self.directory.taxi_city(r)}
                                       for r in rows] for side, rows in matches.items()},
                    "note": "请用户补充缺少的地点，或从同名地点中确认城市和具体名称，再查询候选。"}
        params = {key: arguments[key] for key in ("departure_at", "vehicle_class") if key in arguments}
        params.update(from_id=matches["origin"][0].id, to_id=matches["destination"][0].id)
        if params["from_id"] == params["to_id"]:
            raise MCPRegistryError("location_missing_or_ambiguous")
        adapter = TaxiAdapter(self._call("amap-taxi"), self.clock, mode="live", store=self.store)
        packet = await adapter.query(params, self.scope, require_points=True)
        data = packet["result"]
        if data.get("kind") != "pickup_choices" or not data.get("options"):
            raise MCPRegistryError(data.get("reason") or "provider_error")
        self.issued = True
        return self._point_choices(packet)

    async def taxi_quote(self, arguments):
        if self.issued:
            # A quote needs the next user message; the same run cannot choose on the user's behalf.
            raise MCPRegistryError("user_choice_required")
        context_id, choice_id = arguments.get("context_id"), arguments.get("choice_id")
        if not context_id:
            saved = self.state.get(self.state_key)
            if not saved:
                raise MCPRegistryError("context_expired")
            if self.clock() >= datetime.fromisoformat(saved["expires_at"]):
                self.state.pop(self.state_key, None)
                raise MCPRegistryError("context_expired")
            context_id = saved["context_id"]
            if not choice_id:
                index = arguments.get("choice_index")
                if type(index) is not int or not 1 <= index <= len(saved["options"]):
                    raise MCPRegistryError("invalid_arguments")
                choice_id = saved["options"][index - 1]["id"]
        if not choice_id:
            raise MCPRegistryError("invalid_arguments")
        adapter = TaxiAdapter(self._call("amap-taxi"), self.clock, mode="live", store=self.store)
        try:
            packet = await adapter.choose(self.scope, context_id, choice_id,
                                          vehicle_class=arguments.get("vehicle_class"),
                                          departure_at=arguments.get("departure_at"))
        except ChoiceError as error:
            code = {"expired": "context_expired", "forbidden": "authorization",
                    "invalid_choice": "invalid_arguments", "already_chosen": "invalid_arguments"}[error.reason]
            raise MCPRegistryError(code) from None
        data = packet["result"]
        if data.get("kind") == "pickup_choices" and data.get("options"):
            return self._point_choices(packet)
        if data.get("candidate_kind") != "taxi" or not data.get("options"):
            raise MCPRegistryError(data.get("reason") or "provider_error")
        rows = data["options"]
        quotes = [{"id": row["id"], "vehicle_class": row["vehicle_class"], "min_fen": row["min_fen"],
                   "max_fen": row["max_fen"], "unit": "vehicle"} for row in rows]
        basis = data.get("basis", {})
        self._clear_quotes("taxi")
        for quote in quotes:
            self._record("taxi", f"taxi:{quote['vehicle_class']}", "range", {
                "category": "transport", "label": f"打车（{quote['vehicle_class']}，整车）",
                "currency": "CNY", "min_fen": quote["min_fen"], "max_fen": quote["max_fen"],
            })
        return {"kind": "taxi_quote", "quote_status": data.get("quote_status", "current"),
                "quote_scope": "vehicle", "from_id": basis.get("from_id"), "to_id": basis.get("to_id"),
                "from_label": basis.get("from_label"),
                "to_label": basis.get("to_label"), "departure_at": basis.get("departure_at"),
                "vehicle_class": basis.get("vehicle_class"), "currency": data["currency"],
                "checked_at": packet["generated_at"], "source": packet["evidence"][0]["publisher"],
                "source_url": packet["evidence"][0]["source_url"],
                "options": quotes, "provider_calls": list(self.provider_calls),
                "booking_status": "not_booked", "price_status": "estimated",
                "note": "金额是所选端点和车型的整车行前预估区间，不是最终扣款；不乘人数。"}

    async def hotel_search(self, arguments):
        arguments = {**arguments, **self.hotel_fields,
                     **{key: self.party[key] for key in ("adults", "children", "child_ages") if key in self.party}}
        check_in = date.fromisoformat(arguments["check_in"])
        today = self.clock().astimezone(BEIJING).date()
        if not 0 <= (check_in - today).days <= 365:
            raise MCPRegistryError("invalid_arguments")
        children = arguments.get("children", 0)
        ages = arguments.get("child_ages") or []
        if len(ages) != children or any(not 0 <= age <= 17 for age in ages):
            raise MCPRegistryError("invalid_arguments")
        place_id = arguments["place_id"]
        if place_id == "jiaxiulou" and re.search(r"在贵阳|贵阳市", self.question):
            # A city-wide request should compare hotels across Guiyang, with 甲秀楼 as the next stop.
            place_id = "guiyang"
        next_stop = arguments.get("next_stop_id")
        if next_stop == "jiaxiulou" or (next_stop and self.directory.get(next_stop) is not None
                                         and not self.directory.get(next_stop).coordinates
                                         and "甲秀楼" in self.question):
            next_stop = "jiaxiu-entry"
        if not next_stop:
            named = [entity for entity in self.directory.entities.values()
                     if entity.kind in {"poi", "entrance"}
                     and any(name and name in self.question for name in (entity.label, *entity.aliases))]
            if named:
                best = max(named, key=lambda entity: max(len(name) for name in (entity.label, *entity.aliases)
                                                         if name and name in self.question))
                next_stop = "jiaxiu-entry" if best.id == "jiaxiulou" else best.id
        if next_stop and self.directory.get(next_stop) is None:
            raise MCPRegistryError("location_missing_or_ambiguous")
        compare_two = bool(re.search(r"[两二2]\s*家(?:不同的?)?\s*(?:酒店|宾馆|住宿)", self.question))
        adapter = HotelAdapter(self._call("rollinggo"), self.clock, mode="live", route=self._hotel_route,
                               city_center=place_id == "guiyang" and bool(re.search(r"贵阳(?:市区|市内)|市中心", self.question)),
                               fill_details=compare_two)
        self._clear_quotes("hotel")
        packet = await adapter.query({
            "place_id": place_id, "check_in": arguments["check_in"],
            "nights": arguments["nights"], "adults": arguments["adults"], "rooms": arguments["rooms"],
            "children": children, "child_ages": ages, "next_stop_id": next_stop,
        })
        data = packet["result"]
        if data.get("kind") != "candidates" or data.get("candidate_kind") != "hotel":
            reason = next((row["error"] for row in reversed(self.provider_calls) if row.get("error")), None)
            error = MCPRegistryError(reason or data.get("reason") or "provider_error")
            error.provider_calls = list(self.provider_calls)
            raise error
        candidates = []
        for row in data["options"]:
            stay = row.get("stay_total_fen")
            cancel = dict(row.get("cancellation") or {})
            terms = cancel.get("terms") or ""
            if terms.startswith("免费取消"):
                cancel["status"] = "free"
            elif "不可免费取消" in terms or "不可取消" in terms or "不可退" in terms:
                cancel["status"] = "non_refundable"
            candidates.append({
                "hotel_id": row["id"], "label": row["label"], "room_name": row.get("room_name"),
                "address": row.get("address"), "currency": row.get("currency", "CNY"),
                "nightly_reference_fen": row.get("nightly_reference_fen"), "stay_total_fen": stay,
                "cancellation": cancel, "next_stop_leg": row.get("next_stop_leg"),
                "inventory_detail": row.get("inventory_detail"), "price_scope": (data.get("price_meaning") or ""),
                "missing_costs": row.get("missing_costs", []),
            })
            if stay is not None:
                self._record("hotel", f"hotel:{row['id']}", "amount", {
                    "category": "hotel", "label": f"住宿（{row['label']}）", "currency": row.get("currency", "CNY"),
                    "amount_fen": stay, "note": "供应商返回的整段入住总价。",
                })
            else:
                self._record("hotel", f"hotel:{row['id']}", "missing", {
                    "category": "hotel", "label": f"住宿（{row['label']}）", "currency": row.get("currency", "CNY"),
                    "amount_fen": None, "nightly_reference_fen": row.get("nightly_reference_fen"),
                })
        details = sum(bool(row["room_name"]) for row in candidates)
        detail_target = 2 if compare_two else len(candidates)
        detail_status = "complete" if details == detail_target else "partial" if details else "missing"
        missing_fields = []
        if re.search(r"总价|总额|一共|合计", self.question) and any(row["stay_total_fen"] is None for row in candidates):
            missing_fields.append("stay_total_fen")
        if re.search(r"退订|退改|退费|取消|可退", self.question) and any(
                not row["cancellation"].get("terms") for row in candidates):
            missing_fields.append("cancellation")
        return {"kind": "hotel_candidates", "detail_status": detail_status, "missing_requested_fields": missing_fields,
                "check_in": arguments["check_in"],
                "check_out": (check_in + timedelta(days=arguments["nights"])).isoformat(),
                "nights": arguments["nights"], "adults": arguments["adults"], "rooms": arguments["rooms"],
                "children": children, "child_ages": ages, "place_id": place_id,
                "next_stop_id": next_stop, "candidates": candidates,
                "provider_calls": list(self.provider_calls), "booking_status": "not_booked",
                "inventory_status": "unverified",
                "note": "房型与价格来自本次搜索后的详情查询；只有供应商明确 totalPrice 才是整段入住总价，否则保持 null。家庭入住政策、库存和退改须另行确认。"}

    def _policy_document(self):
        return json.loads(POLICY_PATH.read_text(encoding="utf-8"))

    def _season(self, document, day):
        for season in document["seasons"]:
            start, end = season["from"], season["to"]
            if (start <= end and start <= day.strftime("%m-%d") <= end) or (
                    start > end and (day.strftime("%m-%d") >= start or day.strftime("%m-%d") <= end)):
                return season
        raise MCPRegistryError("policy_season_missing")

    async def family_fare(self, arguments):
        arguments = {**arguments, **{key: self.party[key] for key in ("adults", "child_ages") if key in self.party}}
        document = self._policy_document()
        day = date.fromisoformat(arguments["date"])
        season = self._season(document, day)
        policy = dict(document["policy"])
        policy["adult_fen"] = season["adult_fen"]
        ages = list(arguments.get("child_ages") or [])
        heights = list(arguments.get("child_heights_mm") or [])
        if heights and len(heights) != len(ages):
            raise MCPRegistryError("invalid_arguments")
        if not heights:
            heights = [None] * len(ages)
        students = list(arguments.get("children_students") or [False] * len(ages))
        if len(students) != len(ages):
            raise MCPRegistryError("invalid_arguments")
        older = list(arguments.get("older_ages") or [])
        shuttle = document["extras"]["shuttle"]
        lines, question = quote_family(
            arguments.get("adults", 0), heights, policy, shuttle["unit_fen"], child_ages=ages,
            older_ages=older, target_date=day.isoformat(), data_mode="snapshot",
            shuttle_evidence_ids=tuple(shuttle["evidence_ids"]),
        )
        conditions, alternatives, student_free = [], [], 0
        for index, (line, age) in enumerate(zip([row for row in lines if row["item_id"].startswith("child-")],
                                                ages), 1):
            if line["unit_fen"] is None and age is not None:
                if 6 <= age <= 18 and students[index - 1]:
                    line.update(unit_fen=0, subtotal_fen=0, price_status="free_by_policy",
                                eligibility={"status": "free_by_policy_student",
                                             "policy_id": policy["policy_id"],
                                             "condition": "凭有效学生证明或学生证件"})
                    student_free += 1
                    conditions.append(f"{age} 岁儿童按在校学生凭学生证免门票。")
                elif age >= 6:
                    line.update(unit_fen=season["adult_fen"], subtotal_fen=season["adult_fen"],
                                price_status="known",
                                eligibility={"status": "no_child_discount", "policy_id": policy["policy_id"]})
                    conditions.append(f"{age} 岁儿童若无学生证明，按成人门票 {season['adult_fen']/100:g} 元计。")
        for line, age in zip([row for row in lines if row["item_id"].startswith("older-")], older):
            if line["unit_fen"] is None:
                line.update(unit_fen=season["adult_fen"], subtotal_fen=season["adult_fen"],
                            price_status="known",
                            eligibility={"status": "no_older_discount", "policy_id": policy["policy_id"]})
                conditions.append(f"{age} 岁未达到 65 周岁门票免费条件，按成人票计。")
        student_eligible = [age is not None and 6 <= age <= 18 and not flag
                            for age, flag in zip(ages, students)]
        potential_saving = season["adult_fen"] * sum(student_eligible)
        summary = summarize_costs(lines)
        self._clear_quotes("fare")
        for line in lines:
            self._record("fare", f"fare:{line['item_id']}",
                         "missing" if line["subtotal_fen"] is None else "amount", {
                             "category": line["category"],
                             "label": {"adults": "成人门票", "shuttle": "观光车"}.get(
                                 line["item_id"], "儿童门票" if line["item_id"].startswith("child-")
                                 else "老人门票" if line["item_id"].startswith("older-") else line["item_id"]),
                             "currency": line["currency"], "amount_fen": line["subtotal_fen"],
                             "unit_fen": line["unit_fen"], "quantity": line["quantity"],
                         })
        if student_free:
            alternatives.append({"condition": "儿童无学生证明时",
                                 "total_fen": summary["total_fen"] + season["adult_fen"] * student_free
                                 if summary["total_fen"] is not None else None,
                                 "extra_fen": season["adult_fen"] * student_free})
        if potential_saving:
            alternatives.append({"condition": "儿童凭有效学生证明时",
                                 "total_fen": summary["total_fen"] - potential_saving
                                 if summary["total_fen"] is not None else None,
                                 "saving_fen": potential_saving})
        missing = []
        if any(age is None for age in ages):
            missing.append("child_age")
        if any(line["unit_fen"] is None for line in lines):
            missing.extend(key for key in summary["missing_costs"] if key not in missing)
        sources = [{key: row[key] for key in ("evidence_id", "url", "publisher", "excerpt")}
                   for row in document["sources"]]
        return {"kind": "family_fare", "park_id": document["park_id"], "park_label": document["park_label"],
                "date": day.isoformat(), "season": {"id": season["id"], "label": season["label"],
                                                    "adult_fen": season["adult_fen"]},
                "policy_id": policy["policy_id"], "effective_from": policy["effective_from"],
                "effective_to": policy["effective_to"], "lines": lines, "totals": summary,
                "conditions": conditions, "alternatives": alternatives,
                "sources": sources, "missing_fields": missing, "provider_calls": [],
                "note": "门票与观光车分项；观光车属特许经营项目，不在 2026 年门票免费政策内。扶梯为可选，未计入。"}

    async def _amap_places(self, anchor, keywords, region="贵阳"):
        key = self.settings.get("AMAP_KEY") if self.settings else setting("AMAP_KEY")
        if not key:
            raise ProviderFailure("unbound", "amap_key")
        latitude, longitude = gcj02(anchor["latitude"], anchor["longitude"])
        started = clock_time.monotonic()
        try:
            async with httpx2.AsyncClient(timeout=bounded_timeout(15), follow_redirects=False) as client:
                with dispatch("amap_place_http"):
                    response = await client.get("https://restapi.amap.com/v5/place/text", params={
                        "key": key, "keywords": keywords, "region": region, "city_limit": "true",
                        "page_size": "10", "show_fields": "business", "location": f"{longitude},{latitude}",
                        "sortrule": "distance",
                    })
                response.raise_for_status()
                payload = response.json()
        except DispatchLimit as error:
            raise ProviderFailure("unbound", error.code) from None
        except (httpx2.HTTPError, ValueError):
            self.provider_calls.append({"service": "amap-place", "tool": "place/text",
                                        "transport_status": "error", "error": "provider_error",
                                        "elapsed_ms": round((clock_time.monotonic() - started) * 1000)})
            raise ProviderFailure("provider_error", "amap_place") from None
        pois = payload.get("pois") if isinstance(payload, dict) else None
        if payload.get("status") != "1" or not isinstance(pois, list):
            self.provider_calls.append({"service": "amap-place", "tool": "place/text",
                                        "transport_status": "error", "error": "amap_status"})
            raise ProviderFailure("provider_error", "amap_status")
        self.provider_calls.append({"service": "amap-place", "tool": "place/text",
                                    "transport_status": "returned", "response_sha256": hash_payload(payload),
                                    "count": len(pois),
                                    "elapsed_ms": round((clock_time.monotonic() - started) * 1000)})
        return pois, (latitude, longitude)

    async def _originals(self, food, place_label):
        if not self.food or self.originals is None:
            return []
        try:
            body = await self._invoke("travel-search", "search_travel_sources", {
                "query": f"{place_label} {food} 到访 评价", "subject": food, "limit": 2,
                "source_domains": sorted(PUBLIC_MEDIA),
            })
        except ProviderFailure:
            return []
        urls = [row["url"] for row in body.get("sources", [])
                if isinstance(row.get("url"), str) and urlsplit(row["url"]).hostname in PUBLIC_MEDIA]
        results = []
        for url in list(dict.fromkeys(urls))[:2]:
            try:
                data = await self.originals(url)
            except Exception:
                continue
            if getattr(data, "status", None) == "success":
                results.append(material_visit(data.data, food))
        return results

    async def dining_search(self, arguments):
        requested = arguments["place_id"]
        place = self.directory.get(requested)
        if place is None:
            matches = [entity for entity in self.directory.resolve(requested)
                       if entity.kind in {"entrance", "poi"} and entity.coordinates]
            place = matches[0] if len(matches) == 1 else None
        if place is not None and place.id == "jiaxiulou":
            place = self.directory.get("jiaxiu-entry")
        if place is None and "甲秀楼" in requested:
            place = self.directory.get("jiaxiu-entry")
        if place is None or not place.coordinates:
            raise MCPRegistryError("location_missing_or_ambiguous")
        try:
            meal = datetime.fromisoformat(arguments["meal_at"]).replace(tzinfo=BEIJING)
        except ValueError:
            raise MCPRegistryError("invalid_arguments") from None
        region = {"黔南": "黔南布依族苗族自治州", "黔东南": "黔东南苗族侗族自治州"}.get(place.region, place.region)
        region_args = (region,) if region and region != "贵阳" else ()
        self._clear_quotes("dining")
        pois, (anchor_lat, anchor_lon) = await self._amap_places(place.coordinates, "餐厅", *region_args)
        rows = []
        for poi in pois:
            name = poi.get("name")
            location = poi.get("location")
            if not isinstance(name, str) or not name or not isinstance(location, str) or "," not in location:
                continue
            try:
                longitude, latitude = (float(value) for value in location.split(",", 1))
            except ValueError:
                continue
            distance = distance_between(anchor_lat, anchor_lon, latitude, longitude)
            if distance > 1200:
                continue
            business = poi.get("business") if isinstance(poi.get("business"), dict) else {}
            cost = business.get("cost")
            try:
                cost_fen = int(round(float(cost) * 100)) if cost not in {None, ""} else None
            except (TypeError, ValueError):
                cost_fen = None
            hours = business.get("opentime_week") or business.get("opentime_today")
            rows.append({
                "id": "food-" + str(poi.get("id") or len(rows)),
                "label": name, "address": poi.get("address"), "distance_m": distance,
                "distance_scope": "straight_line_gcj02", "walk_min": None,
                "price_per_person_fen": cost_fen, "price_scope": "平台人均参考，非最终消费",
                "platform_rating": business.get("rating"), "phone": business.get("tel"),
                "snapshot_hours": hours, "snapshot_at": format_time(self.clock()),
                "opening_status": "unconfirmed", "promotion_status": "unconfirmed",
                "sponsored_claims": [], "independent_reviews": [], "verified_facts": [],
                "uncertainties": ["口味", "排队", "目标日营业", "过敏原"],
                "reason": f"距离{place.label}直线约 {distance} 米；营业与口味待核实。",
            })
        rows.sort(key=lambda row: (row["distance_m"], row["label"]))
        rows = rows[:5]
        for row in rows[:2]:
            originals = await self._originals(row["label"], place.label)
            inspected = food_evidence(list(originals or ()), {"id": row["id"], "label": row["label"]},
                                      meal, self.clock(), "live")
            for item, role in inspected:
                if role == "independent_reviews":
                    row["independent_reviews"].append(item["evidence_id"])
                elif role == "sponsored_claims":
                    row["sponsored_claims"].append(item["evidence_id"])
                    row["promotion_status"] = "declared"
        self._record("dining", "dining:meal", "missing", {
            "label": COST_CATEGORIES["dining"], "currency": "CNY", "amount_fen": None,
            "per_person_options": [{"label": row["label"], "price_per_person_fen": row["price_per_person_fen"]}
                                   for row in rows if row["price_per_person_fen"] is not None],
        })
        return {"kind": "dining_candidates", "place_id": place.id, "place_label": place.label,
                "meal_at": format_time(meal), "party_size": arguments.get("party_size"),
                "budget_fen": arguments.get("budget_fen"), "preferences": arguments.get("preferences", []),
                "candidates": rows, "provider_calls": list(self.provider_calls),
                "booking_status": "not_booked", "inventory_status": "unverified",
                "note": "最多 5 家按直线距离排序；平台人均和营业时间只是查询快照。推广与独立到访分别标记，"
                        "没有独立资料时不声称口碑证实，也不保证目标日营业或无过敏交叉接触。"}

    def _clear_quotes(self, kind):
        for key in [key for key, row in self.ledger.items() if row["kind"] == kind]:
            del self.ledger[key]

    def _record(self, kind, key, record_type, values):
        self.ledger[key] = {"kind": kind, "record": record_type,
                            "condition_version": self.quote_versions.get(kind, 0),
                            "recorded_at": self.clock().isoformat(), **values}

    async def cost_summary(self, arguments):
        totals, ranges, missing, items, active = {}, [], [], [], []
        categories = arguments.get("categories", [])
        now = self.clock().timestamp()
        for key, item in list(self.ledger.items()):
            if item.get("condition_version", 0) != self.quote_versions.get(item["kind"], 0):
                self.ledger.pop(key, None)
                continue
            try:
                age = now - datetime.fromisoformat(item.get("recorded_at", "")).timestamp()
                if age >= (5 if item["kind"] == "taxi" else 30) * 60:
                    self.ledger.pop(key, None)
                    continue
            except ValueError:
                self.ledger.pop(key, None)
                continue
            if not categories or item["kind"] in categories:
                active.append(item)
        present = {item["kind"] for item in active}
        missing.extend(COST_CATEGORIES[kind] for kind in categories if kind not in present)
        hotels = [item for item in active if item["kind"] == "hotel"]
        selection = re.match(r"\s*(?:我(?:们)?)?\s*(?:就选|(?:已经)?选定|已选|确定选)\s*([^，。；！？\n]+)",
                             self.question)
        hotel_name = arguments.get("selected_hotel") or (selection[1].strip() if selection else None)
        selected = [item for item in hotels if
                    item.get("label", "").removeprefix("住宿（").removesuffix("）") == hotel_name]
        alternatives = len(hotels) > 1 and len(selected) != 1
        alternative_items = []
        if alternatives:
            missing.append("住宿候选待选")
        for item in active:
            record = item["record"]
            entry = {key: value for key, value in item.items() if key not in {"record", "condition_version"}}
            items.append(entry)
            if item["kind"] == "hotel" and (alternatives or len(selected) == 1 and item != selected[0]):
                alternative_items.append(entry)
                continue
            if record == "range":
                ranges.append(entry)
                continue
            if record == "missing" or entry.get("amount_fen") is None:
                missing.append(entry.get("label") or entry.get("kind"))
                continue
            currency = entry.get("currency", "CNY")
            totals[currency] = totals.get(currency, 0) + entry["amount_fen"]
        known = totals.get("CNY", 0)
        total = known if not missing and not ranges and set(totals) == {"CNY"} else None
        return {"kind": "cost_summary", "currency_totals": totals, "known_lower_fen": known,
                "total_fen": total, "range_items": ranges, "missing_items": missing,
                "items": items, "alternative_items": alternative_items,
                "note": "单一总额只汇总已确定的人民币项目。保留区间、缺项、住宿备选和其他币种。"}

    async def call(self, tool, arguments):
        name = tool["original_name"]
        if not Draft202012Validator(tool["input_schema"]).is_valid(arguments):
            raise MCPRegistryError("invalid_arguments")
        try:
            if name == "taxi_points":
                return await self.taxi_points(arguments)
            if name == "taxi_quote":
                return await self.taxi_quote(arguments)
            if name == "hotel_search":
                return await self.hotel_search(arguments)
            if name == "family_fare":
                return await self.family_fare(arguments)
            if name == "cost_summary":
                return await self.cost_summary(arguments)
            if name == "dining_search":
                return await self.dining_search(arguments)
        except ProviderFailure as error:
            raise MCPRegistryError(error.status, reason=error.reason) from None
        except (KeyError, TypeError, ValueError):
            raise MCPRegistryError("invalid_arguments") from None
        raise MCPRegistryError("authorization")


def _provider_status(error):
    if error.code == "timeout":
        return "timeout"
    if error.code == "rate_limited":
        return "rate_limited"
    if error.code == "auth_failed":
        return "auth_failed"
    if error.code == "business" and error.reason == "no_results":
        return "empty"
    return "provider_error"
