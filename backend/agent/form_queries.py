"""Dispatch the four visitor forms through discovered, authorized business tools."""
from datetime import datetime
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


def selected_result(state, question, stamp):
    groups = list(state["structured_results"].values())
    valid = [group for group in groups if datetime.fromisoformat(group["expires_at"]) > datetime.fromisoformat(stamp)]
    explicit = question.startswith("关于刚才查询的")
    if explicit:
        text = question.removeprefix("关于刚才查询的")
        selected = next((card for group in valid for card in group["cards"]
                         if text.startswith(card["reference"] + "，")), None)
        return selected, None if selected else "这条候选已失效，请重新查询后再选择。"
    if not re.match(r"(?:这班|这趟|这一班|这家酒店|这条路线|这一家酒店)", question):
        return None, None
    category = ("hotel_search",) if "酒店" in question[:5] else (
        ("map_route",) if "路线" in question[:5] else ("rail_search", "flight_search"))
    matching = [group for group in valid if group.get("task_type") in category]
    selected = next((card for group in reversed(matching) for card in group["cards"]
                     if card["reference"] == state.get("selected_query_ref")), None)
    if selected:
        return selected, None
    if matching:
        cards = matching[-1]["cards"]
        if len(cards) == 1:
            return cards[0], None
        names = "、".join(card["title"] for card in cards)
        return None, f"上次查到{names}。你指哪一项？请从查询结果中选择要继续讨论的候选。"
    if any(group.get("task_type") in category for group in groups):
        return None, "上次的候选已经过期，请重新查询后再选择。"
    return None, None


def find_tool(catalog, service, name):
    return next((entry for entry in catalog if (entry["service_id"], entry["original_name"]) == (service, name)
                 and valid_tool(entry)), None)


async def execute_query(chat, owner, conversation, run_id, snapshot, emit, accept, trace):
    request = snapshot["task_request"]
    kind, params = request["task_type"], request["parameters"]
    service, name, label = TASKS[kind]
    trace.update(model=[], tools=[])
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
        row["reference"] = f"{row['title']}（第{index}项，查询于 {data['checked_at']}）"
    packet["result"].update(task_type=kind, cards=cards)
    return packet
