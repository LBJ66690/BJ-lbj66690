"""Bind hotel prose to a named supplier offer before it leaves ReplyComposer."""
from decimal import Decimal
import re


# Remaining words may express a preference or connect verified fields, but cannot introduce
# an amenity, quantity, transaction, different price unit or an unsupported hotel attribute.
CONNECTORS = re.compile(
    r"(?:我会|我更|我|更倾向于|更倾向|更推荐|推荐|建议|优先考虑|优先选|优先看|考虑|选择|看看|可以看|选|"
    r"如果你|如果|想住|想选|想要|喜欢|偏好|那就|的话|可以|首选|备选|比较适合|更适合|合适|你们|你|"
    r"原因是|因为|而且|它的|支持|另一家|这家|这间|房型是|房型为|房型|提供的是|提供|对应|退改条款为|退改条款|退改方面|"
    r"按目前的报价|从报价看|按报价|从房型看|入住|起住|起|的|是|为|和|或|可|按|住|看|选|"
    r"[\s，、。；：:;,.！？!？「」“”（）()\-—*])"
)
TOTAL = re.compile(r"(?:整段|整次|全程|入住|住宿|这次|这几晚|这两晚|两晚|三晚|四晚|\d+晚)?"
                   r"(?:入住总价|总价|总额|总共|一共|合计|共计)(?:是|为|约|一共|约为|要|需|共|只要)?\s*"
                   r"(?:[￥¥]\s*)?(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百千]+)\s*(?:元|块钱|块|CNY|USD)?")
UNKNOWN = re.compile(r"(?:这几家|两家|各家|整段|住宿|入住)?(?:入住总价|总价)(?:还|仍|暂时|目前)?"
                     r"(?:待核实|未知|未确认|无法确认|不能确认|还没给出|尚未确认)")
# Advice about what to verify is safe without an observed amenity or inventory claim.
CHECK_BEFORE_BOOKING = re.compile(
    r"(?:建议|可以|最好)?(?:预订前|订房前|下单前)?(?:先|再)?(?:向酒店|跟酒店)?(?:确认|询问|核实|问清)"
    r"(?:一下)?(?:房间是否临街|是否有安静房间|能否安排背街房间|能否连续入住|是否需要换房|儿童入住要求)"
)
MONEY = r"(?:\d+(?:\.\d+)?)"


_PRICE = re.compile(
    r"(?:(?P<stay>入住总价|入住合计|住宿总价|全程住宿总价|整段(?:住宿|入住)?总价)|"
    r"每(?:晚|房晚)(?:参考价|参考|房价|报价|价格)?)\s*(?:约为|大约|约|为|是|：|:)?\s*"
    rf"(?P<amount>{MONEY})\s*(?P<currency>人民币|港元|美元|欧元|日元|元|CNY|HKD|USD|EUR|JPY)",
    re.I,
)
_CURRENCIES = {"人民币": "CNY", "元": "CNY", "港元": "HKD", "美元": "USD", "欧元": "EUR", "日元": "JPY"}


def hotel_claim_conflicts(text, tools):
    """Check explicit room prices when a specific observed offer can be identified."""
    offers = [(offer, row["observation_evidence_id"]) for row in tools
              if row.get("name") == "hotel_search" and row.get("status") == "PASS"
              and row.get("observation_evidence_id")
              for offer in row.get("observed", {}).get("candidates", ())
              if offer.get("label") and offer.get("currency")]
    if not offers:
        return []
    conflicts = []
    for clause in re.split(r"[。！？；;\n]", text):
        if re.match(r"^\s*(?:如果|若|假如|假设)", clause):
            continue
        previous_end = 0
        active = None
        for match in _PRICE.finditer(clause):
            context = clause[previous_end:match.start()]
            previous_end = match.end()
            named = [(offer, ref) for offer, ref in offers if offer["label"] in context]
            if named:
                active = named[0] if len(named) == 1 else None
            elif len(offers) == 1:
                active = offers[0]
            if active is None:
                continue
            offer, ref = active
            unit = match["currency"]
            currency = _CURRENCIES.get(unit, unit.upper())
            field = "stay_total_fen" if match["stay"] else "nightly_reference_fen"
            amount = Decimal(match["amount"]) * 100
            if currency != offer["currency"].upper():
                field, actual = "currency", currency
            elif amount != offer.get(field):
                actual = int(amount) if amount == int(amount) else float(amount)
            else:
                continue
            conflicts.append({"code": "claim_conflict", "field": "hotel." + field,
                              "expected": offer.get(field), "actual": actual,
                              "evidence_id": ref, "candidate": offer["label"]})
    return conflicts


def grounded_hotel(draft, observed):
    """Return checked prose or None if its scope or a factual assertion is ambiguous."""
    rows = observed.get("candidates", ())[:2]
    if (not rows or len({row["label"] for row in rows}) != len(rows)
            or any(not row.get("room_name") for row in rows)):
        return None
    found = [set() for _ in rows]
    active = 0 if len(rows) == 1 else None
    day = observed["check_in"]
    has_day = has_nights = False
    kept = []
    missing_total = []
    for clause in re.findall(r"[^，,。！？；;\n]+[，,。！？；;\n]*", draft):
        content = clause.strip(" ，,。！？；;\n")
        if CHECK_BEFORE_BOOKING.fullmatch(content):
            kept.append(clause)
            continue
        owners = [i for i, row in enumerate(rows) if row["label"] in content]
        if len(owners) > 1:
            return None
        if owners:
            active, = owners
        if active is not None and rows[active].get("stay_total_fen") is None:
            if TOTAL.fullmatch(content) or UNKNOWN.fullmatch(content):
                # Move the scoped unknown to one shared qualification; never multiply nightly prices.
                continue
        published = clause
        rest = content
        if day in rest:
            has_day = True
            rest = rest.replace(day, "")
        rest, nights_count = re.subn(rf"住\s*{observed['nights']}\s*晚", "", rest)
        has_nights |= bool(nights_count)
        if active is not None:
            row = rows[active]
            flags = found[active]
            for field in ("label", "room_name"):
                if row[field] in rest:
                    rest = rest.replace(row[field], "")
                    flags.add(field)
            terms = (row.get("cancellation") or {}).get("terms")
            if terms and terms in rest:
                flags.add("terms")
                rest = rest.replace(terms, "")
            unit = r"(?:元|人民币|CNY)" if row["currency"] == "CNY" else re.escape(row["currency"])
            for field, prefix in (
                ("nightly_reference_fen", r"(?:每晚|一晚|晚均|每房晚)(?:的)?(?:参考价|参考|约为|约|价格|报价|房价)?"),
                ("stay_total_fen", r"(?:入住总价|整段总价|入住合计)"),
            ):
                pattern = rf"{prefix}\s*(?:是|为|约)?\s*[￥¥]?\s*({MONEY})\s*{unit}"
                match = re.search(pattern, rest)
                if match:
                    if Decimal(match[1]) * 100 != row.get(field):
                        true_price = row.get(field)
                        if true_price is None:
                            return None
                        # Correct the matched assertion only; a known nightly price cannot supply a total.
                        corrected = match[0].replace(match[1], f"{true_price / 100:g}", 1)
                        published = published.replace(match[0], corrected, 1)
                    flags.add(field)
                    rest = rest[:match.start()] + rest[match.end():]
            comparison = re.search(r"(?:每晚(?:参考价|报价|房价)?|晚均价)(?:是|为)?(?:更便宜|最低|更低)", rest)
            if comparison:
                offers = observed["candidates"]
                comparable = all(item.get("currency") == row["currency"] and item.get("nightly_reference_fen") is not None
                                 for item in offers)
                if not comparable or len(offers) < 2 or any(row["nightly_reference_fen"] >= item["nightly_reference_fen"]
                                                           for item in offers if item is not row):
                    return None
                rest = rest[:comparison.start()] + rest[comparison.end():]
        if CONNECTORS.sub("", rest):
            return None
        kept.append(published)
    if not any("label" in flags for flags in found):
        return None
    text = "".join(kept).strip().rstrip("，,；;")
    if not text:
        return None
    context = [] if has_day else [f"{day} 入住"]
    if not has_nights:
        context.append(f"住 {observed['nights']} 晚")
    party = f"{observed['adults']} 位成人"
    if observed.get("children"):
        ages = "、".join(f"{age} 岁" for age in observed.get("child_ages", ()))
        party += f"、{observed['children']} 位儿童" + (f"（{ages}）" if ages else "")
    context.append(f"{party}，{observed['rooms']} 间房")
    notes = ["，".join(context) + "。"]
    for row, flags in zip(rows, found):
        details = []
        unit = "元" if row["currency"] == "CNY" else row["currency"]
        if "room_name" not in flags:
            details.append(row["room_name"])
        for field, label in (("nightly_reference_fen", "每晚参考"), ("stay_total_fen", "入住总价")):
            if field in flags:
                continue
            value = row.get(field)
            if value is None and field == "stay_total_fen":
                missing_total.append(row["label"])
            else:
                details.append(f"{label}待核实" if value is None else f"{label} {value / 100:g} {unit}")
        if "terms" not in flags:
            details.append((row.get("cancellation") or {}).get("terms") or "退改条款待核实")
        leg = row.get("next_stop_leg") or {}
        if leg.get("travel_min") is not None:
            details.append(f"到次日首站约 {leg['travel_min']} 分钟")
        if details:
            notes.append(row["label"] + "：" + "，".join(details) + "。")
    if missing_total:
        notes.append("、".join(missing_total) + "的入住总价待核实。")
    notes.append("税费、库存与家庭入住政策须另行确认，未订房。")
    return "\n".join([text, *notes])
