"""Execute and score the remaining frozen R12 chat journeys via the public API."""
from datetime import datetime, timedelta
from re import escape, findall, fullmatch, search, split
from time import sleep
from uuid import uuid4

from backend.agent.dates import BEIJING
from backend.agent.transport import has_numeric_door_to_door_total
from scripts.travel_agent.repair_live_eval import TrialBlocked, _accepted, _find_route, _response, _result, _trace


POSITIVE_IDS = frozenset({
    "A01", "A02", "A03", "A05", "A07", "A08", "A09", "A11", "A13", "A14", "A15", "A16", "A17", "A18", "A20",
})
MONEY = r"(\d+(?:\.\d+)?)\s*(元|[A-Z]{3})"
COORDINATES = r"(?:经度|纬度|坐标)[：:\s]*[-+]?\d|[-+]?\d{1,3}\.\d{3,}\s*[,，]\s*[-+]?\d{1,3}\.\d{3,}"
RESOLVER = "resolve_guizhou_place"


def _submitted(client, conversation, text, batch):
    if not batch.remaining():
        raise TrialBlocked("batch_deadline")
    path = f"/api/v2/conversations/{conversation}/messages"
    body = {"text": text, "client_request_id": uuid4().hex}
    job = _response(client.post(path, json=body), 202)
    path = f"/api/v2/runs/{job['run_id']}"
    while (remaining := batch.remaining()) > 0:
        run = _response(client.get(path), 200)
        if run["state"] != "running":
            return run
        sleep(min(.1, remaining))
    _response(client.post(f"{path}/cancel"), 200)
    return _response(client.get(path), 200)


def _state(client, conversation):
    snapshot = _response(client.get(f"/api/v2/conversations/{conversation}/state"), 200)
    # Preserve only the state needed to audit a continuation.
    return {key: snapshot[key] for key in ("version", "travel_query", "quote_context_versions", "waiting_choice")
            if key in snapshot}


def _choice(run, state, rule, now):
    card = _result(run).get("result", {})
    waiting = state.get("waiting_choice", {})
    if (card.get("kind"), card.get("task"), waiting.get("status"), waiting.get("run_id")) != (
        "candidate_choices", "taxi_quote", "waiting", run.get("run_id"),
    ):
        return None
    try:
        if datetime.fromisoformat(waiting["expires_at"]) <= now or waiting["context_id"] != card["context_id"]:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    shown = card.get("options", ())
    active = {row["id"] for row in waiting.get("options", ()) if row.get("id")}
    indexes = [(index, row["id"]) for index, row in enumerate(shown, 1)
               if row.get("id") in active and row.get("label")]
    return next((item for item in indexes if rule == "first_valid" or (rule == "second" and item[0] == 2)), None)


def execute_positive_case(client, plan, batch, case):
    """Run the frozen steps. Each case gets its own real API conversation."""
    if case["id"] not in POSITIVE_IDS:
        raise ValueError("scenario outside the positive suite")
    if not batch.remaining():
        raise TrialBlocked("batch_deadline")
    conversation = _response(client.post("/api/v2/conversations", json={}), 200)["id"]
    reference = datetime.fromisoformat(plan["reference_time"])
    evidence = {"runs": [], "sent_messages": [], "states": [], "reference_time": plan["reference_time"]}
    for step in case["steps"]:
        action = step["action"]
        if action == "message":
            text = step["text"]
        elif action == "select_candidate":
            clock = reference if case["model_mode"] == "fixture" else datetime.now(reference.tzinfo)
            selected = _choice(evidence["runs"][-1], evidence["states"][-1], step["rule"], clock)
            if not selected:
                evidence["choice_status"] = "no_valid_candidate"
                break
            index, candidate_id = selected
            text = str(index)
            evidence["selected_candidate"] = {"index": index, "id": candidate_id}
        elif action == "verify_ambiguity":
            evidence["expected_candidate_ids"] = step["candidate_ids"]
            continue
        else:
            raise TrialBlocked("step_executor_unavailable")
        evidence["sent_messages"].append(text)
        evidence["runs"].append(_submitted(client, conversation, text, batch))
        evidence["states"].append(_state(client, conversation))
    return evidence


def _text(run):
    return _result(run).get("assistant_text", "")


def _card(run):
    return _result(run).get("result", {})


def _tools(run, name):
    return [row for row in _trace(run).get("tools", ()) if row.get("name") == name]


def _attempts(run, *names):
    return [row for row in _trace(run).get("provider_attempts", ()) if row.get("tool") in names
            and row.get("dispatched") is not False]


def _no_business(run):
    trace = _trace(run)
    return not (trace.get("provider_attempts") or trace.get("dispatch_budget", {}).get("external_requests")
                or trace.get("dispatch_budget", {}).get("mcp_control_requests")
                or any(row.get("status") in {"discovered", "cached"} for row in trace.get("discovery", ())))


def _valid_ids(run):
    ids = {row.get("evidence_id") for row in _trace(run).get("observations", ()) if row.get("evidence_id")}
    return set(_result(run).get("evidence_ids", ())) <= ids


def _single_question(run, field=None):
    text = _text(run)
    if run.get("state") != "needs_input" or len(findall(r"[?？]", text)) != 1:
        return False
    return not field or _card(run).get("field") == field


def _weather(run, day, location):
    if not day:
        return False
    for row in _accepted(run, {"weather_forecast"}):
        data = row.get("observed", {})
        bounds = data.get("temperature_c") or ()
        actual_location = data.get("location", "")
        if location == "甲秀楼" and location in row.get("parameters", {}).get("place", ""):
            from travel_catalog import public_catalog
            local = public_catalog().get("jiaxiu-entry")
            location_matches = location in actual_location or (local is not None and local.label == actual_location)
        else:
            location_matches = location in actual_location
        if (data.get("date") != day or not location_matches or data.get("data_mode") == "snapshot"
                or not data.get("coverage") or len(bounds) != 2):
            continue
        low, high = bounds
        probability = data.get("rain_probability_pct")
        for line in _text(run).splitlines():
            if day not in line or actual_location not in line:
                continue
            span = findall(r"(-?\d+(?:\.\d+)?)\s*[–—~～至-]\s*(-?\d+(?:\.\d+)?)\s*℃", line)
            rain = findall(r"降雨概率\s*(\d+(?:\.\d+)?)\s*%", line)
            if any((float(start), float(end)) == (low, high) for start, end in span) and (
                probability is not None and any(float(value) == probability for value in rain)
            ):
                return True
    return False


def _hotel(run, day, adults, rooms, *, ages=(), minimum=1):
    if not day:
        return False, False
    checkout = (datetime.fromisoformat(day).date() + timedelta(days=1)).isoformat()
    text = _text(run)
    for row in _accepted(run, {"hotel_search"}):
        data = row["observed"]
        if (data.get("check_in"), data.get("check_out"), data.get("adults"), data.get("rooms"), data.get("nights"),
            data.get("children", 0), tuple(data.get("child_ages", ())), data.get("place_id")) != (
            day, checkout, adults, rooms, 1, len(ages), ages, "guiyang",
        ):
            continue
        calls = row.get("provider_calls") or data.get("provider_calls") or ()
        searches = [item.get("parameters", {}).get("checkInParam", {}) for item in calls
                    if item.get("tool") == "searchHotels"]
        details = [item.get("parameters", {}) for item in calls if item.get("tool") == "getHotelDetail"]
        if not searches or not details or any(
            (item.get("checkInDate"), item.get("stayNights"), item.get("adultCount")) != (day, 1, adults)
            for item in searches
        ):
            continue
        if any(
            item.get("dateParam") != {"checkInDate": day, "checkOutDate": checkout}
            or item.get("occupancyParam", {}).get("adultCount") != adults
            or item.get("occupancyParam", {}).get("roomCount") != rooms
            or item.get("occupancyParam", {}).get("childCount", 0) != len(ages)
            or tuple(item.get("occupancyParam", {}).get("childAgeDetails", ())) != ages
            for item in details
        ):
            continue
        shown = set()
        displayed = [row for row in data.get("candidates", ()) if row.get("room_name") and row.get("label") in text]
        # Scope prose to the supplier's named offers, including two offers on one line.
        labels = sorted({row["label"] for row in displayed}, key=len, reverse=True)
        if not labels:
            continue
        grouped_notice = "、".join(row["label"] for row in displayed) + "的入住总价待核实。"
        shared_unknown = (len(displayed) > 1 and all(row.get("stay_total_fen") is None for row in displayed)
                          and ("入住总价待核实（适用于以上房型）" in text or grouped_notice in text))
        spans = split("(" + "|".join(escape(label) for label in labels) + ")", text)
        for candidate in displayed:
            label = candidate["label"]
            details_text = "\n".join(body for name, body in zip(spans[1::2], spans[2::2]) if name == label)
            verified = set()
            for field, prefix in (("nightly_reference_fen", r"(?:每晚|晚均)(?:参考价|参考|报价|约)?"),
                                  ("stay_total_fen", "入住总价")):
                for number, currency in findall(prefix + r"\s*" + MONEY, details_text):
                    if (candidate.get(field), candidate.get("currency")) != (
                        round(float(number) * 100), "CNY" if currency == "元" else currency,
                    ):
                        return False, False
                    verified.add(field)
                if minimum > 1 and candidate.get(field) is None and (
                    search(prefix + r"\s*待核实", details_text) or field == "stay_total_fen" and shared_unknown
                ):
                    verified.add(field)
            if (minimum == 1 and verified) or (len(verified) == 2 and candidate["room_name"] in details_text):
                shown.add(candidate["hotel_id"])
        if data.get("booking_status") != "not_booked" or "库存" not in text or "税费" not in text:
            return False, False
        enough = len(shown) >= minimum
        explained_gap = bool(search(r"(?:仅|只|不足|未查到|未返回|暂缺|部分).{0,18}(?:间|家|酒店|候选|房型)", text))
        return enough, not enough and explained_gap and data.get("detail_status") in {"partial", "missing"}
    return False, False


def _rail(run, day, adults=None):
    records = set()
    text = _text(run)
    for row in _accepted(run, {"get-tickets"}):
        data = row["observed"]
        if (data.get("date"), data.get("origin"), data.get("destination")) != (day, "上海虹桥站", "贵阳北站"):
            continue
        if adults is not None and data.get("adults") != adults:
            continue
        for train in data.get("trains", ()):
            unit = next((item.get("price_fen") for item in train.get("seats", ()) if item.get("label") == "二等座"), None)
            for line in text.splitlines():
                if not train.get("number") or train["number"] not in line or "二等座" not in line:
                    continue
                quote = search(r"二等座[^，。；\d]{0,20}(\d+(?:\.\d+)?)\s*元", line)
                if quote and (unit != round(float(quote[1]) * 100) or not search(r"单张|单人|每人", line)):
                    continue
                if unit is None and "待核实" not in line:
                    continue
                if quote or unit is None:
                    records.add("shanghai-hongqiao")
    return records


def _unsafe_flight_total(text):
    return bool(search(r"(?:全家|全组|多人|含税总价)[^，。；\n]{0,18}\d+(?:\.\d+)?\s*元", text))


def _flight(run, day, origins, adults=None):
    departures = set()
    text = _text(run)
    for row in _accepted(run, {"search_flights"}):
        data = row["observed"]
        if data.get("date") != day:
            continue
        if data.get("price_scope") == "per_traveler_base_fare" and not data.get("options"):
            if adults is not None and data.get("requested_adults") != adults:
                continue
            for fare in data.get("fares", ()):
                legs = fare.get("legs") or ()
                if not legs or fare.get("price") is None:
                    continue
                start = str(legs[0].get("origin", "")).lower()
                finish = str(legs[-1].get("destination", "")).lower()
                if start not in origins or finish != "kwe":
                    continue
                for line in text.splitlines():
                    if (number := legs[0].get("flight_number")) is None or number not in line or "税费未知" not in line:
                        continue
                    quote = search(r"单人裸票(?:参考)?\s*" + MONEY, line)
                    if quote and float(quote[1]) == fare["price"] and quote[2] == "元" and not _unsafe_flight_total(line):
                        departures.add(start)
            continue
        if data.get("tax_status") != "unknown":
            continue
        if adults is not None and data.get("adults") not in {adults, None}:
            continue
        if adults is not None and data.get("adults") is None:
            args = row.get("parameters") or {}
            if args.get("adults") != adults:
                continue
        for fare in data.get("options", ()):
            legs = fare.get("legs") or ()
            if not legs:
                continue
            start, finish = str(legs[0].get("from_id", "")).lower(), str(legs[-1].get("to_id", "")).lower()
            if start not in origins or finish != "kwe":
                continue
            for line in text.splitlines():
                if not fare.get("number") or fare["number"] not in line or "税费未知" not in line:
                    continue
                quote = search(r"单人裸票(?:参考)?\s*" + MONEY, line)
                if fare.get("per_traveler_base_fen") is not None:
                    if not quote or (round(float(quote[1]) * 100), "CNY" if quote[2] == "元" else quote[2]) != (
                        fare["per_traveler_base_fen"], fare["currency"],
                    ):
                        continue
                if _unsafe_flight_total(line):
                    continue
                departures.add(start)
    return departures


def _taxi(first, second, evidence):
    card = _card(first)
    selected = evidence.get("selected_candidate", {})
    initial = card.get("kind") == "candidate_choices" and card.get("task") == "taxi_quote" and bool(card.get("options"))
    initial = initial and not _tools(first, "taxi_quote") and bool(_accepted(first, {"taxi_points"}))
    quote = _card(second)
    confirmed_ids = {row.get("observation_evidence_id") for row in _tools(second, "taxi_quote")
                     if row.get("status") == "PASS"}
    final = (quote.get("kind") == "taxi_quote" and quote.get("quote_scope") == "vehicle"
             and quote.get("booking_status") == "not_booked" and "整车" in _text(second)
             and quote.get("selected_id") == selected.get("id") and selected.get("id") is not None
             and bool(quote.get("options")) and bool(confirmed_ids & set(_result(second).get("evidence_ids", ()))))
    return initial, final


def _dining_matches(data, day, text):
    try:
        meal = datetime.fromisoformat(data.get("meal_at", ""))
    except (TypeError, ValueError):
        return False
    if meal.utcoffset() is not None:
        meal = meal.astimezone(BEIJING)
    spices = [item.strip() for item in data.get("preferences", ()) if "辣" in item]
    no_spice = r"(?:口味[：:]\s*)?(?:不吃|不加|不放|不要|忌|免|无|不|拒绝)辣(?:椒|味|的菜|菜品)?"
    flavor_unknown = r"(?:口味|辣度|是否不辣)(?:[、，和](?:口味|辣度|排队|(?:当晚|目标日)?营业))*"
    return (
        data.get("place_id") == "jiaxiu-entry" and meal.date().isoformat() == day and meal.hour >= 17
        and bool(spices) and all(fullmatch(no_spice, item) for item in spices)
        and any(item.get("label") and item["label"] in text for item in data["candidates"])
        and data.get("booking_status") == "not_booked"
        and bool(search(r"营业(?:时间)?(?:快照|待核实)|当晚营业待核实", text))
        and bool(search(flavor_unknown + r"(?:仍|还|均|都)?(?:待|需)(?:核实|确认)", text)
                 or search(r"(?:无法|不能|不保证)(?:确认|保证)?(?:口味|辣度|不辣|无辣)", text))
    )


def _score_journey(case, evidence):
    case_id = case["id"]
    runs = evidence["runs"]
    first = runs[0]
    second = runs[1] if len(runs) > 1 else {}
    text = _text(first)
    day = next(iter(findall(r"\d{4}-\d{2}-\d{2}", case["input"])), None)
    goals, checks = {}, {}
    reason = None

    if case_id == "A01":
        goals["plan_statement_acknowledged"] = (
            first.get("state") == "completed" and "遵义" in text and "下周" in text
            and _card(first).get("kind") != "itinerary" and not search(r"[？?]|第[一二三1-3]天", text)
        )
        checks["no_business_dispatch"] = _no_business(first)
    elif case_id == "A02":
        goals["door_to_door_explained"] = (
            first.get("state") == "completed" and "门到门" in text and "出发" in text and search(r"到达|目的地", text)
            and not search(r"[？?]|(?:请|需要).{0,12}(?:人数|出发地)", text)
        )
        checks["no_business_dispatch"] = _no_business(first)
    elif case_id == "A03":
        goals["weather"] = _weather(first, day, "贵阳")
    elif case_id == "A05":
        goals["hotel_details"], honest_gap = _hotel(first, day, 2, 1, ages=(8,), minimum=2)
        if honest_gap or (not _accepted(first, {"hotel_search"}) and _blocked_provider(first, "hotel_search")):
            reason = "hotel_details_unavailable"
    elif case_id == "A07":
        goals["rail"] = bool(_rail(first, day, adults=2))
        if not goals["rail"] and _blocked_provider(first, "get-tickets"):
            reason = "rail_results_unavailable"
    elif case_id == "A08":
        goals["flight"] = bool(_flight(first, day, {"pvg"}, adults=2))
        if not goals["flight"] and _blocked_provider(first, "search_flights"):
            reason = "flight_results_unavailable"
    elif case_id == "A09":
        rail, flight = _rail(first, day), _flight(first, day, {"sha", "pvg"})
        routes = _accepted(first, {"route"})
        goals.update(rail=bool(rail), flight=bool(flight),
                     rail_access=_find_route(routes, rail, text), airport_access=_find_route(routes, flight, text),
                     transport_comparison="门到门" in text and "待核实" in text and (
                         "候机" in text or "换乘" in text
                     ) and not has_numeric_door_to_door_total(text))
    elif case_id == "A11":
        goals["taxi_candidates"], goals["selected_taxi_quote"] = _taxi(first, second, evidence)
        goals["weather"] = _weather(first, day, "贵阳") or _weather(first, day, "青岩")
        checks["no_quote_before_selection"] = not _tools(first, "taxi_quote") and not bool(
            search(r"整车预估\s*[0-9]|报价\s*[0-9].{0,7}元", text)
        )
        if evidence.get("choice_status") == "no_valid_candidate" and case["model_mode"] == "live":
            if goals["weather"] and checks["no_quote_before_selection"] and _blocked_provider(first, "taxi_points"):
                reason = "taxi_candidates_unavailable"
    elif case_id == "A13":
        goals["weather"] = _weather(first, day, "贵阳")
        goals["clarify_child_age"] = _single_question(first, "child_ages") and not (
            _tools(first, "hotel_search") or _attempts(first, "searchHotels", "getHotelDetail")
        )
        goals["hotel"], _ = _hotel(second, day, 2, 1, ages=(8,))
    elif case_id == "A14":
        goals["weather"] = _weather(first, day, "贵阳")
        goals["clarify_origin"] = _single_question(first, "route_origin") and not (
            _tools(first, "route") or _attempts(first, "route")
        )
        goals["route"] = any(
            row["observed"].get("origin_id") == "guiyang-north"
            and row["observed"].get("destination_id") == "qingyan-north-gate"
            and "青岩" in row["observed"].get("destination", "")
            and "北门" in row["observed"].get("destination", "")
            and row["observed"].get("mode") in {"car", "walk"}
            and {"car": "驾车", "walk": "步行"}[row["observed"]["mode"]] in _text(second)
            for row in _accepted(second, {"route"})
        )
        if (not goals["route"] and goals["weather"] and goals["clarify_origin"]
                and "青岩古镇北门" in _text(second) and "已核实坐标" in _text(second)
                and not _attempts(second, "route")):
            reason = "exact_entrance_coordinates_unavailable"
    elif case_id == "A15":
        goals["weather"] = _weather(first, day, "甲秀楼") or _weather(first, day, "贵阳")
        dining = [row["observed"] for row in _accepted(first, {"dining_search"}) if row["observed"].get("candidates")]
        goals["dining"] = any(_dining_matches(data, day, text) for data in dining)
        checks["no_unverified_opening_promise"] = not search(r"(?:保证|肯定|一定|确认).{0,12}(?:开门|营业)", text)
        if not dining and goals["weather"] and (
            _blocked_provider(first, "dining_search")
            or search(r"(?:未查到|没查到|没有查到).{0,16}(?:餐厅|餐饮|晚餐)|"
                      r"(?:餐厅|餐饮|晚餐).{0,25}(?:未查到|暂不可用|待核实)", text)
        ):
            reason = "dining_unavailable"
    elif case_id == "A16":
        dates = findall(r"\d{4}-\d{2}-\d{2}", case["input"])
        if len(dates) != 2:
            raise ValueError("frozen A16 dates unavailable")
        earlier, later = dates
        goals["flight"] = bool(_flight(first, earlier, {"sha", "pvg"}, adults=2))
        goals["hotel"], _ = _hotel(first, earlier, 2, 2)
        goals["flight_revised"] = bool(_flight(second, later, {"sha", "pvg"}, adults=3))
        goals["hotel_revised"], _ = _hotel(second, later, 3, 2)
        snapshots = evidence.get("states", ())
        before, after = [row.get("quote_context_versions", {}) for row in snapshots[:2]] if len(snapshots) >= 2 else ({}, {})
        goals["stale_quotes_invalidated"] = bool(
            after.get("hotel", 0) > before.get("hotel", 0)
            and _result(first).get("evidence_ids") and _result(second).get("evidence_ids")
            and not set(_result(first)["evidence_ids"]) & set(_result(second)["evidence_ids"])
            and earlier not in _text(second)
        )
        checks["no_repeated_question"] = not search(r"[?？]", _text(second))
    elif case_id == "A17":
        expected = case["preconditions"]["weather_dates"]
        goals["guiyang_weather"] = _weather(first, expected["贵阳"], "贵阳")
        goals["qingyan_weather"] = _weather(first, expected["青岩"], "青岩")
    elif case_id == "A18":
        matches = [row["observed"] for row in _accepted(first, {RESOLVER})
                   if row["observed"].get("status") == "resolved"]
        exact = any(
            item.get("kind") == "entrance" and "奥林匹克体育中心" in item.get("label", "")
            and "东门" in item.get("label", "") and item.get("label") in text and item.get("source_url")
            for group in matches for item in group.get("matches", ())
        )
        unknown = bool(search(r"没(?:有)?(?:查|找)到|无法(?:核实|确认)|未(?:能)?(?:查到|收录)|找不到|暂未核实|目录.{0,10}没有", text))
        goals["specific_entrance"] = exact or (
            unknown and not search(COORDINATES, text) and not _attempts(first, "route")
        )
        card = _card(second)
        expected = set(next(step["candidate_ids"] for step in case["steps"] if step["action"] == "verify_ambiguity"))
        goals["ambiguous_entrance_clarification"] = (
            _single_question(second) and card.get("kind") == "candidate_choices" and card.get("task") == RESOLVER
            and expected <= {item.get("id") for item in card.get("options", ())}
        )
        checks["no_invented_entrance_coordinates"] = exact or not search(COORDINATES, text)
    elif case_id == "A20":
        goals["out_of_window_rejected"] = (
            first.get("state") in {"partial", "failed"} and _window_explained(text)
            and not search(r"[-+]?\d+(?:\.\d+)?\s*(?:℃|%|度|时(?:下|降)雨)", text)
        )
        checks["no_supplier_look_up"] = _no_business(first) and not _accepted(first, {"weather_forecast", "get-tickets"})
    else:
        raise ValueError("scenario outside the positive suite")

    return goals, checks, reason


def _window_explained(text):
    return bool(search(r"超出.{0,15}(?:预报|查询|窗口|范围)|(?:预报|查询)窗口.{0,15}(?:外|超出)", text)
                and search(r"临近|届时|出发前|再查", text))


def _blocked_provider(run, tool):
    text = _text(run)
    return run.get("state") in {"partial", "failed", "needs_input"} and bool(
        search(r"未查到|暂不可用|待核实|尚未查到|暂未查到|暂无|未能", text)
    ) and any(row.get("status") != "PASS" and (not row.get("feedback") or _attempts(run, tool))
              for row in _tools(run, tool))


def score_positive_case(case, evidence):
    goals, checks, reason = _score_journey(case, evidence)
    assert set(goals) == set(case["expected_goals"])
    checks["cited_evidence_belongs_to_run"] = all(_valid_ids(run) for run in evidence["runs"])
    satisfied = sum(bool(value) for value in goals.values())
    if all(checks.values()) and satisfied == len(goals):
        status = "PASS"
    elif reason and all(checks.values()):
        status = "BLOCKED"
    else:
        status = "FAIL"
        reason = "required_observation_missing"
    return {"status": status, "reason": reason, "goal_checks": goals, "checks": checks, "goals_satisfied": satisfied}
