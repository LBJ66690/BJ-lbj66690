"""Catalog-grounded weather and route tools backed by the discovered M07 providers."""
import re
import time
from dataclasses import asdict
from datetime import date, datetime

from jsonschema import Draft202012Validator

from backend.dispatch_budget import DispatchLimit, retry_dispatch_scope
from backend.retry_policy import RetryPolicy, retry_chain, retry_chain_active
from backend.tools.registry import MCPRegistryError
from travel_catalog import public_catalog
from travel_transport import FlightAdapter, RailAdapter, WeatherAdapter, Result, hash_payload, rail_option, read, source
from .airport_arguments import normalize_airport
from .dates import clock as travel_clock, date_spans
from .journey import location, parse_route, route_matches, route_point
from .memory import NUMBER, number
from .notice_verification import question_dates
from travel_transport_skills import route_waypoints

RAIL_SERVICE = "12306"
RAIL_TICKETS = "get-tickets"
RAIL_STATION_CODES = "get-station-code-by-names"
PROVIDERS = {"open-meteo": "weather_forecast", "osm": "route", RAIL_SERVICE: RAIL_TICKETS}


def has_numeric_door_to_door_total(text):
    """Identify unsupported whole-trip totals while allowing segment estimates and fares."""
    amount = r"[0-9０-９零〇一二两三四五六七八九十百千万]+(?:[.．][0-9０-９]+)?"
    time = rf"{amount}\s*(?:分钟|小时|天|分(?=钟|\s|[，。；、]|$))"
    price = rf"(?:(?:[¥￥]|CNY|RMB)\s*{amount}|{amount}\s*(?:元|块|CNY|RMB))"
    join = r"[^。；，、！？：:\n0-9０-９]{0,16}(?:[:：]\s*)?"
    time_label = r"(?:(?:全程|门到门)(?:总)?(?:耗时|时长|时间|用时|需)?|总(?:耗时|时长|用时))"
    price_label = r"(?:(?:全程|门到门)(?:总)?(?:价格|费用|票价|花费|需)?|总(?:价|费用|花费))"
    return bool(re.search(rf"(?:{time_label}{join}{time}|{price_label}{join}{price})", text, re.I))


def public_transport_intent(question):
    return bool(re.search(r"公共交通", question) and re.search(r"(?:从|由).+?(?:到|至|去|前往)", question))


def transport_comparison_intent(question):
    return bool(rail_intent(question) and re.search(r"飞机|航班", question))


def city_pair(directory, question):
    route = parse_route(question, directory)
    pair = tuple(location(directory, route, side) for side in ("origin", "destination"))
    return pair if pair[0] != pair[1] and all(point and point.kind == "city" and point.station_id for point in pair) else None


def requested_adults(question):
    match = re.search(rf"({NUMBER})\s*(?:个|位)?\s*(?:成人|大人)", question)
    return number(match[1]) if match else 1


def rail_intent(question):
    if re.search(r"(?:不用|不要|别|无需)\s*(?:查|查询)\s*(?:高铁|动车|火车|列车|铁路|12306|二等座|一等座)", question, re.I):
        return False
    return bool(re.search(r"高铁(?!站)|动车|火车|列车|铁路(?!局|集团|公司|博物馆|历史|文化)|12306|[一二]等座",
                          question, re.I) or public_transport_intent(question))


def flight_only_intent(question):
    if not re.search(r"航班|机票|飞机|直飞", question) or rail_intent(question):
        return False
    if re.search(r"(?:只|仅)(?:查|查询)(?:一下)?(?:航班|机票)", question):
        return True
    return not re.search(r"酒店|住宿|房价|打车|接驳|公共交通|天气|景区|门票|行程规划", question)


def rail_only_intent(question):
    return rail_intent(question) and not re.search(r"飞机|航班|天气|地图|接驳|打车|酒店|步行|公共交通|怎么走|怎么去|路线", question)


TOOL_SCHEMAS = {
    RAIL_TICKETS: {
        "origin": {"type": "string", "minLength": 1, "maxLength": 60},
        "destination": {"type": "string", "minLength": 1, "maxLength": 60},
        "date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
    },
    "weather_forecast": {
        "place": {"type": "string", "minLength": 1, "maxLength": 100},
        "date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
        "hourly": {"type": "boolean", "description": "需要核对某个时段时传 true。读取对应时段原值；仅有全天数据时，说明该时段待核实。"},
    },
    "route": {
        "origin": {"type": "string", "minLength": 1, "maxLength": 100},
        "destination": {"type": "string", "minLength": 1, "maxLength": 100},
        "mode": {"enum": ["car", "walk"]},
    },
}
DESCRIPTIONS = {
    RAIL_TICKETS: "12306 实际列车查询。填用户给出的出发站、到达站及北京时间日期。出发与到达站不可交换。座席为单张参考，门到门费用及末段未查时保持未知。",
    "weather_forecast": (
        "指定地点和日期的天气预报。place 填用户问到的地点，date 用北京时间 YYYY-MM-DD。"
        "需要具体时段时传 hourly=true。引用对应时段的气温原值和最大降雨概率；全天值单独标明。"
        "直接回答游客问的时段，照该时段回执写名称和起止时间。其他时段若只用于穿衣建议，可以定性说明。"
        "最大降雨概率是该时段各小时概率的最大值，不说明雨量或雨量分布。"
        "没有对应时段回执时说明待核实，可按全天预报给有条件的衣伞建议。"
    ),
    "route": "查询两点间的 OSM 路线。origin 与 destination 支持地点目录中的 id 或名称。若已有地点结果，使用所选起终点的 id；多个候选仍需用户选择时先询问。mode 为 car 或 walk。结果含实际使用的起终点、distance_m（米）和 duration_s（秒），是静态路网估算。",
}


def adapt_catalog(entries):
    station_alias = next((entry["alias"] for entry in entries
                          if entry["service_id"] == RAIL_SERVICE and entry["original_name"] == RAIL_STATION_CODES), None)
    for entry in entries:
        name = entry["original_name"]
        tripmatch = (entry["service_id"], name) == ("flights", "searchTrainTickets")
        if tripmatch:
            name = RAIL_TICKETS
            entry = {**entry, "original_name": name, "provider_tool": "searchTrainTickets"}
        if entry["service_id"] == RAIL_SERVICE:
            if name != RAIL_TICKETS or station_alias is None:
                continue
            entry = {**entry, "station_alias": station_alias}
        if not tripmatch and PROVIDERS.get(entry["service_id"]) != name:
            yield entry
            continue
        properties = TOOL_SCHEMAS[name]
        yield {**entry, "description": DESCRIPTIONS[name].replace("12306", "飞常准 Tripmatch") if tripmatch else DESCRIPTIONS[name],
               "provider_schema": entry["input_schema"],
               "input_schema": {"type": "object", "additionalProperties": False,
                                "properties": properties,
                                "required": [field for field in properties if field != "hourly"]}}


def weather_periods(hourly):
    """Summarize only time windows with all expected local China hourly readings."""
    by_time = {row["at"][11:16]: row for row in hourly}
    periods = {}
    for label, start, stop in (("凌晨", 0, 6), ("上午", 6, 12), ("下午", 12, 18), ("晚上", 18, 24)):
        times = [f"{hour:02d}:00" for hour in range(start, stop)]
        if all(at in by_time for at in times):
            rows = [by_time[at] for at in times]
            temperatures = [row["temperature_c"] for row in rows]
            periods[label] = {"from": times[0], "through": times[-1],
                              "temperature_c": [min(temperatures), max(temperatures)],
                              "rain_probability_pct": max(row["rain_probability_pct"] for row in rows)}
    return periods


def tripmatch_rail(payload, stations, day, adults, children, clock):
    names = tuple(station.label.removesuffix("站") for station in stations)
    rows = payload.get("trains") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return Result("invalid_response")
    options = {}
    for row in rows:
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in ("fromStation", "toStation")):
            return Result("invalid_response")
        if (row.get("fromStation"), row.get("toStation")) != names:
            continue
        try:
            depart, arrive = (datetime.fromtimestamp(row[field], clock.tzinfo) for field in ("fromTimeStamp", "toTimeStamp"))
            if depart.strftime("%H:%M") != row["fromTime"] or arrive.strftime("%H:%M") != row["toTime"]:
                raise ValueError
            normalized = dict(start_train_code=row["trainNumber"], from_station=names[0], to_station=names[1],
                              start_date=depart.date().isoformat(), start_time=row["fromTime"],
                              arrive_date=arrive.date().isoformat(), arrive_time=row["toTime"],
                              prices=[dict(seat_name=seat["seatName"], price=seat.get("seatPrice"), num=seat.get("ticketLeft"))
                                      for seat in row["seatLists"]])
            item = rail_option(normalized, names, (row["fromTccode"], row["toTccode"]), day, adults, children)
            if item is None:
                raise ValueError
        except (TypeError, ValueError, KeyError, OSError, OverflowError):
            return Result("invalid_response")
        options.setdefault(item["id"], item)
    if not options:
        return Result("empty", reason="empty_result")
    evidence = source("tripmatch", day, clock.isoformat(), "live", rows, "飞常准返回的指定站点、日期和席别快照。")
    return Result("success", dict(options=list(options.values())[:8], evidence=[evidence]))


class TransportCalls:
    def __init__(self, registry, user_messages, catalog=(), *, route=None, party=None, dates=None,
                 weather_reference=None, weather_city=None):
        self.registry = registry
        self.directory = public_catalog()
        self.user_text = "\n".join(user_messages).casefold()
        self.question = user_messages[-1]
        self.weather_reference = weather_reference if weather_reference is not None else next(
            (message for message in reversed(user_messages[:-1]) if re.search(r"天气|预报|下雨|降雨", message)), "")
        self.weather_city = weather_city
        self.route = parse_route(self.question, self.directory) if route is None else route
        self.origin = location(self.directory, self.route, "origin")
        self.destination = location(self.directory, self.route, "destination")
        self.route_origin = route_point(self.directory, self.origin)
        self.party = party
        self.dates = dates
        self.tools = {entry["original_name"]: entry for entry in catalog}
        self.flight_airports = set()

    def weather_point(self, requested):
        place = re.sub(r"^贵阳(?:市)?\s*", "", requested.strip())
        if place in {"甲秀楼", "jiaxiulou", "甲秀楼一带", "甲秀楼附近"} and "甲秀楼" in self.question:
            return self.directory.get("jiaxiu-entry")
        cities = self.directory.resolve(requested, kind="city")
        context = self.question
        if re.search(r"刚才|接着|那|户外.*调整", self.question):
            context += "\n" + self.weather_reference
        city_from_candidate = self.weather_city and not any(
            point.label in self.question for point in self.directory.entities.values()
            if point.kind in {"city", "poi"}
        )
        if (len(cities) == 1 and cities[0].id == "guiyang"
                and ((city_from_candidate and self.weather_city == cities[0].label)
                     or re.search(r"贵阳(?:市)?(?!北站|东站|站|机场|龙洞堡)", context))):
            return self.directory.get("jiaxiu-entry")
        try:
            return self.point(requested, {"poi", "entrance", "city"})
        except MCPRegistryError:
            matches = [point for point in self.directory.entities.values()
                       if point.kind in {"poi", "entrance"} and point.coordinates
                       and any(name in self.question for name in (point.label, *point.aliases))]
            if len(matches) == 1:
                return matches[0]
            raise

    def clock(self):
        return travel_clock()

    def point(self, requested, kinds):
        matches = [point for point in self.directory.resolve(requested)
                   if point.kind in kinds and point.coordinates
                   and any(name.casefold() in self.user_text for name in (point.label, *point.aliases))]
        if len(matches) != 1:
            raise MCPRegistryError("location_missing_or_ambiguous")
        return matches[0]

    def route_station(self, requested):
        direct = self.directory.resolve(requested)
        if len(direct) == 1:
            point = direct[0]
            if point.kind == "station":
                return point
            if point.station_id:
                return self.directory.get(point.station_id)
        cities = [city for city in self.directory.entities.values()
                  if city.kind == "city" and city.station_id
                  and any(name in requested for name in (city.label, *city.aliases))]
        if len(cities) == 1:
            return self.directory.get(cities[0].station_id)
        anchored = [(len(name), point) for point in self.directory.entities.values()
                    if point.kind in {"station", "poi", "entrance"}
                    for name in (point.label, *point.aliases) if name in requested]
        longest = max((length for length, _ in anchored), default=0)
        stations = []
        for length, point in anchored:
            if length != longest:
                continue
            station = point if point.kind == "station" else self.directory.get(point.station_id) if point.station_id else None
            if station is not None and station not in stations:
                stations.append(station)
        return stations[0] if len(stations) == 1 else None

    def reference_target(self, requested, origin):
        try:
            return self.point(requested, {"poi", "entrance", "station", "airport", "parking"})
        except MCPRegistryError as error:
            matches = [point for point in self.directory.resolve(requested) if point.coordinates]
            if len(matches) != 1:
                raise error
            target = matches[0]
            allowed = set(self.flight_airports)
            if origin.kind == "city":
                allowed.update((origin.station_id, origin.airport_id))
            elif origin.id == "jiaxiu-entry":
                allowed.update(city.station_id for city in self.directory.entities.values()
                               if city.kind == "city" and city.label == origin.region)
            if target.id not in allowed:
                raise error
            return target

    def flight_arguments(self, arguments):
        params = dict(arguments)
        if self.origin and self.destination:
            if any(point.kind not in {"city", "airport"} for point in (self.origin, self.destination)):
                raise MCPRegistryError("location_missing_or_ambiguous")
            for side, point in (("origin", self.origin), ("destination", self.destination)):
                if arguments.get(side) != normalize_airport(point.label, self.directory):
                    raise MCPRegistryError(f"{side}_mismatch")
        if self.dates and (len(self.dates) != 1 or params.get("depart_date") not in self.dates):
            raise MCPRegistryError("unverified_target_date")
        if self.party and "adults" in self.party:
            params["adults"] = self.party["adults"]
        return params

    async def flight(self, tool, arguments):
        pair = (self.origin, self.destination)
        if any(point is None or point.kind not in {"city", "airport"} for point in pair):
            raise MCPRegistryError("location_missing_or_ambiguous")
        expected = tuple(normalize_airport(point.label, self.directory) for point in pair)
        if (arguments.get("origin"), arguments.get("destination")) != expected:
            raise MCPRegistryError("origin_mismatch")
        dates = question_dates(self.question) if self.dates is None else self.dates
        day = arguments.get("depart_date")
        if len(dates) != 1 or day not in dates:
            raise MCPRegistryError("unverified_target_date")
        adults = (self.party or {}).get("adults", requested_adults(self.question))
        if not 1 <= adults <= 9 or arguments.get("adults") != adults:
            raise MCPRegistryError("invalid_arguments")
        points = [self.directory.get(code.lower()) for code in expected]
        if any(point is None or point.kind != "airport" for point in points):
            raise MCPRegistryError("unresolved_airport")
        provider_calls = []

        async def primary(_name, params):
            started = time.monotonic()
            try:
                data = await self.registry.call(tool["alias"], params)
            except Exception as error:
                provider_calls.append({"tool": "search_flights", "parameters": params, "transport_status": "error",
                                       "error": getattr(error, "code", type(error).__name__),
                                       "elapsed_ms": round((time.monotonic() - started) * 1000)})
                if (isinstance(error, MCPRegistryError)
                        and (error.code == "timeout" or (error.code == "business" and error.reason == "timeout"))):
                    raise TimeoutError() from None
                if isinstance(error, MCPRegistryError) and error.code == "business" and error.reason in {"no_results", "unpriced"}:
                    raise MCPRegistryError(error.reason) from None
                raise
            raw = data.get("result", data)
            provider_calls.append({"tool": "search_flights", "parameters": params, "transport_status": "returned",
                                   "response_sha256": hash_payload(raw),
                                   "elapsed_ms": round((time.monotonic() - started) * 1000)})
            return raw

        policy = RetryPolicy(read_only=True, max_attempts=1 if retry_chain_active() else 2)
        adapter = FlightAdapter(self.directory, primary, None, self.clock, mode="live")
        for attempt in range(1, policy.max_attempts + 1):
            try:
                with retry_chain(), retry_dispatch_scope(enabled=attempt > 1):
                    result = await adapter.query(
                        points[0].id, points[1].id, day, adults=adults, currency=arguments.get("currency", "CNY"))
            except MCPRegistryError as error:
                decision = policy.decide(error.code, attempt, error.retry_after)
                if not decision.retryable:
                    error.provider_calls = list(provider_calls)
                    raise
            else:
                decision = policy.decide(result.status, attempt)
                if not decision.retryable:
                    break
            if provider_calls:
                provider_calls[-1]["retry_policy"] = asdict(decision)
            try:
                await policy.wait(decision, kind="mcp")
            except DispatchLimit as stop:
                error = MCPRegistryError(stop.code)
                error.provider_calls = list(provider_calls)
                raise error from None
        if result.status != "success":
            error = MCPRegistryError(result.reason or result.status)
            error.provider_calls = list(provider_calls)
            raise error
        options = result.data["options"]
        for option in options:
            for leg in option["legs"]:
                self.flight_airports.update((leg["from_id"].lower(), leg["to_id"].lower()))
        evidence = result.data["evidence"][0]
        checked_at = evidence["collected_at"]
        return {"origin": expected[0], "destination": expected[1], "date": day, "adults": adults,
                "currency": options[0]["currency"], "options": options, "checked_at": checked_at,
                "evidence": result.data["evidence"], "provider_calls": provider_calls,
                "source_url": evidence["source_url"], "publisher": evidence["publisher"],
                "party_status": "known" if all(row["party_status"] == "known" for row in options) else "unknown",
                "tax_status": "unknown", "door_to_door_min": None, "total_fen": None,
                "note": "per_traveler_base_fen 是单人裸票参考，税费未含，不能当作多人总价。reference_fen 仅在 party_status=known 时是全组机票参考；机场接驳、候机缓冲、门到门总价与耗时待核实。"}

    async def rail(self, tool, arguments, *, full_schedule=False):
        stations = []
        basis = "explicit_stations"
        for point, key in zip((self.origin, self.destination), ("origin", "destination")):
            if point is None:
                raise MCPRegistryError("location_missing_or_ambiguous")
            if point.kind == "station":
                station = point
            elif point.kind == "city" or public_transport_intent(self.question):
                station = self.directory.get(point.station_id)
                basis = ("catalog_public_transport_reference_stations" if public_transport_intent(self.question)
                         else "catalog_city_reference_stations")
            else:
                station = None
            if station is None:
                raise MCPRegistryError("location_missing_or_ambiguous")
            if not route_matches(self.directory, arguments[key], point, station):
                raise MCPRegistryError("origin_mismatch")
            stations.append(station)
        dates = question_dates(self.question) if self.dates is None else self.dates
        day = arguments["date"]
        if len(dates) != 1 or day not in dates:
            raise MCPRegistryError("unverified_target_date")
        if not 0 <= (date.fromisoformat(day) - self.clock().date()).days < 15:
            raise MCPRegistryError("out_of_window")
        adults = (self.party or {}).get("adults", requested_adults(self.question))
        children = (self.party or {}).get("children", 0)
        if not 1 <= adults <= 30:
            raise MCPRegistryError("invalid_arguments")

        provider_calls = []

        async def invoke(name, params):
            alias = tool["station_alias"] if name == RAIL_STATION_CODES else tool["alias"]
            policy = RetryPolicy(read_only=True, max_attempts=1 if retry_chain_active() else 2)
            for attempt in range(1, policy.max_attempts + 1):
                started = time.monotonic()
                entry = {"tool": name, "parameters": params, "attempt": attempt}
                provider_calls.append(entry)
                try:
                    with retry_chain(), retry_dispatch_scope(enabled=attempt > 1):
                        data = await self.registry.call(alias, params)
                    raw = data.get("result", data) if isinstance(data, dict) else data
                    entry.update(status="returned", response_sha256=hash_payload(raw))
                    return raw
                except MCPRegistryError as error:
                    entry.update(status="failed", error=error.code)
                    decision = policy.decide(error.code, attempt, error.retry_after)
                    entry["retry_policy"] = asdict(decision)
                    if not decision.retryable:
                        error.provider_calls = provider_calls
                        raise
                finally:
                    entry["elapsed_ms"] = round((time.monotonic() - started) * 1000)
                try:
                    await policy.wait(decision, kind="mcp")
                except DispatchLimit as stop:
                    error = MCPRegistryError(stop.code)
                    error.provider_calls = provider_calls
                    raise error from None

        if tool.get("provider_tool") == "searchTrainTickets":
            cities = [point if point.kind == "city" else next(
                (city for city in self.directory.entities.values() if city.kind == "city" and city.station_id == station.id),
                self.directory.get(station.parent_id)) for point, station in zip((self.origin, self.destination), stations)]
            city_names = [(city.label if city and city.kind == "city" else station.region or
                           (self.party or {}).get(side + "_city", "")).removesuffix("市")
                          for side, city, station in zip(("origin", "destination"), cities, stations)]
            if not all(city_names):
                raise MCPRegistryError("location_missing_or_ambiguous")
            raw = await invoke("searchTrainTickets", {"from_city": city_names[0], "to_city": city_names[1], "date": day})
            result = tripmatch_rail(raw, stations, day, adults, children, self.clock())
        else:
            result = await RailAdapter(self.directory, invoke, self.clock, mode="live").query(
                stations[0].id, stations[1].id, day, adults=adults, children=children,
                full_schedule=full_schedule)
        if result.status != "success":
            error = MCPRegistryError(result.reason or result.status)
            error.provider_calls = provider_calls
            raise error
        fields = ("number", "depart_at", "arrive_at", "seats", "reference_fen", "currency")
        options = [{key: row[key] for key in fields} for row in result.data["options"]]
        return {"origin": stations[0].label, "destination": stations[1].label, "date": day,
                "adults": adults, "children": children, "currency": "CNY", "trains": options,
                "provider": result.data["evidence"][0]["publisher"],
                "source_url": result.data["evidence"][0]["source_url"], "checked_at": result.data["evidence"][0]["collected_at"],
                "evidence": result.data["evidence"], "provider_calls": provider_calls, "door_to_door_min": None,
                "total_fen": None, "last_service": None,
                "price_scope": "reference_fen 为对应车次二等座按成人数计算的全组列车段参考价，不含接驳；无二等座报价时为 null。",
                "note": "仅为列车段查询，车站接驳、进出站和候车缓冲、目的地末段及末班需分别核实。",
                "station_basis": basis}

    def weather_input(self, arguments):
        try:
            target = date.fromisoformat(arguments["date"])
        except ValueError:
            raise MCPRegistryError("invalid_arguments") from None
        spans = date_spans(self.question, now=self.clock())
        if not spans and re.search(r"刚才|接着|那|户外.*调整", self.question):
            spans = date_spans(self.weather_reference, now=self.clock())
        if len(spans) == 1 and spans[0].start == spans[0].end:
            target = spans[0].start
        elif spans and not any(span.includes(target) for span in spans):
            raise MCPRegistryError("unverified_target_date")
        if not 0 <= (target - self.clock().date()).days < 16:
            raise MCPRegistryError("out_of_window")
        point = self.weather_point(arguments["place"])
        cities = self.directory.resolve(arguments["place"].strip(), kind="city")
        city_reference = (point.id == "jiaxiu-entry" and len(cities) == 1 and cities[0].id == "guiyang")
        label = "贵阳市区" if city_reference else point.label
        coverage = ("甲秀楼附近参考点的预报网格" if city_reference
                    else point.weather_area or (f"{point.label}市区参考点的预报网格" if point.kind == "city"
                                                else f"{point.label}坐标周边"))
        return point, target, label, coverage

    async def call(self, tool, arguments, *, model_route=False, full_rail_schedule=False):
        if not Draft202012Validator(tool["input_schema"]).is_valid(arguments):
            raise MCPRegistryError("invalid_arguments")

        async def invoke(_name, params):
            data = await self.registry.call(tool["alias"], params)
            return data.get("result", data)

        if tool["original_name"] == RAIL_TICKETS:
            return await self.rail(tool, arguments, full_schedule=full_rail_schedule)
        if tool["original_name"] == "search_flights":
            return await self.flight(tool, arguments)
        if tool["original_name"] == "weather_forecast":
            point, target, label, coverage = self.weather_input(arguments)
            hourly = arguments.get("hourly", False)
            result = await WeatherAdapter(self.directory, invoke, self.clock, mode="live").query(
                point.id, target.isoformat(), hourly=hourly, allow_daily_fallback=True
            )
            if result.status != "success":
                raise MCPRegistryError(result.reason or result.status)
            return {"location": label, "date": target.isoformat(), "coverage": coverage, **result.data,
                    **({"weather_periods": weather_periods(result.data["hourly"])} if hourly else {})}

        def resolve_endpoint(bound_point, label):
            matches = self.directory.resolve(label)
            if len(matches) == 1 and (bound_point is None or matches[0] == bound_point
                                      or matches[0].parent_id == bound_point.id):
                return matches[0]
            if bound_point is not None and route_matches(self.directory, label, bound_point,
                                                        route_point(self.directory, bound_point)):
                return bound_point
            raise MCPRegistryError("location_missing_or_ambiguous")

        origin_place = resolve_endpoint(None if model_route else self.origin, arguments["origin"])
        origin = route_point(self.directory, origin_place)
        if origin is None:
            raise MCPRegistryError("location_missing_or_ambiguous")
        is_first_leg = not model_route and (public_transport_intent(self.question) or transport_comparison_intent(self.question))
        if is_first_leg:
            destination = re.sub(r"国际机场$", "机场", arguments["destination"])
            target = self.reference_target(destination, origin)
        else:
            destination_place = resolve_endpoint(None if model_route else self.destination, arguments["destination"])
            target = route_point(self.directory, destination_place)
            if target is None:
                raise MCPRegistryError("location_missing_or_ambiguous")
        if origin.id == target.id:
            raise MCPRegistryError("invalid_arguments")
        mode = arguments["mode"] if model_route else self.route.get("mode", arguments["mode"])
        if mode != arguments["mode"]:
            raise MCPRegistryError("mode_mismatch")
        profile = "car" if mode == "car" else "foot"
        args = {"profile": profile, "waypoints": route_waypoints(origin, target, "osm")}
        provider_calls = []

        async def route_invoke(name, params):
            raw = await invoke(name, params)
            provider_calls.append({"tool": name, "parameters": params, "response_sha256": hash_payload(raw)})
            return raw

        result = await read(route_invoke, "route", args, "osm", None)
        if result.status != "success":
            raise MCPRegistryError(result.reason or result.status)
        raw = result.data["raw"]
        if (not isinstance(raw, dict) or raw.get("profile") != profile
                or not all(type(raw.get(k)) is int and raw[k] > 0 for k in ("distance_m", "duration_s"))):
            raise MCPRegistryError("invalid_response")
        origin_ref = origin != origin_place
        destination_ref = not is_first_leg and target != destination_place
        origin_label = f"{origin_place.label}（{origin.label}参考点）" if origin_ref else origin.label
        target_label = f"{destination_place.label}（{target.label}参考点）" if destination_ref else target.label
        origin_basis = ("poi_nearby_reference_not_exact_user_location" if origin_ref
                        else origin.coordinates.get("precision", "catalogued_point"))
        return {"origin": origin_label, "destination": target_label, "origin_id": origin.id, "destination_id": target.id,
                "origin_basis": origin_basis, "coordinate_system": "WGS84", "estimated": True,
                "origin_coordinate_source": origin.coordinates["source_url"],
                "destination_coordinate_source": target.coordinates["source_url"],
                "mode": mode, "distance_m": raw["distance_m"], "duration_s": raw["duration_s"],
                "provider": "OSM", "source_url": "https://www.openstreetmap.org/", "provider_calls": provider_calls}
