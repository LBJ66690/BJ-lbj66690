"""Check selected taxi quote amounts in their vehicle and route context."""
from decimal import Decimal
import re


_RANGE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*元?\s*[-–—~～至到]\s*([0-9]+(?:\.[0-9]+)?)\s*元")


_PLANNING_BUFFER = re.compile(
    r"(?:建议|可以)(?:出发前|上车前|换乘前)?\s*(?:预留|留出|多留)\s*"
    r"(?:[0-9０-９]+|[一二两三四五六七八九十百]+)\s*(?:分钟|小时)(?:的)?\s*(?:缓冲|余量)"
)


def taxi_text(text, data, *, conflicts=None):
    """Admit a natural quote or repair a single unambiguous vehicle's numeric range."""
    origin, destination = data.get("from_label"), data.get("to_label")
    if not origin or not destination:
        return None
    connection = r"(?:出发|上车)?[，,\s]*(?:前往|到|去|→)\s*"
    if (not re.search(re.escape(origin) + connection + re.escape(destination), text)
            or re.search(re.escape(destination) + connection + re.escape(origin), text)):
        return None
    # A price caveat may say "实际价格会变化". A final charge, booking or per-person
    # price attached to this estimate would change the meaning of the supplier data.
    claims = re.sub(r"不是每人|并非按人收费|不按人数乘算|不是最终扣款", "", text)
    if re.search(r"每人|人均|平摊|(?:实际|最终)(?:价格|费用|车费|扣款)?(?:为|是|约|[：:])?\s*[\d¥￥]|"
                 r"已(?:经)?(?:为你|为您|帮你|替你)?(?:叫车|叫到车|下单|预订|订车|付款|派车|保存|取消)|保证|免费", claims):
        return None
    offers = {option["vehicle_class"]: option for option in data.get("options", ())}
    if not offers or len(offers) != len(data["options"]):
        return None
    seen = set()
    output = []
    # A comma starts a new price only when it introduces a named vehicle.
    vehicle = "|".join(re.escape(name) for name in offers)
    boundary = rf"(?<=[。！？；;\n])|(?<=[，,])(?=\s*(?:而|另外|则)?\s*(?:{vehicle}))"
    for segment in filter(None, re.split(boundary, text)):
        rest = segment.replace(origin, "").replace(destination, "")
        for key in ("departure_at", "checked_at"):
            value = data.get(key)
            if value:
                rest = rest.replace(value[:16].replace("T", " "), "")
        named = [name for name in offers if name in rest]
        prices = list(_RANGE.finditer(rest))
        if prices:
            if len(named) != 1 or len(prices) != 1 or named[0] in seen:
                return None
            name, = named
            offer = offers[name]
            price = prices[0]
            if rest.index(name) > price.start():
                return None
            seen.add(name)
            verified = (offer["min_fen"], offer["max_fen"])
            claimed = tuple(Decimal(v) * 100 for v in price.groups())
            if claimed != verified:
                if conflicts is not None:
                    conflicts.append({"code": "claim_conflict", "field": "taxi.range_fen",
                                      "vehicle_class": name, "expected": list(verified),
                                      "actual": [int(v) if v == int(v) else float(v) for v in claimed]})
                    return None
                interval = "–".join(f"{v / 100:g}" for v in verified) + " 元"
                segment = segment.replace(price[0], interval, 1)
            rest = rest[:price.start()] + rest[price.end():]
        if re.search("省钱|划算|便宜|更低|最低|较低|更贵|较高|最贵|最高", rest):
            bounds = ("min_fen", "max_fen")
            if re.search("起步价|起价|下限", rest):
                bounds = ("min_fen",)
            elif re.search("封顶价|上限", rest):
                bounds = ("max_fen",)
            extreme = max if re.search("更贵|较高|最贵|最高", rest) else min
            if len(named) != 1 or any(offers[named[0]][key] != extreme(o[key] for o in offers.values())
                                      for key in bounds):
                if prices:
                    return None
                continue
        for name in named:
            rest = rest.replace(name, "")
        # With endpoint labels, verified timestamps and fares removed, any remaining
        # numeric claim (distance, duration, discount or extra charge) has no evidence.
        numeric_claims = rest
        if not re.search(r"(?:官方|平台|供应商)(?:的)?(?:规定|要求|建议)", rest):
            numeric_claims = _PLANNING_BUFFER.sub("", rest)
        if re.search(r"\d|[一二两三四五六七八九十百千]+\s*(?:元|块钱|公里|分钟|小时|折)", numeric_claims):
            if conflicts is not None:
                conflicts.append({"code": "unverified_taxi_claim", "field": "taxi.numeric_claim",
                                  "actual": segment.strip()})
                return None
            if prices:
                return None
            continue
        output.append(segment)
    if seen != set(offers) or not re.search(r"整车|全车|一辆车", text):
        return None
    natural = "".join(output).strip()
    if origin not in natural or destination not in natural:
        natural = f"从{origin}到{destination}，" + natural
    if not re.search(r"预估|估价|估算|预计|参考", natural):
        natural += "\n这是整车预估价，实际以叫车页面为准。"
    return natural
