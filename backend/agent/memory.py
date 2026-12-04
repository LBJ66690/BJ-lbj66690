"""Source-linked conversation facts, bounded snapshots and user-approved preferences."""
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .journey import numeric_answer, selection_index
from .dates import DATE_TOKEN, day_value as civil_day

from travel_state import PREFERENCE_FIELDS, build_context
from travel_state_app import Conflict, TravelApplication

NUMBER = r"[0-9一二两三四五六七八九十]+"
DATE = DATE_TOKEN
EDITABLE = {"start_date", "days", "adults", "children", "travelers_total",
            "child_ages", "budget_yuan", "budget_scope", "must_visit", "return_constraint", "pace", "origin", "destination"}
LOCK_SENSITIVE = {"start_date", "days", "destination", "return_constraint"}
NOTE_ONLY = re.compile(
    r"不(?:用|要)(?:[再先])?(?:查(?:询)?|搜索)(?=\s*(?:[，。！？；,.!?;\n]|$))"
    r"|不搜索|不做查询|(?:只|先)记(?:一下|下来|住)|只用于这趟"
)


def records_only(text):
    return bool(NOTE_ONLY.search(text))


def number(raw):
    if raw.isdecimal():
        return int(raw)
    digits = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if "十" in raw and raw.count("十") == 1:
        lead, tail = raw.split("十")
        return digits.get(lead, 1) * 10 + digits.get(tail, 0) if len(lead) <= 1 and len(tail) <= 1 else -1
    return 0 if raw in {"零", "〇"} else digits.get(raw, -1)


def day_value(raw, clock):
    return civil_day(raw, clock).isoformat()


def duration_text(text):
    """Exclude references to individual itinerary days from duration extraction."""
    return re.sub(rf"(?:最后|倒数第?|第)\s*{NUMBER}\s*天", "", text)


NEW_TRIP = re.compile(
    r"(?:下一趟(?:想|计划|打算|准备|去|带)|未来另一次)|(?:还想|另外.{0,25})(?:再去一趟|另一次旅行)|另一趟(?:旅行|贵州游|带|去)|另一次旅行|"
    r"(?:重新开始|开始|再聊|另开|另外计划|另外安排)(?:一趟|一个)?(?:新的旅行|新行程)|新的一趟旅行")
HYPOTHESIS = re.compile(r"(?:如果|假如|假设|要是|万一)")
TRIP_REFERENCE = re.compile(
    r"^(?:说回|回到|我是说|指的是|我说的是)?"
    r"(情侣游|带爸妈|带父母|带老人|国庆|春节|暑假|寒假|五一|清明|端午|中秋|之前|上|前|下|这|当前这|那|其中一|第[一二三四五六七八九十0-9]+)(?:的)?(?:那|一)?[趟次]"
)
PREFERENCES = {
    "同行关系": r"和(?:女朋友|男朋友|伴侣|爱人)(?:一起|两个人)?",
    "旅行重点": r"(?:不喜欢|更想|喜欢|偏爱|偏好|更想看)(?:看)?(?:自然风景|自然风光|人文历史|历史人文|轻松度假)",
    "拍照": r"(?:不喜欢|喜欢|偏爱)拍照",
    "早起": r"(?:不想|不愿|不喜欢)早起",
    "住宿变动": r"(?:不想|不愿|不喜欢|不要)(?:每天|天天|频繁|经常)换酒店",
    "商业化": r"(?:不喜欢|不想去|避开)商业化(?:太重|比较重)?(?:的)?景区",
    "安静": r"(?:喜欢|偏好|想住)(?:安静|清静)",
    "住宿品质": r"(?:重视|看重|在意)住宿品质",
    "车程": r"(?:不喜欢|不想|不能)长时间坐车",
    "预算偏好": r"(?:控制预算|想省钱)",
    "同行需求": r"(?:带|同行有)(?:爸妈|父母|老人|小朋友|儿童)(?:同行)?",
}


def starts_trip(text):
    match = NEW_TRIP.search(text)
    return bool(match and not HYPOTHESIS.search(text[:match.end()]) and not re.search(
        r"(?:不要|暂不|不想|是否)[^，。！？,?]{0,12}$", text[:match.start()]))


def trip_reference(text, entries, active, previous):
    """Resolve only explicit descriptors from this conversation, before applying edits."""
    prefix = TRIP_REFERENCE.match(text)
    if not prefix:
        return None
    term = prefix[1]
    if term in {"这", "当前这"}:
        return [active]
    if term in {"上", "前"}:
        return [previous] if previous else []
    if term == "下":
        return [i for i in entries if i == active + 1]
    if term == "之前":
        return [i for i in entries if i != active]
    if term in {"那", "其中一"}:
        return list(entries)
    if term.startswith("第"):
        return [i for i in entries if i == number(term[1:])]
    pattern = {"情侣游": "女朋友|男朋友|情侣|伴侣|爱人", "带爸妈": "爸妈|父母",
               "带父母": "爸妈|父母", "带老人": "老人"}.get(term, re.escape(term))
    return [i for i, entry in entries.items() if any(
        re.search(pattern, str(entry["slots"].get(k, {}).get("value", "")))
        for k in ("同行关系", "同行需求", "旅行时段"))]


def preference_facts(clause):
    return {key: match[0] for key, pattern in PREFERENCES.items() if (match := re.search(pattern, clause))}


TENTATIVE = re.compile(r"可能|也许|暂定|待定|(?:还|暂时|尚)?(?:没|未)(?:有)?(?:想好|决定|确定|定下来|定)|(?:还)?不确定|假如|如果|要是|假设|备选")


def condition_clauses(parts):
    """Separate explicit inputs from tentative clauses before storing or suggesting values."""
    confirmed, tentative = [], []
    previous_confirmed = False
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if TENTATIVE.search(part):
            if previous_confirmed and TENTATIVE.fullmatch(part):
                tentative.append(confirmed.pop())
            tentative.append(part)
            previous_confirmed = False
        else:
            confirmed.append(part)
            previous_confirmed = True
    return "，".join(confirmed), "，".join(tentative)


BUDGET_LABEL = r"(?:人均(?:预算)?|每人(?:预算)?|全团(?:总?预算)?|总预算|预算)"
BUDGET_DIGIT = r"[一二两三四五六七八九1-9]"
BUDGET_AMOUNT = rf"(?:\d{{2,7}}|{BUDGET_DIGIT}千(?:{BUDGET_DIGIT}百)?)"
BUDGET_UNIT = r"(?:元|块钱?)"
BUDGET_PREVIOUS = rf"从\s*{BUDGET_AMOUNT}\s*{BUDGET_UNIT}?\s*"
BUDGET_DECLARATION = re.compile(
    rf"(?:我(?:们)?的?)?\s*(?:现在|请|确认|决定|先)?\s*(?:(?:这趟|这次|本次)的?)?\s*"
    rf"(?:(?P<previous>{BUDGET_PREVIOUS})?把\s*|而?是\s*)?"
    rf"(?P<label>{BUDGET_LABEL})\s*"
    rf"(?:(?:{BUDGET_PREVIOUS})?(?P<correction>改[成为到]|调整[为到])"
    r"|定为|按|大概|大约|只有|只剩|约|是|为|不超过|最多|上限(?:是|为)?|[:：])?\s*"
    rf"(?P<amount>{BUDGET_AMOUNT})\s*{BUDGET_UNIT}?(?:左右|来?算)?"
)
BUDGET_MENTION = re.compile(rf"{BUDGET_LABEL}\D{{0,8}}{BUDGET_AMOUNT}")
BUDGET_REPORT = re.compile(r"^(?!(?:我|我们)说)[\u4e00-\u9fff]{1,8}(?:说|建议)")
BUDGET_OPTIONS = re.compile(
    rf"(?:还是|或者|可能|也许|或许|或)\s*(?:{BUDGET_LABEL}\s*)?{BUDGET_AMOUNT}(?![\d年月日号天晚人])"
    rf"|(?:^|[，,；;])\s*{BUDGET_AMOUNT}\s*{BUDGET_UNIT}?(?:也|都)(?:可以|行|好)"
    r"|(?:作为|两个|几[个种])备选"
)
QUOTED_TEXT = re.compile(
    r'“[^”]*(?:”|$)|‘[^’]*(?:’|$)|「[^」]*(?:」|$)|『[^』]*(?:』|$)|"[^"]*(?:"|$)'
    r"|'[^']*(?:'|$)"
)


def _without_unconfirmed_budget_options(text):
    """Keep reported or undecided budget options out of the condition extractors."""
    text = QUOTED_TEXT.sub(lambda quote: "\x00" if BUDGET_MENTION.search(quote[0]) else quote[0], text)
    statements = re.split(r"([。！？!?\n])", text)
    for index, statement in enumerate(statements):
        if not BUDGET_MENTION.search(statement):
            continue
        parts = re.split(r"([，,；;])", statement)
        undecided = BUDGET_OPTIONS.search(statement) or any(
            TENTATIVE.fullmatch(part.strip().removeprefix("我们").removeprefix("我").strip())
            for part in parts[::2]
        )
        for part_index in range(0, len(parts), 2):
            part = parts[part_index]
            budget_mentions = BUDGET_MENTION.findall(part)
            if (budget_mentions and not HYPOTHESIS.search(part)
                    and (len(budget_mentions) > 1 or undecided or BUDGET_REPORT.match(part.lstrip()))):
                parts[part_index] = "\x00"
        statements[index] = "".join(parts)
    return "".join(statements)


def _budget_facts(text):
    """Validate evidence for the single budget slot before recording a source."""
    claims = set()
    # Keep a placeholder so a quotation cannot make surrounding text an assertion.
    unquoted = HYPOTHESIS.split(QUOTED_TEXT.sub("\x00", text), maxsplit=1)[0]
    for sentence in re.split(r"[。！!\n]", unquoted):
        confirmed, tentative = condition_clauses(re.split(r"[，,；;]", sentence.strip().removesuffix(".")))
        if BUDGET_OPTIONS.search(sentence) or re.search(BUDGET_LABEL, tentative):
            continue
        for clause in confirmed.split("，"):
            trip = TRIP_REFERENCE.match(clause)
            if trip:
                clause = clause[trip.end():].strip().removeprefix("的")
            claim = BUDGET_DECLARATION.fullmatch(clause)
            if claim and (not claim["previous"] or claim["correction"]):
                label, amount = claim["label"], claim["amount"]
                scope = ("person" if label.startswith(("人均", "每人"))
                         else "group" if label != "预算" else None)
                if "千" in amount:
                    thousands, hundreds = amount.split("千")
                    amount = number(thousands) * 1000 + (number(hundreds[0]) * 100 if hundreds else 0)
                claims.add((int(amount), scope))
    if len(claims) != 1:
        return {}
    amount, scope = claims.pop()
    facts = {"budget_yuan": amount}
    if scope:
        facts["budget_scope"] = scope
    return facts


def values_from(text, clock):
    text = _without_unconfirmed_budget_options(text)
    facts = _budget_facts(text)
    text = HYPOTHESIS.split(text, maxsplit=1)[0]
    if TENTATIVE.search(text):
        text, _ = condition_clauses(re.split(r"[，。；！？,;!\n]", text))
    for clause in re.split(r"[，。；！？\n,;]", text):
        if re.search(r"复述|重复一遍|告诉我.{0,16}(?:哪些|什么|多少|哪天|是不是)|我说过的", clause):
            continue
        refusal = re.fullmatch(r"(?:这次|我们|我)?(?:不想去|不考虑|决定不去|不去)([^呢吗么？?]{1,20}?)(?:了)?", clause.strip())
        if preference_facts(clause).get("商业化"):
            facts.update(preference_facts(clause))
            continue
        if refusal and not re.search(r"(?:不去|不想去)" + re.escape(refusal[1]) + r"(?:了)?[？?]", text):
            places = facts.get("excluded_places", "").split("、") if "excluded_places" in facts else []
            facts["excluded_places"] = "、".join(dict.fromkeys([*places, refusal[1].strip()]))
        if re.match(r"^\s*(?:如果|假如|万一|是不是|能否|是否|不是|不要|不想去|不去|不改|不再|暂不)", clause) or re.search(r"(?:吗|么)\s*$", clause):
            continue
        facts.update(preference_facts(clause))
        if not re.search(r"是否|[吗呢？?]|查", clause) and re.search(r"(?:准备|打算|计划|想)去贵州(?:玩|旅游|旅行|[一二两三四五六七八九十0-9]+天|$)", clause):
            facts["destination"] = "贵州"
        season = re.search(r"(国庆|春节|暑假|寒假|五一|清明|端午|中秋)(?:期间|假期)?", clause)
        if season and not re.search(r"那[次趟]|[吗呢？?]|天气|查询", clause):
            facts["旅行时段"] = season[1]
        stay_length = re.search(rf"(?:连住|入住|住)({NUMBER})晚", clause)
        if stay_length and not re.search(r"还是|或者|吗|呢|能否|可否|是否|能不能|不住|不想住", clause) and 1 <= number(stay_length[1]) <= 14:
            facts["stay_nights"] = number(stay_length[1])
        stay = re.search(rf"({NUMBER})间(?:客房|房)", clause)
        if stay and not re.search(r"还是|或者|[吗呢？?]", clause) and 1 <= number(stay[1]) <= 30:
            facts["rooms"] = number(stay[1])
        if "入住" in clause and not re.search(r"能否|是不是|是否|哪天|还是|或者|[吗呢？?]", clause) and (day := re.search(DATE, clause)):
            try:
                facts["check_in"] = day_value(day[0], clock)
            except ValueError:
                pass
        day = re.search(DATE, clause)
        if day and not re.search(r"返程|回来|返回|查|[?？]", clause):
            if re.search(r"出发|开始|到贵阳|改|行程|日期", clause) or clause.strip() == day[0] or clause.strip().startswith("是"):
                try:
                    facts["start_date"] = day_value(day[0], clock)
                except ValueError:
                    pass
        for key, suffix in (("days", "天"), ("adults", r"(?:位|个)?\s*(?:成人|大人)"),
                            ("children", r"(?:位|个)?\s*(?:儿童|小孩|孩子)"),
                            ("travelers_total", r"(?:位|个)?\s*人")):
            match = re.search(rf"({NUMBER})\s*{suffix}", duration_text(clause) if key == "days" else clause)
            if match:
                n = number(match[1])
                if (0 if key == "children" else 1) <= n <= 30:
                    facts[key] = n
        must = re.search(r"(?:必去|一定要去|必须去)\s*[：:]?\s*(.{1,120})", clause)
        if must:
            facts["must_visit"] = must[1].strip()
        if re.search(r"返程|回来|返回", clause) and re.search(r"必须|之前|最晚|以前|不晚于", clause):
            facts["return_constraint"] = clause.strip()[:120]
        origin = re.search(r"从([^，。；！？]{1,35}?)出发", clause)
        if origin:
            facts["origin"] = origin[1].strip()
        destination = re.fullmatch(
            r"(?:(?:行程)?目的地(?:改(?:成|为)|是|为)?|(?:行程|这趟|这次)(?:改去|去|安排在))\s*(.{1,80})",
            clause.strip())
        if destination:
            facts["destination"] = destination[1].strip()
        if re.search(r"慢一点|慢节奏|轻松一点|别太赶|不想太累|轻松度假", clause):
            facts["pace"] = "慢节奏"
        elif re.search(r"常规节奏|正常节奏", clause):
            facts["pace"] = "常规节奏"
        if "有一个老人" in clause or "有一位老人" in clause:
            facts["older_travelers"] = 1
    family = re.search(rf"({NUMBER})\s*大\s*({NUMBER})\s*小", text)
    if family:
        facts.update(adults=number(family[1]), children=number(family[2]))
    ages = [number(raw) for raw in re.findall(rf"({NUMBER})\s*岁\s*(?:的)?\s*(?:儿童|小孩|孩子)", text)]
    ages += [number(raw) for raw in re.findall(rf"(?:孩子|儿童|小孩)\s*(?:今年|现在|是)?\s*({NUMBER})\s*岁", text)]
    if not ages and family and number(family[2]) == 1:
        shorthand = re.match(rf"\s*[（(]?\s*({NUMBER})\s*岁", text[family.end():])
        if shorthand:
            ages.append(number(shorthand[1]))
    if ages and all(0 <= age <= 17 for age in ages):
        facts["child_ages"] = ages
        facts.setdefault("children", len(ages))
    if re.search(r"(?:孩子|小孩|儿童)(?:们)?\s*(?:不去|不来|不参加|不同行)|不带(?:孩子|小孩|儿童)|没有(?:孩子|小孩|儿童)", text):
        facts.update(children=0, child_ages=[])
    return facts


def slot_values(state):
    return {key: entry["value"] for key, entry in state["slots"].items()}


def planner_form(state):
    slots = slot_values(state)
    fields = {key: slots[key] for key in EDITABLE - {"budget_yuan"} if key in slots}
    preferences = {key: slots[key] for key in (*PREFERENCES, "excluded_places") if key in slots}
    if preferences:
        fields["trip_preferences"] = preferences
    if "budget_yuan" in slots:
        fields["budget_fen"] = slots["budget_yuan"] * 100
    return fields or None


def clean_patch(patch):
    if patch is None:
        return None
    if not isinstance(patch, dict) or set(patch) != {"form_version", "changes"}:
        raise ValueError("invalid form patch")
    version, changes = patch["form_version"], patch["changes"]
    if type(version) is not int or version < 0 or not isinstance(changes, dict) or not changes.keys() <= EDITABLE:
        raise ValueError("invalid form patch")
    for key, value in changes.items():
        if key == "start_date" and isinstance(value, str):
            date.fromisoformat(value)
        elif key == "child_ages":
            if not isinstance(value, list) or len(value) > 30 or any(type(age) is not int or not 0 <= age <= 17 for age in value):
                raise ValueError("invalid child ages")
        elif key in {"days", "adults", "children", "travelers_total", "budget_yuan"}:
            if type(value) is not int or not (0 if key == "children" else 1) <= value <= (10**7 if key == "budget_yuan" else 30):
                raise ValueError("invalid form value")
        elif not isinstance(value, str) or not value.strip() or len(value) > 120:
            raise ValueError("invalid form value")
        if key == "budget_scope" and value not in {"person","group"}:
            raise ValueError("invalid budget scope")
    return patch


def empty_state():
    return {"slots": {}, "active_task": None, "pending_question": None,
            "candidate_context_refs": [], "trip_ref": None, "proposal": {},
            "discarded_form_version": None, "summary_version": 1}


def list_choices(text):
    if not re.search(r"候选|选项|备选", text):
        return []
    return [match.strip() for match in re.findall(
        r"(?:^|[：:\n，,；;])\s*[1-9][.、）)]\s*([^，,；;\n。]{1,80})", text) if match.strip()][:5]


def update(state, version, text, message_id, stamp, patch):
    clock = datetime.fromisoformat(stamp)
    explicit = values_from(text, clock)
    state["discarded_form_version"] = None
    edits = {}
    if patch is not None:
        if patch["form_version"] == version:
            edits = patch["changes"]
        else:
            state["discarded_form_version"] = patch["form_version"]
    slots = state["slots"]
    excluded = slots.get("excluded_places", {}).get("value", "").split("、")
    kept = [place for place in excluded if place and not re.search(
        r"(?:还是想去|决定去|改为去)" + re.escape(place), HYPOTHESIS.split(text, maxsplit=1)[0])]
    if "excluded_places" in explicit or len(kept) < len([p for p in excluded if p]):
        places = [*kept, *explicit.get("excluded_places", "").split("、")]
        remaining = list(dict.fromkeys(p for p in places if p))[-12:]
        if remaining:
            explicit["excluded_places"] = "、".join(remaining)
        else:
            slots.pop("excluded_places", None)
    if re.search(r"(?:这次|这趟)?换成带(?:爸妈|老人|父母)", HYPOTHESIS.split(text, maxsplit=1)[0]):
        for field in ("同行关系", "adults", "children", "child_ages", "travelers_total"):
            slots.pop(field, None)
    old_candidate_conditions = {key: slots.get(key, {}).get("value") for key in ("start_date", "origin", "destination")}
    move = re.search(r"(?:改|推迟|延到).{0,8}下周(?![一二三四五六日天])", text)
    if move and not HYPOTHESIS.search(text) and not re.search(r"\d{4}-\d{2}-\d{2}|\d{1,2}月\d{1,2}", text):
        weekday = re.search(r"(?:还是|仍是|仍然是)周([一二三四五六日天])", text)
        previous = slots.get("start_date", {}).get("value")
        if weekday or previous:
            selected = weekday[1] if weekday else "一二三四五六日"[date.fromisoformat(previous).weekday()]
            explicit["start_date"] = day_value("下周" + selected, clock)
    values = {**edits, **explicit}
    previous_total = slots.get("travelers_total", {}).get("value")
    total = values.get("travelers_total", previous_total)
    response = numeric_answer(text)
    pending_field = (state.get("pending_question") or {}).get("field")
    if total and re.fullmatch(r"\s*(?:(?:全|都|全都|全部)是(?:成人|大人)|(?:成人|大人)(?:全部|全都|都)是)[。！!]?\s*", text):
        explicit.update(adults=total, children=0, child_ages=[])
        values.update(explicit)
    if pending_field in {"adults", "children", "travelers_total"} and response is not None and 0 <= response <= 30:
        if response or pending_field == "children":
            explicit[pending_field] = values[pending_field] = response
    if pending_field == "child_ages" and "child_ages" not in values:
        ages = [number(value) for value in re.findall(rf"({NUMBER})\s*岁", text)]
        if response is not None:
            ages = [response]
        if ages and all(0 <= age <= 17 for age in ages):
            explicit["child_ages"] = values["child_ages"] = ages
    if "adults" in values and "children" not in values and total is not None:
        previous_adults = slots.get("adults", {}).get("value")
        previous_children = slots.get("children", {}).get("value")
        if (previous_adults is None and previous_children is None or "travelers_total" in values) and values["adults"] <= total:
            values["children"] = total - values["adults"]
    if "children" in values and "adults" not in values and total is not None and "adults" not in slots:
        if 0 < total - values["children"]:
            values["adults"] = total - values["children"]
    if "adults" in values and "children" not in slots and "children" not in values:
        values["children"] = 0
    if values.get("children") == 0:
        values["child_ages"] = []
    elif "children" in values and "child_ages" not in values:
        if slots.get("children", {}).get("value") != values["children"]:
            slots.pop("child_ages", None)
    if re.search(r"(?:帮我|请).{0,8}(?:安排|规划).{0,12}(?:行程|旅行|旅游)", text):
        state["active_task"] = "trip_planning"
    for key, value in values.items():
        entry = {"value": value, "source": "message" if key in explicit else "form_patch",
                 "message_id": message_id, "recorded_at": stamp}
        if key not in explicit:
            # Older callers still consume the slot value. Form suggestions need
            # to distinguish an actual form field from a derived party default.
            entry["confirmed_input"] = key in edits
        if key in LOCK_SENSITIVE and (state.get("trip_ref") or {}).get("locked_items"):
            current = slots.get(key, {}).get("value")
            if current != value:
                state["proposal"][key] = entry
            continue
        slots[key] = entry
    if values:
        state["pending_question"] = None
    if "start_date" in slots and "days" in slots and {"start_date", "days"} & values.keys():
        if not (state.get("trip_ref") or {}).get("locked_items"):
            end = date.fromisoformat(slots["start_date"]["value"]) + timedelta(days=slots["days"]["value"]-1)
            slots["end_date"] = {"value": end.isoformat(), "source": "derived",
                                 "message_id": message_id, "recorded_at": stamp}
    if "travelers_total" in values and values["travelers_total"] != previous_total and not {"adults", "children"} <= values.keys():
        for field in ("adults", "children", "child_ages"):
            if field not in values:
                slots.pop(field, None)
    elif {"adults", "children"} & values.keys():
        if "adults" in slots:
            slots["travelers_total"] = {"value": slots["adults"]["value"]+slots.get("children",{}).get("value",0),
                                         "source": "derived", "message_id": message_id, "recorded_at": stamp}
    candidates = list_choices(text)
    if candidates:
        state["candidate_context_refs"] = [{"id": f"{message_id}:{i}", "label": label,
            "source_message_id": message_id, "expires_at": (clock+timedelta(hours=24)).isoformat()}
            for i,label in enumerate(candidates,1)]
    elif any(slots.get(key, {}).get("value") != old_candidate_conditions[key]
             for key in old_candidate_conditions):
        state["candidate_context_refs"] = []
    state["candidate_context_refs"] = [item for item in state["candidate_context_refs"]
                                       if datetime.fromisoformat(item["expires_at"]) > clock]
    ids = {row["id"] for row in state["candidate_context_refs"]}
    if state.get("selected_candidate") not in ids:
        state["selected_candidate"] = None
    state["candidate_resolution"] = None
    pick = re.search(r"第([一二三四五12345])个", text)
    if pending_field == "review_candidate":
        return
    if pick:
        i = number(pick[1])-1
        if 0 <= i < len(state["candidate_context_refs"]):
            state["selected_candidate"] = state["candidate_context_refs"][i]["id"]
        else:
            state["selected_candidate"] = None
            state["candidate_resolution"] = "missing_or_expired"
    elif "那个" in text:
        if len(state["candidate_context_refs"]) == 1:
            state["selected_candidate"] = state["candidate_context_refs"][0]["id"]
        elif state["selected_candidate"] is None:
            state["candidate_resolution"] = "missing_or_expired"


def update_structured(state, version, *, message_id, stamp, patch):
    """Apply validated form inputs without turning surrounding prose into memory."""
    update(state, version, "", message_id, stamp, patch)


def displayed_offers(packet, stamp):
    """Remember only supplier offers actually named in this reply, within the existing choice TTL."""
    from travel_candidate_context import CONTEXT_TTL

    text = packet.get("assistant_text", "")
    expires = (datetime.fromisoformat(stamp) + CONTEXT_TTL).isoformat()
    offers = []
    for row in packet.get("trace", {}).get("tools", []):
        ref = row.get("observation_evidence_id")
        if row.get("status") != "PASS" or not ref or ref not in packet.get("evidence_ids", ()):
            continue
        data = row.get("observed") or {}
        if row["name"] == "hotel_search":
            items, category = data.get("candidates", []), "hotel"
        elif row["name"] in {"search_flights", "get-tickets"}:
            items = data.get("options", []) if row["name"] == "search_flights" else data.get("trains", [])
            category = "flight" if row["name"] == "search_flights" else "rail"
            if category == "flight" and not items:
                items = [{"number": leg.get("flight_number"), "depart_at": leg.get("depart_local")}
                         for fare in data.get("fares", []) for leg in fare.get("legs", [])[:1]]
        else:
            continue
        for index, item in enumerate(items):
            label = item.get("label") if category == "hotel" else item.get("number")
            if not label or not re.search(re.escape(label) + r"(?![A-Za-z0-9])", text):
                continue
            offer = {"id": f"{ref}:{index}", "source_run_id": packet["run_id"], "label": label,
                     "category": category, "observation_id": ref, "expires_at": expires}
            if category == "hotel":
                amount = item.get("nightly_reference_fen")
                if type(amount) is not int or not item.get("currency"):
                    continue
                offer.update(value=amount, unit=item["currency"], display=f"每晚参考 {amount / 100:g} {item['currency']}")
            else:
                try:
                    at = datetime.fromisoformat(item["depart_at"])
                except (ValueError, KeyError, TypeError):
                    continue
                if at.utcoffset() is None:
                    continue
                offer.update(value=at.timestamp(), unit="time", display=at.strftime("%m月%d日 %H:%M 出发"))
            offers.append(offer)
    return offers[:24]


@dataclass
class CandidateReview:
    text: str
    options: tuple = ()
    selected: dict | None = None


def candidate_opinion(text, state, pending, stamp):
    from .context import advisor_focus
    if advisor_focus(text) == "flight_options":
        active = [o for o in state.get("candidate_context_refs", []) if o.get("category") == "flight"
                  and datetime.fromisoformat(o["expires_at"]) > datetime.fromisoformat(stamp)]
        if not active or len({o["observation_id"] for o in active}) != 1:
            return CandidateReview("目前没有同一次查询中仍有效的航班候选，需要按出发日期重新查询。")
        return None  # The ordinary advice turn receives the scoped offers through context().
    pending_pick = (pending or {}).get("field") == "review_candidate"
    ordinal = selection_index(text) if pending_pick else None
    match = re.fullmatch(r"(?:那|选)?(最晚|最早|晚一点|早一点|晚些|早些|最便宜|便宜一点)(?:出发|起飞)?的?(?:那|的那)?(班航班|班飞机|班高铁|趟车|班|家酒店|家)(?:怎么样|如何|是哪[个家班]|呢)?[？?。]*", text.strip())
    if ordinal is None and not match:
        return None
    offers = [o for o in state.get("candidate_context_refs", []) if o.get("category") and
              datetime.fromisoformat(o["expires_at"]) > datetime.fromisoformat(stamp)]
    if ordinal is not None:
        offers = [o for o in offers if o["id"] in state.get("review_options", [])]
        options = {o["id"]: o for o in offers}
        ordered = [options[key] for key in state.get("review_options", []) if key in options]
        if len(ordered) != len(state.get("review_options", [])) or not 1 <= ordinal <= len(ordered):
            return CandidateReview("请重新查询候选后再比较。")
        offers = [ordered[ordinal - 1]]
    else:
        rule, noun = match.groups()
        categories = ({"hotel"} if "家" in noun else {"rail"} if noun in {"班高铁", "趟车"}
                      else {"flight"} if noun in {"班飞机", "班航班"} else {"rail", "flight"})
        offers = [o for o in offers if o["category"] in categories]
        if not offers or len({o["unit"] for o in offers}) != 1:
            return CandidateReview("这组候选目前无法按同一口径比较，请重新查询。")
        if ("便宜" in rule) != (offers[0]["category"] == "hotel"):
            return CandidateReview("上次展示的候选里没有能按这个条件比较的数据。")
        if len({o.get("observation_id") for o in offers}) > 1:
            return CandidateReview("这组候选目前无法按同一口径比较，请重新查询。")
        if len({o["category"] for o in offers}) == 1:
            values = sorted({o["value"] for o in offers}, reverse="晚" in rule)
            targets = values[:1] if "最" in rule or len(values) <= 2 else values[:-1]
            offers = [o for o in offers if o["value"] in targets]
    if len(offers) == 1:
        offer = offers[0]
        return CandidateReview(f"按上次查到的结果，你指的是{offer['label']}，{offer['display']}。", selected=offer)
    labels = "；".join(f"{i}）{o['label']}（{o['display']}）" for i, o in enumerate(offers, 1))
    return CandidateReview(f"{labels}。你想比较哪一项？", tuple(o["id"] for o in offers))


def attached_trip(repo, db, owner, ref):
    if not isinstance(ref, dict) or set(ref) != {"trip_id", "revision"} or not isinstance(ref["trip_id"], str) or type(ref["revision"]) is not int or ref["revision"] < 1:
        raise ValueError("invalid trip reference")
    from travel_state_app import NotFound
    version = repo.version(db, owner, ref["trip_id"], ref["revision"])
    if version is None:
        raise NotFound()
    return {**ref, "fields": version.fields, "locked_items": [
        {"id": item.stable_id, "kind": item.kind, "fields": item.fields, "fields_hash": item.fields_hash}
        for item in version.locked_items if item.locked
    ]}


def preference_snapshot(repo, db, owner):
    row = db.execute("SELECT version FROM preference_versions WHERE owner_id=?", (owner,)).fetchone()
    consent = TravelApplication._consent(db, owner)
    fields = repo.read_preferences(db, owner) if consent.can_read else {}
    return {"version": row["version"] if row else 0, "enabled": consent.can_read,
            "preferences": {key: fields[key] for key in consent.fields if key in fields}}


def put_preferences(repo, owner, body, stamp):
    if not isinstance(body, dict) or type(body.get("expected_version")) is not int:
        raise ValueError("expected_version is required")
    revoke = body.get("revoke") is True
    toggle = set(body) == {"enabled", "expected_version"} and type(body["enabled"]) is bool
    if toggle:
        fields = None
    elif revoke:
        if set(body) != {"revoke","expected_version"}:
            raise ValueError("invalid revoke request")
        fields = {}
    else:
        if set(body) != {"explicit_consent","changes","expected_version"} or body.get("explicit_consent") is not True:
            raise ValueError("explicit consent is required")
        fields = body.get("changes")
        if not isinstance(fields, dict) or not fields or not fields.keys() <= PREFERENCE_FIELDS:
            raise ValueError("invalid preference fields")
        checked = build_context(fields, now=datetime.fromisoformat(stamp), required=()).known_fields
        if set(checked) != set(fields):
            raise ValueError("invalid preference values")
        fields = checked
    with repo.transaction() as db:
        row = db.execute("SELECT version FROM preference_versions WHERE owner_id=?", (owner,)).fetchone()
        version = row["version"] if row else 0
        if version != body["expected_version"]:
            raise Conflict()
        if toggle:
            consent = TravelApplication._consent(db, owner)
            if not consent.authorized:
                raise ValueError("explicit consent is required")
            db.execute("UPDATE consents SET enabled=?, updated_at=? WHERE owner_id=?",
                       (int(body["enabled"]), stamp, owner))
            action = "enable" if body["enabled"] else "disable"
        elif revoke:
            action = "revoke"
            db.execute("DELETE FROM preferences WHERE owner_id=?", (owner,))
        else:
            action = "grant"
            db.execute("INSERT INTO preferences VALUES (?,?) ON CONFLICT(owner_id) DO UPDATE SET fields_json=excluded.fields_json",
                       (owner, json.dumps(fields, ensure_ascii=False)))
        if not toggle:
            db.execute("""INSERT INTO consents VALUES (?,?,?,?,?) ON CONFLICT(owner_id) DO UPDATE SET
                       authorized=excluded.authorized, enabled=excluded.enabled, fields_json=excluded.fields_json,
                       updated_at=excluded.updated_at""",
                       (owner,int(not revoke),int(not revoke),json.dumps(sorted(fields)),stamp))
        db.execute("INSERT INTO preference_versions VALUES (?,?) ON CONFLICT(owner_id) DO UPDATE SET version=excluded.version",
                   (owner, version+1))
        db.execute("INSERT INTO preference_audit VALUES (?,?,?,?)",
                   (owner,version+1,action,stamp))
        return preference_snapshot(repo, db, owner)
