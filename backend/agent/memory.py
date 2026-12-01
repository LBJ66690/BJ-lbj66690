"""Source-linked conversation facts, bounded snapshots and user-approved preferences."""
import json
import re
from datetime import date, datetime, timedelta

from .journey import selection_index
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


def values_from(text, clock):
    facts = {}
    for clause in re.split(r"[，。；！？\n,;]", text):
        if re.search(r"复述|重复一遍|告诉我.{0,16}(?:哪些|什么|多少|哪天|是不是)|我说过的", clause):
            continue
        if re.match(r"^\s*(?:如果|假如|万一|是不是|能否|是否|不是|不要|不去|不改|不再|暂不)", clause) or re.search(r"(?:吗|么)\s*$", clause):
            if re.match(r"^\s*(?:不去|不想去)", clause):
                facts["excluded_places"] = re.sub(r"^\s*(?:不想去|不去)", "", clause).strip()[:120]
            continue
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
        budget = re.search(r"(人均|每人|全团|总预算|预算)[^\d，。]{0,9}(\d{2,7})\s*元?", clause)
        if budget:
            facts["budget_yuan"] = int(budget[2])
            qualifiers = re.findall(r"人均|每人|全团|总预算", budget[0])
            if qualifiers:
                facts["budget_scope"] = "person" if qualifiers[-1] in {"人均", "每人"} else "group"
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
        if re.search(r"慢一点|慢节奏|轻松一点|别太赶", clause):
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
    old_candidate_conditions = {key: slots.get(key, {}).get("value") for key in ("start_date", "origin", "destination")}
    move = re.search(r"(?:改|推迟|延到).{0,8}下周(?![一二三四五六日天])", text)
    if move and not re.search(r"\d{4}-\d{2}-\d{2}|\d{1,2}月\d{1,2}", text):
        weekday = re.search(r"(?:还是|仍是|仍然是)周([一二三四五六日天])", text)
        previous = slots.get("start_date", {}).get("value")
        if weekday or previous:
            selected = weekday[1] if weekday else "一二三四五六日"[date.fromisoformat(previous).weekday()]
            explicit["start_date"] = day_value("下周" + selected, clock)
    values = {**edits, **explicit}
    previous_total = slots.get("travelers_total", {}).get("value")
    total = values.get("travelers_total", previous_total)
    response = selection_index(text)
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
    if values or re.search(r"(?:帮我|请).{0,8}(?:安排|规划).{0,12}(?:行程|旅行|旅游)", text):
        state["active_task"] = "trip_planning"
    for key, value in values.items():
        entry = {"value": value, "source": "message" if key in explicit else "form_patch",
                 "message_id": message_id, "recorded_at": stamp}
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
