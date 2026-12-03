"""Model-visible preview capability for the authenticated trip currently open in chat."""
from backend.agent.revisions import PERIODS, attraction_choices, visit_window
from travel_patch_plan import day_id


NAME = "preview_saved_trip_edit"
DESCRIPTION = "当游客希望调整正在查看的行程时，按原话提出局部修改预览。单纯咨询时可直接回答。"


def context(version, planner, question):
    days = (version.timeline or {}).get("result", {}).get("days", [])
    result = []
    for number, day in enumerate(days, 1):
        stops = []
        for stop in day["stops"]:
            replacements = attraction_choices(planner, days, stop, question)
            stops.append({"id": stop["stop_id"], "name": stop["label"], "window": visit_window(stop),
                          "protected": any(stop.get(k) for k in ("locked", "required", "completed")),
                          "replacements": {key: point.label for key, point in replacements.items()}})
        row = {"day": number, "date": day["date"], "stops": stops}
        for kind, key in (("hotel", "lodging"), ("meal", "meal")):
            if item := day.get(key):
                row[kind] = {"id": day_id(day) + "-" + kind, "name": item["label"]}
        result.append(row)
    return result


def spec():
    nullable = {"type": ["string", "null"]}
    fields = {
        "action": {"enum": ["retime", "attraction", "hotel", "meal", "clarify"]},
        "date": {**nullable, "description": "要调整的已有日期"},
        "stop_id": {**nullable, "description": "要调整的游览站点 ID"},
        "period": {"enum": list(PERIODS), "description": "游客明确限定整次游览的时段。未限定或明确给出跨时段的起止时间时填 day；原话自相矛盾时用 clarify。"},
        "period_quote": {**nullable, "description": "限定当前目标站整次游览时段的连续原话。时钟前缀、其他站和其他日期的限制不填。"},
        "choice": {**nullable, "description": "替换景点的候选 ID，其余动作填 null"},
        "arrival": {**nullable, "description": "retime 的新到达时间 HH:MM"},
        "departure": {**nullable, "description": "retime 的新离开时间 HH:MM"},
        "protected": {"type": "array", "items": {"enum": ["hotel", "meal", "attraction", "retime"]},
                      "description": "只填游客要求整类保留的安排；单个景点用 keep_ids"},
        "keep_ids": {"type": "array", "items": {"type": "string"},
                     "description": "游客点名照旧的具体站点、住宿或用餐 ID"},
        "exact_times": {"type": "array", "description": "逐项引用游客明确指定的到达或离开时间；建议时间不填在这里",
                        "items": {"type": "object", "properties": {
                            "field": {"enum": ["arrival", "departure"]},
                            "quote": {"type": "string", "description": "含时间及对应动作的连续原话"},
                            "time": {"type": "string", "description": "原话对应的 HH:MM"}},
                            "required": ["field", "quote", "time"], "additionalProperties": False}},
        "explanation": {"type": "string", "description": "说明修改理由或需澄清的问题"},
    }
    return {"alias": NAME, "original_name": NAME, "service_id": "workbench",
            "description": DESCRIPTION, "input_schema": {"type": "object", "properties": fields,
            "required": [key for key in fields if key != "period_quote"], "additionalProperties": False}}
