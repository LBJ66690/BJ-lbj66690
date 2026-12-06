"""Dispatch the four visitor forms through discovered, authorized business tools."""
from datetime import datetime
from uuid import uuid4

from starlette.concurrency import run_in_threadpool
from travel_candidate_context import CONTEXT_TTL
import re

from backend.structured_tasks import INTERCITY_TASKS
from backend.agent.dates import clock
from backend.agent.form_flights import search_flights
from backend.agent.protocol import reply
from backend.agent.quotes import QUOTE_SERVICE, QuoteCalls, build_quote_tools
from backend.agent.runtime import partial_from_observations
from backend.agent.transport import RAIL_SERVICE, RAIL_TICKETS, TransportCalls
from backend.tools.capabilities import valid_tool
from backend.tools.registry import MCPRegistryError
from travel_catalog import public_catalog

TASKS = {
    "rail_search": (RAIL_SERVICE, RAIL_TICKETS, "列车"),
    "flight_search": ("flights", "search_flights", "航班"),
    "hotel_search": (QUOTE_SERVICE, "hotel_search", "酒店"),
    "map_route": ("osm", "route", "路线"),
}
CABINS = {"economy": "经济舱", "premium_economy": "高端经济舱", "business": "商务舱", "first": "头等舱"}


def card(title, fields):
    return {"title": title, "fields": [{"label": key, "value": str(value)} for key, value in fields
                                      if value is not None and value != ""]}


def price(fen, currency):
    return f"{fen / 100:g} {currency}" if type(fen) is int and currency else None


def rail_comparison(data, parameters):
    trains = data["trains"]
    start, end = parameters.get("arrival_from"), parameters.get("arrival_to")
    limit = parameters.get("max_results", len(trains))
    if start and end:
        matches = [train for train in trains if train["arrive_at"][:10] == data["date"]
                   and start <= train["arrive_at"][11:16] <= end]
        return (matches or trains)[:limit], len(matches)
    return trains[:limit], None


def hotel_budget_candidates(rows, max_nightly_yuan):
    limit = max_nightly_yuan * 100
    priced, pending = [], []
    for row in rows:
        nightly = row.get("nightly_reference_fen")
        if type(nightly) is not int or row.get("currency") != "CNY":
            pending.append(row)
        elif 0 <= nightly <= limit:
            priced.append(row)
    return priced, pending


def cards_for(kind, data, parameters=None):
    source = data.get("publisher") or data.get("provider")
    common = [("数据来源", source), ("查询时间", data["checked_at"])]
    if kind == "map_route":
        return [card(f"{data['origin']} → {data['destination']}", [
            ("交通方式", {"car": "驾车", "walk": "步行"}[data["mode"]]),
            ("路线距离", f"{data['distance_m'] / 1000:g} 公里"),
            ("预计用时", f"{(data['duration_s'] + 59) // 60} 分钟"), *common])]
    if kind == "hotel_search":
        rows = data["candidates"]
        pending = []
        if ceiling := (parameters or {}).get("max_nightly_yuan"):
            priced, pending = hotel_budget_candidates(rows, ceiling)
            rows = priced + pending
        cards = []
        for row in rows:
            leg = row.get("next_stop_leg") or {}
            minutes = leg.get("travel_min")
            cards.append(card(row["label"], [("资料情况", "已取得房型详情" if row.get("room_name") else "仅取得基本信息"),
                ("地址", row.get("address")), ("房型", row.get("room_name")),
                ("每晚参考", price(row.get("nightly_reference_fen"), row.get("currency")) or "待核实"),
                ("预算符合性", "待核实" if row in pending else None),
                ("整段参考总价", price(row.get("stay_total_fen"), row.get("currency")) or "待核实"),
                ("退改条款", (row.get("cancellation") or {}).get("terms") or "待核实"),
                ("至下一站驾车估时", f"{minutes} 分钟" if type(minutes) is int else None),
                ("库存", "待确认"), *common]))
        return cards
    if kind == "flight_search":
        return [card(row["number"], [
            ("出发机场", row["legs"][0]["from_id"]), ("到达机场", row["legs"][-1]["to_id"]),
            ("起飞时间", row["depart_at"]), ("到达时间", row["arrive_at"]),
            ("舱位", CABINS.get(row.get("cabin"))), ("单人基础票价", price(row["per_traveler_base_fen"], row["currency"])),
            ("计价说明", "税费未包含，全组及最终支付价待核实。"), *common]) for row in data["options"]]
    cards = []
    trains, _ = rail_comparison(data, parameters or {})
    for row in trains:
        duration = datetime.fromisoformat(row["arrive_at"]) - datetime.fromisoformat(row["depart_at"])
        fields = [("查询日期", data["date"]), ("出发站", data["origin"]), ("到达站", data["destination"]),
                  ("出发时间", row["depart_at"]), ("到达时间", row["arrive_at"]),
                  ("运行时长", f"{int(duration.total_seconds() // 60)} 分钟")]
        for seat in row.get("seats", ()):
            available = {"available": "有票", "unavailable": "无票"}.get(seat.get("availability"))
            if type(seat.get("remaining")) is int:
                available = f"余 {seat['remaining']} 张"
            quote = price(seat.get("price_fen"), row["currency"])
            if seat["label"] == "二等座" and quote is None:
                quote = "参考票价待核实"
            description = " · ".join(filter(None, (quote, available)))
            fields.append((seat["label"], description))
        if not any(seat["label"] == "二等座" for seat in row.get("seats", ())):
            fields.append(("二等座", "参考票价待核实"))
        cards.append(card(row["number"], [*fields, *common]))
    return cards


def query_summary(kind, action, state, parameters=None):
    data = action["observed"]
    if kind == "map_route":
        return partial_from_observations([action], ending="").strip()
    if kind == "hotel_search":
        hotels = data["candidates"]
        if ceiling := (parameters or {}).get("max_nightly_yuan"):
            priced, pending = hotel_budget_candidates(hotels, ceiling)
            if priced:
                coverage = f"本次返回的酒店中，有 {len(priced)} 家每晚参考价在 {ceiling} 元以内。"
            else:
                coverage = f"本次返回的酒店中，没有每晚参考价在 {ceiling} 元以内的酒店。"
            if pending:
                coverage += f"另有 {len(pending)} 家缺少可比较的人民币每晚参考价，是否符合预算待核实。"
            return coverage + "报价仅供参考，儿童入住条件、库存和最终支付价待核实。"
        detailed = [row for row in hotels if row.get("room_name")]
        if detailed:
            coverage = f"{detailed[0]['label']}已取得房型信息。"
            if len(detailed) > 1:
                coverage = f"包括{detailed[0]['label']}在内，{len(detailed)} 家有房型信息。"
            if len(detailed) < len(hotels):
                coverage += f"另外 {len(hotels) - len(detailed)} 家只取得基本信息。"
        else:
            coverage = f"包括{hotels[0]['label']}在内，目前只有酒店基本信息，房型待核实。"
        return f"查到 {len(hotels)} 家酒店。{coverage}卡片中的报价仅供参考，实际库存仍需确认。"

    flight = kind == "flight_search"
    if not flight and parameters and ("arrival_from" in parameters or "max_results" in parameters):
        shown, match_count = rail_comparison(data, parameters)
        if match_count is not None:
            window = f"{parameters['arrival_from']}–{parameters['arrival_to']}"
            if match_count:
                return f"本次返回的车次中，{window} 到达的有 {match_count} 趟，展示 {len(shown)} 趟供比较。票价和余量以出票条件为准。"
            return f"本次返回的车次中没有 {window} 到达的车次，展示其他时段的 {len(shown)} 趟供参考。"
        return f"查到 {len(data['trains'])} 趟列车，展示 {len(shown)} 趟供比较。票价和余量以出票条件为准。"
    rows = data["options"] if flight else data["trains"]
    count = f"{len(rows)} 班航班" if flight else f"{len(rows)} 趟列车"
    late_start = state.get("slots", {}).get("早起", {}).get("value") in {"不想早起", "不愿早起", "不喜欢早起"}
    field = "depart_at" if late_start else "arrive_at"
    candidate = (max if late_start else min)(rows, key=lambda row: datetime.fromisoformat(row[field]))
    when = datetime.fromisoformat(candidate[field]).strftime("%m月%d日 %H:%M")
    if late_start:
        meaning = f"你提过不想早起，这批候选中 {candidate['number']} 出发最晚，{when} 出发。"
    else:
        meaning = f"如果想早点到，{candidate['number']} 计划在 {when} 到达，是这批候选里到达最早的。"
    caveat = "还需留出前往机场和值机的时间。卡片是单人基础票价，税费待核实。" if flight else "选车次时还要看对应席别的余票。"
    return f"查到 {count}。{meaning}{caveat}"


def query_failure(run_id, kind, message, trace):
    packet = reply(run_id, "partial", message, "answer", trace)
    packet["result"].update(task_type=kind, query_status="failed")
    return packet


def trip_scope(state):
    ref = state.get("trip_ref") or {}
    return {key: ref[key] for key in ("trip_id", "revision") if key in ref} or None


def active_groups(state):
    return [g for g in state.get("structured_results", {}).values()
            if g.get("trip_ref") == trip_scope(state)
            and g.get("trip_context_id", 1) == state.get("trip_context_id", 1)]


def current(group, stamp):
    return datetime.fromisoformat(group["expires_at"]) > datetime.fromisoformat(stamp)


def confirmed_transport_queries(state, conversation, stamp):
    queries = []
    for group in active_groups(state):
        if (group.get("task_type") not in INTERCITY_TASKS
                or group.get("conversation_id") != conversation or not group.get("evidence_ids")
                or not current(group, stamp)):
            continue
        queries.append({
            "task_type": group["task_type"], "parameters": group["parameters"],
            "checked_at": group["created_at"], "evidence_ids": group["evidence_ids"],
            "options": [{"班次": card["title"], **{f["label"]: f["value"] for f in card["fields"]}}
                        for card in group["cards"]],
        })
    return queries


def resolve_action(state, action, conversation, stamp):
    group = next((g for g in active_groups(state) if g.get("conversation_id") == conversation
                  and g.get("query_id") == action["query_id"]), None)
    if not group or (action["action"] != "requery" and not current(group, stamp)):
        return None, None
    card = next((c for c in group["cards"] if c.get("candidate_id") == action["candidate_id"]), None)
    return (group, card) if card and (action["action"] == "requery" or group.get("evidence_ids")) else (None, None)


ROUTE_REFERENCE = re.compile(
    r"(?:从这[里儿]过去(?:大概|大约)?(?:要|需要)?(?:多久|多少钱)|"
    r"(?:这段路|这条路线)(?:怎么走|(?:大约|大概)?(?:要|需要)?多久|打车多少钱|如果打车呢)|"
    r"(?:那|如果)?打车(?:呢|要多少钱|多少钱|费用是多少)|"
    r"(?:帮我|请)?(?:查询?|看)(?:一下)?(?:这段路的?)?打车(?:报价|费用))[。？！!?]*")


ARRIVAL_TRANSFER = re.compile(r"(?:(?:落地|到达|抵达)后|到(?P<place>[\u4e00-\u9fff]{1,12})后)[，, ]*(?:怎么|如何)(?:从机场)?(?:去|到|前往)酒店[呢吗。？!?]*")
FLIGHT_TIME = re.compile(
    r"(?:刚才选(?:择|中)?的(?:那班)?航班|这(?:一)?班(?:航班|飞机)?)(?:是)?(?:几点|什么时候)"
    r"(起飞|出发|到达|抵达|到)(?:[呢吗啊])?[。？！!?]*")
CANDIDATE_REFERENCE = re.compile(r"(?:这(?:一)?班|这趟(?:车|航班|高铁|列车|飞机)|这(?:一)?家酒店|刚才选(?:择|中)?的(?:那班)?航班)")
FAMILY_FOLLOWUP = re.compile(r"(?:那|如果|要是)?(?:带|带上)(?:着)?(?:爸妈|父母|老人)(?:一起)?(?:出行|去|的话)?(?:呢|怎么样|合适吗)[。？！!?]*")


def comparable_rail_groups(state, flight, fields, stamp):
    params = flight.get("parameters") or {}
    if not all(params.get(key) for key in ("origin", "destination", "depart_date")):
        return
    directory = public_catalog()

    def same_city(name, endpoint, airport):
        if name == params[endpoint].removesuffix("市"):
            return True
        return any(city.airport_id == airport.lower() for city in directory.resolve(name, kind="city"))

    for group in active_groups(state):
        if (group.get("task_type") != "rail_search" or group.get("conversation_id") != flight["conversation_id"]
                or not group.get("evidence_ids") or not current(group, stamp)):
            continue
        rail = group.get("parameters") or {}
        if not (rail.get("date") == params["depart_date"]
                and same_city(rail.get("origin_city", ""), "origin", fields.get("出发机场", ""))
                and same_city(rail.get("destination_city", ""), "destination", fields.get("到达机场", ""))):
            continue
        yield group


def candidate_snapshot(group, card):
    return {**card, **{key: group[key] for key in ("task_type", "query_id", "created_at", "expires_at", "evidence_ids")}}


def comparable_train(question, state, flight, fields, stamp):
    matches = []
    for group in comparable_rail_groups(state, flight, fields, stamp):
        for card in group["cards"]:
            if "高铁" in question and not re.fullmatch(r"G[0-9]+", card["title"]):
                continue
            times = {item["label"]: item["value"] for item in card["fields"]}
            if times.get("出发时间") and times.get("到达时间"):
                matches.append((card["title"], datetime.fromisoformat(times["出发时间"]),
                                datetime.fromisoformat(times["到达时间"]), times.get("到达站"), group["evidence_ids"]))
    if not matches:
        return None
    train, depart, arrive, station, ids = min(matches, key=lambda match: match[2])
    flight_arrival = datetime.fromisoformat(fields["到达时间"])
    difference = int((arrive - flight_arrival).total_seconds() / 60)
    timing = "两班的计划抵达时刻相同。"
    if difference:
        order = "早" if difference > 0 else "晚"
        timing = f"航班计划落地比列车到站{order} {abs(difference)} 分钟。"
    return (f"同日同方向已查到的 {train} 在 {depart:%H:%M} 发车，{arrive:%m月%d日 %H:%M} 到达{station or '目的站'}。"
            f"{timing}进出机场、车站和前往住处的时间仍需另算。"), ids


def flight_guidance(question, candidate, state, group=None, stamp=None):
    """Answer common decisions using only the validated selected flight card."""
    question = question.removeprefix(f"关于刚才查询的{candidate['reference']}，")
    fields = {f["label"]: f["value"] for f in candidate["fields"]}
    departure, arrival = fields.get("起飞时间"), fields.get("到达时间")
    if not departure or not arrival or not fields.get("到达机场"):
        return None
    takeoff, landing = (datetime.fromisoformat(value) for value in (departure, arrival))
    transfer = ARRIVAL_TRANSFER.fullmatch(question)
    directory = public_catalog() if transfer else None
    airport_code = fields["到达机场"]
    airport = directory.get(airport_code.lower()) if directory else None
    destination = f"{airport.label}（{airport_code}）" if airport else airport_code
    schedule = f"{candidate['title']} 的计划起飞时间是 {takeoff:%m月%d日 %H:%M}，计划在 {landing:%m月%d日 %H:%M} 到达{destination}。"
    if FLIGHT_TIME.fullmatch(question):
        return schedule, []
    if transfer:
        place = transfer["place"]
        if place and airport and not any(point.airport_id == airport.id or point.id == airport.id
                                         for point in directory.resolve(place.removesuffix("市"))):
            return schedule + f"你提到的是{place}。想查这班航班落地后的接驳，还是在{place}当地去酒店的路线？", []
        return schedule + "确定机场到住处的路线，还需要酒店名称或具体地址。你准备住哪家酒店？", []
    if FAMILY_FOLLOWUP.fullmatch(question):
        return schedule + "带父母同行，可以先算上到机场、安检、落地取行李和去酒店的时间，再看是否需要久站或换乘。", []
    if re.fullmatch(r"这(?:一)?(?:班|趟)(?:航班|飞机)?(?:和|跟|比起)(?:高铁|火车)(?:相比|比|比较)?(?:呢|怎么样|如何)?[。？！!?]*", question):
        if group and (comparison := comparable_train(question, state, group, fields, stamp)):
            text, evidence = comparison
            return schedule + text, evidence
        return schedule + "和高铁比较时，要把两端接驳、候机或候车都计入。可以从火车票入口确认车站和日期，查到具体车次后再比总用时与费用。", []
    if re.fullmatch(r"这(?:一)?(?:班|趟)(?:航班|飞机)?(?:的)?时间(?:安排)?(?:合适|合不合适|适合我们)(?:吗|呢)?[。？！!?]*", question):
        if state.get("slots", {}).get("早起") and 12 <= takeoff.hour < 18:
            return schedule + "下午起飞，符合你提过的不想早起。还要算上出门去机场和提前值机的时间。", []
        return schedule + "决定是否合适，还要给出发端值机和落地后到酒店留出时间，尤其要核对酒店最晚入住时间。", []
    return None


def selected_result(state, question, stamp, *, conversation=None):
    groups = [g for g in active_groups(state) if conversation is None or g.get("conversation_id") == conversation]
    valid = [g for g in groups if current(g, stamp) and (conversation is None or g.get("evidence_ids"))]
    if question.startswith("关于刚才查询的"):
        text = question.removeprefix("关于刚才查询的")
        matches = [card for group in valid for card in group["cards"] if text.startswith(card["reference"] + "，")]
        if len(matches) > 1:
            return None, "有多个同名候选，请从对应查询卡片中选择。"
        selected = matches[0] if matches else None
        return selected, None if selected else "这条候选已失效，请重新查询后再选择。"
    route = ROUTE_REFERENCE.fullmatch(question)
    family = FAMILY_FOLLOWUP.fullmatch(question)
    transfer = ARRIVAL_TRANSFER.fullmatch(question)
    reference = CANDIDATE_REFERENCE.match(question)
    if not (family or transfer or route or reference):
        return None, None
    category = (None if family else ("map_route",) if route else
                ("flight_search",) if transfer or "航班" in (reference[0] if reference else "") else
                ("hotel_search",) if "酒店" in question[:5] else ("rail_search", "flight_search"))
    matching = [g for g in valid if not category or g["task_type"] in category]
    identifier = state.get("selected_query_candidate")
    if identifier:
        scoped = next((g for g in groups if g.get("query_id") == identifier.get("query_id")), None)
        if scoped and scoped not in valid and (not category or scoped["task_type"] in category):
            return None, "上次选择的候选已失效，请重新查询后再选择。"
        selected = next((c for g in matching if g.get("query_id") == identifier["query_id"]
                         for c in g["cards"] if c.get("candidate_id") == identifier["candidate_id"]), None)
    else:
        legacy = [c for g in matching for c in g["cards"] if c["reference"] == state.get("selected_query_ref")]
        selected = legacy[0] if len(legacy) == 1 else None
    if selected:
        return selected, None
    if family and not identifier and not any(g["task_type"] == "flight_search" for g in matching):
        return None, None
    if matching:
        if len(matching) > 1:
            return None, "有多次符合条件的查询，请从对应日期的结果卡片中选择。"
        group = matching[-1]
        if len(group["cards"]) == 1:
            return group["cards"][0], None
        names = "、".join(c["title"] for c in group["cards"])
        return None, f"上次查到{names}。你指哪一项？请从查询结果中选择要继续讨论的候选。"
    if any(not category or group["task_type"] in category for group in groups):
        return None, "上次的候选已经过期，请重新查询后再选择。"
    if reference:
        return None, "当前旅行没有可用的对应候选，请先查询或重新选择。"
    return None, None


def route_map(data):
    directory = public_catalog()
    def endpoint(side):
        point = directory.get(data[side + "_id"])
        coordinates = {key: point.coordinates[key] for key in ("latitude", "longitude", "system")}
        return {"id": point.id, "label": data[side], "coordinates": coordinates}
    return {"origin": endpoint("origin"), "destination": endpoint("destination"),
            **{key: data[key] for key in ("mode", "distance_m", "duration_s", "checked_at")},
            "source": data["provider"]}


def find_tool(catalog, service, name):
    return next((entry for entry in catalog if (entry["service_id"], entry["original_name"]) == (service, name)
                 and valid_tool(entry)), None)


async def execute_query(chat, owner, conversation, run_id, snapshot, emit, accept, trace, *, force_refresh=False):
    request = snapshot["task_request"]
    kind, params = request["task_type"], request["parameters"]
    service, name, label = TASKS[kind]
    trace.update(model=[], tools=[])
    if not (force_refresh or snapshot.get("force_refresh")):
        group = next((g for g in active_groups(snapshot["state"]) if g.get("conversation_id") == conversation
                      and g.get("task_type") == kind and g.get("parameters") == params
                      and current(g, snapshot["turn_at"])), None)
        if group:
            from backend.agent_storage import completed_query

            source = await run_in_threadpool(completed_query, chat.repo, owner, conversation, group["query_id"])
            if source:
                trace["reused_query_id"] = group["query_id"]
                saved_state = source["result"].get("query_status") or source["state"]
                observation = next((a for a in source.get("trace", {}).get("tools", [])
                                    if a.get("status") == "PASS" and a.get("observed")), None)
                summary = query_summary(kind, observation, snapshot["state"], params) if observation else source["assistant_text"]
                packet = reply(run_id, saved_state, "沿用有效期内的上次查询结果。\n\n" + summary,
                               "structured_task", trace, evidence_ids=source["evidence_ids"])
                packet["result"] = {**source["result"], "query_status": saved_state,
                                    "selected_candidate_id": group.get("selected_candidate_id")}
                # A new submission may reuse the observed facts, but owns its own form.
                packet["result"].pop("suggestion_id", None)
                return packet
    services = {"rollinggo"} if kind == "hotel_search" else {service}
    if kind == "hotel_search" and params.get("next_stop_id"):
        services.add("osm")
    catalog = await chat.catalog(services)
    if kind == "hotel_search":
        catalog.extend(build_quote_tools(catalog))
    tool = find_tool(catalog, service, name)
    if kind == "rail_search" and tool is None:
        service = "flights"
        catalog = await chat.catalog({service})
        tool = find_tool(catalog, service, name)
    if tool is None:
        return query_failure(run_id, kind, f"{label}查询服务暂时不可用，请稍后重试。", trace)
    action = {"name": name, "service": service, "parameters": dict(params)}
    trace["tools"].append(action)
    await emit("tool.started", {"tool": name})
    try:
        if kind == "hotel_search":
            quote = QuoteCalls(chat.registry, catalog, owner=owner, conversation=conversation,
                               store=chat.candidate_store, limits=chat.limits, settings=chat.settings,
                               ledger_state=chat.cost_ledger, quote_versions=snapshot["state"].get("quote_context_versions"))
            data = await quote.call(tool, {key: value for key, value in params.items() if key != "max_nightly_yuan"})
            data["publisher"] = "RollingGo"
        elif kind == "flight_search":
            resolver = find_tool(catalog, service, "resolve_airports")
            if resolver is None:
                raise MCPRegistryError("unresolved_airport")
            async with chat.limits[service]:
                data = await search_flights(chat.registry, tool, resolver, params)
        else:
            directory = public_catalog()
            ends = {side: directory.get(params[side]) for side in ("origin", "destination")}
            route = {side: {"ids": [point.id], "text": point.label} for side, point in ends.items()}
            arguments = {side: point.label for side, point in ends.items()}
            if kind == "map_route":
                route["mode"] = arguments["mode"] = params["mode"]
            else:
                arguments["date"] = params["date"]
            transport = TransportCalls(chat.registry, [""], catalog, route=route, party=params,
                                       dates={params["date"]} if kind == "rail_search" else None)
            action["parameters"] = arguments
            async with chat.limits[service]:
                data = await transport.call(tool, arguments, full_rail_schedule=(
                    kind == "rail_search" and "arrival_from" in params and "arrival_to" in params))
            if kind == "map_route":
                from backend.structured_tasks import task_options
                labels = {row["id"]: row["label"] for row in task_options()["places"]}
                for side in ("origin", "destination"):
                    data[side] = labels[params[side]]
        data.setdefault("checked_at", clock().isoformat())
        cards = cards_for(kind, data, params)
        budget_excluded_all = (kind == "hotel_search" and "max_nightly_yuan" in params and data["candidates"])
        if not cards and not budget_excluded_all:
            raise MCPRegistryError("no_results")
        evidence_id = accept(trace, action, data)
        if not evidence_id:
            raise MCPRegistryError("no_evidence")
    except MCPRegistryError as error:
        reason = error.reason or error.code
        action.update(status="FAIL", error=reason, provider_calls=getattr(error, "provider_calls", []))
        await emit("tool.finished", {"tool": name, "status": "FAIL"})
        explanation = {
            "out_of_window": "请选择铁路在售日期重新查询。",
            "unresolved_airport": "无法唯一确认机场，请填写明确的国内机场三字码后重试。",
            "no_results": "当前条件下未查到可核实的候选。", "empty": "当前条件下未查到可核实的候选。",
            "empty_result": "当前条件下未查到可核实的候选。", "invalid_arguments": "查询服务未能按已确认的条件返回结果，可以重试。",
            "unpriced": "未取得所选舱位的可核实票价，无法比较价格。",
            "auth_failed": "查询服务鉴权失败，本次未取得结果。",
            "forbidden": "供应商未授权此次查询，本次未取得结果。",
            "invalid_response": "供应商返回的数据不完整或与确认条件不符，无法据此推荐班次。",
            "timeout": "本次查询超时，可稍后重试。",
        }.get(reason, "本次未取得可靠结果，可稍后重试。")
        return query_failure(run_id, kind, f"{label}查询：{explanation}", trace)
    action.update(status="PASS", observed=data, provider_calls=data.get("provider_calls", []))
    await emit("tool.finished", {"tool": name, "status": "PASS", "observation_id": action["observation_id"]})
    text = query_summary(kind, action, snapshot["state"], params)
    state = "partial" if kind == "hotel_search" and data.get("detail_status") != "complete" else "completed"
    packet = reply(run_id, state, text, "structured_task", trace, evidence_ids=[evidence_id])
    for index, row in enumerate(cards, 1):
        row["candidate_id"] = "c_" + uuid4().hex
        row["reference"] = f"{row['title']}（第{index}项，查询于 {data['checked_at']}）"
    if kind == "map_route":
        cards[0]["map_route"] = route_map(data)
    stamp = snapshot["turn_at"]
    packet["result"].update(task_type=kind, query_status=state, cards=cards, conversation_id=conversation,
                            trip_ref=trip_scope(snapshot["state"]), trip_context_id=snapshot["state"].get("trip_context_id", 1),
                            query_id=run_id, parameters=params,
                            evidence_ids=[evidence_id], created_at=stamp,
                            expires_at=(datetime.fromisoformat(stamp) + CONTEXT_TTL).isoformat(),
                            selected_candidate_id=None)
    return packet
