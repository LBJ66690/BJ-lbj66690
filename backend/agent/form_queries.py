"""Dispatch the four visitor forms through discovered, authorized business tools."""
from datetime import datetime
from uuid import uuid4

from starlette.concurrency import run_in_threadpool
from travel_candidate_context import CONTEXT_TTL
import re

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


def cards_for(kind, data):
    source = data.get("publisher") or data.get("provider")
    common = [("数据来源", source), ("查询时间", data["checked_at"])]
    if kind == "map_route":
        return [card(f"{data['origin']} → {data['destination']}", [
            ("交通方式", {"car": "驾车", "walk": "步行"}[data["mode"]]),
            ("路线距离", f"{data['distance_m'] / 1000:g} 公里"),
            ("预计用时", f"{(data['duration_s'] + 59) // 60} 分钟"), *common])]
    if kind == "hotel_search":
        cards = []
        for row in data["candidates"]:
            leg = row.get("next_stop_leg") or {}
            minutes = leg.get("travel_min")
            cards.append(card(row["label"], [("地址", row.get("address")), ("房型", row.get("room_name")),
                ("每晚参考", price(row.get("nightly_reference_fen"), row.get("currency"))),
                ("整段参考总价", price(row.get("stay_total_fen"), row.get("currency"))),
                ("退改条款", (row.get("cancellation") or {}).get("terms")),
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
    for row in data["trains"]:
        duration = datetime.fromisoformat(row["arrive_at"]) - datetime.fromisoformat(row["depart_at"])
        fields = [("查询日期", data["date"]), ("出发站", data["origin"]), ("到达站", data["destination"]),
                  ("出发时间", row["depart_at"]), ("到达时间", row["arrive_at"]),
                  ("运行时长", f"{int(duration.total_seconds() // 60)} 分钟")]
        for seat in row.get("seats", ()):
            available = {"available": "有票", "unavailable": "无票"}.get(seat.get("availability"))
            if type(seat.get("remaining")) is int:
                available = f"余 {seat['remaining']} 张"
            description = " · ".join(filter(None, (price(seat.get("price_fen"), row["currency"]), available)))
            fields.append((seat["label"], description))
        cards.append(card(row["number"], [*fields, *common]))
    return cards


def trip_scope(state):
    ref = state.get("trip_ref") or {}
    return {key: ref[key] for key in ("trip_id", "revision") if key in ref} or None


def active_groups(state):
    return [g for g in state.get("structured_results", {}).values()
            if g.get("trip_ref") == trip_scope(state)
            and g.get("trip_context_id", 1) == state.get("trip_context_id", 1)]


def current(group, stamp):
    return datetime.fromisoformat(group["expires_at"]) > datetime.fromisoformat(stamp)


def resolve_action(state, action, conversation, stamp):
    group = next((g for g in active_groups(state) if g.get("conversation_id") == conversation
                  and g.get("query_id") == action["query_id"]), None)
    if not group or (action["action"] != "requery" and not current(group, stamp)):
        return None, None
    card = next((c for c in group["cards"] if c.get("candidate_id") == action["candidate_id"]), None)
    return (group, card) if card else (None, None)


ROUTE_REFERENCE = re.compile(
    r"(?:从这[里儿]过去(?:大概|大约)?(?:要|需要)?(?:多久|多少钱)|"
    r"(?:这段路|这条路线)(?:怎么走|(?:大约|大概)?(?:要|需要)?多久|打车多少钱|如果打车呢)|"
    r"(?:那|如果)?打车(?:呢|要多少钱|多少钱|费用是多少)|"
    r"(?:帮我|请)?(?:查询?|看)(?:一下)?(?:这段路的?)?打车(?:报价|费用))[。？！!?]*")


def selected_result(state, question, stamp):
    groups = active_groups(state)
    valid = [g for g in groups if current(g, stamp)]
    if question.startswith("关于刚才查询的"):
        text = question.removeprefix("关于刚才查询的")
        matches = [card for group in valid for card in group["cards"] if text.startswith(card["reference"] + "，")]
        if len(matches) > 1:
            return None, "有多个同名候选，请从对应查询卡片中选择。"
        selected = matches[0] if matches else None
        return selected, None if selected else "这条候选已失效，请重新查询后再选择。"
    route = ROUTE_REFERENCE.fullmatch(question)
    refresh = re.fullmatch(r"(?:请|帮我)?(?:重新查(?:询)?|再查一次|刷新)(?:一下)?[。！!？?]*", question)
    if not route and not refresh and not re.match(r"(?:这班|这趟|这一班|这家酒店|这一家酒店)", question):
        return None, None
    category = (None if refresh else ("map_route",) if route else
                ("hotel_search",) if "酒店" in question[:5] else ("rail_search", "flight_search"))
    matching = [g for g in (groups if refresh else valid)
                if (not category or g["task_type"] in category) and (not refresh or g.get("parameters"))]
    identifier = state.get("selected_query_candidate")
    if identifier:
        selected = next((c for g in matching if g.get("query_id") == identifier["query_id"]
                         for c in g["cards"] if c.get("candidate_id") == identifier["candidate_id"]), None)
    else:
        legacy = [c for g in matching for c in g["cards"] if c["reference"] == state.get("selected_query_ref")]
        selected = legacy[0] if len(legacy) == 1 else None
    if selected:
        return selected, None
    if matching:
        if len(matching) > 1 and not refresh:
            return None, "有多次符合条件的查询，请从对应日期的结果卡片中选择。"
        group = matching[-1]
        if refresh or len(group["cards"]) == 1:
            return group["cards"][0], None
        names = "、".join(c["title"] for c in group["cards"])
        return None, f"上次查到{names}。你指哪一项？请从查询结果中选择要继续讨论的候选。"
    if any(not category or group["task_type"] in category for group in groups):
        return None, "上次的候选已经过期，请重新查询后再选择。"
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
                packet = reply(run_id, "completed", "沿用有效期内的上次查询结果。\n\n" + source["assistant_text"],
                               "structured_task", trace, evidence_ids=source["evidence_ids"])
                packet["result"] = {**source["result"], "selected_candidate_id": group.get("selected_candidate_id")}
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
        return reply(run_id, "partial", f"{label}查询服务暂时不可用，请稍后重试。", "answer", trace)
    action = {"name": name, "service": service, "parameters": dict(params)}
    trace["tools"].append(action)
    await emit("tool.started", {"tool": name})
    try:
        if kind == "hotel_search":
            quote = QuoteCalls(chat.registry, catalog, owner=owner, conversation=conversation,
                               store=chat.candidate_store, limits=chat.limits, settings=chat.settings,
                               ledger_state=chat.cost_ledger, quote_versions=snapshot["state"].get("quote_context_versions"))
            data = await quote.call(tool, params)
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
                data = await transport.call(tool, arguments)
            if kind == "map_route":
                from backend.structured_tasks import task_options
                labels = {row["id"]: row["label"] for row in task_options()["places"]}
                for side in ("origin", "destination"):
                    data[side] = labels[params[side]]
        data.setdefault("checked_at", clock().isoformat())
        cards = cards_for(kind, data)
        if not cards:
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
            "empty_result": "当前条件下未查到可核实的候选。", "invalid_arguments": "请核对地点、日期和人数。",
            "timeout": "本次查询超时，可稍后重试。",
        }.get(reason, "本次未取得可靠结果，可稍后重试。")
        return reply(run_id, "partial", f"{label}查询：{explanation}", "answer", trace)
    action.update(status="PASS", observed=data, provider_calls=data.get("provider_calls", []))
    await emit("tool.finished", {"tool": name, "status": "PASS", "observation_id": action["observation_id"]})
    text = partial_from_observations([action], ending="").strip()
    state = "partial" if kind == "hotel_search" and data.get("detail_status") != "complete" else "completed"
    packet = reply(run_id, state, text, "structured_task", trace, evidence_ids=[evidence_id])
    for index, row in enumerate(cards, 1):
        row["candidate_id"] = "c_" + uuid4().hex
        row["reference"] = f"{row['title']}（第{index}项，查询于 {data['checked_at']}）"
    if kind == "map_route":
        cards[0]["map_route"] = route_map(data)
    stamp = snapshot["turn_at"]
    packet["result"].update(task_type=kind, cards=cards, conversation_id=conversation,
                            trip_ref=trip_scope(snapshot["state"]), trip_context_id=snapshot["state"].get("trip_context_id", 1),
                            query_id=run_id, parameters=params,
                            evidence_ids=[evidence_id], created_at=stamp,
                            expires_at=(datetime.fromisoformat(stamp) + CONTEXT_TTL).isoformat(),
                            selected_candidate_id=None)
    return packet
