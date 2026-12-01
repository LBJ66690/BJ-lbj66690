"""Track the forms offered by one visitor request, using existing query and candidate IDs."""
import re
from datetime import datetime

from .memory import number
from .form_queries import active_groups, current, flight_guidance, resolve_action, trip_scope


def scoped(state):
    batch = state.get("form_suggestions", {})
    if (batch.get("trip_ref") == trip_scope(state)
            and batch.get("trip_context_id") == state.get("trip_context_id", 1)):
        return batch.get("items", {})
    return {}


def cancel(state, sid):
    items = scoped(state)
    item = items[sid]
    item["status"] = "cancelled"
    if item["task_type"] == "flight_search":
        for other in items.values():
            if (other.get("rule", {}).get("condition") in {"arrival", "arrival_after"}
                    and other["status"] in {"waiting", "ready"}):
                other["status"] = "cancelled"


def status(item, state, stamp):
    value = item["status"]
    if value in {"waiting", "ready"} and (query_id := item.get("source_query")):
        group = next((g for g in active_groups(state) if g.get("query_id") == query_id), None)
        if not group or not current(group, stamp):
            return "expired"
        if value == "ready" and state.get("selected_query_candidate") != {
                "query_id": query_id, "candidate_id": item.get("candidate_id")}:
            return "waiting"
    return value


def arrival_dependency(question):
    """Recognize the explicit arrival → accommodation handoff without scheduling a lookup."""
    hotel = re.search(r"酒店|住宿|入住|民宿", question)
    flight = re.search(r"航班|飞机|机票", question)
    arrival = re.search(r"到达|抵达|落地|晚到|到得晚|到贵阳.{0,4}晚", question)
    conditional = re.search(r"(?:如果|假如|要是|若|万一)(.+?)(?:[，,]\s*(?:就|那么|再)?|就再|就查|再查)(.+)", question)
    if conditional:
        premise, consequence = conditional.groups()
        from .chat_conditions import structured_intent
        kind = structured_intent("帮我查" + consequence)
        if kind:
            if (kind == "hotel_search" and flight and re.search(r"到达|抵达|落地|晚到|到得晚|到贵阳.{0,4}晚", premise)
                    and re.search(r"晚|迟|超过|之后|以后|点后", premise)):
                return {"condition": "arrival_after", "cutoff": cutoff(premise)}
            return {"condition": "manual", "task_type": kind}
    if hotel and flight and arrival:
        if re.search(r"如果|假如|要是|若|万一", question):
            return {"condition": "manual", "task_type": "hotel_search"}
        if re.search(r"根据|依据|再按|选定|选好|选中|等.{0,12}(?:到达|落地)|按.{0,8}(?:到达|落地)", question):
            return {"condition": "arrival"}
    return None


# Use the same clock grammar in the initial request and in a threshold clarification.
CLOCK = re.compile(r"(?P<period>凌晨|上午|中午|下午|晚上)?\s*(?P<hour>[0-9零〇一二两三四五六七八九十]{1,3})"
                   r"(?:[:：](?P<minutes>[0-5]\d)|[点时](?P<spoken>半|[0-9零一二两三四五六七八九十]{1,3}分?)?)")


def clock_minutes(match):
    hour = number(match["hour"])
    minutes = match["minutes"] or match["spoken"] or "0"
    if minutes.startswith("零") and len(minutes.rstrip("分")) == 2:
        minutes = minutes[1:]
    minutes = 30 if minutes == "半" else number(minutes.rstrip("分"))
    if not (0 <= hour < 24 and 0 <= minutes < 60):
        return None
    if match["period"] in {"晚上", "下午", "中午"} and 1 <= hour < 12:
        hour += 12
    elif match["period"] == "凌晨" and hour == 12:
        hour = 0
    return hour * 60 + minutes


def cutoff(text):
    for match in CLOCK.finditer(text):
        if (re.search(r"(?:晚于|超过|迟于|晚过)\s*$", text[:match.start()])
                or re.match(r"\s*(?:以后|之后|后)", text[match.end():])):
            return clock_minutes(match)
    return None


def activate(item, card, version):
    rule = item["rule"]
    arrival = next((f["value"] for f in card["fields"] if f["label"] == "到达时间"), None)
    try:
        arrival = datetime.fromisoformat(arrival)
    except (TypeError, ValueError):
        return None, "这班还没有可核实的到达时间，请选择有到达时刻的候选。"
    if rule["condition"] == "arrival_after":
        boundary = rule.get("cutoff")
        if boundary is None:
            return None, f"这班在 {arrival:%H:%M} 到达。你认为晚于几点需要查酒店？"
        departure = next((f["value"] for f in card["fields"] if f["label"] == "起飞时间"), None)
        # A landing after midnight is later than the departure evening's cutoff.
        overnight = bool(departure and arrival.date() > datetime.fromisoformat(departure).date())
        if (not overnight or boundary < 12 * 60) and arrival.hour * 60 + arrival.minute <= boundary:
            return None, f"这班在 {arrival:%H:%M} 到达，未超过约定时间，酒店查询继续等待。"
    result = {**item["suggestion"], "availability": "ready", "state_version": version,
              "reason": f"已选的{card['title']}在 {arrival:%m月%d日 %H:%M} 到达。请确认实际入住日期、地点和人数。"}
    return result, result["reason"]


def remember_batch(state, suggestions, rule):
    items = {}
    for suggestion in suggestions:
        entry = {"task_type": suggestion["task_type"], "status": suggestion["availability"]}
        if entry["status"] == "waiting":
            entry.update(rule=rule, suggestion=suggestion)
        items[suggestion["suggestion_id"]] = entry
    state["form_suggestions"] = {"items": items, "trip_ref": trip_scope(state),
                                 "trip_context_id": state.get("trip_context_id", 1)}


def hotel_gate(state, query_id):
    items = scoped(state)
    for sid, item in items.items():
        if (item.get("rule", {}).get("condition") in {"arrival", "arrival_after"} and item["status"] in {"ready", "waiting"}
                and item.get("source_query", query_id) == query_id):
            parent = next((x for x in items.values() if x["task_type"] == "flight_search"), None)
            if not parent or parent.get("query_id") == query_id:
                return sid, item
    return None


def threshold_reply(state, text):
    """Only an answer to the current arrival threshold can continue the pending hotel step."""
    match = CLOCK.search(text)
    if (not match or not re.fullmatch(r"(?:我觉得|我认为)?(?:晚于|超过|迟于)?\s*", text[:match.start()])
            or not re.fullmatch(r"(?:以后|之后|后)?(?:就|才|都)?(?:算晚|算比较晚|需要查酒店)?[。！! ]*", text[match.end():])):
        return None
    minutes = clock_minutes(match)
    if minutes is None:
        return None
    for sid, item in scoped(state).items():
        if (item.get("rule", {}).get("condition") == "arrival_after" and item["rule"]["cutoff"] is None
                and item["status"] == "waiting" and item.get("candidate_id")):
            return sid, minutes
    return None


def selected_flight(state, conversation, stamp):
    ref = state.get("selected_query_candidate") or {}
    if not ref.get("query_id") or not ref.get("candidate_id"):
        return None, None
    group, card = resolve_action(state, {**ref, "action": "select"}, conversation, stamp)
    if group and group.get("task_type") == "flight_search" and group.get("evidence_ids"):
        return group, card
    return None, None

def discusses_selected_flight(state, conversation, stamp, text, action):
    group, card = selected_flight(state, conversation, stamp)
    if not group or (action and (action["action"] != "ask" or action["query_id"] != group["query_id"]
                                 or action["candidate_id"] != card["candidate_id"])):
        return False
    return bool(flight_guidance(text, card, state))
