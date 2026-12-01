"""Bind transport prose to the services, legs and map points observed this turn."""
import re
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
from travel_catalog import public_catalog
from .memory import number

TOOLS = {"get-tickets", "search_flights", "route"}
GUARDS = {None, "unverified_numeric_buffer", "unverified_door_to_door_total",
          "incomplete_transport_delivery", "unverified_flight_total", "unverified_transit_duration"}


NUM = r"(?:\d{1,7}(?:\.\d{1,2})?|[零〇一二两三四五六七八九十百千]{1,9})"
DURATION = rf"(?:(?P<h>{NUM})(?:个)?(?P<half>半)?(?:小时|钟头)(?:(?P<m>{NUM})分钟)?|(?P<minutes>{NUM})分钟)"


def quantity(value):
    if re.fullmatch(r"\d+(?:\.\d+)?", value):
        return Decimal(value)
    # Require conventional decreasing place values, including internal zeroes.
    match = re.fullmatch(r"(?:([一二两三四五六七八九])千)?(?:零?([一二两三四五六七八九])百)?"
                         r"(?:零?([一二两三四五六七八九]?)十)?(?:零?([一二两三四五六七八九]))?", value)
    if not match or not any(x is not None for x in match.groups()):
        return 0 if value in {"零", "〇"} else None
    return sum((1 if digit == "" else number(digit)) * unit
               for digit, unit in zip(match.groups(), (1000, 100, 10, 1)) if digit is not None)


def planned_minutes(item):
    try:
        start, end = (datetime.fromisoformat(item[key]) for key in ("depart_at", "arrive_at"))
    except (KeyError, TypeError, ValueError):
        return None
    if start.utcoffset() is None or end.utcoffset() is None:
        return None
    seconds = (end.astimezone(timezone.utc) - start.astimezone(timezone.utc)).total_seconds()
    return int(seconds // 60) if seconds > 0 and seconds % 60 == 0 else None


@lru_cache(maxsize=1)
def _catalog():
    return public_catalog()


def place_names(label, entity_id):
    catalog = _catalog()
    entity = catalog.get(entity_id)
    if entity is None and len(matches := catalog.resolve(label)) == 1:
        entity = matches[0]
    names = {label}
    if entity:
        names.update(name for name in (entity.label, *entity.aliases) if catalog.resolve(name) == [entity])
    return "(?:" + "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True)) + ")"


def service_items(rows):
    return [("rail" if row["name"] == "get-tickets" else "air", item) for row in rows
            if row["name"] in {"get-tickets", "search_flights"}
            for item in row["observed"].get("trains", row["observed"].get("options", [])) if item.get("number")]


def checked_difference(sentence, services):
    match = re.fullmatch(rf"([A-Z0-9]+)比([A-Z0-9]+)(?:的)?计划在途时间(短|长)(?:约)?({NUM})分钟[。；]?", sentence)
    if not match:
        return None
    times = []
    for code in match.group(1, 2):
        values = [planned_minutes(item) for _, item in services if item["number"] == code]
        if len(values) != 1 or values[0] is None:
            return None
        times.append(values[0])
    delta = times[0] - times[1]
    if not delta or (delta < 0) != (match[3] == "短"):
        return None
    return sentence if quantity(match[4]) == abs(delta) else sentence[:match.start(4)] + str(abs(delta)) + sentence[match.end(4):]


def checked_claims(sentence, services):
    """Bind a sentence to one service; sibling amount claims are checked independently."""
    words = sentence.strip().rstrip("。；;")
    candidates = []
    for kind, item in services:
        prefix = re.match(r"(?:列车|航班|高铁)?\s*" + re.escape(item["number"]) + r"(?![A-Za-z0-9])\s*[，,]?", words)
        if prefix:
            candidates.append((kind, item, prefix.end()))
    if not candidates:
        kind = "rail" if re.match(r"(?:列车|高铁|运行)", words) else "air" if re.match(r"(?:航班|飞行)", words) else None
        candidates = [(k, item, 0) for k, item in services if k == kind]
    if len(candidates) != 1:
        return None
    kind, item, offset = candidates[0]
    subject = words[:offset].rstrip("，, ") or item["number"]
    if re.search(r"[A-Za-z]+\d+|\d+[A-Za-z]+\d+", words[offset:]):
        return None
    output = []
    for part in re.split("[，,]", words[offset:]):
        verb = r"(?:列车|高铁)?(?:计划)?(?:运行|车程|在途时间)" if kind == "rail" else r"(?:航班)?(?:计划)?(?:飞行段|飞行时间|飞行|在途时间)"
        duration = re.fullmatch(rf"(?P<label>{verb})(?P<approx>大约|大概|约|为)?(?P<amount>{DURATION})(?P<suffix>左右)?", part)
        if duration and (expected := planned_minutes(item)) is not None:
            values = [quantity(duration[k] or "0") for k in ("h", "m", "minutes")]
            if None in values:
                continue
            minutes = values[0] * 60 + values[1] + values[2] + (30 if duration["half"] else 0)
            step = 1 if duration["m"] or duration["minutes"] else 30 if duration["half"] else 60
            if duration["h"] and "." in duration["h"] and not duration["m"]:
                step = Decimal(60) / 10 ** len(duration["h"].partition(".")[2])
            tolerance = step / 2 if duration["approx"] in {"约", "大概", "大约"} or duration["suffix"] else 0
            if abs(minutes - expected) > tolerance:
                part = part[:duration.start("amount")] + f"{expected}分钟" + part[duration.end("amount"):]
            output.append(part if "计划" in part else part + "（按计划时刻计算）")
            continue
        prices = ({s["label"] + "单张": s.get("price_fen") for s in item.get("seats", [])}
                  if kind == "rail" else {"单人裸票": item.get("per_traveler_base_fen")})
        for label, fen in prices.items():
            price = re.fullmatch(re.escape(label) + rf"(?:参考价|参考|约为|约|为)?({NUM})(元|块钱)", part)
            if price and fen is not None and item.get("currency") == "CNY":
                if quantity(price[1]) != Decimal(fen) / 100:
                    part = part[:price.start(1)] + format(Decimal(fen) / 100, "f") + part[price.end(1):]
                output.append(part)
                break
    if output:
        return subject + "，" + "，".join(output) + "。"
    return None


def checked_advice(clause, rows):
    match = re.fullmatch(
        r"(?:如果|若)?(?:你|您)?(?:更|比较)?"
        r"(时间比较紧|赶时间|在意出行时间|看重出行时间|在意在途时间|想少花时间|想省时间|不想处理机场流程|想避开机场流程|"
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
            return min(planned_minutes(i) for i in items)
        if any(planned_minutes(item) is None for item in (*trains, *flights)):
            return False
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
        city_ref = data.get("origin_basis") == "city_reference_people_square"
        origin_pattern = r"(?:上海)?人民广场(?:（城市参考点）)?" if city_ref else place_names(origin, data.get("origin_id"))
        destination = place_names(data["destination"], data.get("destination_id"))
        route = rf"(?:从)?{origin_pattern}(?:到|去|至){destination}[，,]?"
        modes = r"(?:驾车|开车|自驾)" if mode == "驾车" else r"(?:步行|走路)"
        distance = re.fullmatch(route + modes + rf"(?:距离|路程)?(?:大约|约)({NUM})(公里|千米|米)[。；]?", clause)
        if distance and data.get("distance_m") is not None:
            scale = 1 if distance[2] == "米" else 1000
            value = Decimal(data["distance_m"]) / scale
            amount = quantity(distance[1])
            if amount is None or abs(amount - value) > Decimal("0.5") / (10 ** len(distance[1].partition(".")[2])):
                clause = clause[:distance.start(1)] + format(value, "f") + clause[distance.end(1):]
            return clause.rstrip("。；") + "。" + fact
        minutes = re.fullmatch(route + modes + rf"(?:估计|预计|估时约|大概|大约|约)\s*({NUM})\s*分钟[。；]?", clause)
        if minutes:
            expected = (data["duration_s"] + 59) // 60
            if quantity(minutes[1]) != expected:
                clause = clause[:minutes.start(1)] + str(expected) + clause[minutes.end(1):]
            scope = "起点为城市参考点。" if city_ref and "城市参考点" not in clause else ""
            return clause.rstrip("。；") + "。" + scope + fact.partition("分钟")[2].lstrip("。；")
        return None
    items = data.get("trains") or data.get("options") or []
    for item in items:
        rail = row["name"] == "get-tickets"
        if rail:
            start, end = place_names(data["origin"], None), place_names(data["destination"], None)
        elif item.get("legs"):
            first, last = item["legs"][0]["from_id"], item["legs"][-1]["to_id"]
            start, end = place_names(first, first.lower()), place_names(last, last.lower())
        else:
            continue
        movement = r"(?:到|开往|至)" if rail else r"(?:到|飞往|至)"
        if re.fullmatch(re.escape(item["number"]) + rf"从{start}{movement}{end}[。；]?", clause):
            return clause.rstrip("；。") + "。" + fact
        depart = r"(?:发车|出发)" if rail else r"(?:出发|起飞)"
        arrive = r"(?:到达|抵达|到站)" if rail else r"(?:到达|抵达|落地)"
        match = re.fullmatch(r"(?:可以坐|可以看|可选|乘坐)?" + re.escape(item["number"])
                             + rf"[，,\s]*(\d\d:\d\d){depart}[，,、](\d\d:\d\d){arrive}[。；]?", clause)
        if not match:
            match = re.fullmatch(re.escape(item["number"]) + r"[：:，,\s]*(\d{1,2}[:：]\d\d)\s*(?:至|到|[-–—~～])\s*(\d{1,2}[:：]\d\d)[。；]?", clause)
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
    services = service_items(rows)
    advice, claims, order, rendered = [], [], [], {}
    previous = None
    for clause in re.findall(r"[^。；;\n]+[。；;]?", text):
        clause = clause.strip()
        linked = clause
        if previous:
            kind, item = previous
            pronoun = r"^(?:这趟车|该车次)" if kind == "rail" else r"^(?:这班航班|该航班)"
            linked = re.sub(pronoun, item["number"], clause, count=1)
        named = [(kind, item) for kind, item in services if re.match(
            r"(?:列车|航班|高铁)?\s*" + re.escape(item["number"]) + r"(?![a-zA-Z0-9])", linked)]
        previous = None
        if checked := checked_difference(clause, services) or checked_claims(linked, services):
            previous = named[0] if len(named) == 1 else None
            claims.append(checked)
            continue
        if checked_advice(clause, rows):
            advice.append(clause)
            continue
        matches = [(i, checked) for i, row in enumerate(rows) if (checked := checked_leg(clause, row, facts[i]))]
        if len(matches) == 1:
            index, checked = matches[0]
            if index not in rendered:
                rendered[index] = checked
                order.append(index)
    comparing = {"search_flights", "get-tickets"} <= {row["name"] for row in rows}
    if not advice and not claims and not rendered:
        return None
    if comparing:
        for index, row in enumerate(rows):
            sentences = rendered.get(index, facts[index])
            for repeated in ("接驳、缓冲、门到门耗时和总价待核实。", "机场接驳、候机缓冲和门到门总价待核实。"):
                sentences = sentences.replace(repeated, "")
            rendered[index] = sentences.strip()
    lines = ["".join(advice), *claims, *(rendered.get(i, facts[i]) for i in dict.fromkeys([*order, *range(len(rows))]))]
    if comparing:
        if any("时间" in item for item in advice):
            lines[0] += "这里比较的是列车和航班的在途时间。"
        lines.append("两种方式的候车或候机缓冲、到达后的接驳仍待核实，暂时无法比较门到门总时长和全程费用。")
    return "\n".join(filter(None, lines))
