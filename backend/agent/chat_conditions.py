"""Structured chat input shared by tool selection and supplier adapters."""
import re
from datetime import date

from travel_catalog import public_catalog

from .journey import MAP_REQUEST, TAXI_REQUEST, endpoint, parse_route
from .memory import NUMBER, number, slot_values, values_from
from .notice_verification import question_dates
from .transport import public_transport_intent, rail_intent, transport_comparison_intent

PARTY_FIELDS = {"adults", "children", "child_ages", "travelers_total"}
HOTEL = re.compile(r"酒店|住宿|房型|房晚|住哪")
FLIGHT = re.compile(r"航空|机票|航班|飞机|直飞")
FARE = re.compile(r"门票|景交|观光车|儿童票|学生票|老人票")
CORRECTION = re.compile(r"^(?:改|换|其他不变|其余不变|都(?:是成人|是大人)|全(?:部)?是(?:成人|大人)|(?:孩子|小孩|儿童)不去|不带孩子)")


def query_conditions(question, state, pending, clock):
    slots = slot_values(state)
    party = {key: slots[key] for key in PARTY_FIELDS if key in slots}
    prior = state.get("travel_query") or {}
    book = bool(HOTEL.search(question))
    fare = bool(FARE.search(question))
    rail = rail_intent(question)
    flight = bool(FLIGHT.search(question))
    taxi = bool(TAXI_REQUEST.search(question))
    local_route = bool(MAP_REQUEST.search(question)) and not (book or fare or taxi or rail or flight)
    kind = ("hotel" if book else "fare" if fare and not rail and not flight else
            "rail" if rail else "flight" if flight else "taxi" if taxi else "route" if local_route else None)
    field = (pending or {}).get("field")
    correction = bool(CORRECTION.search(question.strip()))
    supplied = values_from(question, clock) if not kind else {}
    party_followup = field in PARTY_FIELDS and bool(PARTY_FIELDS & party.keys())
    route_followup = prior.get("kind") in {"route", "taxi", "rail", "flight"} and (
        field in {"route_origin", "route_destination"}
        or correction and bool(re.search(r"出发|目的地|终点|起点|步行|驾车|改(?:去|到)", question)))
    continuation = prior.get("kind") in {"hotel", "fare", "rail", "flight", "taxi", "route"} and (
        (kind is None or kind == prior["kind"] and correction)
        and (party_followup or route_followup or correction and PARTY_FIELDS & supplied.keys()))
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
        dates = sorted(question_dates(question))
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
            if dates:
                hotel_fields["check_in"] = dates[0]
            nights = re.search(rf"({NUMBER})\s*(?:个)?晚(?!上)", question)
            rooms = re.search(rf"({NUMBER})\s*间(?:房|客房)?", question)
            if nights:
                hotel_fields["nights"] = number(nights[1])
            elif len(dates) == 2:
                hotel_fields["nights"] = (date.fromisoformat(dates[1]) - date.fromisoformat(dates[0])).days
            if rooms:
                hotel_fields["rooms"] = number(rooms[1])
            if re.search(r"贵阳(?:市区|市内|市)", question):
                hotel_fields["place_id"] = "guiyang"
    effective = prior["question"] + "\n补充：" + question if continuation else question
    # A single request can ask for more than one mode. Keep the original request for its tool routing.
    query = {"kind": kind, "question": prior["question"] if continuation else question,
             "route": route, "dates": dates, "hotel_fields": hotel_fields}
    if re.search(r"二等座", effective):
        query["seat"] = "二等座"
    simple_map = kind == "route" and not (public_transport_intent(effective) or transport_comparison_intent(effective)
                                         or re.search(r"公交|地铁|天气|预报|接驳|末班|班次", effective))
    return query, party, effective, simple_map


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

