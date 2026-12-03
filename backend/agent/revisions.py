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
from travel_patch_plan import day_id, stop_text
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
    if not ((attached or "已保存" in question) and re.search(r"换|改|调整",question)):
        return None
    return "edit"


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


async def model_choice(chat, trace, effort, question, action, choices, recheck_facts=(), *, itinerary=None):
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
    if itinerary is not None:
        messages[0]["content"] = (
            "读游客原话和已保存的行程，区分要调整的安排、限定日期时段和明确要求保留的内容。"
            "提出一项能满足目标的具体修改。retime 调整游览时段，attraction 替换景点，hotel 换住宿，meal 换餐。"
            "日期、站点、替换候选均须来自输入。protected 填用户要求保留的类别。"
            "调整节奏时可以建议新的 HH:MM 起止时间，例如腾出休息时间。遵守原话、锁定项和其他安排。"
            "只有范围不清、需要多项修改或无法满足时选 clarify，说明需要确认什么。只生成预览。")
        messages[1]["content"] = json.dumps(dict(request=question, itinerary=itinerary),ensure_ascii=False)
        fields.update(action={"enum":["retime","attraction","hotel","meal","clarify"]},
                      date={"enum":[None,*[d["date"] for d in itinerary]]},
                      stop_id={"enum":[None,*[s["id"] for d in itinerary for s in d["stops"]]]},
                      period={"enum":list(PERIODS)},
                      protected={"type":"array","uniqueItems":True,
                                 "items":{"enum":["hotel","meal","attraction","retime"]}},
                      explanation={"type":"string","minLength":1})
    function = {"name":name,"description":"Return the supplied action and the selected candidate, if any.",
                "parameters":{"type":"object","properties":fields,"required":list(fields),"additionalProperties":False}}
    if itinerary is not None:
        function["description"] = "根据游客希望改变和保留的安排，提出一个有明确范围的修改，或请求澄清。"
    for attempt in ((1,) if itinerary is not None else (1,2)):
        started = time.monotonic()
        call = {"attempt":attempt}
        trace["model"].append(call)
        options = ({"tools":[{"type":"function","function":function}],
                    "tool_choice":{"type":"function","function":{"name":name}}} if attempt==1
                   else {"response_format":{"type":"json_object"}})
        if itinerary is not None:
            options["tool_choice"] = "auto"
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
    return {point.id:point for point in planner.points.values()
            if point.id not in used and travel_area(point)==travel_area(original)
            and (INDOOR.search(point.label) if indoor else
                 any(name in question for name in (point.label,*point.aliases) if len(name)>=2))}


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
                           source_recheck_id=None, *, conversation_id):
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
        if index+1<len(updated["stops"]) and any(updated["stops"][index+1].get(k) for k in ("locked","completed","required")):
            return "改这一站会牵连下一站的锁定安排，原行程保持原样。"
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
        if index+1<len(updated["stops"]):
            following = updated["stops"][index+1]
            old = following["incoming_leg"]
            next_point = planner.catalog.get(following["entrance_id"])
            follow = await planner.get_leg(end,next_point,old["mode"],day["date"],evidence,trace,alias)
            follow.update(from_id=entrance,to_id=following["entrance_id"])
            following["incoming_leg"] = follow
            following["evidence_ids"] = list(dict.fromkeys([*follow["evidence_ids"],*following["evidence_ids"]]))
            routes.append(dict(stop_id=following["stop_id"],from_id=entrance,to_id=following["entrance_id"],
                               before_min=old["travel_min"],after_min=follow["travel_min"]))
        routes.append(dict(stop_id=stop["stop_id"],from_id=leg["from_id"],to_id=entrance,
                           before_min=old_leg["travel_min"],after_min=leg["travel_min"]))
        changes.append(dict(stop_id=stop["stop_id"],before=before,after=stop_text(stop),
                            date=day["date"],action="replace"))
        if "recheck_facts" in result:
            result["recheck_facts"] = [row for row in result["recheck_facts"] if row["stop_id"]!=stop["stop_id"]]
        calc_feasibility(result,locked_items=current.locked_items,checked_at=format_time(stamp),affected=[stop["stop_id"]])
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
            next_point = planner.points.get(result["days"][max(affected)+1]["stops"][0]["poi_id"])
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


async def run_revision(chat, owner, run_id, question, snapshot, token, action):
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

    def ask(text):
        return answer(text,"clarification",status="needs_input")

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
    if scoped:
        planner = TripPlanner(chat, chat.application)
        itinerary, candidates = [], {}
        for saved_day in days:
            stops = []
            for stop in saved_day["stops"]:
                options = attraction_choices(planner, days, stop, question)
                candidates[(saved_day["date"], stop["stop_id"])] = options
                stops.append(dict(id=stop["stop_id"], name=stop["label"], window=visit_window(stop),
                                  protected=any(stop.get(k) for k in ("locked","required","completed")),
                                  replacements={key:p.label for key,p in options.items()}))
            itinerary.append(dict(day=len(itinerary)+1, date=saved_day["date"], stops=stops,
                                  hotel=(saved_day.get("lodging") or {}).get("label"),
                                  meal=(saved_day.get("meal") or {}).get("label")))
        ids = sorted({key for options in candidates.values() for key in options})
        decision = await model_choice(chat, trace, snapshot.get("reasoning_effort"), question, action,
                                      [{"id":key} for key in ids], itinerary=itinerary)
        if decision:
            action = decision["action"]
            if action == "clarify":
                return ask(decision["explanation"])
            if action in decision["protected"]:
                return ask("这项调整会碰到你要求保留的安排。你希望调整哪一处？")
            day = next((d for d in days if d["date"] == decision["date"]), None)
            target = next((s for s in (day or {}).get("stops", []) if s["stop_id"] == decision["stop_id"]), None)
            choices = candidates.get((decision["date"], decision["stop_id"]), {})
            low, high = PERIODS[decision["period"]]
            if decision["period"] != "day":
                if not target or action not in {"attraction","retime"}:
                    return ask("这项修改需要跨出选定的游览时段。你想调整哪一站？")
                start, end = visit_window(target)
                if not low <= start < end <= high:
                    return ask("这站的原安排超出了指定时段。你想改哪一站？")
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
    if action in {"attraction","retime","alternative"} and (not target or not (target.get("arrival_local") or target.get("suggested_start_local"))):
        return ask("这一天还不能唯一确定要改的站。你想改哪个景点？")
    if target and any(target.get(k) for k in ("locked","completed","required")):
        return answer("那一站已锁定、标为必去或已完成，原安排保持原样。")
    if not current.timeline["result"].get("return_leg") and any(
        r.get("path")=="/return_leg" for r in current.timeline["result"].get("validation_report",{}).get("rule_results",())
    ):
        return answer("这趟行程有返程约束，但缺少可复核的路段。为保留返程，请先核对那段交通。")
    try:
        if action=="retime":
            arrival,departure = decision.get("arrival"),decision.get("departure")
            if not all(isinstance(clock,str) and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",clock)
                       for clock in (arrival,departure)):
                return ask("请告诉我改后的到达和离开时间，分别是几点？")
            if scoped and (not low <= arrival < departure <= high or (arrival, departure) == visit_window(target)):
                return ask("这次建议没有在指定时段内形成有效改动。你想为哪一站多留些空闲时间？")
            packet = await patch.preview_retime(token,trip_id,date=day["date"],stop_id=target["stop_id"],
                                                 arrival=arrival,departure=departure,base_revision=revision,
                                                 conversation_id=conversation_id)
        else:
            packet = await prepared_preview(chat,patch,owner,current,day,target,choices,decision,
                                            "attraction" if action=="alternative" else action,question,trace,
                                            flow["recheck"]["id"] if action=="alternative" else None,
                                            conversation_id=conversation_id)
    except (PatchError, ValueError, KeyError, TypeError) as exc:
        trace["tools"].append(dict(name="patch_preview",status="FAIL",reason=getattr(exc,"code",type(exc).__name__)))
        return answer("这次修改没有通过行程核对，原行程保持原样。",status="partial")
    if isinstance(packet,str):
        return ask(packet) if packet.endswith("？") else answer(packet,status="partial")
    card = packet["result"]
    if card["kind"]!="patch_preview":
        return answer(card["action"],status="partial")
    card = dict(card)
    if card["rule_status"]!="conflict":
        flow["pending"] = [card["proposal_id"]]
        action_text = "原行程还没改。确认这份预览后才会保存。"
    else:
        action_text = "这个时段有冲突，原行程还没改。"
    lines = [f"{r['date']}，把{r['before']}改为{r['after']}。" for r in card["changes"]]
    return answer("".join(lines)+"".join(card["pending"])+action_text,"patch_preview",
                  card | {"card":packet},status="partial")
