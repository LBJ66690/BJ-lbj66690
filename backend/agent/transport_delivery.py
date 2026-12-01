"""Bind transport prose to the services, legs and map points observed this turn."""
import re
from datetime import datetime

TOOLS = {"get-tickets", "search_flights", "route"}
GUARDS = {None, "unverified_numeric_buffer", "unverified_door_to_door_total",
          "incomplete_transport_delivery", "unverified_flight_total", "unverified_transit_duration"}


def checked_advice(clause, rows):
    match = re.fullmatch(
        r"(?:如果|若)?(?:你|您)?(?:更|比较)?"
        r"(在意出行时间|看重出行时间|在意在途时间|想少花时间|想省时间|不想处理机场流程|想避开机场流程|"
        r"更喜欢坐火车|看重铁路出行的舒适度|只比较单人裸票和二等座票价)"
        r"(?:的话)?[，,]?(?:我建议|建议|我会|可以|不妨)?(?:优先考虑|优先选|先看|考虑|选)(航班|飞机|高铁)[。；！]?", clause)
    if not match:
        return False
    trains = [t for row in rows for t in row["observed"].get("trains", [])]
    flights = [f for row in rows for f in row["observed"].get("options", []) if f.get("legs")]
    if not trains or not flights:
        return False
    if "时间" in match[1]:
        def shortest(items):
            return min(datetime.fromisoformat(i["arrive_at"]) - datetime.fromisoformat(i["depart_at"]) for i in items)
        return shortest(flights) < shortest(trains) if match[2] != "高铁" else shortest(trains) < shortest(flights)
    if "票价" in match[1]:
        seats = [s["price_fen"] for t in trains for s in t.get("seats", [])
                 if s.get("label") == "二等座" and s.get("price_fen") is not None]
        fares = [f["per_traveler_base_fen"] for f in flights
                 if f.get("currency") == "CNY" and f.get("per_traveler_base_fen") is not None]
        return bool(seats and fares and (min(seats) < min(fares) if match[2] == "高铁" else min(fares) < min(seats)))
    return match[2] == "高铁"


def checked_leg(clause, row, fact):
    """Admit scoped sentence forms and replace only the bound times or duration."""
    data = row["observed"]
    if row["name"] == "route":
        origin = "上海人民广场（城市参考点）" if data.get("origin_basis") == "city_reference_people_square" else data["origin"]
        mode = {"car": "驾车", "walk": "步行"}.get(data["mode"])
        match = re.fullmatch(r"(?:从)?" + re.escape(origin) + r"(?:到|去)" + re.escape(data["destination"])
                             + r"[，,]?" + re.escape(mode or "") + r"(?:估计|预计|估时约|大约|约)\s*(\d+)\s*分钟[。；]?", clause)
        if match:
            return clause[:match.start(1)] + str((data["duration_s"] + 59) // 60) + clause[match.end(1):].rstrip("。；") + "。" + fact.partition("分钟")[2].lstrip("。；")
    items = data.get("trains") or data.get("options") or []
    for item in items:
        match = re.fullmatch(r"(?:可以坐|可以看|可选|乘坐)?" + re.escape(item["number"])
                             + r"[，,\s]*(\d\d:\d\d)(?:出发|起飞)[，,、](\d\d:\d\d)(?:到达|抵达|落地)[。；]?", clause)
        if match and item["number"] in fact and item["depart_at"][:10] == item["arrive_at"][:10] == data.get("date"):
            times = [item["depart_at"][11:16], item["arrive_at"][11:16]]
            natural = clause[:match.start(1)] + times[0] + clause[match.end(1):match.start(2)] + times[1] + clause[match.end(2):]
            if row["name"] == "get-tickets":
                return fact.replace(item["number"] + " " + times[0] + "出发、" + times[1] + "到达", natural.rstrip("。；"), 1)
            pattern = re.escape("航班 " + item["number"] + "：") + r"[^；]+；"
            return re.sub(pattern, lambda _: natural.rstrip("。；") + "；", fact, count=1)
    return None


def transport_text(draft, rows):
    from .runtime import partial_from_observations

    facts = [partial_from_observations([row], ending="").strip() for row in rows]
    if not all(facts):
        return None
    text = draft
    for fact in facts:
        text = text.replace(fact, "")
    advice, order, rendered = [], [], {}
    for clause in re.findall(r"[^。；;\n]+[。；;]?", text):
        clause = clause.strip()
        if checked_advice(clause, rows):
            advice.append(clause)
            continue
        for index, row in enumerate(rows):
            if index not in rendered and (checked := checked_leg(clause, row, facts[index])):
                rendered[index] = checked
                order.append(index)
                break
    comparing = {"search_flights", "get-tickets"} <= {row["name"] for row in rows}
    if not advice and not rendered:
        return None
    if comparing:
        for index, row in enumerate(rows):
            sentences = rendered.get(index, facts[index])
            for repeated in ("接驳、缓冲、门到门耗时和总价待核实。", "机场接驳、候机缓冲和门到门总价待核实。"):
                sentences = sentences.replace(repeated, "")
            rendered[index] = sentences.strip()
    lines = ["".join(advice), *(rendered.get(i, facts[i]) for i in dict.fromkeys([*order, *range(len(rows))]))]
    if comparing:
        if any("时间" in item for item in advice):
            lines[0] += "这里比较的是列车和航班的在途时间。"
        lines.append("两种方式的候车或候机缓冲、到达后的接驳仍待核实，暂时无法比较门到门总时长和全程费用。")
    return "\n".join(filter(None, lines))
