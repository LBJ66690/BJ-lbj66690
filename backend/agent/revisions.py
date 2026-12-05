"""Scoped changes to an attached saved trip, using the existing proposal transaction."""
import asyncio
from copy import deepcopy
from hashlib import sha256
from uuid import uuid4
import json
import re
import time
from types import SimpleNamespace

from jsonschema import Draft202012Validator
from starlette.concurrency import run_in_threadpool

from backend.agent.planning import TripPlanner, model_http_failure
from backend.agent.planning_logistics import DailyLogistics, travel_area
from backend.agent.protocol import reply
from travel_contract import validate_reply
from travel_patch import PatchError, PROPOSAL_TTL
from travel_patch_plan import day_id, protected_stop, stop_text
from travel_recheck import RecheckError
from travel_rules import format_time
from travel_state_app import NotFound
from travel_timeline import calc_feasibility


INDOOR = re.compile(r"博物馆|展览馆|陈列馆|纪念馆|美术馆|科技馆|水族馆")
DAY = re.compile(r"第\s*([1-7一二三四五六七])\s*天")
CONFIRM = re.compile(r"(?:我)?确认(?:保存|提交)(?:刚才|这次|这个|该|的|这份|修改|提案|预览|行程)*[。！!]?$")
CANCEL = re.compile(r"(?:取消|放弃)(?:刚才|这次|这个|该|的|这份|修改|提案|预览|行程)*(?:[，, ]*保持原样)?[。！!]?$")
KEY = re.compile(r"(?<![\w-])([a-f0-9]{32})(?![\w-])", re.I | re.ASCII)


MAP_ADD = re.compile(r"(?:请|帮我)?把([^，。？！?]{1,32}?)(?:加进|加入|添加到)(?:这次|本次|当前)?(?:第[一二三四五六七1-7]天)?(?:旅行|行程)[。！!]*$")


def revision_intent(question, attached):
    if MAP_ADD.fullmatch(question):
        return "map_add"
    if "不要再保存" in question or "究竟保存成功" in question:
        return "receipt"
    if "保存" in question and KEY.search(question):
        return "stale"
    if CONFIRM.fullmatch(question):
        return "confirm"
    if CANCEL.fullmatch(question):
        return "discard"
    if re.search(r"复查|重新打开",question) and re.search(r"方案|替代",question):
        return "alternative"
    if re.search(r"复查|重新打开",question) and (attached or "行程" in question):
        return "recheck"
    if re.fullmatch(r"(?:那就|请|帮我)?把[^，。？！?]{1,24}(?:安排进去|加入行程)[。！!]*", question):
        return "add_request"
    return None


def replacement_question(question, state, pending):
    from travel_catalog import public_catalog

    area_request = (state.get("revision_flow") or {}).get("area_add")
    ref = state.get("trip_ref") or {}
    if (area_request and (pending or {}).get("field") == "area_add_place"
            and ref.get("trip_id") == area_request.get("trip_id") and ref.get("revision") == area_request.get("revision")
            and state.get("version") == area_request["version"] + 1):
        # Only a literal place from the displayed list resumes this preview.
        for place_id in area_request["places"]:
            place = public_catalog().get(place_id)
            names = "|".join(re.escape(n) for n in (place.label, *place.aliases))
            when = r"第[一二三四五六七1-7]天"
            match = re.fullmatch(rf"(?:那就|就|我想)?({when})?[，, ]*(?:选|去|加入)?(?:{names})[，, ]*({when})?[。！!]?", question)
            if match:
                if match[1] and match[2] and match[1] != match[2]:
                    return question
                return f"把{place.label}加入{match[1] or match[2] or area_request.get('day', '')}行程"
    request = (state.get("revision_flow") or {}).get("replacement_request")
    if not request or (pending or {}).get("field") != "replacement_target":
        return question
    if ref.get("trip_id") != request["trip_id"] or ref.get("revision") != request["base_revision"]:
        return question
    # Only an explicit target in the existing itinerary can resume the preview.
    if re.fullmatch(r"(?:那就|就)?(?:替换|换掉|换)?第[一二三四五六七1-7]天的?[\u4e00-\u9fff]{2,20}[。！!]?", question):
        if not re.search(r"不|别|不要|还是|如果|想问|能否|是否|取消", question):
            return question.rstrip("。！!") + "换成" + request["place"]
    return question


def selected_day(days, text):
    if match := DAY.search(text):
        number = int(match[1]) if match[1].isdigit() else "一二三四五六七".index(match[1])+1
        return days[number-1] if number<=len(days) else None
    return next((d for d in days if d["date"] in text), days[0] if len(days)==1 else None)


def visit_window(stop):
    return tuple((stop.get(primary) or stop.get(suggested) or "")[11:16]
                 for primary, suggested in (("arrival_local", "suggested_start_local"),
                                            ("departure_local", "suggested_end_local")))


PERIODS = {"day": ("00:00", "24:00"), "morning": ("00:00", "12:00"),
           "afternoon": ("12:00", "18:00"), "evening": ("18:00", "24:00")}
STOP_NUMBER = re.compile(r"第\s*([1-9一二三四五六七八九])\s*站")
PERIOD_WORD = re.compile(r"上午|早上|午前|正午|中午|下午|傍晚|晚上")


def target_time_text(question, days, day, stop=None):
    """Bind clock quotes to literal itinerary references within each sentence."""
    from backend.agent.memory import number

    day_number = days.index(day) + 1
    stop_number = day["stops"].index(stop) + 1 if stop else None
    parts = []
    current_day = current_stop = True
    for clause, end in re.findall(r"([^，,。；;！？!?]*)([，,。；;！？!?]|$)", question):
        dates = [number(ref[1]) for ref in DAY.finditer(clause)]
        if dates:
            current_day = all(value == day_number for value in dates)
            current_stop = True
        numbers = [number(ref[1]) for ref in STOP_NUMBER.finditer(clause)]
        names = [s["label"] for s in day["stops"] if s["label"] in clause]
        if stop and (numbers or names):
            current_stop = all(n == stop_number for n in numbers) and all(name == stop["label"] for name in names)
        if current_day and current_stop:
            parts.append(clause)
        parts.append(end)
        if end not in {"，", ","}:
            current_day = current_stop = True
    return "".join(parts)


def requested_time_fields(question, decision):
    """Return the explicitly labelled endpoints, or None for inconsistent time evidence."""
    from backend.agent.task_handoff import CLOCK, clock_minutes

    arrival = r"到达|抵达|到场|入园|进场|签到|到站|到(?=[，。；、,;\s]|$)"
    if decision["action"] in {"retime_block", "rest"}:
        arrival += r"|开始"
    departure = r"离开|离场|离园|出园|出发|结束|走(?=[，。；、,;\s吧]|$)"
    remaining = list(decision["exact_times"])
    labelled = set()
    for match in CLOCK.finditer(question):
        minutes = clock_minutes(match)
        if minutes is None:
            continue
        clock = f"{minutes // 60:02d}:{minutes % 60:02d}"
        before = re.split(r"[，。；、,;]", question[:match.start()])[-1]
        after = question[match.end():]
        # A clock attached to an old or rejected arrangement is context, not a new appointment.
        if (re.search(r"(?:原定|原来|原本|之前|本来|此前|不要|不用|不想|不是|别)(?:安排|计划|在|是|定在|就|再|调整到|改成|改到|改为|到达|离开|出发|到|让|这站)*\s*$", before)
                or re.search(r"(?:列车|高铁|火车|航班|班车|末班车)(?:是|在|的)?\s*$", before)
                or re.match(r"\s*(?:太早|太晚|不行|不合适|不去了|不用了)", after)
                or re.match(r"\s*(?:调整|推迟|提前|改|挪)(?:到|为|至|成)", after)):
            continue
        stated = phrase = None
        for field, action in (("arrival", arrival), ("departure", departure)):
            if verb := re.match(r"\s*(?:就|准时|必须|整|再|才|左右)*\s*(?:" + action + ")", after):
                stated = field
                phrase = match[0].strip() + verb[0]
                break
        if stated is None:
            for field, action in (("arrival", arrival), ("departure", departure)):
                if verb := re.search(r"(?:" + action + r")(?:时间|时刻)?(?:定在|改到|改为|提前到|推迟到|是|为|在)?\s*$", before):
                    stated = field
                    phrase = verb[0] + match[0].lstrip()
                    break
        for item in remaining:
            field, quote = item["field"], item["quote"]
            if ((stated is None or stated == field) and item["time"] == clock
                    and decision.get(field) == clock and quote and quote in question
                    and match[0].strip() in quote):
                remaining.remove(item)
                if stated == field and phrase in quote:
                    labelled.add(field)
                break
        else:
            # Unlabelled clocks may describe trains, bookings or a previous plan.
            if stated is not None:
                return None
    return None if remaining else labelled


def retime_period(question, decision, labelled):
    from backend.agent.task_handoff import CLOCK

    def independent_period(text):
        return PERIOD_WORD.search(CLOCK.sub("", text.replace("早上", "上午")))

    period = decision["period"]
    quote = decision.get("period_quote")
    if quote and quote not in question:
        return None
    fixed_visit = labelled == {"arrival", "departure"}
    if fixed_visit and not independent_period(question):
        # Quoting the two verified endpoints again adds no separate part-of-day constraint.
        return "exact"
    if quote or fixed_visit:
        if period == "day":
            return None
        if quote and not independent_period(quote):
            return None
    return period


def scope_matches(question, decision, days, day, stop):
    """Check the model's target against literal dated and numbered references."""
    from backend.agent.memory import number

    quote = decision.get("scope_quote")
    if quote is not None and (not quote.strip() or quote not in question):
        return False
    if day is None:
        return False

    def referenced(text):
        refs = {number(item[1]) for item in DAY.finditer(text)}
        refs.update(i for i, row in enumerate(days, 1) if row["date"] in text)
        return refs

    chosen = days.index(day) + 1
    protected_dates = set()
    positive = []
    for sentence in re.split(r"[。；;！!？?]", question):
        recent = set()
        for clause in re.split(r"[，,]", sentence):
            literal_dates = referenced(clause)
            if re.search(r"照旧|不动|不改|不能碰|保持不变|保持原样|别动", clause):
                if not re.search(r"其他|其它|其余|剩下", clause):
                    protected_dates.update(literal_dates or (recent if not STOP_NUMBER.search(clause) else ()))
            else:
                positive.append(clause)
            if literal_dates:
                recent = literal_dates
    if chosen in protected_dates:
        return False
    all_dates = referenced(question) - protected_dates
    allowed_dates = (referenced(quote) if quote else set()) or all_dates
    if allowed_dates and allowed_dates != {chosen}:
        return False
    scope_text = quote or "，".join(positive)
    stop_numbers = {number(i[1]) for i in STOP_NUMBER.finditer(scope_text)}
    if stop_numbers:
        if stop is None or stop_numbers != {day["stops"].index(stop) + 1}:
            return False
        if not allowed_dates and sum(len(row["stops"]) >= min(stop_numbers) for row in days) > 1:
            return False
    if stop is None:
        return True
    named = {row["stop_id"] for candidate in ([day] if allowed_dates else days) for row in candidate["stops"]
             if row.get("label") and row["label"] in scope_text}
    return not named or named == {stop["stop_id"]}


def scope_conflict(base, candidate, decision):
    action, date, stop_id = decision["action"], decision["date"], decision["stop_id"]
    protected = set(decision["protected"])
    keep = set(decision["keep_ids"])
    structural = action in {"remove", "rest"}
    if base.get("return_leg") != candidate.get("return_leg"):
        return "这项修改会改变返程接驳。要一起调整返程吗？"
    for before, after in zip(base["days"], candidate["days"], strict=True):
        if before["date"] != date:
            if before != after:
                return f"这项修改会牵动{before['date']}的其他安排。要一起调整吗？"
            continue
        for field, kind in (("lodging", "hotel"), ("meal", "meal")):
            if before.get(field) != after.get(field) and (
                kind != action or kind in protected or day_id(before) + "-" + kind in keep
            ):
                return f"这项修改还会影响{before['date']}的{'住宿' if kind=='hotel' else '用餐'}。要扩大修改范围吗？"
        other_fields = (before.keys() | after.keys()) - {"stops", "lodging", "meal", "day_id", "time_blocks"}
        if structural:
            other_fields -= {"next_stop_id"}
        if any(before.get(key) != after.get(key) for key in other_fields):
            return f"这项修改会牵动{before['date']}的其他安排。要一起调整吗？"
        old_blocks = {row["block_id"]: row for row in before.get("time_blocks", ())}
        new_blocks = {row["block_id"]: row for row in after.get("time_blocks", ())}
        if action == "rest":
            added = new_blocks.keys() - old_blocks.keys()
            if len(added) != 1 or new_blocks[next(iter(added))]["kind"] != "rest":
                return "改动超出这处休息安排，需要重新确认。"
            new_blocks = {key: row for key, row in new_blocks.items() if key in old_blocks}
        elif action == "retime_block":
            block_id = decision["block_id"]
            new = new_blocks.get(block_id)
            if not new or (new["starts_at"][11:16], new["ends_at"][11:16]) != (
                decision["arrival"], decision["departure"]
            ):
                return "实际时间块与指定时段不一致，请重新确认。"
            new_blocks = {**new_blocks, block_id: {**new, **{
                field: old_blocks[block_id][field] for field in ("starts_at", "ends_at")
            }}}
        if old_blocks != new_blocks:
            return "此修改会影响其他用餐或休息时段。要一起调整吗？"

        previous = before["stops"]
        updated = after["stops"]
        expected_ids = [row["stop_id"] for row in previous if not structural or row["stop_id"] != stop_id]
        if [row["stop_id"] for row in updated] != expected_ids:
            return "实际改动超出了选中的站点。要一起调整其他站吗？"
        lookup = {row["stop_id"]: row for row in updated}
        route_fields = {"incoming_leg", "evidence_ids", "next_stop_id", "plan_role", "arrival_local", "departure_local",
                        "suggested_start_local", "suggested_end_local"}
        for index, old in enumerate(previous):
            new = lookup.get(old["stop_id"])
            if old == new or (structural and old["stop_id"] == stop_id):
                continue
            label = old["label"]
            if old["stop_id"] in keep or any(old.get(key) for key in ("completed", "required", "locked")):
                return f"这项修改会影响要保留的{label}。请选择其他安排。"
            fields = {key for key in old.keys() | new.keys() if old.get(key) != new.get(key)}
            if structural and index + 1 < len(previous) and previous[index + 1]["stop_id"] == stop_id and fields <= {"next_stop_id"}:
                continue
            if (structural or action == "attraction") and index and previous[index - 1]["stop_id"] == stop_id:
                if visit_window(old) == visit_window(new) and fields <= route_fields:
                    continue
            if stop_id != old["stop_id"] or action not in {"retime", "attraction"}:
                detail = "的接驳" if old["incoming_leg"] != new["incoming_leg"] else "的安排"
                return f"这项修改还会改变{label}{detail}。要一起调整吗？"
            window = visit_window(new)
            if action == "retime":
                time_fields = {"arrival_local", "departure_local", "suggested_start_local", "suggested_end_local"}
                if (window != (decision["arrival"], decision["departure"])
                        or any(old.get(key) != new.get(key) for key in (old.keys() | new.keys()) - time_fields)):
                    return f"{label}的实际改动超出了建议时段，请确认需要调整哪些安排。"
            elif window != visit_window(old) and "retime" in protected:
                return "替换景点会改变你要求保留的游览时间。要一起调整吗？"
            for item in decision["exact_times"]:
                if window[0 if item["field"] == "arrival" else 1] != item["time"]:
                    return f"{label}的实际时段与指定时间不一致，请确认游览时段。"
    return None


async def model_choice(chat, trace, effort, question, action, choices, recheck_facts=()):
    messages = [
        {"role":"system","content":"你协助修改已保存行程。只提交给定动作和候选景点ID。"
         "改时间时仅填写用户明确要求的新时段，格式 HH:MM。没有要求或无法确定的字段填 null。"
         "不要执行保存、预约或下单。"},
        {"role":"user","content":json.dumps(dict(question=question,action=action,choices=choices,
                                               recheck_facts=recheck_facts),ensure_ascii=False)}
    ]
    name = "choose_revision_candidate"
    fields = {"action":{"enum":[action]},"choice":{"enum":[None,*[r["id"] for r in choices]]},
              "arrival":{"type":["string","null"]},"departure":{"type":["string","null"]}}
    function = {"name":name,"description":"Return the supplied action and the selected candidate, if any.",
                "parameters":{"type":"object","properties":fields,"required":list(fields),"additionalProperties":False}}
    for attempt in (1,2):
        started = time.monotonic()
        call = {"attempt":attempt}
        trace["model"].append(call)
        options = ({"tools":[{"type":"function","function":function}],
                    "tool_choice":{"type":"function","function":{"name":name}}} if attempt==1
                   else {"response_format":{"type":"json_object"}})
        try:
            status, body = await chat.model.turn(messages,max_tokens=4096,reasoning_effort=effort,**options)
            call["http_status"] = status
            if not 200 <= status < 300:
                call["error"] = model_http_failure(status, body)
                if attempt == 1 and call["error"] == "unsupported_response_format":
                    continue
                break
            call.update(model=body.get("model"), usage=body.get("usage"))
            choice = body["choices"][0]
            call["finish_reason"] = choice.get("finish_reason")
            message = choice["message"]
            calls = message.get("tool_calls") or []
            if calls:
                if len(calls)!=1 or calls[0]["function"]["name"]!=name:
                    raise ValueError("invalid_revision_choice")
                content = calls[0]["function"]["arguments"]
                call["native_selection"] = name
            else:
                content = message.get("content")
            value = json.loads(content)
            if not Draft202012Validator(function["parameters"]).is_valid(value):
                raise ValueError("invalid_revision_choice")
            trace["selection"] = value
            return value
        except (RuntimeError, TimeoutError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            call["error"] = getattr(exc,"code",None) or "invalid_revision_choice"
            if isinstance(exc, (RuntimeError, TimeoutError)):
                break
        finally:
            call["elapsed_ms"] = round((time.monotonic()-started)*1000)
    return None


def attraction_choices(planner, days, target, question):
    original = planner.points.get(target["poi_id"])
    if not original:
        return {}
    used = {stop["poi_id"] for day in days for stop in day["stops"]}
    indoor = bool(re.search(r"室内|下雨",question))
    return {point.id: point for point in planner.points.values()
            if point.id not in used and travel_area(point) == travel_area(original)
            and (not indoor or INDOOR.search(point.label))}


def target_stop(day, question, choices):
    stops = day["stops"]
    named = [s for s in stops if s["label"] in question and s["poi_id"] not in choices]
    if len(named)==1:
        return named[0]
    if "下午" in question:
        stops = [s for s in stops if (start := s.get("arrival_local") or s.get("suggested_start_local")) and start[11:16]>="12:00"]
    if "上午" in question and "下午" not in question:
        stops = [s for s in stops if (start := s.get("arrival_local") or s.get("suggested_start_local")) and start[11:16]<"12:00"]
    return stops[0] if len(stops)==1 else None


def description(item, kind):
    if not item:
        return "原来未安排"
    cost = item.get("nightly_reference_fen" if kind=="hotel" else "price_per_person_fen")
    unit = "每晚" if kind=="hotel" else "人均"
    return item["label"] + (f"（{unit}参考 {cost/100:g} 元）" if cost is not None else "")


def requested_business(question):
    match = re.search(r"(?:换成|改成|改住)\s*[「“]?([^」”，。；,;]{2,60})",question)
    if not match:
        return None
    text = match[1].strip()
    return text if re.search(r"酒店|宾馆|民宿|餐厅|饭店|酒楼|餐馆",text) else None


async def prepared_preview(chat, patch, owner, current, day, target, choices, selected, action, question, trace,
                           source_recheck_id=None, *, conversation_id, candidate_guard=None):
    planner = TripPlanner(chat,chat.application)
    candidate = deepcopy(current.timeline)
    base = current.timeline["result"]
    result = candidate["result"]
    dates = (day["date"],)
    updated = next(d for d in result["days"] if d["date"]==day["date"])
    stamp = patch.clock()
    evidence = {r["evidence_id"]:r for r in candidate["evidence"]}
    original_refs = set(evidence)
    pending = []
    changes = []
    routes = []
    if action=="attraction":
        replacement = choices.get(selected.get("choice"))
        if not replacement:
            return "这一天没找到能替换到原时段的景点。原行程保持原样。"
        stop = next(s for s in updated["stops"] if s["stop_id"]==target["stop_id"])
        index = updated["stops"].index(stop)
        if (index==0 and updated.get("travel_between_days") or updated.get("local_transfers")
                or updated.get("park_guidance") or (base.get("return_leg") and day is base["days"][-1])):
            return "这站牵涉已排好的接驳或返程。请先选一个能单独调整的景点。"
        if index + 1 < len(updated["stops"]) and protected_stop(day, updated["stops"][index + 1], current.locked_items):
            return "改这一站会牵连下一站的锁定安排，原行程保持原样。"
        if any((block.get("incoming_leg") or {}).get("from_id") == stop["entrance_id"]
               for block in updated.get("time_blocks", ())):
            return "这个景点也是下一个用餐或休息时段的接驳起点。要一起核对接驳吗？"
        catalog = await chat.catalog({"osm"})
        alias = next((r["alias"] for r in catalog if r["original_name"]=="route"),None)
        start = planner.catalog.get(stop["incoming_leg"]["from_id"])
        end = planner.endpoint(replacement)
        entrance = end.id if end else "unverified-"+replacement.id
        old_leg = stop["incoming_leg"]
        leg = await planner.get_leg(start,end,old_leg["mode"],day["date"],evidence,trace,alias)
        leg.update(from_id=old_leg["from_id"],to_id=entrance)
        if leg["status"]=="unknown":
            pending.append("替换后的路段耗时待核实，可以先按原时段预留。")
        ticket_ids = {r["item_id"] for r in stop["cost"]["items"]}
        if any(r["item_id"] in ticket_ids for other in base["days"] for s in other["stops"]
               if s["stop_id"]!=stop["stop_id"] for r in s["cost"]["items"]):
            return "原景点门票和其他站共用费用，暂时无法单独替换。"
        ticket = planner.unknown_cost(stop["stop_id"]+"-ticket","ticket")
        result["budget"]["items"] = [r for r in result["budget"]["items"] if r["item_id"] not in ticket_ids]+[ticket]
        if "reference_prices" in result["budget"]:
            result["budget"]["reference_prices"] = [r for r in result["budget"]["reference_prices"] if r["item_id"] not in ticket_ids]
        before = stop_text(stop)
        proof = await planner.opening(owner,replacement,day["date"],evidence,trace)
        if any(p.get("claim",{}).get("value")=="closed" and p["claim"].get("status") in {"confirmed","contradicted"} for p in proof):
            return f"{replacement.label}有适用于当天的关闭证据，先保留原行程。"
        stop.update(label=replacement.label,poi_id=replacement.id,entrance_id=entrance,incoming_leg=leg,
                    opening={"status":"unconfirmed","applies_to":day["date"]},
                    cost=planner.stop_cost([ticket]),evidence_ids=leg["evidence_ids"])
        if replacement.source_url:
            ref = f"place-{replacement.id}-{day['date']}"
            evidence.setdefault(ref,dict(evidence_id=ref,source_url=replacement.source_url,
                publisher="项目景点目录",source_group_id=ref,collected_at=f"{replacement.collected_at}T00:00:00+08:00",
                applies_to=[],source_kind="other",data_mode="snapshot",excerpt=replacement.label+"，开放与预约待核实。"))
            stop["evidence_ids"] = list(dict.fromkeys([*stop["evidence_ids"],ref]))
        if end and not any(p["id"]==end.id for p in result["map_points"]):
            result["map_points"].append(dict(id=end.id,label=end.label,latitude=end.coordinates["latitude"],
                                             longitude=end.coordinates["longitude"]))
        affected_stops = [stop["stop_id"]]
        if index + 1 < len(updated["stops"]):
            following = updated["stops"][index + 1]
            old = following["incoming_leg"]
            if old["from_id"] == target["entrance_id"]:
                next_point = planner.catalog.get(following["entrance_id"])
                follow = await planner.get_leg(end, next_point, old["mode"], day["date"], evidence, trace, alias)
                follow.update(from_id=entrance, to_id=following["entrance_id"])
                following["incoming_leg"] = follow
                unchanged_refs = [ref for ref in following["evidence_ids"] if ref not in old["evidence_ids"]]
                following["evidence_ids"] = list(dict.fromkeys([*follow["evidence_ids"], *unchanged_refs]))
                routes.append(dict(stop_id=following["stop_id"], from_id=entrance, to_id=following["entrance_id"],
                                   before_min=old["travel_min"], after_min=follow["travel_min"]))
                affected_stops.append(following["stop_id"])
        routes.append(dict(stop_id=stop["stop_id"],from_id=leg["from_id"],to_id=entrance,
                           before_min=old_leg["travel_min"],after_min=leg["travel_min"]))
        changes.append(dict(stop_id=stop["stop_id"],before=before,after=stop_text(stop),
                            date=day["date"],action="replace"))
        if "recheck_facts" in result:
            result["recheck_facts"] = [row for row in result["recheck_facts"] if row["stop_id"]!=stop["stop_id"]]
        calc_feasibility(result, locked_items=current.locked_items, checked_at=format_time(stamp),
                         affected=affected_stops, affected_dates=dates)
        pending.append("替换景点的开放、预约和门票待核实。")
    else:
        services = {"rollinggo","osm"} if action=="hotel" else {"osm"}
        catalog = await chat.catalog(services)
        draft = SimpleNamespace(draft_id=current.trip_id,fields=base["party"])
        logistics = DailyLogistics(planner,owner,draft,catalog,evidence,trace,question)
        field = "lodging" if action=="hotel" else "meal"
        old = day.get(field)
        previous = old["label"] if old else None
        requested = requested_business(question)
        if action=="hotel":
            if day.get("local_transfers") or day.get("travel_between_days"):
                return "这晚酒店连着已排好的换乘，请先单独安排那段接驳。"
            point = next((planner.points.get(s["poi_id"]) for s in day["stops"] if s["poi_id"] in planner.points),None)
            if not point:
                return "没能确认这晚住宿所在的地区。"
            area = travel_area(point)
            if any(city in question and city!=area for city in ("荔波","贵阳","安顺","凯里","铜仁","遵义","雷山","镇远","黎平","毕节")):
                return "改住另一地会影响当天和次日的交通。请先确认要重排哪两天。"
            nights = old["nights"] if old else 1
            if old and nights>1:
                if not re.search(r"整段|全程|所有|连住.*都|都换",question):
                    return f"这家酒店原来连住 {nights} 晚。你想把这 {nights} 晚一起换掉吗？"
                group = [d for d in result["days"] if (d.get("lodging") or {}).get("check_in")==old["check_in"]
                         and (d.get("lodging") or {}).get("id")==old["id"]]
                if len(group)!=nights or any(d.get("travel_between_days") or d.get("local_transfers") for d in group):
                    return "住宿和接驳跨了多个安排，暂时不能只换酒店。"
            else:
                group = [updated]
            # A following arrival or a next-day route anchored at the existing hotel must be replanned separately.
            affected = [result["days"].index(d) for d in group]
            if any((d.get("travel_between_days") or {}).get("segments",[{}])[0].get("from_label")==previous
                   or any(t["from_label"]==previous or t["to_label"]==previous for t in d.get("local_transfers",[]))
                   for d in result["days"] if previous):
                return "旧酒店是接驳的上下车点，请先确认一并重排那段交通。"
            first = group[0]["date"]
            if max(affected)==len(result["days"])-1:
                return "原行程末日没有安排当晚住宿，请先明确要加住的日期。"
            next_stops = result["days"][max(affected) + 1]["stops"]
            next_point = planner.points.get(next_stops[0]["poi_id"]) if next_stops else None
            last_stop = planner.endpoint(next_point) if next_point else None
            district = await logistics.hotel_district(previous,area) if previous else None
            if previous and not district:
                return "暂时没核实到原酒店在哪个区。请告诉我想住哪个片区，原住宿先保留。"
            new = await logistics.lodging(area,first,nights,last_stop.id if last_stop else None,
                                          exclude=previous,requested=requested,district=district)
            if not new or new["label"]==previous:
                return "暂时没查到同一片区、又符合入住日期和人数的另一家酒店。原来的住宿还在。"
            for d in group:
                d["lodging"] = deepcopy(new)
            dates = tuple(d["date"] for d in group)
            cost_keys = {f"day-{min(affected)+1}-hotel", f"day-{result['days'].index(updated)+1}-hotel"}
            result["budget"]["items"] = [planner.unknown_cost(r["item_id"],"hotel") if r["item_id"] in cost_keys else r
                                         for r in result["budget"]["items"]]
            if len(group)>1:
                pending.append(f"只换 {group[0]['date']} 到 {group[-1]['date']} 这 {len(group)} 晚住宿，景点和用餐保持原样。")
            pending.append("酒店库存、实际入住总价和酒店到景点的时间待核实。")
        else:
            new = None
            for stop in day["stops"]:
                point = planner.points.get(stop["poi_id"])
                if point:
                    new = await logistics.meal(point,day["date"],exclude=previous,requested=requested)
                    if new:
                        break
            if not new:
                return "附近暂时没找到另一家可用餐厅。原来的行程还在。"
            updated[field] = new
            pending.append("请临出发核对餐厅当天营业，人均只是参考。")
        changes.append(dict(stop_id=day_id(day)+"-"+action,before=description(old,action),
                            after=description(new,action),date=day["date"],action="replace"))
    # Keep the budget arithmetic and the revision validator in the same existing rules.
    from travel_fares import summarize_costs
    result["budget"].update({k:v for k,v in summarize_costs(result["budget"]["items"],result["budget"]["cap_fen"]).items()
                             if k in {"known_lower_fen","total_fen","missing_costs","budget_status","items"}})
    candidate.update(evidence=list(evidence.values()),generated_at=format_time(stamp),run_status="partial")
    if result["locked_items"]!=base["locked_items"] or any(
        old!=new for old,new in zip(base["days"],result["days"],strict=True) if old["date"] not in dates
    ):
        raise ValueError("scope changed")
    if candidate_guard and (reason := candidate_guard(candidate)):
        return reason
    validate_reply(candidate,fixture_mode=False)
    details = dict(changes=changes,time_impact={"delta_min":None,"return_buffer_min":None},
                   cost_impact={"delta_fen":None,"currency":"CNY","status":"unknown"},
                   unchanged=[day_id(d) for d in base["days"] if d["date"] not in dates],
                   rule_status=result["feasibility"],pending=pending,route_changes=routes)
    if source_recheck_id:
        details["source_recheck_id"] = source_recheck_id
    return patch.stage(current,dates,stamp+PROPOSAL_TTL,format_time(stamp),candidate,details,
                       [r for k,r in evidence.items() if k not in original_refs],
                       {"candidate":candidate,"details":details},prepared=True,conversation_id=conversation_id)


async def run_revision(chat, owner, run_id, question, snapshot, token, action, *, edit_decision=None):
    state = snapshot["state"]
    conversation_id = snapshot["conversation_id"]
    attached = state.get("trip_ref")
    trace = {"model":[],"tools":[]}
    flow = deepcopy(state.get("revision_flow") or {"pending":[]})

    def answer(text, kind="answer", result=None, status="completed"):
        value = reply(run_id,status,text,kind,trace,evidence_ids=(result or {}).get("evidence_ids",()))
        if result:
            value["result"].update(result)
        value["_revision_flow"] = flow
        return value

    def ask(text, *, edit_feedback=None):
        packet = answer(text, "clarification", status="needs_input")
        if edit_feedback:
            packet["_edit_feedback"] = {"code": edit_feedback, "can_correct": True}
        return packet

    if not attached:
        return ask("请先打开要修改的已保存行程。你想改哪一趟？")
    trip_id, revision = attached["trip_id"], attached["revision"]
    if action == "add_request":
        place = re.search(r"把(.+?)(?:安排进去|加入行程)", question)[1]
        flow["replacement_request"] = {"place": place, "trip_id": trip_id, "base_revision": revision}
        packet = ask(f"当前已保存行程支持替换景点。你愿意把哪一天的哪一站换成{place}？")
        packet["result"]["field"] = "replacement_target"
        return packet
    patch = chat.application.get_patch_service()
    current = await run_in_threadpool(patch.recent_version,token,trip_id)
    if action not in {"receipt","stale"} and current.revision!=revision:
        flow["pending"] = []
        return answer("这趟行程已经有新版本。请重新打开最新版本，再改这一次。")
    from backend.dispatch_budget import ACTIVE_BUDGET
    if action not in {"receipt", "stale", "confirm", "discard"} and (budget := ACTIVE_BUDGET.get()):
        budget.admit(profile="planner", reason="owned_trip_revision")
    days = current.timeline["result"]["days"] if current.timeline else []
    day = selected_day(days,question)
    if action == "map_add":
        from travel_catalog import public_catalog
        from backend.agent.journey import route_point
        catalog = public_catalog()
        name = MAP_ADD.fullmatch(question)[1].strip()
        places = catalog.resolve(name, kind="poi")
        if not places:
            area = name.removesuffix("县")
            options = [p for p in catalog.entities.values() if p.kind == "poi" and
                       (travel_area(p) == area or any(n == area + p.label for n in p.aliases))]
            if options:
                flow.update(pending=[], area_add={"places": [p.id for p in options], "version": state["version"],
                            "trip_id": trip_id, "revision": revision,
                            "day": DAY.search(question)[0] if DAY.search(question) else ""})
                day_note = day["date"] if DAY.search(question) and day else "日期待定"
                packet = ask(f"修改草案：在行程中增加{area}一站，具体景点待选，{day_note}。"
                             + "可选" + "、".join(p.label for p in options) + "。请选择一个景点，也可以指定第几天。")
                packet["result"]["field"] = "area_add_place"
                return packet
        if len(places) != 1:
            return ask("请提供目录中能唯一识别的景点名称。")
        place = places[0]
        point = route_point(catalog, place)
        flow.pop("area_add", None)
        if any(stop["poi_id"] == place.id for d in days for stop in d["stops"]):
            return answer(f"{place.label}已在这份行程中。")
        if DAY.search(question) and not day:
            return ask(f"这份行程有 {len(days)} 天。请重新指定要把{place.label}加入哪一天。")
        day = day or next((d for d in days if d.get("stops")), None)
        if not day or not day["stops"]:
            return ask("请先打开含有游览站点的行程，方便核对新增地点的衔接。")
        stop = day["stops"][-1]
        if day.get("local_transfers") or day.get("park_guidance"):
            return answer("这一天已有接驳安排，需先核对接驳时段，再安排新增景点。", status="partial")

        async def plan(version, dates, instruction):
            # Unknown travel time clears the provisional visit window in ApplyPlan.
            key = point.id if point else "unverified-" + place.id
            if any(p["id"] == key for p in version.timeline["result"]["map_points"]):
                raise ValueError("existing route endpoint requires manual planning")
            points = []
            if point:
                coords = point.coordinates
                provenance = {"source_url": coords["source_url"], "collected_at": format_time(patch.clock())}
                if version.timeline["result"]["data_mode"] == "fixture":
                    provenance = {"source_url": "fixture://map-catalog-" + key}
                points.append({"id": key, "poi_id": place.id, "label": place.label,
                               "latitude": coords["latitude"], "longitude": coords["longitude"], **provenance})
            return {"operations": [{"op": "add", "date": day["date"], "after_id": stop["stop_id"],
                        "new_stop_id": "visit-" + uuid4().hex[:12], "point_id": key,
                        "arrive": "12:00", "leave": "13:00", "ticket_fen": None}],
                    "points": points, "routes": [], "unknown_cost_ids": []}

        preview = await patch.preview(token, trip_id, scope_dates=[day["date"]], instruction=question,
                                      base_revision=revision, plan_factory=plan, conversation_id=conversation_id,
                                      unlocated_poi_id=None if point else place.id)
        card = preview["result"]
        if card["kind"] != "patch_preview":
            return answer(card["action"], status="partial")
        if card["rule_status"] != "conflict":
            flow["pending"] = [card["proposal_id"]]
        return answer(f"行程修改预览：{day['date']}在{stop['label']}后加入{place.label}。"
                      "接驳时间、开放和费用待核实。请核对预览后决定是否保存。",
                      "patch_preview", card | {"card": preview}, status="partial")
    rechecked = []
    if not day and action in {"attraction","retime"} and not DAY.search(question):
        matches = [d for d in days if any(s["label"] in question for s in d["stops"])]
        day = matches[0] if len(matches)==1 else None
    if action=="alternative":
        ref = flow.get("recheck")
        day = next((d for d in days if ref and d["date"]==ref["date"]),None)
        if not day or ref["revision"]!=revision:
            return ask("请先复查要调整的那一天。你想复查哪天？")
        report = await run_in_threadpool(chat.application.get_recheck_service().get,token,trip_id,ref["id"])
        rechecked = [{"kind":r["kind"],"status":r["status"],"value":(r.get("latest") or {}).get("value")}
                     for r in report["station_changes"]]
    target = None
    choices = {}
    if day and action in {"attraction","retime","alternative"}:
        planning_question = question if action!="alternative" else "下午换成室内"
        target = target_stop(day,planning_question,[])
        if target and action!="retime":
            choices = attraction_choices(TripPlanner(chat,chat.application),days,target,planning_question)
    scoped = action == "edit"
    block = None
    if scoped:
        decision = edit_decision
        if not decision:
            return ask("请说明想调整哪项安排。")
        trace["selection"] = decision
        action = decision["action"]
        if action == "clarify":
            return ask(decision["explanation"])
        if action not in {"retime", "attraction", "hotel", "meal", "remove", "rest", "retime_block"}:
            return ask("请说明想调整哪项安排。")
        day = next((d for d in days if d["date"] == decision["date"]), None)
        target = next((s for s in (day or {}).get("stops", []) if s["stop_id"] == decision["stop_id"]), None)
        if not scope_matches(question, decision, days, day, target):
            return ask("拟调整的日期或站点没有和你的修改范围对上。你想改哪一处？",
                       edit_feedback="edit_scope_mismatch")
        block = next((row for row in day.get("time_blocks", ()) if row["block_id"] == decision.get("block_id")), None)
        if action == "retime_block" and not block:
            return ask("没找到这一天要改的时间块。你想调整哪次用餐或休息？",
                       edit_feedback="edit_block_mismatch")
        if block and (any(block.get(key) for key in ("completed", "required", "locked"))
                      or block["block_id"] in decision["keep_ids"] or block["kind"] in decision["protected"]):
            return ask("这处用餐或休息时间已要求保留。你想调整哪一处？")
        known_stops = {s["stop_id"] for d in days for s in d["stops"]}
        known_stops.update(row["block_id"] for d in days for row in d.get("time_blocks", ()))
        known_stops.update(item.stable_id for item in current.locked_items)
        known_stops.update(day_id(d)+"-"+kind for d in days for kind, field in
                           (("hotel","lodging"),("meal","meal")) if d.get(field))
        if not set(decision["keep_ids"]).issubset(known_stops):
            return ask("这份行程里找不到你想保留的一站。你指的是哪一站？")
        if action in decision["protected"] or (target and target["stop_id"] in decision["keep_ids"]):
            return ask("这项调整会碰到你要求保留的安排。你希望调整哪一处？")
        time_text = target_time_text(question, days, day, target) if action in {"retime", "retime_block", "rest"} else question
        labelled = requested_time_fields(time_text, decision)
        if labelled is None:
            return ask("修改建议和原话里的时间没有对上。请确认要保留的到达或离开时间。",
                       edit_feedback="edit_time_mismatch")
        period = retime_period(time_text, decision, labelled) if action == "retime" else decision["period"]
        if period is None:
            return ask("你给的游览时间和时段限制没有对上。请确认这站从几点到几点可以游览？")
        low, high = (decision["arrival"], decision["departure"]) if period == "exact" else PERIODS[period]
        if period not in {"day", "exact"}:
            if block and action == "retime_block":
                start, end = block["starts_at"][11:16], block["ends_at"][11:16]
            elif target and action in {"attraction", "retime", "remove", "rest"}:
                start, end = visit_window(target)
            else:
                return ask("这项修改需要跨出选定的游览时段。你想调整哪一站？")
            if not low <= start < end <= high:
                return ask("这站的原安排超出了指定时段。你想改哪一站？")
        if target and action == "attraction":
            choices = attraction_choices(TripPlanner(chat, chat.application), days, target, question)
    elif action in {"receipt","stale","confirm","discard","recheck"}:
        # These commands have exact, authenticated scope; their transaction or read does not need model approval.
        trace["tools"].append({"name":"saved_trip_command","action":action})
        decision = {}
    else:
        decision = await model_choice(chat,trace,snapshot.get("reasoning_effort"),question,action,
                                      [{"id":key,"name":p.label} for key,p in choices.items()],rechecked)
    if decision is None:
        return answer("这轮模型没能完成判断，原行程没有改动。可以再试一次。",status="partial")
    if action=="receipt":
        key = KEY.search(question)
        if not key:
            return ask("请把那次保存的操作编号发给我，可以吗？")
        receipt = await run_in_threadpool(patch.operation_status,token,trip_id,key[1])
        text = (f"那次修改已经保存，行程是第 {receipt['revision']} 版。刚才只查询了回执。"
                if receipt["save_status"]=="saved" else "没有查到这次操作的保存回执。当前行程未重新保存。")
        return answer(text,"patch_receipt",receipt)
    if action=="stale":
        return answer("这条消息提到了一个旧预览编号。请重新打开当前行程，确认最新预览后再保存。")
    if action in {"confirm","discard"}:
        pending = patch.pending_for(current,flow.get("pending",[]),conversation_id)
        flow["pending"] = pending
        if len(pending)!=1:
            return ask("有多份修改预览，请先在预览卡片上选一份。你想确认哪一份？") if pending else answer(
                "当前对话没有可操作的修改预览。请先告诉我要改哪一处。")
        proposal = pending[0]
        try:
            if action=="discard":
                result = await run_in_threadpool(patch.discard,token,trip_id,proposal_id=proposal,
                                                 base_revision=revision,conversation_id=conversation_id)
                flow["pending"] = []
                return answer("已取消这次修改，原行程保持原样。","patch_receipt",result | {"proposal_id":proposal})
            key = sha256(f"chat:{trip_id}:{proposal}".encode()).hexdigest()[:32]
            result = await run_in_threadpool(patch.commit,token,trip_id,proposal_id=proposal,base_revision=revision,
                                             idempotency_key=key,confirmed=True,active_run_id=run_id,
                                             conversation_id=conversation_id)
            flow.update(pending=[],revision=result["revision"],recheck=None)
            return answer(f"已保存这次修改。现在是第 {result['revision']} 版，其他安排保持原样。",
                          "patch_receipt",result | {"operation_key":key})
        except (PatchError,NotFound) as exc:
            flow["pending"] = []
            return answer(str(exc) if isinstance(exc,PatchError) else "这份预览已不可用。请重新预览。")
    if not day:
        return ask("请告诉我是行程里的第几天，或者给我具体日期？")
    if action=="recheck":
        # Text after “不查” cannot widen the provider scope.
        positive = re.split(r"不查|不用查|别查",question,maxsplit=1)[0]
        kinds = [kind for term,kind in (("天气","weather"),("开放","opening"),("预约","booking"),
                 ("末班","last_service"),("价格","quote")) if term in positive] or ["weather","opening"]
        service = chat.application.get_recheck_service()
        try:
            report = await run_in_threadpool(service.start,token,trip_id,base_revision=revision,trigger="manual",
                                             target_date=day["date"],kinds=kinds)
            if report["check_state"]=="running":
                await run_in_threadpool(service.wait,report["run_id"])
                report = await run_in_threadpool(service.get,token,trip_id,report["run_id"])
        except (RecheckError,TimeoutError) as exc:
            return answer(str(exc) if isinstance(exc,RecheckError) else "这次复查还没结束。原行程保持原样。")
        flow["recheck"] = dict(id=report["run_id"],date=day["date"],revision=revision)
        trace["tools"].append(dict(name="recheck",provider_calls=report["provider_calls"],kinds=kinds))
        lines = [f"已打开第 {revision} 版，只复查了 {day['date']} 指定的项目。"]
        for item in report["station_changes"]:
            latest = (item.get("latest") or {}).get("value")
            if item["kind"]=="weather" and isinstance(latest,dict):
                lines.append(f"{item['stop_label']}预报 {latest['low_c']:g} 到 {latest['high_c']:g}℃，降雨概率 {latest['rain_pct']:g}%。")
            elif item["status"]=="pending":
                label = {"opening":"开放","booking":"预约","last_service":"末班","quote":"价格","weather":"天气"}[item["kind"]]
                lines.append(f"{item['stop_label']}的{label}还没核实。")
            elif item["kind"]=="opening" and latest in {"open","closed"}:
                lines.append(f"{item['stop_label']}当天{ '开放' if latest=='open' else '关闭'}。")
        lines.append("原行程保持原样。")
        return answer("".join(lines),"recheck",{"report":report,"card":service.report_packet(report)})

    if action=="hotel" and any(item.locked and item.kind=="hotel" for item in current.locked_items):
        return answer("这趟行程有锁定的酒店，我先保留原住宿。要换酒店，请先在行程里核对并解除相应锁定。")
    if action in {"attraction", "retime", "alternative", "remove", "rest"} and (
            not target or action != "remove" and not (target.get("arrival_local") or target.get("suggested_start_local"))):
        return ask("这一天还不能唯一确定要改的站。你想改哪个景点？")
    if target and protected_stop(day, target, current.locked_items):
        return answer("那一站已锁定、标为必去或已完成，原安排保持原样。")
    if not current.timeline["result"].get("return_leg") and any(
        r.get("path")=="/return_leg" for r in current.timeline["result"].get("validation_report",{}).get("rule_results",())
    ):
        return answer("这趟行程有返程约束，但缺少可复核的路段。为保留返程，请先核对那段交通。")
    def check_candidate(candidate):
        return scope_conflict(current.timeline["result"], candidate["result"], decision)

    try:
        if action=="retime":
            arrival,departure = decision.get("arrival"),decision.get("departure")
            if scoped:
                old_arrival, old_departure = visit_window(target)
                if arrival is None:
                    arrival = old_arrival
                if departure is None:
                    departure = old_departure
                decision = {**decision, "arrival": arrival, "departure": departure}
            if not all(isinstance(clock,str) and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",clock)
                       for clock in (arrival,departure)):
                return ask("请告诉我改后的到达和离开时间，分别是几点？")
            if scoped and (not low <= arrival < departure <= high or (arrival, departure) == visit_window(target)):
                return ask("这次建议没有在指定时段内形成有效改动。你想为哪一站多留些空闲时间？")
            packet = await patch.preview_retime(token,trip_id,date=day["date"],stop_id=target["stop_id"],
                                                 arrival=arrival,departure=departure,base_revision=revision,
                                                 conversation_id=conversation_id,
                                                 candidate_guard=check_candidate if scoped else None)
        elif action in {"remove", "rest", "retime_block"}:
            operation = {"op": action, "date": day["date"]}
            if block is None:
                operation["stop_id"] = target["stop_id"]
            if action != "remove":
                if block is not None:
                    operation["block_id"] = block["block_id"]
                    old_arrival, old_departure = block["starts_at"][11:16], block["ends_at"][11:16]
                else:
                    operation["new_block_id"] = "rest-" + uuid4().hex[:12]
                    old_arrival, old_departure = visit_window(target)
                arrival = decision["arrival"] or old_arrival
                departure = decision["departure"] or old_departure
                if not all(isinstance(clock, str) and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", clock)
                           for clock in (arrival, departure)) or not low <= arrival < departure <= high:
                    return ask("新时段超出了你指定的范围。可以确认开始和结束时间吗？")
                operation.update(arrive=arrival, leave=departure)
                decision = {**decision, "arrival": arrival, "departure": departure}

            async def plan(*_):
                return {"operations": [operation], "points": [], "routes": [], "unknown_cost_ids": []}

            packet = await patch.preview(token, trip_id, scope_dates=[day["date"]], instruction=question,
                                         base_revision=revision, plan_factory=plan, conversation_id=conversation_id,
                                         candidate_guard=check_candidate)
        else:
            packet = await prepared_preview(chat,patch,owner,current,day,target,choices,decision,
                                            "attraction" if action=="alternative" else action,question,trace,
                                            flow["recheck"]["id"] if action=="alternative" else None,
                                            conversation_id=conversation_id, candidate_guard=check_candidate if scoped else None)
    except (PatchError, ValueError, KeyError, TypeError) as exc:
        trace["tools"].append(dict(name="patch_preview",status="FAIL",reason=getattr(exc,"code",type(exc).__name__)))
        return answer("这次修改没有通过行程核对，原行程保持原样。",status="partial")
    if isinstance(packet,str):
        return ask(packet) if packet.endswith("？") else answer(packet,status="partial")
    card = packet["result"]
    if card["kind"] != "patch_preview":
        packet = answer(card["action"], status="partial")
        if scoped and card.get("reason") == "invalid_response":
            packet["_edit_feedback"] = {"code": "edit_validation_conflict", "can_correct": True}
        return packet
    card = dict(card)
    if card["rule_status"]!="conflict":
        flow["pending"] = [card["proposal_id"]]
        action_text = "原行程还没改。确认这份预览后才会保存。"
    else:
        action_text = "这个时段有冲突，原行程还没改。"
    lines = [f"{r['date']}，把{r['before']}改为{r['after']}。" for r in card["changes"]]
    return answer("".join(lines)+"".join(card["pending"])+action_text,"patch_preview",
                  card | {"card":packet},status="partial")
