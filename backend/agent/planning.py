"""Dynamic, read-only trip planning for the authenticated chat and form."""
import asyncio
from copy import deepcopy
from datetime import date, datetime, timedelta
import json
import math
import re
import time
from uuid import uuid4

from jsonschema import Draft202012Validator
from starlette.concurrency import run_in_threadpool

from backend.agent.dates import clock, date_spans
from backend.agent.notice_verification import NoticeVerifier
from backend.agent.memory import NUMBER, duration_text, number
from backend.agent.planning_logistics import DailyLogistics, travel_area, xiaoqikong_slot
from backend.dispatch_budget import ACTIVE_BUDGET
from backend.agent.protocol import reply
from backend.tools.registry import MCPRegistryError
from travel_catalog import public_catalog
from travel_contract import planned_return_origin, validate_reply
from travel_fares import cost_line
from travel_rules import POLICY_VERSION, EvidenceIndex, opening_status, validate_itinerary
from travel_state import BEIJING, Provenance
from travel_transport import WeatherAdapter
from travel_timeline import CATEGORIES, planned_day_rule_inputs, stamp
from travel_timeline_route import OSM_SOURCE

PLAN_WORDS = re.compile(r"安排|规划|行程|怎么玩|怎么玩儿|玩.{0,5}天|旅游计划|旅游路线")
DURATION = re.compile(r"(?:[1-7一二两三四五六七]|半)\s*(?:个)?\s*(?:天|日|晚)")
REGIONS = frozenset({"贵阳", "安顺", "黔南", "黔东南", "铜仁", "遵义", "毕节"})
LIBO_POIS = frozenset({"xiaoqikong", "yaoshan-village"})
RETURN_WORD = re.compile(r"返程|回程|返回|回去|回来")
BOOKED = re.compile(r"已(?:经)?(?:订|买|购|定|确定)|(?:订|买)(?:好|了)|(?:请|要)锁定")
RETURN_CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3])(?:[:：]([0-5]\d)(?!\d)|点(?:(半)|([0-5]?\d)分)?)")
RETURN_QUESTION = "这趟请确认已订返程的出发站或机场、日期和时间？"


def location_terms(point):
    return (point.region, point.county, point.label, *point.aliases,
            "荔波" if point.id in LIBO_POIS else None)


def excluded_places(form):
    value = ((form or {}).get("trip_preferences") or {}).get("excluded_places", "")
    return tuple(place for place in value.split("、") if place)


def excluded_point(point, places):
    return any(place in name for place in places for name in location_terms(point) if name)


def plan_intent(question, pending=None):
    if isinstance(pending, dict) and pending.get("field") == "return_at" and RETURN_WORD.search(question):
        return bool(date_spans(question) or RETURN_CLOCK.search(question) or BOOKED.search(question))
    if isinstance(pending, dict) and pending.get("field") in {
        "destination", "start_date", "adults", "travelers_total", "days", "budget_scope", "budget_fen",
    } and str(pending.get("text", "")).startswith("这趟"):
        return bool(date_spans(question) or re.search(
            r"\d|一|二|两|三|四|五|六|元|预算|贵阳|安顺|黔南|铜仁|遵义|荔波|毕节", question))
    planning_request = PLAN_WORDS.search(question) or (
        DURATION.search(question) and re.search(
            r"想去|节奏|起玩|玩遍|喜欢|必去|旅行|全团预算|全组预算|不换酒店|回头路|顺路|主要景点|每天最多|室内|户外", question
        )
    )
    if not planning_request or re.search(r"(?:别|不要|不用)安排行程", question):
        return False
    return bool(DURATION.search(question)
                or re.search(r"安排.{0,18}行程|规划.{0,18}行程|旅行计划|旅游计划", question)
                or any(span.start != span.end for span in date_spans(question)))


class PlanInput(ValueError):
    def __init__(self, field, message, *, code=None, **details):
        self.field = field
        self.code = code
        self.details = details
        super().__init__(message)


def model_http_failure(status, payload):
    detail = payload.get("error") if isinstance(payload, dict) else None
    if status == 400 and isinstance(detail, dict) and detail.get("code") == "unsupported_response_format":
        return "unsupported_response_format"
    return {400: "bad_request", 401: "auth_failed", 403: "forbidden", 429: "rate_limited"}.get(
        status, "service_unavailable" if status >= 500 else "model_http")


def counted_integer(data, key, low, high, message):
    value = data.get(key)
    if type(value) is not int or not low <= value <= high:
        raise PlanInput(key, message)
    return value


def requirements(raw, now):
    if not isinstance(raw, dict):
        raise ValueError("invalid plan inputs")
    if type(raw.get("days")) is int and raw["days"] > 7:
        raise PlanInput("days", "这趟超过 7 天了，可以先排前 7 天，再继续排后面几天吗？")
    destination = raw.get("destination")
    if not isinstance(destination, str) or not destination.strip():
        raise PlanInput("destination", "这趟想去哪座城市或哪个景区？")
    try:
        start = date.fromisoformat(raw.get("start_date") or "")
    except (ValueError, TypeError):
        raise PlanInput("start_date", "这趟打算哪天开始玩？") from None
    if start < now.date():
        raise PlanInput("start_date", "这趟的开始日期已经过去了，你打算改到哪天？")
    days = counted_integer(raw, "days", 1, 7, "这趟想安排几天？目前可排 1 到 7 天。")
    values = dict(destination=destination.strip()[:120], start_date=start.isoformat(), days=days)
    total = raw.get("travelers_total")
    if total is not None:
        total = counted_integer(raw, "travelers_total", 1, 6, "这趟最多可给 6 位同行者一起排，你想先给哪一组排？")
        values["travelers_total"] = total
    if raw.get("adults") is not None or total is None:
        adults = counted_integer(raw, "adults", 1, 6, "这趟一共几位成人？如果带孩子，也告诉我有几个。")
        children = counted_integer({"children": raw.get("children", 0)}, "children", 0, 5,
                                   "这趟带几位孩子？")
        if adults + children > 6 or (total is not None and adults + children != total):
            raise PlanInput("adults", "这趟请确认一起出行的成人和儿童人数，目前最多能给 6 位同行者一起排。")
        total = adults + children
        values.update(adults=adults, children=children)
    for key in ("child_ages", "must_visit", "pace", "return_constraint", "origin"):
        if key in raw:
            values[key] = raw[key]
    if raw.get("budget_fen") is not None:
        budget = counted_integer(raw, "budget_fen", 0, 10**10, "这趟预算大概多少元？")
        scope = raw.get("budget_scope")
        if scope is None and total == 1:
            scope = "group"
        if scope not in ("person", "group"):
            raise PlanInput("budget_scope", "这趟的预算是人均，还是所有人加起来？")
        values.update(budget_fen=budget, budget_scope=scope)
    return values


def merge_planning_conditions(selected, stored, sources):
    """Use current model parameters, with an explicit boundary for a confirmed form."""
    if sources is None:
        return {**selected, **(stored or {})}
    chosen = {**(stored or {}), **{key: value for key, value in selected.items() if value is not None}}
    labels = {"start_date": "出发日期", "destination": "目的地", "origin": "出发地", "days": "天数",
              "adults": "成人人数", "children": "儿童人数", "travelers_total": "同行人数",
              "budget_fen": "预算", "budget_scope": "预算口径", "child_ages": "儿童年龄"}
    for field, source in sources.items():
        if field not in (stored or {}):
            continue
        if source in {"confirmed_form", "user_quote"} and chosen[field] != stored[field]:
            label = labels.get(field, field)
            before, after = stored[field], chosen[field]
            if field == "budget_fen":
                before, after = f"{before / 100:g} 元", f"{after / 100:g} 元"
            if source == "confirmed_form":
                raise PlanInput(field, f"已确认表单中的{label}是「{before}」，这次提到的是「{after}」。本次按哪一个{label}安排？",
                                code="confirmed_form_conflict")
            raise PlanInput(field, f"原话记录的{label}是「{before}」，方案里是「{after}」。"
                            "请按原条件安排，或先引用游客本轮的明确更正。",
                            code="stored_plan_condition_conflict")
        if source == "current_message":
            chosen[field] = stored[field]
    return chosen


def plan_start_dates(quote, now):
    """Normalize a sourced date without assigning an unqualified weekday to a week."""
    return {span.start.isoformat() for span in date_spans(quote, now=now)
            if not quote[span.offset:span.stop].startswith(("周", "星期"))}


CLOCK_SCHEMA = {"type": "string", "pattern": r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$"}
MAX_ACTIVITIES = 12
MAX_VISITS = 6


def day_plans_schema(points, endpoints):
    window = {"type": "object", "properties": {"start": CLOCK_SCHEMA, "end": CLOCK_SCHEMA},
              "required": ["start", "end"], "additionalProperties": False}
    fields = {"type": {"enum": ["visit", "meal", "rest"]}, "start": CLOCK_SCHEMA,
              "duration_min": {"type": "integer", "minimum": 1, "maximum": 1440},
              "poi_id": {"enum": sorted(points)}, "location_ref": {"enum": [None, *sorted(endpoints)]},
              "transport": {"enum": ["walk", "car"]}}
    activity = {"type": "object", "properties": fields, "required": ["type", "start", "duration_min"],
                "additionalProperties": False}
    lodging = {"type": "object", "properties": {
        "same_as_previous": {"type": "boolean"}, "area_hint": {"type": ["string", "null"], "maxLength": 80},
    }, "required": ["same_as_previous"], "additionalProperties": False}
    day = {"type": "object", "properties": {
        "day": {"type": "integer", "minimum": 1, "maximum": 7}, "window": window,
        "activities": {"type": "array", "maxItems": MAX_ACTIVITIES, "items": activity}, "lodging": lodging,
    }, "required": ["day", "window", "activities"], "additionalProperties": False}
    return {"type": "array", "minItems": 1, "maxItems": 7, "items": day,
            "description": "按日给出时间窗和活动。允许零景点；餐饮/休息不填 poi_id，景点必须有目录 ID。"
                           "start 是建议开始时刻，duration_min 只算活动时间；接驳须留空档。lodging 只表达连住意图。"
                           "与旧 plans 二选一。明示交通只支持 walk 或 car，确切位置未知可省略 location_ref。"}


class TripPlanner:
    def __init__(self, chat, application):
        self.chat = chat
        self.application = application
        self._reference_time = clock(getattr(application, "clock", None))
        self.catalog = public_catalog()
        self.points = {e.id: e for e in self.catalog.entities.values()
                       if e.kind == "poi" and e.parent_id is None and e.region in REGIONS}
        self.endpoints = {e.id: e for e in self.catalog.entities.values()
                          if e.kind in {"poi", "entrance", "station", "airport"} and e.coordinates}
        self.schedule_routes = {}
        self.schedule_openings = {}

    def clock(self):
        return self._reference_time

    def choices(self, hint):
        regions = {e.region for e in self.points.values()
                   if any(n and len(n) >= 2 and n in hint for n in location_terms(e))}
        return {key: e for key, e in self.points.items()
                if (not regions or e.region in regions)
                and (e.region != "黔南" or "荔波" not in hint or "黔南" in hint or key in LIBO_POIS)}

    def proposal_context(self, text, prior, form, *, model_driven=False):
        excluded = excluded_places(form)
        pool = self.points
        if not model_driven:
            hint = text + str(form or "") + " ".join(row["content"] for row in prior[-6:] if row["role"] == "user")
            for place in excluded:
                hint = hint.replace(place, "")
            pool = self.choices(hint)
        candidates = {key: point for key, point in pool.items() if not excluded_point(point, excluded)}
        station_choices = [{"id": e.id, "name": e.label} for e in self.catalog.entities.values()
                           if e.kind in {"station", "airport"} and e.coordinates]
        # The model can change a trip scope or retract an exclusion before calling this tool.
        # The executor checks the latest scope against the eligible subset.
        catalog_points = self.points if model_driven else candidates
        directory = {"candidates": [{"id": e.id, "name": e.label, "region": e.region}
                                    for e in catalog_points.values()],
                     "stations": station_choices}
        properties = {
            "destination": {"type": ["string", "null"], "description": "本趟游玩的目的地或景区。"},
            "start_date": {"type": ["string", "null"], "description": "北京时间的首日日期，格式 YYYY-MM-DD。"},
            "days": {"type": ["integer", "null"], "description": "旅行天数，日期区间含首尾两天。"},
            "adults": {"type": ["integer", "null"], "description": "已知的成人人数。"},
            "children": {"type": ["integer", "null"], "description": "儿童人数，仅有成人时为 0。"},
            "travelers_total": {"type": ["integer", "null"], "description": "只知道总人数时填写，成人和儿童可省略。"},
            "budget_fen": {"type": ["integer", "null"], "minimum": 0, "description": "人民币分。口述金额从元乘 100，表单的分直接沿用。"},
            "budget_scope": {"enum": ["person", "group", None], "description": "person 为人均，group 为全团总额。"},
            "origin": {"type": ["string", "null"], "description": "游客说明的出发地，城市名可以直接填写。"},
            "origin_id": {"type": ["string", "null"], "description": "仅明确从某站出发时填 stations 中的 ID。"},
            "return_id": {"type": ["string", "null"], "description": "已订返程或明确要求抵达的站点 ID，取自 stations。"},
            "return_at": {"type": ["string", "null"], "description": "明确的返程时刻或到站期限，含日期和 +08:00。"},
            "plans": {"type": "array", "description": "数组的日序和每一天的景点顺序就是游客看到的顺序。每一天支持同一旅行区域的 1 至 2 个 candidates.id，全程不重复。", "items": {
                "type": "array", "minItems": 1, "maxItems": 2, "uniqueItems": True,
                "items": {"type": "string", "enum": list(catalog_points)} if catalog_points else False,
            }},
        }
        properties["day_plans"] = day_plans_schema(
            catalog_points, {key for key, e in self.endpoints.items() if e.kind == "entrance"}
            | {row["id"] for row in station_choices})
        function = {
            "name": "propose_trip_draft",
            "description": "游客委托安排一日或多日游、按预算排日或把景点分配到每天时，创建可讨论、可确认保存的聊天行程卡。"
                           "使用游客已给定的真实日期、人数及条件。天气、票价和开放情况可待核实。"
                           "若日期未定或只要商量方案，直接写相对日文字草案。"
                           "用 day_plans 提交每天的具体时段、用餐、休息、可选景点和连住；旧 plans 兼容同区域每天 1 至 2 站。"
                           "两种格式只提交一种。返回未保存的草案或具体缺项、冲突。",
            "parameters": {"type": "object", "properties": properties, "additionalProperties": False},
        }
        return candidates, directory, function

    async def select(self, text, prior, form, trace, effort):
        candidates, directory, function = self.proposal_context(text, prior, form)
        system = (function["description"] + f"今天北京时间是 {self.clock().date()}。沿用已确认的表单条件，"
                  "已有偏好和必去点优先，同一区域尽量连住，跨城留给次日上午。只输出 JSON。")
        user = json.dumps({"question": text, "form": form, **directory,
                           "previous_user_messages": [r["content"] for r in prior[-6:] if r["role"] == "user"]},
                          ensure_ascii=False)
        kwargs = {"reasoning_effort": effort} if effort else {}
        for attempt in range(1, 3):
            started = time.monotonic()
            entry = {"attempt": attempt}
            trace["model"].append(entry)
            try:
                mode = ({"tools":[{"type":"function","function":function}],
                         "tool_choice":{"type":"function","function":{"name":function["name"]}}}
                        if attempt==1 else {"response_format":{"type":"json_object"}})
                status, payload = await self.chat.model.turn(
                    [{"role": "system", "content": system if attempt == 1 else
                      system + json.dumps(function["parameters"], ensure_ascii=False)}, {"role": "user", "content": user}],
                    max_tokens=4096, **mode, **kwargs)
                entry["http_status"] = status
                if not 200 <= status < 300:
                    entry["error"] = model_http_failure(status, payload)
                    if attempt == 1 and entry["error"] == "unsupported_response_format":
                        continue
                    break
                entry.update(usage=payload.get("usage"), model=payload.get("model"))
                choice = payload["choices"][0]
                entry["finish_reason"] = choice.get("finish_reason")
                message = choice["message"]
                calls = message.get("tool_calls") or []
                if calls:
                    if len(calls)!=1 or calls[0]["function"]["name"]!=function["name"]:
                        raise ValueError("unexpected planning decision")
                    content = calls[0]["function"]["arguments"]
                    entry["native_selection"] = function["name"]
                else:
                    content = message.get("content")
                if not isinstance(content, str):
                    raise ValueError("missing planning decision")
                content = content.strip()
                if fenced := re.fullmatch(r"```(?:json)?\s*(.+?)\s*```",content,re.S):
                    content = fenced[1]
                selected = json.loads(content)
                if not isinstance(selected, dict):
                    raise ValueError("invalid plan result")
                trace["selection"] = {key: selected.get(key) for key in
                                      ("destination", "start_date", "days", "adults", "children", "plans")}
                return selected, candidates
            except (RuntimeError, TimeoutError, KeyError, TypeError, ValueError, IndexError) as exc:
                entry["error"] = getattr(exc, "code", "invalid_plan_response" if isinstance(
                    exc, (ValueError, KeyError, IndexError, TypeError)
                ) else "plan_model_response_failed")
                if isinstance(exc, (RuntimeError, TimeoutError)):
                    break
            finally:
                entry["elapsed_ms"] = round((time.monotonic()-started)*1000)
        if trace["model"][-1].get("http_status", 200) >= 400:
            raise PlanInput("planner", "模型服务暂未完成行程生成，刚才的安排还没保存。")
        raise PlanInput("planner", "这趟行程的生成超时了，刚才的安排还没保存。可以再试一次。")

    def normalize_schedule(self, selected, candidates, values):
        schedule = selected["day_plans"]
        if "plans" in selected or not isinstance(schedule, list) or len(schedule) != values["days"]:
            raise PlanInput("plans", "请只提交一种规划格式，并让 day_plans 与旅行天数一致。", code="plan_day_count")
        schema = day_plans_schema(self.points, self.endpoints)
        if invalid := next(Draft202012Validator(schema).iter_errors(schedule), None):
            path = ".".join(map(str, invalid.absolute_path))
            raise PlanInput("plans", "时间轴有无法识别的活动、位置或时刻，请按卡片格式重新提交。",
                            code="invalid_day_plan", path=f"day_plans.{path}")
        used = set()
        start_date = date.fromisoformat(values["start_date"])
        days = []
        required_names = values.get("must_visit") or ""
        required_ids = {p.id for p in self.points.values()
                        if any(name and name in required_names for name in (p.label, *p.aliases))}
        for i, proposed in enumerate(schedule, 1):
            current_date = (start_date + timedelta(days=i-1)).isoformat()

            def issue(code, path, message):
                return PlanInput("plans", f"第 {i} 天{message}", code=code,
                                 day=i, path=f"day_plans.{i - 1}.{path}")

            if proposed["day"] != i:
                raise issue("plan_day_order", "day", "的编号需要按实际日序排列。")
            window = {key: stamp(current_date, proposed["window"][source]) for key, source in
                      (("starts_at", "start"), ("ends_at", "end"))}
            previous_end = datetime.fromisoformat(window["starts_at"])
            closing = datetime.fromisoformat(window["ends_at"])
            if closing <= previous_end:
                raise issue("invalid_day_window", "window", "的结束时间必须晚于开始时间。")
            visits, blocks, areas = [], [], set()
            for index, activity in enumerate(proposed["activities"]):
                path = f"activities.{index}"
                start = datetime.fromisoformat(stamp(current_date, activity["start"]))
                end = start + timedelta(minutes=activity["duration_min"])
                if start < previous_end or end > closing:
                    raise issue("overlapping_activities", path, "包含重叠、顺序颠倒或超出当日时间窗的安排。")
                previous_end = end
                if activity["type"] == "visit":
                    key = activity.get("poi_id")
                    if key not in candidates or key in used or activity.get("location_ref") is not None:
                        raise issue("invalid_plan_place", path, "含不在当前目录、已排除或重复的游览站。")
                    used.add(key)
                    areas.add(travel_area(candidates[key]))
                    visits.append((index, key, start.isoformat(), end.isoformat(), activity.get("transport", "car")))
                else:
                    if "poi_id" in activity:
                        raise issue("invalid_activity_place", path, "的用餐或休息请使用 location_ref，无需填写景点 ID。")
                    location = activity.get("location_ref")
                    if location is not None and location not in self.endpoints:
                        raise issue("invalid_activity_place", path, "的活动位置不在现有地点目录。")
                    if location:
                        areas.add(travel_area(self.endpoints[location]))
                    blocks.append((index, {
                        "block_id": f"day-{i}-block-{index+1}", "kind": activity["type"],
                        "starts_at": start.isoformat(), "ends_at": end.isoformat(),
                        "location_ref": location, "source": "model_proposal",
                    }, activity.get("transport", "car")))
            if len(visits) > MAX_VISITS:
                raise issue("unsupported_stop_count", "activities", f"最多支持 {MAX_VISITS} 个游览景点。")
            if len(areas) > 1:
                raise issue("unsupported_day_area", "activities", "有同日跨旅行区域安排，请调整日期或先讨论未核实接驳。")
            lodging = proposed.get("lodging")
            if lodging is not None:
                area = (lodging.get("area_hint") or "").strip() or None
                if lodging["same_as_previous"]:
                    previous = days[-1].get("lodging_plan") if days else None
                    if not previous or (area and previous["area_hint"] and area != previous["area_hint"]):
                        raise issue("invalid_lodging_continuity", "lodging", "的连住计划缺少一致的上一晚安排。")
                    area = area or previous["area_hint"]
                lodging = {**lodging, "area_hint": area, "source": "model_proposal"}
            plan = {"date": current_date, "day_id": f"day-{i}", "window": window, "visits": visits, "blocks": blocks}
            if lodging is not None:
                plan["lodging_plan"] = lodging
            days.append(plan)
        if missing := required_ids - used:
            labels = "、".join(self.points[key].label for key in sorted(missing))
            raise PlanInput("plans", f"草案漏了必去的{labels}，请保留必去点。", code="missing_required_stop")
        return days

    def validate_selection(self, selected, candidates, values, text):
        plans = selected.get("plans")

        def place_id(entry):
            if not isinstance(entry, dict):
                return entry
            key = entry.get("poi_id", entry.get("spot_id", entry.get("id", entry.get("spot"))))
            if key is not None:
                return key
            name = entry.get("location")
            matches = [e.id for e in candidates.values() if name and name in (e.label, *e.aliases)]
            return matches[0] if len(matches) == 1 else None

        if isinstance(plans, list):
            flat = [place_id(entry) for entry in plans]
            if flat and all(isinstance(key, str) for key in flat):
                if values["days"] == 1:
                    plans = [flat]
                elif len(flat) == values["days"]:
                    plans = [[key] for key in flat]
            plans = [day.get("spots", day.get("poi_ids", day.get("stops", day.get("schedule", day.get("activities")))))
                     if isinstance(day, dict) else day for day in plans]
            plans = [[place_id(entry) for entry in day] if isinstance(day, list) else day for day in plans]
        if not isinstance(plans, list) or len(plans) != values["days"]:
            submitted = len(plans) if isinstance(plans, list) else 0
            raise PlanInput("plans", f"计划是 {values['days']} 天，这次提交了 {submitted} 天，请按实际日数安排。",
                            code="plan_day_count")
        used = set()
        for number, day in enumerate(plans, 1):
            if not isinstance(day, list) or not day:
                raise PlanInput("plans", f"第 {number} 天缺少景点。休息日或只有餐饮住宿的安排可在文字草案中保留。",
                                code="unsupported_empty_day")
            if len(day) > 2:
                raise PlanInput("plans", f"第 {number} 天提交了 {len(day)} 站，现有卡片每天支持 1 至 2 站。",
                                code="unsupported_stop_count")
            areas = set()
            for key in day:
                if not isinstance(key, str) or key not in candidates:
                    raise PlanInput("plans", f"第 {number} 天有地点不在本次有效目录中，请核对景点或已排除的地点。",
                                    code="invalid_plan_place")
                point = candidates[key]
                if key in used:
                    raise PlanInput("plans", f"第 {number} 天重复安排了{point.label}，请核对是否确实需要再到访。",
                                    code="repeated_plan_stop")
                used.add(key)
                areas.add(travel_area(point))
            if len(areas) > 1:
                labels = "、".join(candidates[key].label for key in day)
                raise PlanInput("plans", f"第 {number} 天的{labels}跨旅行区域，现有卡片无法核验同日跨城接驳。",
                                code="unsupported_day_area")
        required_text = values.get("must_visit") or (text if re.search(r"必去|一定要去|必须去", text) else "")
        required = {point.id for point in self.points.values()
                    if any(name and name in required_text for name in (point.label, *point.aliases))}
        if missing := required - used:
            labels = "、".join(self.points[key].label for key in sorted(missing))
            raise PlanInput("plans", f"草案漏了必去的{labels}，请补上或和游客确认取舍。", code="missing_required_stop")
        return plans

    def named_transport(self, key, text):
        point = self.catalog.get(key) if isinstance(key, str) else None
        return point if point and point.kind in {"station", "airport"} and any(
            name in text for name in (point.label, *point.aliases)) else None

    def booked_return(self, text, prior, form, now):
        sources = [(text, now)]
        if form and form.get("return_constraint"):
            sources.append((form["return_constraint"], now))
        sources.extend((row["content"], datetime.fromisoformat(row["created_at"]) if row.get("created_at") else now)
                       for row in reversed(prior) if row["role"] == "user")
        for source, reference in sources:
            facts = set()
            for sentence in re.split(r"[。；;！!？?\n]", source):
                if (not RETURN_WORD.search(sentence) or not BOOKED.search(sentence)
                        or re.search(r"如果|假如|万一|是否|是不是|能否|尚未|没有订|没订|未订|不要锁定", sentence)):
                    continue
                clauses = [part for part in re.split(r"[，,]", sentence)
                           if RETURN_WORD.search(part) and BOOKED.search(part)]
                for clause in clauses or (sentence,):
                    dates = date_spans(clause, now=reference)
                    times = list(RETURN_CLOCK.finditer(clause))
                    rail, air = re.search(r"高铁|火车|动车|铁路", clause), re.search(r"航班|飞机|机票", clause)
                    kinds = {"station"} if rail and not air else {"airport"} if air and not rail else {"station", "airport"}
                    places = [point for point in self.catalog.entities.values()
                              if point.kind in kinds and point.coordinates
                              and any(name in clause for name in (point.label, *point.aliases))]
                    if len(dates) != 1 or dates[0].start != dates[0].end or len(times) != 1 or len(places) != 1:
                        raise PlanInput("return_at", RETURN_QUESTION)
                    hour, colon_minute, half, point_minute = times[0].groups()
                    hour = int(hour)
                    if hour < 12 and re.search(r"下午|晚上|傍晚", clause[:times[0].start()]):
                        hour += 12
                    minute = int(colon_minute or point_minute or (30 if half else 0))
                    facts.add((places[0].id, stamp(dates[0].start.isoformat(), f"{hour:02d}:{minute:02d}")))
            if len(facts) > 1:
                raise PlanInput("return_at", RETURN_QUESTION)
            if facts:
                point, departure = facts.pop()
                return self.catalog.get(point), departure, 30
        return None

    def written_deadline(self, text, values, *, reference=None):
        for clause in re.split(r"[，。！？；\n]",text):
            if not re.search(r"必须(?:先)?到|最晚(?:要)?到|之前到|前(?:要|须|必须)到|前抵达",clause):
                continue
            clock = re.search(r"(?<!\d)([01]?\d|2[0-3])(?:[:：]([0-5]\d)|点(?:([0-5]?\d)分)?)",clause)
            if not clock:
                continue
            candidates = [e for e in self.catalog.entities.values() if e.kind in {"station","airport"}
                          and e.coordinates and any(name in clause for name in (e.label,*e.aliases))]
            if len(candidates)!=1:
                continue
            hour = int(clock[1])
            if hour < 12 and re.search(r"下午|晚上|傍晚",clause):
                hour += 12
            last_day = (date.fromisoformat(values["start_date"])+timedelta(days=values["days"]-1)).isoformat()
            dates = date_spans(clause, now=reference or self.clock())
            if len(dates) > 1 or dates and dates[0].start != dates[0].end:
                return None
            day = dates[0].start.isoformat() if dates else last_day
            return candidates[0],stamp(day,f"{hour:02d}:{int(clock[2] or clock[3] or 0):02d}"),0
        return None

    def endpoint(self, point):
        entries = [e for e in self.catalog.entities.values()
                   if e.kind == "entrance" and e.parent_id == point.id and e.coordinates]
        # Multiple entrances need an explicit location. A scenic center is only a route reference.
        if len(entries) == 1:
            return entries[0]
        if len(entries) > 1 and point.coordinates is None:
            return None
        return point if point.coordinates else None

    def coordinate_source(self, evidence, endpoint, day):
        coords = endpoint.coordinates
        key = "point-" + day + "-" + endpoint.id
        evidence[key] = dict(evidence_id=key, source_url=coords["source_url"], publisher="项目地点目录",
                             source_group_id="directory-" + endpoint.id, collected_at=self.clock().isoformat(),
                             applies_to=[day], source_kind="provider", data_mode="snapshot",
                             excerpt=endpoint.label + ("（坐标参考点，入口待核实）" if endpoint.kind != "entrance" else ""))
        return key

    async def get_leg(self, start, end, mode, day, evidence, trace, alias):
        checked = self.clock().isoformat()
        refs = [self.coordinate_source(evidence, e, day) for e in (start, end) if e]
        leg = dict(from_id=start.id if start else "start-unconfirmed",
                   to_id=end.id if end else "entrance-unconfirmed",
                   mode=mode, travel_min=None, distance_m=None, duration_s=None,
                   status="unknown", evidence_ids=list(dict.fromkeys(refs)),
                   profile="foot" if mode == "walk" else "car", coordinate_system="WGS84",
                   checked_at=checked, reason="unbound", data_mode="snapshot")
        if not start or not end or start.id == end.id or not alias:
            return leg
        started = time.monotonic()
        detail = {"name": "route", "from_id": start.id, "to_id": end.id, "status": "FAIL"}
        trace["tools"].append(detail)
        coords = [f"{e.coordinates['latitude']},{e.coordinates['longitude']}" for e in (start,end)]
        try:
            async with self.chat.limits["osm"]:
                data = await self.chat.registry.call(alias, {"profile": leg["profile"], "waypoints": coords})
            data = data.get("result", data)
            length, seconds = data.get("distance_m"), data.get("duration_s")
            if (data.get("profile") != leg["profile"] or
                    any(type(n) is not int or n <= 0 for n in (length,seconds))):
                raise MCPRegistryError("invalid_response")
        except MCPRegistryError as exc:
            detail["error"] = exc.code
            leg["reason"] = exc.code if exc.code in {"timeout", "auth_failed", "rate_limited",
                                                       "invalid_response", "quota_exhausted"} else "provider_error"
        else:
            key = "route-" + day + "-" + start.id + "-" + end.id + "-" + mode
            evidence[key] = dict(evidence_id=key, source_url=OSM_SOURCE, publisher="OpenStreetMap 路由",
                                 source_group_id=key, collected_at=checked, applies_to=[day],
                                 source_kind="provider", data_mode="live",
                                 excerpt=f"{length} 米、{seconds} 秒，路线估算。")
            leg.update(distance_m=length, duration_s=seconds, travel_min=math.ceil(seconds/60),
                       reason=None, status="estimate", data_mode="live", evidence_ids=[*leg["evidence_ids"], key])
            detail.update(status="PASS", duration_s=seconds, distance_m=length)
        finally:
            detail["elapsed_ms"] = round((time.monotonic()-started)*1000)
        return leg

    async def opening(self, owner, point, day, evidence, trace):
        if not self.chat.official_corpus or not point.authority_hosts:
            return ()
        verifier = NoticeVerifier([], None, official=self.chat.official_corpus, owner=owner, evidence_mode="offline")
        try:
            result = await verifier.verify({"subject": point.label, "claim_type": "opening", "target_date": day},
                                           f"请核对{point.label}在{day}的开放时间。")
        except (MCPRegistryError, ValueError):
            return ()
        trace["tools"].append({"name": "verify_travel_notice", "poi_id": point.id, "date": day,
                               "status": result["claim"]["status"], "mode": "local"})
        for row in result.get("evidence", ()):
            if not row.get("excerpt") or not row.get("source_url"):
                continue
            key = row["evidence_id"]
            evidence[key] = dict(evidence_id=key, source_url=row["source_url"],
                                 publisher=row.get("publisher") or point.label,
                                 source_group_id=row.get("source_group_id") or key,
                                 collected_at=row["retrieved_at"], applies_to=[day],
                                 source_kind="provider", data_mode="snapshot", excerpt=row["excerpt"][:1600])
        return (result,)

    async def planning_weather(self, owner, plans, start, trace):
        catalog = await self.chat.catalog({"open-meteo"}) if "open-meteo" in self.chat.limits else []
        provider = next((tool for tool in catalog if tool["original_name"]=="weather_forecast"),None)
        if provider is None:
            raise PlanInput("planner", "这趟暂时查不到真实预报，户外和室内怎么选还不能确定。")
        evidence = {}

        async def query(_name, args):
            async with self.chat.limits["open-meteo"]:
                result = await self.chat.registry.call(provider["alias"],args)
            return result.get("result",result)

        adapter = WeatherAdapter(self.catalog, query, self.clock, mode="live")
        window = []
        for i, day_plan in enumerate(plans):
            target = (date.fromisoformat(start)+timedelta(days=i)).isoformat()
            regions = {self.points[key].region for key in day_plan}
            for region in sorted(regions):
                point = next((e for e in self.catalog.entities.values()
                              if e.region==region and e.kind in {"poi","entrance"} and e.coordinates),None)
                found = await adapter.query(point.id,target) if point else None
                trace["tools"].append({"name":"weather_forecast","status":found.status if found else "unbound",
                                       "location":region,"date":target,"mode":"live"})
                if found is None or found.status != "success":
                    continue
                risk = found.data["rain_probability_pct"]
                for item in found.data["evidence"]:
                    evidence[item["evidence_id"]] = {k:v for k,v in item.items()
                                                     if k not in {"provider","content_hash"}}
                window.append(dict(date=target,region=region,rain_probability_pct=risk))
        return window, evidence

    def directory_fallback(self, text, days, dates, confirmed=None):
        adults = re.search(r"([1-6])\s*(?:个|位|名)?\s*成人",text)
        children = re.search(r"([1-5])\s*(?:个|位|名)?\s*\d{1,2}\s*岁(?:的)?(?:孩子|儿童)",text)
        if confirmed is None:
            if not adults or len(dates) != 1 or not 3 <= days <= 7:
                return None
            if re.search(r"亲子|孩子|儿童", text) and not children:
                return None
        else:
            text = " ".join(part for part in (confirmed.get("must_visit"), confirmed["destination"]) if part)
        locations = {}
        for key,point in self.points.items():
            labels = [name for name in location_terms(point)
                      if name and len(name)>=2 and name in text]
            if labels:
                priority = min(text.index(name) for name in labels)
                locations.setdefault(point.region,[]).append((priority,key))
        if not locations or len(locations)>days:
            return None
        ordered = sorted(locations.values(),key=lambda pool:min(row[0] for row in pool))
        groups = [[key for _,key in sorted(pool,key=lambda r:(
            self.points[r[1]].label not in text, not self.points[r[1]].core,
            not bool(self.endpoint(self.points[r[1]])),r[0]))] for pool in ordered]
        if sum(map(len,groups))<days:
            return None
        counts = [1]*len(groups)
        for _ in range(days-len(groups)):
            group = max((i for i in range(len(groups)) if counts[i]<len(groups[i])),
                        key=lambda i:len(groups[i])-counts[i])
            counts[group] += 1
        destination = "、".join(self.points[pool[0]].region for pool in groups)
        plans = [[key] for pool, count in zip(groups, counts) for key in pool[:count]]
        if confirmed is not None:
            return {**confirmed, "plans": plans}, self.points
        selected = dict(destination=destination,start_date=next(iter(dates)),days=days,
                        adults=int(adults[1]),children=int(children[1]) if children else 0, plans=plans)
        if budget := re.search(r"(全组|全团|人均)预算\s*(\d+)\s*元",text):
            selected.update(budget_fen=int(budget[2])*100,
                            budget_scope="person" if budget[1]=="人均" else "group")
        elif re.search(r"预算|只要",text):
            return None
        return selected,self.points

    def order_libo_visits(self, plans, context, trace):
        # For an unpinned two-day stay, use the verified station-to-east-gate chain on arrival day.
        # This also keeps the next day's road plan tied to the same hotel.
        if not any(word in context for word in ("小七孔", "瑶山古寨")):
            for i in range(1,len(plans)-1):
                if (plans[i:i+2] == [["yaoshan-village"],["xiaoqikong"]]
                        and travel_area(self.points[plans[i-1][0]]) != "荔波"):
                    plans[i], plans[i+1] = plans[i+1], plans[i]
                    trace["tools"].append(dict(name="order_libo_visits",status="applied",
                                               reason="prefer_verified_rail_to_east_gate",
                                               days=[i+1,i+2]))
                    break

    async def draft(self, token, owner, text, prior, form, trace, effort=None, *, proposal=None, form_sources=None,
                    return_recorded_at=None, retracted_conditions=frozenset()):
        now = self.clock()
        spans = date_spans(text, now=now) if form_sources is None else ()
        explicit_dates = {day.isoformat() for span in spans for day in (span.start, span.end)}
        duration = re.search(rf"({NUMBER})\s*(?:个)?天", duration_text(text)) if form_sources is None else None
        explicit_length = number(duration[1]) if duration else None
        if len(spans) == 1 and spans[0].start != spans[0].end:
            span = spans[0]
            range_days = (span.end - span.start).days + 1
            if explicit_length is not None and explicit_length != range_days:
                raise PlanInput("days", f"这趟按日期区间是 {range_days} 天，你想安排 {range_days} 天还是 {explicit_length} 天？")
            explicit_length = range_days
            explicit_dates = {span.start.isoformat()}
            form = {**(form or {}), "start_date": span.start.isoformat(), "days": range_days}
        if explicit_length is not None and explicit_length > 7:
            raise PlanInput("days", "这趟超过 7 天了，可以先排前 7 天，再继续排后面几天吗？")
        try:
            if proposal is None:
                selected, candidates = await self.select(text, prior, form, trace, effort)
            else:
                selected, candidates = proposal
        except PlanInput as error:
            if error.field != "planner":
                raise
            fallback = None
            if form:
                try:
                    confirmed = requirements(form, now)
                except PlanInput:
                    confirmed = None
                if confirmed:
                    fallback = self.directory_fallback(text, confirmed["days"], (), confirmed)
            if fallback is None and explicit_length:
                fallback = self.directory_fallback(text, explicit_length, explicit_dates)
            if fallback is None:
                raise
            selected, candidates = fallback
            trace["candidate_source"] = "catalog_fallback_after_unsuccessful_model"
        chosen = merge_planning_conditions(selected, form, form_sources)
        if not (form or {}).get("must_visit") or (form_sources is not None and "must_visit" not in form_sources):
            chosen.pop("must_visit", None)  # Suggested stops never become a confirmed requirement.
        if form_sources is None and form and "travelers_total" in form and "adults" not in form:
            chosen.pop("adults", None)
            chosen.pop("children", None)
        if form_sources is not None:
            start = chosen.get("start_date")
            has_date_source = form_sources.get("start_date") in {"confirmed_form", "current_message", "user_quote"}
            if not start or not has_date_source:
                raise PlanInput("start_date",
                                "还没有可核实的出发日期。可以先保留相对日草案，需要生成卡片时再确认实际日期。",
                                code="unconfirmed_plan_date")
        if form_sources is None:
            booked = self.booked_return(text, prior, form, now)
            return_constraint = chosen.get("return_constraint")
            constraints = " ".join(str(chosen[key]) for key in ("origin", "pace", "return_constraint")
                                   if chosen.get(key))
            history = " ".join(row["content"] for row in prior[-6:] if row["role"] == "user")
            context = " ".join(part for part in (text, "" if return_constraint else history, constraints) if part)
            origin_context = return_context = context
            return_reference = now
        else:
            # Use the live trip state as evidence for transport conditions in chat.
            for field in retracted_conditions:
                chosen.pop(field, None)
            source_form = {field: value for field, value in (form or {}).items() if field in form_sources}
            return_constraint = source_form.get("return_constraint")
            if return_constraint is None:
                chosen.pop("return_constraint", None)
            else:
                chosen["return_constraint"] = return_constraint
            return_context = "" if "return_constraint" in retracted_conditions else return_constraint or text
            return_reference = (datetime.fromisoformat(return_recorded_at).astimezone(BEIJING)
                                if return_constraint and return_recorded_at else now)
            booked = self.booked_return(return_context, (), None, return_reference)
            origin_context = "" if "origin" in retracted_conditions else source_form.get("origin") or text
            context = text
        preference_text = " ".join(str(chosen.get(key) or "") for key in ("origin", "pace"))
        visit_text = text if form_sources is None else ""
        if not isinstance(chosen.get("destination"), str) or not chosen["destination"].strip():
            named = {name for point in candidates.values() for name in location_terms(point)
                     if name and len(name) >= 2 and name in context}
            if named:
                chosen["destination"] = "、".join(sorted(named, key=context.index))
        if len(explicit_dates) == 1 and not (form or {}).get("start_date"):
            chosen["start_date"] = next(iter(explicit_dates))
        if explicit_length and (not form or "days" not in form):
            chosen["days"] = explicit_length
        values = requirements(chosen, now)
        schedule = self.normalize_schedule(selected, candidates, values) if "day_plans" in selected else None
        try:
            plans = self.validate_selection(selected, candidates, values, visit_text) if schedule is None else None
        except PlanInput:
            if proposal is not None:
                raise
            if re.search(r"保证.{0,8}不超预算",text):
                raise PlanInput("planner","这趟的住宿或门票等费用还没查全，我不能保证不超预算。"
                                "我可以先按你的预算排草稿，等价格核实后再算总额。") from None
            fallback = self.directory_fallback(text, values["days"], explicit_dates, values)
            if fallback is None:
                raise
            alternative, candidates = fallback
            plans = self.validate_selection(alternative, candidates, values, visit_text)
            trace["candidate_source"] = "catalog_fallback_after_unsuccessful_model"
        excluded = excluded_places(form)
        if plans is not None and any(excluded_point(candidates[key], excluded) for day in plans for key in day):
            raise PlanInput("planner", "这组安排包含你已排除的地方，需要换一组景点。")
        # Regional defaults only apply to the explicitly labelled catalog fallback.
        fallback = trace.get("candidate_source") == "catalog_fallback_after_unsuccessful_model"
        if fallback and plans is not None:
            self.order_libo_visits(plans, context, trace)
        weather, weather_evidence = ([], {})
        origin = self.named_transport(selected.get("origin_id"), origin_context)
        returning = self.named_transport(selected.get("return_id"), return_context)
        arrangement = None
        hard_return = booked
        raw_return = selected.get("return_at")
        deadline = re.search(r"必须(?:先)?到|最晚(?:要)?到|之前到|前(?:要|须|必须)到|前抵达", return_context)
        if booked:
            station, departure, _ = booked
            arrangement = {"kind": "rail" if station.kind == "station" else "flight",
                           "fields": {"purpose": "return", "departure_at": departure, "from_label": station.label}}
        elif deadline:
            hard_return = self.written_deadline(return_context, values, reference=return_reference)
            if hard_return is None and returning and isinstance(raw_return, str):
                try:
                    depart = datetime.fromisoformat(raw_return)
                except ValueError:
                    depart = None
                if depart and depart.utcoffset() is not None:
                    hard_return = (returning, depart.astimezone(BEIJING).isoformat(), 0)
        if deadline and hard_return is None:
            raise PlanInput("return_at", "这趟最晚要几点到哪一站？我需要先把返程时间留出来。")
        if budget := ACTIVE_BUDGET.get():
            budget.admit(profile="planner", reason="validated_itinerary")
        if plans is not None and proposal is None and re.search(r"天气|下雨|降雨|雨天", text) and re.search(r"室内|户外|户外活动", text):
            weather, weather_evidence = await self.planning_weather(owner, plans, values["start_date"], trace)
        provenance = {}
        if form_sources is not None:
            for field in values:
                source = form_sources.get(field)
                if source == "confirmed_form":
                    confirmation = "user_confirmed"
                elif source in {"current_message", "user_quote"} or field == "start_date":
                    source = source or "user_quote"
                    confirmation = "stated"
                elif field in (form or {}) and selected.get(field) is None:
                    source, confirmation = "legacy_cached", "unconfirmed"
                else:
                    source, confirmation = "planner_proposal", "suggested"
                provenance[field] = Provenance(source, field, now.isoformat(), confirmation)
        draft = await run_in_threadpool(self.application.preview_trip, token, values,
                                        arrangements=(arrangement,) if arrangement else (),
                                        confirm_arrangements=arrangement is not None, planning_mode=True,
                                        input_provenance=provenance)
        if draft.next_question:
            await run_in_threadpool(self.application.discard_draft, token, draft.draft_id)
            raise PlanInput(draft.missing_fields[0], draft.next_question)
        try:
            packet = await self.build(draft, plans, owner, origin, hard_return, trace, text + " " + preference_text,
                                      weather, weather_evidence, schedule=schedule)
            if schedule is not None and packet["result"]["feasibility"] == "conflict":
                report = packet["result"]["validation_report"]
                issues = [row for row in report["rule_results"] if row["status"] == "fail"]
                raise PlanInput("plans", " ".join(dict.fromkeys(row["suggested_action"] for row in issues)),
                                code="plan_conflict", issues=issues, missing=report["missing_evidence"])
            await run_in_threadpool(self.application.attach_timeline, token, draft.draft_id, packet,
                                    fixture_mode=False, planning=trace.pop("planning"))
        except BaseException:
            await run_in_threadpool(self.application.discard_draft, token, draft.draft_id)
            raise
        return await run_in_threadpool(self.application.get_draft, token, draft.draft_id)

    async def schedule_leg(self, start, end, mode, day, evidence, trace, alias):
        key = (start.id if start else None, end.id if end else None, mode, day)
        if key not in self.schedule_routes:
            leg = await self.get_leg(start, end, mode, day, evidence, trace, alias)
            self.schedule_routes[key] = deepcopy(leg), {ref: evidence[ref] for ref in leg["evidence_ids"]}
            return leg
        leg, sources = self.schedule_routes[key]
        evidence.update(sources)
        return deepcopy(leg)

    async def build_schedule_days(self, draft, schedule, owner, origin, trace, evidence, alias,
                                  claim_packets, map_points, cost_lines):
        """Build the same timeline cards from typed activities without shifting any planned clock."""
        days = []
        required = draft.fields.get("must_visit", "")
        for index, item in enumerate(schedule):
            day = item["date"]
            card = {key: item[key] for key in ("date", "day_id", "window", "lodging_plan") if key in item}
            card.update(stops=[], time_blocks=[], next_stop_id=None)
            previous = origin if index == 0 else None
            visits = {i: (key, start, end, mode) for i, key, start, end, mode in item["visits"]}
            blocks = {i: (row, mode) for i, row, mode in item["blocks"]}
            for order in range(len(visits) + len(blocks)):
                if order in blocks:
                    block, mode = blocks[order]
                    block = dict(block)
                    endpoint = self.endpoints.get(block["location_ref"])
                    if endpoint and (not previous or previous.id != endpoint.id):
                        block["incoming_leg"] = await self.schedule_leg(previous, endpoint, mode, day, evidence, trace, alias)
                    card["time_blocks"].append(block)
                    if block["kind"] == "meal":
                        cost_lines.append(self.unknown_cost(block["block_id"] + "-meal", "meal"))
                else:
                    key, start, end, mode = visits[order]
                    point = self.points[key]
                    endpoint = self.endpoint(point)
                    leg = await self.schedule_leg(previous, endpoint, mode, day, evidence, trace, alias)
                    entrance = endpoint.id if endpoint else f"unverified-{key}"
                    leg["to_id"] = entrance
                    stop_id = f"{item['day_id']}-stop-{len(card['stops']) + 1}"
                    lines = [self.unknown_cost(stop_id + "-ticket", "ticket")]
                    cost_lines.extend(lines)
                    cache_key = (key, day)
                    if cache_key in self.schedule_openings:
                        packets, sources = self.schedule_openings[cache_key]
                        evidence.update(sources)
                    else:
                        before = set(evidence)
                        packets = await self.opening(owner, point, day, evidence, trace)
                        self.schedule_openings[cache_key] = packets, {ref: evidence[ref] for ref in evidence.keys() - before}
                    claim_packets.extend(packets)
                    opening, refs = EvidenceIndex(packets, self.clock().isoformat(), "live").fact("opening", entrance, day)
                    status = {"pass": "confirmed", "fail": "closed", "pending": "unconfirmed"}[opening_status(opening)]
                    card["stops"].append(dict(
                        stop_id=stop_id, poi_id=key, entrance_id=entrance, label=point.label,
                        plan_role="primary", completed=False, required=any(
                            label and label in required for label in (point.label, *point.aliases)),
                        suggested_start_local=start, suggested_end_local=end, arrival_local=None, departure_local=None,
                        next_stop_id=None, incoming_leg=leg, opening={"status": status, "applies_to": day},
                        cost=self.stop_cost(lines), evidence_ids=list(dict.fromkeys([*leg["evidence_ids"], *refs]))))
                for location in (previous, endpoint):
                    if location:
                        map_points[location.id] = dict(id=location.id, label=location.label,
                                                      latitude=location.coordinates["latitude"],
                                                      longitude=location.coordinates["longitude"])
                previous = endpoint
            if item.get("lodging_plan") is not None:
                cost_lines.append(self.unknown_cost(item["day_id"] + "-hotel", "hotel"))
            days.append(card)
        return days

    async def build(self, draft, plans, owner, origin, returning, trace, text, weather, weather_evidence, *, schedule=None):
        now = self.clock().isoformat()
        # A draft proposes stops and transfers. Live lodging and rail choices
        # require separate visitor-confirmed structured requests.
        catalog = await self.chat.catalog({"osm"} & self.chat.limits.keys())
        alias = next((row["alias"] for row in catalog if row["original_name"] == "route"), None)
        evidence, claim_packets, days, map_points = dict(weather_evidence), [], [], {}
        cost_lines = []
        logistics = DailyLogistics(self, owner, draft, catalog, evidence, trace, text)
        if schedule is not None:
            days = await self.build_schedule_days(draft, schedule, owner, origin, trace, evidence, alias,
                                                  claim_packets, map_points, cost_lines)
        areas = [travel_area(self.points[plan[0]]) for plan in plans or ()]
        lodging = None
        start_date = date.fromisoformat(draft.fields["start_date"])
        slow = bool(re.search(r"少走|轻松|老人|爸妈|慢一点|慢节奏", text))
        first_day_same_origin = bool(origin and re.search(r"每天|都从|往返", text))
        for i, plan in enumerate(plans or ()):
            day = (start_date + timedelta(days=i)).isoformat()
            window = {"starts_at":stamp(day,"09:00"),"ends_at":stamp(day,"19:00")}
            starts = datetime.fromisoformat(window["starts_at"])
            previous = origin if i == 0 or first_day_same_origin else None
            stops = []
            day_card = {"date":day,"day_id":f"day-{i+1}","window":window,"stops":stops,"next_stop_id":None}
            if i and areas[i-1] != areas[i]:
                day_card["travel_between_days"] = await logistics.transfer(
                    areas[i-1],areas[i],self.points[plan[0]],day,starts,
                    datetime.fromisoformat(window["ends_at"]),alias,lodging)
                rail = next((part for part in day_card["travel_between_days"]["segments"]
                             if part["kind"]=="rail" and part.get("train")),None)
                cost_lines.append(logistics.money(f"day-{i+1}-rail","transport",
                    rail["train"].get("reference_fen") if rail else None, rail["evidence_ids"] if rail else []))
                previous = None
            if i == 0 or areas[i-1] != areas[i]:
                lodging = None
                nights = 0
                for j in range(i,len(plans)-1):
                    if areas[j]!=areas[i]:
                        break
                    nights += 1
                if nights:
                    switch = i+nights < len(plans) and areas[i+nights]!=areas[i]
                    next_point = self.endpoint(self.points[plans[i+1][0]])
                    station = logistics.station(areas[i]) if switch else None
                    target = station.id if station else next_point.id if next_point else None
                    lodging = await logistics.lodging(areas[i],day,nights,target)
                    cost_lines.append(logistics.money(f"day-{i+1}-hotel","hotel",
                        lodging.get("stay_total_fen") if lodging and lodging["currency"]=="CNY" else None,
                        lodging["evidence_ids"] if lodging else []))
            if lodging and i < len(plans)-1:
                day_card["lodging"] = lodging
            morning = None
            if (lodging and lodging["check_in"] < day and not previous and not day_card.get("travel_between_days")
                    and plan[0] == "yaoshan-village"):
                morning = await logistics.libo_hotel_transfer(
                    lodging, datetime.fromisoformat(stamp(day,"09:15")),to_hotel=False)
                day_card["local_transfers"] = [morning]
            meal = await logistics.meal(self.points[plan[0]],day)
            if meal:
                day_card["meal"] = meal
            cost_lines.append(self.unknown_cost(f"day-{i+1}-meal","meal"))
            for index,key in enumerate(plan):
                point = self.points[key]
                end = self.endpoint(point)
                mode = "car" if slow or previous is None or previous.region != point.region else "walk"
                leg = await self.get_leg(previous, end, mode, day, evidence, trace, alias)
                stop_id = f"day-{i+1}-stop-{index+1}"
                entry_id = end.id if end else f"unverified-{point.id}"
                leg["to_id"] = entry_id
                morning_route = (morning["taxi"] or morning["bus"]) if morning and index == 0 else None
                if morning_route:
                    entry_id = "yaoshan-visitor-center"
                    leg.update(from_id=str(lodging["id"]),to_id=entry_id,mode=morning_route["mode"],
                               travel_min=morning_route["minutes"],distance_m=morning_route.get("distance_m"),
                               duration_s=morning_route.get("duration_s"),evidence_ids=morning_route["evidence_ids"],
                               status="estimate",data_mode="live",reason=None)
                    leg.pop("coordinate_system",None)
                    leg.pop("profile",None)
                if stops and previous is None:
                    leg["from_id"] = stops[-1]["entrance_id"]
                reference = leg["travel_min"]
                slot = datetime.fromisoformat(stamp(day,"10:00" if index == 0 else "14:00"))
                arrive = max(slot, starts + timedelta(minutes=reference)) if reference is not None else slot
                if morning_route:
                    depart = datetime.fromisoformat(morning["depart_at"])
                    arrive = max(slot,depart + timedelta(minutes=reference + 10))
                leave = arrive + timedelta(minutes=75 if slow else 100)
                amounts = await logistics.ticket(stop_id,point,day) or [self.unknown_cost(f"{stop_id}-ticket","ticket")]
                cost_lines.extend(amounts)
                transfer = day_card.get("travel_between_days")
                if transfer and index == 0 and transfer.get("entrance_id"):
                    entry_id = leg["to_id"] = transfer["entrance_id"]
                if transfer and index==0 and transfer["earliest_arrival"]:
                    arrive = max(arrive,datetime.fromisoformat(transfer["earliest_arrival"]))
                    leave = arrive + timedelta(minutes=75 if slow else 100)
                direct_cross_city = index > 0 and travel_area(self.points[plan[index-1]]) != travel_area(point)
                connected = not transfer or transfer["earliest_arrival"] is not None
                planned = connected and not direct_cross_city and (not stops or stops[-1]["plan_role"] == "primary")
                has_leg = reference is not None or (index == 0 and transfer and transfer["earliest_arrival"])
                timed = planned and has_leg and (not stops or stops[-1]["departure_local"] is not None)
                if direct_cross_city:
                    leg.update(status="unknown",travel_min=None,duration_s=None,distance_m=None,reason="unbound")
                elif transfer and index == 0 and transfer["earliest_arrival"]:
                    leg.update(mode="rail",status="estimate",from_id="previous-stay",
                               travel_min=math.ceil((datetime.fromisoformat(transfer["earliest_arrival"])
                                                     -datetime.fromisoformat(window["starts_at"])).total_seconds()/60),
                               reason=None,evidence_ids=transfer["evidence_ids"])
                    leg.pop("profile",None)
                packets = await self.opening(owner, point, day, evidence, trace)
                claim_packets.extend(packets)
                # A city/scenic reference point does not establish a specific entrance.
                opening_ref = end.id if end and end.kind == "entrance" else entry_id
                opening, refs = EvidenceIndex(packets,now,"live").fact("opening",opening_ref,day)
                status = {"pass":"confirmed","fail":"closed","pending":"unconfirmed"}[opening_status(opening)]
                if entry_id == "xiaoqikong-east-gate" and status != "closed":
                    guidance = logistics.park_guidance(day,arrive if timed else None)
                    if guidance:
                        day_card["park_guidance"] = guidance
                        refs.extend(guidance["evidence_ids"])
                    if lodging and len(plan) == 1 and timed:
                        exit_at = max(leave,arrive + timedelta(hours=3))
                        if exit_at + timedelta(hours=1) <= datetime.fromisoformat(window["ends_at"]):
                            leave = exit_at
                            evening = await logistics.libo_hotel_transfer(lodging,leave,to_hotel=True)
                            day_card.setdefault("local_transfers",[]).append(evening)
                stops.append(dict(stop_id=stop_id, poi_id=point.id, entrance_id=entry_id, label=point.label,
                                  plan_role="primary" if planned else "alternative", completed=False,
                                  **({"suggested_start_local":slot.isoformat(), "suggested_end_local":(slot + timedelta(minutes=75 if slow else 100)).isoformat()} if not timed else {}),
                                  required=bool(point.label in text and re.search(r"必去|一定要去|必须去",text)),
                                  arrival_local=arrive.isoformat() if timed else None,
                                  departure_local=leave.isoformat() if timed else None, next_stop_id=None, incoming_leg=leg,
                                  opening={"status":status,"applies_to":day},
                                  cost=self.stop_cost(amounts),
                                  evidence_ids=list(dict.fromkeys([*leg["evidence_ids"],*refs]))))
                for e in (previous,end):
                    if e:
                        map_points[e.id] = dict(id=e.id,label=e.label,latitude=e.coordinates["latitude"],
                                                longitude=e.coordinates["longitude"])
                previous, starts = end, leave
            days.append(day_card)
        cost_lines.append(self.unknown_cost("trip-local-transport","transport"))
        locked = [dict(stable_id=x.stable_id,kind=x.kind,fields=x.fields,lock_revision=x.lock_revision)
                  for x in draft.locked_items]
        lock_cards = [dict(lock_id=x["stable_id"],kind=x["kind"],locked=True,
                           departure_at=x["fields"]["departure_at"],confirmation="user_confirmed",
                           lock_revision=x["lock_revision"]) for x in locked]
        return_input = None
        if returning:
            point, deadline, buffer = returning
            origin_id, leave_at = planned_return_origin(days[-1])
            if schedule is not None:
                leg = await self.schedule_leg(self.endpoints.get(origin_id), point, "car",
                                              days[-1]["date"], evidence, trace, alias)
            else:
                leg = await self.get_leg(previous, point, "car", days[-1]["date"], evidence, trace, alias)
            leg["from_id"] = origin_id
            map_points[point.id] = dict(id=point.id,label=point.label,latitude=point.coordinates["latitude"],
                                        longitude=point.coordinates["longitude"])
            return_input = dict(leg,leave_at=leave_at,
                                departure_at=deadline,buffer_min=buffer,
                                buffer_source="草稿预留 30 分钟，请核对站方要求" if buffer else "用户的到站截止时间")
        packet = dict(schema_version="1.0", trace_id=uuid4().hex, generated_at=now,timezone="Asia/Shanghai",
                      run_status="partial",persistence="none",evidence=list(evidence.values()),
                      result=dict(kind="itinerary",data_mode="live" if any(t.get("status")=="PASS" for t in trace["tools"]) else "snapshot",
                                  draft_id=draft.draft_id,save_status="draft",feasibility="needs_verification",
                                  party={key: draft.fields[key] for key in ("adults", "children", "travelers_total", "child_ages") if key in draft.fields},
                                  days=days, locked_items=lock_cards,pending=[],map_points=list(map_points.values()),
                                  budget=dict(scope="group",cap_fen=draft.fields.get("group_cap_fen"),known_lower_fen=0,
                                              total_fen=None,missing_costs=[],items=cost_lines,
                                              included_categories=[k for k in CATEGORIES if any(c["category"]==k for c in cost_lines)],
                                              excluded_locked_return=True)))
        self.check(packet, claim_packets, locked, return_input, logistics.verified_costs)
        trace["planning"] = dict(return_input=return_input, claim_packets=claim_packets, slow=slow, weather=weather, verified_costs=logistics.verified_costs)
        return validate_reply(packet, fixture_mode=False)

    @staticmethod
    def stop_cost(lines):
        missing = [row["item_id"] for row in lines if row["subtotal_fen"] is None]
        return {"status":"unknown" if missing else "known", "currency":"CNY",
                "total_fen":None if missing else sum(row["subtotal_fen"] for row in lines),
                "items":lines, "missing_costs":missing}

    @staticmethod
    def unknown_cost(key,category):
        row = cost_line(dict(item_id=key, category=category, unit="group", quantity=1,unit_fen=None,
                             currency="CNY",mandatory=True,evidence_ids=[]),
                        traveler_group="group",data_mode="snapshot")
        row.pop("data_mode")
        row["missing_reason"] = "暂无这项费用的可靠报价"
        return row

    @staticmethod
    def check(packet, claims, locked, returning, verified_costs=()):
        result = packet["result"]
        inputs = [entry for day in result["days"] for entry in planned_day_rule_inputs(day)]
        if returning:
            returning = dict(returning, leave_at=planned_return_origin(result["days"][-1])[1])
        report = validate_itinerary(dict(stops=inputs,data_mode=result["data_mode"],checked_at=packet["generated_at"],
                                         locked_items=locked,return_leg=returning,cost_lines=result["budget"]["items"],
                                         validated_provider_costs=verified_costs,
                                         budget={"original_budget_fen":result["budget"]["cap_fen"],
                                                 "original_budget_scope":"group"}), claims, locked, POLICY_VERSION)
        if returning and locked:
            result["return_leg"] = {key: value for key, value in returning.items()
                                    if key not in {"departure_at", "buffer_source"}}
            result["return_leg"]["arrival_at"] = report["time_details"].get("_return", {}).get("arrival_at")
        result["validation_report"] = report
        result["feasibility"] = report["feasibility"]
        summary = report["cost_summary"]
        for key in ("cap_fen","items","known_lower_fen","total_fen","missing_costs","budget_status"):
            result["budget"][key] = summary[key]
        result["pending"] = list(dict.fromkeys(row["suggested_action"] for row in report["rule_results"]
                                               if row["status"] in {"fail","pending"}))
        return result


def visitor_text(timeline, *, slow=False):
    plan = timeline["result"]
    lines = (["以下是每日建议时段，交通、价格与营业以已核实回执为准。"]
             if any("time_blocks" in day for day in plan["days"]) else
             ["考虑到想少走路，每天最多排两站，给路上和休息留点时间。" if slow else
              "这版每天排一到两站，下面的时间是建议。"])
    party = plan.get("party", {})
    if party.get("adults"):
        description = f"{party['adults']}位成人"
        if party.get("children"):
            description += f"、{party['children']}位儿童"
        lines.append(f"草稿按{description}安排。")
    elif party.get("travelers_total"):
        lines.append(f"草稿按{party['travelers_total']}位同行者安排。")
    for i, day in enumerate(plan["days"], 1):
        visits, untimed = [], []
        for stop in day["stops"]:
            leg = stop["incoming_leg"]
            ride = leg["travel_min"]
            mode_name = {"walk":"步行","car":"驾车","rail":"换乘","taxi":"打车","bus":"公交"}.get(leg["mode"],"路上")
            route = "" if ride is None or leg["mode"] == "rail" else f"（{mode_name}估计约 {ride} 分钟）"
            when = stop["arrival_local"]
            if when:
                visits.append(f"{'约 ' if leg['mode']=='rail' else ''}{when[11:16]} 去{stop['label']}{route}")
            elif stop.get("suggested_start_local"):
                visits.append(f"建议 {stop['suggested_start_local'][11:16]} 游览{stop['label']}（到达时间待核实）")
            else:
                untimed.append(stop["label"])
        if untimed:
            visits.append("抵达后可选" + "、".join(untimed) + "（到达时间待核实）")
        lines.append(f"第 {i} 天（{day['date']}）：" + "；".join(visits) + "。")
        for stop in day["stops"]:
            for item in stop.get("cost", {}).get("items", []):
                if item["unit"] != "person" or item["unit_fen"] is None:
                    continue
                who = {"adults":"成人", "children":"儿童", "all":"同行人"}.get(item["traveler_group"], "同行人")
                what = "门票" if item["category"] == "ticket" else "景区交通"
                lines.append(f"  {stop['label']}{who}{what}：{item['unit_fen']/100:g} 元/人 × {item['quantity']} 人，"
                             f"小计 {item['subtotal_fen']/100:g} 元。")
        if travel := day.get("travel_between_days"):
            pieces = []
            taxi_instructions = None
            for segment in travel["segments"]:
                pair = f"{segment['from_label']} → {segment['to_label']}"
                if train := segment.get("train"):
                    pieces.append(f"{pair} {train['number']} {train['depart_at'][11:16]}–{train['arrive_at'][11:16]}")
                elif segment.get("mode") == "taxi":
                    price = segment.get("price_fen")
                    fare = f"整车参考 {price/100:g} 元" if price is not None else "高德暂未返回车费"
                    taxi_instructions = (f"  到站后打车：从{segment['from_label']}出来，按站内指引到上车区，"
                                         f"目的地选「{segment['to_label']}」。高德估计车程约 {segment['minutes']} 分钟，"
                                         f"{fare}，以叫车时显示为准。给出站、等车和走到东门合计留 "
                                         f"{segment['buffer_min']} 分钟。当日直通车待核实。")
                elif segment.get("minutes") is not None:
                    pieces.append(f"{pair} 约 {segment['minutes']} 分钟（驾车估时）")
                else:
                    pieces.append(f"{pair} 待查" + (f"（{segment['note']}）" if segment.get("note") else ""))
            gap = f"{travel['from_area']} → {travel['to_area']}，{travel.get('reason','接驳待查')}"
            lines.append("  交通：" + ("；".join(pieces) if pieces else gap) + "。")
            if target := travel.get("station_target_at"):
                first_leg = travel["segments"][0]
                if first_leg["minutes"] is None:
                    lines.append(f"  建议 {target[11:16]} 前到{first_leg['to_label']}。"
                                 "订好酒店后查酒店到车站的时间，倒推几点出门。")
                else:
                    leave = datetime.fromisoformat(target) - timedelta(minutes=first_leg["minutes"])
                    lines.append(f"  建议 {leave:%H:%M} 左右从酒店出发，{target[11:16]} 前到{first_leg['to_label']}。")
            if taxi_instructions:
                lines.append(taxi_instructions)
                if not travel["earliest_arrival"] and (eta := travel["segments"][-1].get("arrival_if_on_train")):
                    lines.append(f"  如果坐上这趟车，预计 {eta[11:16]} 左右到小七孔东门。")
        for block in day.get("time_blocks", ()):
            kind = "休息" if block["kind"] == "rest" else "用餐"
            lines.append(f"  {block['starts_at'][11:16]}–{block['ends_at'][11:16]} {kind}。")
        if stay := day.get("lodging_plan"):
            area = stay["area_hint"] or "具体位置待定"
            lines.append("  住宿意向：" + ("与前一晚连住，" if stay["same_as_previous"] else "") + area + "。")
        if guidance := day.get("park_guidance"):
            slot = guidance["suggested_slot"]
            choice = f"按到东门的时间，可先看 {slot} 这一档。" if slot else ""
            party = plan.get("party", {})
            travelers = "、".join(f"{party[key]}位{label}" for key, label in
                                 (("adults", "成人"), ("children", "儿童")) if party.get(key)) or (
                                     f"{party['travelers_total']}位同行者" if party.get("travelers_total") else "实际同行人")
            visit = date.fromisoformat(day["date"])
            lines.append(f"  小七孔预约：打开微信小程序「{guidance['ticket_channel']}」，选 {visit.month} 月 {visit.day} 日，"
                         f"给{travelers}分别核对票种并填实名信息。{choice}"
                         "管理处公布的常规时间是 08:00 开始入园、16:00 停售、16:30 停止入园。"
                         f"当天有没有临时调整、该档还有没有票，请看小程序或打 {guidance['service_phone']} 核实。")
        for transfer in day.get("local_transfers",()):
            at = transfer["depart_at"][11:16]
            if transfer["purpose"] == "to_hotel":
                lines.append(f"  下午留在东门一带游玩，建议 {at} 左右回到东门停车场，再回酒店。")
            else:
                lines.append(f"  建议 {at} 左右从酒店出发。")
            bus, taxi = transfer["bus"], transfer["taxi"]
            if bus:
                fare = f"，参考 {bus['fare_fen']/100:g} 元/人" if bus.get("fare_fen") else ""
                direction = bus["direction"].rsplit("--",1)[-1].rstrip(")") if "--" in bus["direction"] else bus["alight"]
                lines.append(f"  公交：从「{bus['board']}」坐{bus['line']}（往{direction}），"
                             f"到「{bus['alight']}」下车再走到{transfer['to_label']}。"
                             f"高德估计全程约 {bus['minutes']} 分钟，含步行约 {bus['walk_m']} 米{fare}。"
                             "当天几点发车，请到站看。")
            if taxi:
                price = taxi["price_fen"]
                fare = f"，整车参考 {price/100:g} 元" if price is not None else "，车费以叫车页面为准"
                lead = "等不到公交就打车" if bus else "这段没查到合适的公交，建议打车"
                lines.append(f"  {lead}。上车选「{taxi['from_label']}」，下车选「{taxi['to_label']}」。"
                             f"高德估计车程约 {taxi['minutes']} 分钟{fare}。")
            if not (bus or taxi):
                lines.append(f"  {transfer['from_label']}到{transfer['to_label']}暂未查到可用路线或报价。")
        if hotel := day.get("lodging"):
            if hotel["check_in"] == day["date"]:
                price = hotel.get("nightly_reference_fen")
                currency = "元" if hotel["currency"]=="CNY" else hotel["currency"]
                quoted = f"，每晚参考 {price/100:g} {currency}" if price is not None else ""
                lines.append(f"  住宿候选：{hotel['label']}，连住 {hotel['nights']} 晚{quoted}。"
                             + ("入住总价、库存待确认。" if hotel["stay_total_fen"] is None else "库存待确认。"))
            else:
                lines.append(f"  住宿：可继续住{hotel['label']}，少换一次酒店。")
        elif i < len(plan["days"]):
            if "adults" not in party and party.get("travelers_total"):
                lines.append("  住宿可以等确认成人和儿童的人数构成后，再按实际入住条件查价。")
            else:
                lines.append("  住宿：这晚还没查到合适的房型。")
        if meal := day.get("meal"):
            price = meal.get("price_per_person_fen")
            quoted = f"，平台人均约 {price/100:g} 元" if price is not None else ""
            lines.append(f"  吃饭候选：{meal['label']}{quoted}。当天营业待确认。")
    if plan["feasibility"] == "conflict":
        messages = [r["suggested_action"] for r in plan["validation_report"]["rule_results"] if r["status"]=="fail"]
        lines.append("这版有冲突，先别保存。" + messages[0])
    else:
        cap = plan["budget"]["cap_fen"]
        lower = plan["budget"]["known_lower_fen"]
        if lower:
            lines.append(f"已查到的费用分项合计 {lower/100:g} 元，尚未查全，不能当作全程总价。")
        lines.append("总花费待核实。" if cap is None else
                     f"全团预算 {cap/100:g} 元，目前还不能保证不超预算。")
        if plan["pending"]:
            lines.append("出发前请核对景点开放、预约和未查到的接驳。你可以先改时间，再确认保存。")
    return "\n".join(lines)


def plan_reply(run_id, draft, trace):
    timeline = draft.timeline
    state = "partial" if timeline["result"]["feasibility"] != "verified" else "completed"
    result = reply(run_id,state,visitor_text(timeline, slow=draft.planning.get("slow",False)),"itinerary",trace,
                   timeline["result"]["pending"],[e["evidence_id"] for e in timeline["evidence"]])
    result["result"].update(draft_id=draft.draft_id,timeline=timeline)
    if trace.get("candidate_source") == "catalog_fallback_after_unsuccessful_model":
        result["assistant_text"] += "\n这版先用目录排了每天的候选点，跨城交通还要逐段核实。"
    if weather := draft.planning.get("weather"):
        result["result"]["weather"] = weather
        weather_text = "；".join(f"{w['date']} {w['region']}降雨概率 {w['rain_probability_pct']}%" for w in weather)
        result["assistant_text"] += "\n按这次预报：" + weather_text + "。临出发再看一次天气。"
    if return_input := draft.planning.get("return_input"):
        deadline = return_input["departure_at"]
        result["result"]["return_deadline"] = deadline
        report = timeline["result"]["validation_report"]
        target = public_catalog().get(return_input["to_id"])
        label = target.label if target else "返程站点"
        check = next((r for r in report["rule_results"] if r["reason_code"] == "LOCKED_RETURN_TIME_CONFLICT"), None)
        arrival = report["time_details"].get("_return", {}).get("arrival_at")
        if check:
            verdict = "现有安排与返程时间冲突，请提前离开或减少最后一天的景点。"
        elif arrival and any(r["reason_code"] == "RETURN_BUFFER_MET" for r in report["rule_results"]):
            verdict = f"按已查路段预计 {arrival[11:16]} 抵达。"
        else:
            verdict = "末站离开时间或到站路段尚待核实，目前无法确认能按时到站。"
        result["assistant_text"] += f"\n返程约束：{deadline[:10]} {deadline[11:16]}，{label}。{verdict}"
    return result



def edit_time(application, save_lock, token, owner, draft_id, body):
    from travel_state_app import Conflict

    with save_lock:
        with application.repository.connection() as db:
            if db.execute("SELECT 1 FROM save_keys WHERE owner_id=? AND draft_id=?",
                          (owner, draft_id)).fetchone():
                raise Conflict("这份草稿已经保存，请在原行程里发起修改预览")
        draft = application.get_draft(token,draft_id)
        if not draft.timeline or draft.planning is None:
            raise ValueError("这份草稿没有可编辑的动态时间轴")
        timeline = deepcopy(draft.timeline)
        for day in timeline["result"]["days"]:
            for stop in day["stops"]:
                if stop["stop_id"] != body["stop_id"]:
                    continue
                if stop.get("locked"):
                    raise Conflict("该站已锁定")
                arrival = stamp(day["date"],body["arrival"])
                departure = stamp(day["date"],body["departure"])
                if departure <= arrival:
                    raise ValueError("离开时间须晚于到达时间")
                index = day["stops"].index(stop)
                suggested = stop["arrival_local"] is None and bool(stop.get("suggested_start_local"))
                before = day["stops"][index-1] if index else {}
                after = day["stops"][index+1] if index+1 < len(day["stops"]) else {}
                previous_end = before.get("departure_local") or before.get("suggested_end_local")
                next_start = after.get("arrival_local") or after.get("suggested_start_local")
                if ((not suggested and stop["arrival_local"] is None)
                        or (previous_end and arrival < previous_end) or (next_start and departure > next_start)):
                    raise ValueError("新时间与前后站重叠")
                if index == 0 and day.get("park_guidance"):
                    day["park_guidance"]["suggested_slot"] = xiaoqikong_slot(arrival[11:16])
                for transfer in day.get("local_transfers",()):
                    if transfer["purpose"] == "to_hotel" and index == len(day["stops"])-1 and departure != transfer["depart_at"]:
                        transfer.update(depart_at=departure,bus=None)
                    if transfer["purpose"] == "from_hotel" and index == 0 and (route := transfer["taxi"] or transfer["bus"]):
                        earliest = datetime.fromisoformat(transfer["depart_at"]) + timedelta(minutes=route["minutes"]+10)
                        if datetime.fromisoformat(arrival) < earliest:
                            raise ValueError(f"按酒店出发时间预计最早 {earliest:%H:%M} 到景区")
                if suggested:
                    stop.update(suggested_start_local=arrival, suggested_end_local=departure)
                else:
                    stop.update(arrival_local=arrival,departure_local=departure)
                locked = [dict(stable_id=x.stable_id,kind=x.kind,fields=x.fields,lock_revision=x.lock_revision)
                          for x in draft.locked_items]
                TripPlanner.check(timeline,draft.planning["claim_packets"],locked,draft.planning["return_input"],draft.planning.get("verified_costs",()))
                packet = application.attach_timeline(token,draft_id,timeline,fixture_mode=False,
                                                     clone=True,supersede=True)
                return application.get_draft(token,packet["result"]["draft_id"])
        raise ValueError("没有找到这个行程站点")



async def replace_stop(chat, application, save_lock, token, owner, draft_id, body):
    planner = TripPlanner(chat,application)
    draft = await run_in_threadpool(application.get_draft,token,draft_id)
    if not draft.timeline or draft.planning is None:
        raise ValueError("这份草稿没有可编辑的动态时间轴")
    packet = deepcopy(draft.timeline)
    altered = deepcopy(draft.planning)
    result = packet["result"]
    point = planner.points.get(body["poi_id"])
    if point is None:
        raise ValueError("请选择一个目录中已有的景点")
    days = result["days"]
    matches = [(d,i) for d in days for i,item in enumerate(d["stops"]) if item["stop_id"]==body["stop_id"]]
    if len(matches) != 1:
        raise ValueError("没有找到这个行程站点")
    day,index = matches[0]
    stop = day["stops"][index]
    if stop.get("locked") or stop.get("required"):
        raise ValueError("这站已锁定或标为必去")
    if any(row["poi_id"]==point.id and row is not stop for d in days for row in d["stops"]):
        raise ValueError("这个景点已经在行程里了")
    if day.get("time_blocks"):
        start = stop["arrival_local"] or stop.get("suggested_start_local")
        end = stop["departure_local"] or stop.get("suggested_end_local")
        preceding_end = None if not index else (day["stops"][index-1]["departure_local"]
                                                or day["stops"][index-1].get("suggested_end_local"))
        following_start = None if index+1 == len(day["stops"]) else (
            day["stops"][index+1]["arrival_local"] or day["stops"][index+1].get("suggested_start_local"))
        if start and end and any((preceding_end is None or block["starts_at"] >= preceding_end) and
               (following_start is None or block["ends_at"] <= following_start)
               and (block["ends_at"] <= start or block["starts_at"] >= end) and block.get("location_ref")
               for block in day["time_blocks"]):
            raise ValueError("这一站与已定位的餐饮或休息相邻，请用行程修改预览重新核对接驳。")
    original = planner.points[stop["poi_id"]]
    if travel_area(original) != travel_area(point):
        raise ValueError("请先选同一地区的景点，跨城需要重新规划路段")
    if day.get("travel_between_days") and index == 0:
        raise ValueError("换这一天的首站会改变到站后的接驳，请重新生成这天的安排。")
    if index == 0:
        day.pop("meal", None)
        if day.get("local_transfers"):
            day["local_transfers"] = [leg for leg in day["local_transfers"] if leg["purpose"] != "from_hotel"]
    catalog = await chat.catalog({"osm"}) if "osm" in chat.limits else []
    alias = next((row["alias"] for row in catalog if row["original_name"]=="route"),None)
    evidence = {item["evidence_id"]: item for item in packet["evidence"]}
    trace = {"tools":[]}
    start = planner.catalog.get(stop["incoming_leg"]["from_id"])
    end = planner.endpoint(point)
    leg = await planner.get_leg(start,end,stop["incoming_leg"]["mode"],day["date"],evidence,trace,alias)
    entry_id = end.id if end else f"unverified-{point.id}"
    leg["from_id"] = stop["incoming_leg"]["from_id"]
    leg["to_id"] = entry_id
    claims = await planner.opening(owner,point,day["date"],evidence,trace)
    altered["claim_packets"].extend(claims)
    opening,refs = EvidenceIndex(claims,packet["generated_at"],"live").fact("opening",entry_id,day["date"])
    if stop["arrival_local"] is None:
        leg.update(status="unknown",travel_min=None,duration_s=None,distance_m=None,reason="unbound")
    stale_costs = {item["item_id"] for item in stop["cost"]["items"]}
    replacement_cost = planner.unknown_cost(f"{stop['stop_id']}-ticket","ticket")
    result["budget"]["items"] = [row for row in result["budget"]["items"] if row["item_id"] not in stale_costs]
    result["budget"]["items"].append(replacement_cost)
    altered["verified_costs"] = [row for row in altered.get("verified_costs",()) if row["item_id"] not in stale_costs]
    stop.update(poi_id=point.id,label=point.label,entrance_id=entry_id,incoming_leg=leg,
                cost=planner.stop_cost([replacement_cost]),
                opening={"status":{"pass":"confirmed","fail":"closed","pending":"unconfirmed"}[opening_status(opening)],
                         "applies_to":day["date"]},
                evidence_ids=[*leg["evidence_ids"],*refs])
    if index+1 < len(day["stops"]):
        next_one = day["stops"][index+1]
        destination = planner.catalog.get(next_one["entrance_id"])
        pending_leg = await planner.get_leg(end,destination,next_one["incoming_leg"]["mode"],
                                            day["date"],evidence,trace,alias)
        if next_one["arrival_local"] is None:
            pending_leg.update(status="unknown",travel_min=None,duration_s=None,distance_m=None,reason="unbound")
        pending_leg["from_id"] = entry_id
        pending_leg["to_id"] = next_one["entrance_id"]
        next_one.update(incoming_leg=pending_leg,evidence_ids=list(dict.fromkeys(
            [*pending_leg["evidence_ids"],*next_one["evidence_ids"]])))
    if altered["return_input"] and day is days[-1] and stop is day["stops"][-1]:
        returning = altered["return_input"]
        target = planner.catalog.get(returning["to_id"])
        returning.update(await planner.get_leg(end,target,"car",day["date"],evidence,trace,alias))
        returning["from_id"] = entry_id
    if end and all(item["id"]!=end.id for item in result["map_points"]):
        result["map_points"].append(dict(id=end.id,label=end.label,latitude=end.coordinates["latitude"],
                                         longitude=end.coordinates["longitude"]))
    used_points = {key for d in days for row in d["stops"] for key in
                   (row["incoming_leg"]["from_id"],row["entrance_id"])}
    for projected in days:
        for block in projected.get("time_blocks", ()):
            used_points.add(block.get("location_ref"))
            if leg := block.get("incoming_leg"):
                used_points.update((leg["from_id"], leg["to_id"]))
    if altered["return_input"]:
        used_points.add(altered["return_input"]["to_id"])
    result["map_points"] = [item for item in result["map_points"] if item["id"] in used_points]
    packet["evidence"] = list(evidence.values())
    packet["generated_at"] = planner.clock().isoformat()
    if any(item.get("status")=="PASS" for item in trace["tools"]):
        result["data_mode"] = "live"
    altered["last_edit_tools"] = trace["tools"]
    locked = [dict(stable_id=x.stable_id,kind=x.kind,fields=x.fields,lock_revision=x.lock_revision)
              for x in draft.locked_items]
    planner.check(packet,altered["claim_packets"],locked,altered["return_input"],altered.get("verified_costs",()))
    return await run_in_threadpool(commit_replacement,application,save_lock,token,owner,draft_id,packet,altered)


def commit_replacement(application, save_lock, token, owner, draft_id, packet, planning):
    from travel_state_app import Conflict

    with save_lock:
        with application.repository.connection() as db:
            if db.execute("SELECT 1 FROM save_keys WHERE owner_id=? AND draft_id=?",
                          (owner,draft_id)).fetchone():
                raise Conflict("这份草稿已经保存，请在原行程里发起修改预览")
        updated = application.attach_timeline(token,draft_id,packet,fixture_mode=False,
                                             clone=True,supersede=True,planning=planning)
        return application.get_draft(token,updated["result"]["draft_id"])
