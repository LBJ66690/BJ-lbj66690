"""Structured chat input shared by tool selection and supplier adapters."""
import re
from datetime import datetime

from travel_catalog import public_catalog

from .dates import date_spans, without_dates
from .journey import MAP_REQUEST, TAXI_REQUEST, endpoint, location, parse_route, route_point
from .memory import NUMBER, number, records_only, slot_values, values_from
from .notice_verification import local_notice_intent, question_dates
from .transport import public_transport_intent, rail_intent, transport_comparison_intent

PARTY_FIELDS = {"adults", "children", "child_ages", "travelers_total"}
HOTEL = re.compile(r"酒店|住宿|房型|房晚|住哪|找[^。！？；]{0,12}间房")
FLIGHT = re.compile(r"航空|机票|航班|飞机|直飞")
FARE = re.compile(r"门票|景交|观光车|儿童票|学生票|老人票")
CORRECTION = re.compile(r"^(?:改|换|其他不变|其余不变|(?:出发|入住)?日期(?:是|改|换)|(?:房间|住几晚|房晚|目的地|终点|起点|出发地)(?:是|改|换)|都(?:是成人|是大人)|全(?:部)?是(?:成人|大人)|(?:孩子|小孩|儿童)不去|不带孩子)")
NIGHTS = re.compile(rf"({NUMBER})\s*(?:个)?晚(?!上)")
ROOMS = re.compile(rf"({NUMBER})\s*间(?:房|客房)?")
STAY_NIGHTS = rf"(?:入?住|过)\s*{NUMBER}\s*(?:个)?晚(?!上)"
STAY_ROOMS = rf"{NUMBER}\s*间\s*(?:客房|房间|房)"
STAY_TERMS = re.compile(rf"(?:{STAY_NIGHTS}[^。！？；\n]*{STAY_ROOMS}|{STAY_ROOMS}[^。！？；\n]*{STAY_NIGHTS})")
STAY_CO_QUERY = re.compile(r"(?:一起|一并|同时|顺便|另外|并|也|再)\s*(?:请\s*)?(?:帮我\s*)?(?:查|核对|看一下)")
STAY_WITH_TRANSPORT = re.compile(
    rf"(?:机票|航班|飞机|高铁|车票)\s*(?:和|与|及|以及|加上|再加)"
    rf"[^。！？；\n]{{0,36}}?{NUMBER}\s*(?:个)?晚(?!上)"
    rf"[^。！？；\n]{{0,12}}?{STAY_ROOMS}"
)
DINING = re.compile(r"早[饭餐]|午[饭餐]|晚[饭餐]|吃饭|餐饮|餐厅|餐馆|小吃|吃什么|吃啥|宵夜|夜宵|饭店|馆子|附近吃")
STAY_ALREADY_BOOKED = re.compile(
    rf"(?:已(?:经)?(?:预)?订|订好|订了|订妥)[^。！？；\n]{{0,12}}(?:{STAY_ROOMS}|{STAY_NIGHTS})"
)
RESUME = re.compile(r"^(?:按(?:更新后|新|原来)的条件)?\s*(?:重新查|再查|继续查)")
WEATHER = re.compile(r"天气|气温|下雨|降雨|会不会下雨|预报|带不带伞|要带伞")
DATED_KINDS = {"hotel", "fare", "rail", "flight", "taxi", "weather", "notice"}
ROUTE_KINDS = {"route", "taxi", "rail", "flight"}


def hotel_intent(question):
    if HOTEL.search(question):
        return True
    requested = (STAY_TERMS.search(question) and STAY_CO_QUERY.search(question)) or STAY_WITH_TRANSPORT.search(question)
    return bool(requested and not (STAY_ALREADY_BOOKED.search(question) or re.search(r"只(?:查|看|问)", question)))


def dining_intent(question):
    return bool(DINING.search(question))


def absolute_dates(text, clock):
    for span in reversed(date_spans(text, now=clock)):
        dates = span.start.isoformat()
        if span.start != span.end:
            dates += f"至{span.end.isoformat()}"
        text = text[:span.offset] + dates + text[span.stop:]
    return text


def weather_reference(state, history):
    if state.get("weather_reference"):
        return state["weather_reference"]
    # Conversations created before the structured reference retain original message timestamps.
    for row in reversed(history):
        if row["role"] == "user" and row.get("created_at") and WEATHER.search(row["content"]):
            return absolute_dates(row["content"], datetime.fromisoformat(row["created_at"]))
    return None


PRICE_CHALLENGE = re.compile(r"(?:刚才|这个|刚才的|这笔|上面这个)?(?:价格|报价|票价)(?:是不是|好像|似乎)?(?:不对|有误|算错了)(?:吧|吗)?[？?。！!]*")


def query_conditions(question, state, pending, clock):
    slots = slot_values(state)
    party = {key: slots[key] for key in PARTY_FIELDS if key in slots}
    prior = state.get("travel_query") or {}
    book = hotel_intent(question)
    fare = bool(FARE.search(question))
    rail = rail_intent(question)
    flight = bool(FLIGHT.search(question))
    taxi = bool(TAXI_REQUEST.search(question))
    local_route = bool(MAP_REQUEST.search(re.sub(r"步行(?=入口)", "", question))) and not (
        book or fare or taxi or rail or flight
    )
    kind = ("hotel" if book else "fare" if fare and not rail and not flight else
            "rail" if rail else "flight" if flight else "taxi" if taxi else "route" if local_route else None)
    kind = kind or ("weather" if WEATHER.search(question) else "notice" if local_notice_intent(question) else None)
    field = (pending or {}).get("field")
    correction = bool(CORRECTION.search(question.strip()))
    resume = bool(RESUME.search(question.strip()) or (PRICE_CHALLENGE.fullmatch(question.strip()) and
                  prior.get("kind") in {"hotel", "rail", "flight", "taxi", "fare"}))
    requested_dates = sorted(question_dates(question, now=clock))
    supplied = values_from(question, clock) if correction else {}
    nights, rooms = NIGHTS.search(question), ROOMS.search(question)
    party_followup = field in PARTY_FIELDS and bool(PARTY_FIELDS & party.keys())
    route_followup = prior.get("kind") in ROUTE_KINDS and (
        field in {"route_origin", "route_destination"}
        or correction and bool(re.search(r"出发|目的地|终点|起点|步行|驾车|改(?:去|到)", question)))
    date_followup = prior.get("kind") in DATED_KINDS and correction and bool(requested_dates)
    stay_followup = prior.get("kind") == "hotel" and correction and bool(nights or rooms)
    stay_answer = prior.get("kind") == "hotel" and (
        (field == "check_in" and requested_dates) or (field == "nights" and nights) or (field == "rooms" and rooms))
    continuation = bool(prior.get("question") and (kind is None or kind == prior.get("kind")) and (
        party_followup or route_followup or date_followup or stay_followup or stay_answer or resume
        or correction and PARTY_FIELDS & supplied.keys()))
    possible_route = not kind and not continuation and bool(re.search(r"到|至|去|前往", question)) and not re.search(
        r"天气|预报|公告|地点目录|是哪里|在哪|开放|怎么预约", question)
    route = {}
    dates = []
    hotel_fields = {}
    if kind or continuation or possible_route:
        directory = public_catalog()
        route = parse_route(question, directory)
        if possible_route and all(route.get(side, {}).get("ids") for side in ("origin", "destination")):
            kind = "route"
        dates = requested_dates
        if continuation:
            kind = kind or prior["kind"]
            if field in {"route_origin", "route_destination"}:
                side = field.removeprefix("route_")
                if side not in route and (point := endpoint(directory, question.strip("，。！？ "), origin=side == "origin")):
                    route[side] = point
            route = {**prior.get("route", {}), **route}
            dates = dates or prior.get("dates", [])
            hotel_fields = dict(prior.get("hotel_fields", {}))
        elif "origin" not in route and slots.get("origin"):
            # Older conversations may predate directed route state. Only a verified form origin is reusable here.
            if state["slots"]["origin"]["source"] == "form_patch":
                route["origin"] = endpoint(directory, slots["origin"], origin=True)
        if kind == "hotel":
            if not dates and slots.get("check_in"):
                dates = [slots["check_in"]]
            if slots.get("stay_nights") and not nights and len(dates) < 2:
                hotel_fields.setdefault("nights", slots["stay_nights"])
            if slots.get("rooms"):
                hotel_fields.setdefault("rooms", slots["rooms"])
            if dates:
                hotel_fields["check_in"] = dates[0]
            if nights:
                hotel_fields["nights"] = number(nights[1])
            elif re.search(rf"(?:今晚|明晚|后天晚上)\s*(?:的|住)?\s*{NUMBER}\s*间房", question):
                hotel_fields["nights"] = 1
            elif len(dates) == 2:
                spans = date_spans(question, now=clock)
                if len(spans) == 1:
                    hotel_fields["nights"] = (spans[0].end - spans[0].start).days
            if rooms:
                hotel_fields["rooms"] = number(rooms[1])
            if re.search(r"贵阳(?:市区|市内|市)", question):
                hotel_fields["place_id"] = "guiyang"
    intent = prior["question"] if continuation else question
    if continuation and PRICE_CHALLENGE.fullmatch(question.strip()) and dates:
        intent = without_dates(intent) + "\n查询日期：" + "、".join(dates)
    correction_text = question
    if continuation and requested_dates:
        spans = date_spans(question, now=clock)
        dates_text = "、".join(span.start.isoformat() if span.start == span.end else
                              f"{span.start.isoformat()}至{span.end.isoformat()}" for span in spans)
        intent = f"{without_dates(intent)}\n查询日期：{dates_text}"
        correction_text = without_dates(question)
    # Keep the user's request and the latest verified date together for subsequent continuations.
    effective = f"{intent}\n补充：{correction_text}" if continuation and not records_only(question) else question
    query = {"kind": kind, "question": intent, "route": route, "dates": dates, "hotel_fields": hotel_fields}
    if continuation and requested_dates:
        query["corrected_dates"] = requested_dates
    if WEATHER.search(effective) and date_spans(effective, now=clock) and not records_only(question):
        query["weather_reference"] = absolute_dates(effective, clock)
    if re.search(r"二等座", effective):
        query["seat"] = "二等座"
    simple_map = kind == "route" and not (public_transport_intent(effective) or transport_comparison_intent(effective)
                                         or WEATHER.search(effective) or re.search(r"公交|地铁|接驳|末班|班次", effective))
    return query, party, effective, simple_map


def quote_changes(question, state, pending, clock, previous_slots):
    """Find the price scopes affected by this turn's confirmed changes."""
    slots = slot_values(state)
    changed = {key for key in slots.keys() | previous_slots.keys() if slots.get(key) != previous_slots.get(key)}
    scopes = set()
    if changed & (PARTY_FIELDS | {"start_date", "destination"}):
        scopes.update(("hotel", "fare", "taxi"))
    if "origin" in changed:
        scopes.add("taxi")

    prior = state.get("travel_query") or {}
    query, _, _, _ = query_conditions(question, state, pending, clock)
    kind = query["kind"]
    if kind in {"hotel", "fare", "taxi"}:
        if query.get("corrected_dates") and query["dates"] != prior.get("dates"):
            scopes.add(kind)
        if prior.get("kind") == kind:
            if query["dates"] and query["dates"] != prior.get("dates"):
                scopes.add(kind)
            for key, value in query["hotel_fields"].items():
                if prior.get("hotel_fields", {}).get(key) != value:
                    scopes.add(kind)
    if kind in ROUTE_KINDS and prior.get("kind") in ROUTE_KINDS:
        for side in ("origin", "destination"):
            point = query["route"].get(side)
            old_point = prior.get("route", {}).get(side)
            if point and point != old_point:
                scopes.add("taxi")
    return scopes


def missing_party(query, party):
    kind = query["kind"]
    if kind not in {"rail", "hotel", "fare", "flight"}:
        return None
    total = party.get("travelers_total")
    adults = party.get("adults")
    if adults is None and (total or party.get("children")):
        return "adults", (f"这 {total} 位同行者里有几位成人？" if total else "同行者里有几位成人？")
    # An enquiry without a specified party can still use the existing single-adult rail reference.
    if kind in {"hotel", "fare"} and adults is not None and party.get("children", 0) > len(party.get("child_ages", [])):
        return "child_ages", "同行儿童分别几岁？"
    return None


_QUERY_GOALS = {"rail": "rail.tickets", "flight": "flight.search", "hotel": "hotel.search",
                "fare": "fare.family", "taxi": "taxi.quote", "route": "map.route"}


def goal_conditions(question, query, party):
    """Keep the old routing projection while deriving requirements per deliverable."""
    kinds = [query["kind"]] if query["kind"] in _QUERY_GOALS else []
    for kind, matcher in (("rail", rail_intent), ("flight", FLIGHT.search), ("hotel", hotel_intent),
                          ("fare", FARE.search), ("taxi", TAXI_REQUEST.search)):
        if kind not in kinds and matcher(question):
            kinds.append(kind)
    for kind in kinds:
        known = {}
        if kind in {"rail", "flight", "hotel", "fare", "taxi"}:
            known.update(party=party, dates=query["dates"])
        if kind in {"rail", "flight", "taxi", "route"}:
            known["route"] = query["route"]
        if kind == "hotel":
            known.update(query["hotel_fields"])
        missing = missing_party({**query, "kind": kind}, party)
        if kind == "hotel" and missing is None:
            needed = (("check_in", "你打算哪天入住？"), ("nights", "这次准备连住几晚？"),
                      ("adults", "有几位成人入住？"), ("rooms", "需要几间房？"))
            missing = next(((field, prompt) for field, prompt in needed
                            if not (party if field == "adults" else known).get(field)), None)
        if kind == "route" and not (public_transport_intent(question) or transport_comparison_intent(question)):
            directory = public_catalog()
            endpoints = [(side, label, location(directory, query["route"], side))
                         for side, label in (("origin", "起点"), ("destination", "终点"))]
            unresolved = next(((side, label) for side, label, point in endpoints if point is None), None)
            if unresolved:
                side, label = unresolved
                missing = f"route_{side}", f"请告诉我具体{label}名称？"
            else:
                unmapped = [(side, label, point.label) for side, label, point in endpoints
                            if route_point(directory, point) is None]
                if unmapped:
                    side, label, _ = unmapped[0]
                    names = "、".join(name for _, _, name in unmapped)
                    missing = f"route_{side}", f"目录没有{names}的已核实坐标。可以提供附近的具体{label}吗？"
        yield _QUERY_GOALS[kind], known, missing
    if WEATHER.search(question):
        yield "weather.forecast", {"dates": query["dates"] or sorted(question_dates(question))}, None
    if dining_intent(question):
        yield "dining.search", {"dates": query["dates"]}, None
    if local_notice_intent(question):
        yield "notice.verify", {"dates": query["dates"]}, None
