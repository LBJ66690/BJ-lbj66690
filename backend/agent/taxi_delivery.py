"""Check selected taxi quote amounts in their vehicle and route context."""
from decimal import Decimal
import re


_RANGE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*元?\s*[-–—~～至到]\s*([0-9]+(?:\.[0-9]+)?)\s*元")
# Unbound quantities, bookings, amenities, waiting times, fees or other assertions never pass.
_WORDS = re.compile(
    r"(?:你选的|您选的|已选的|从|到|去|出发|上车|下车|前往|这一程|这段路|这一趟|这趟|"
    r"车型|型车|型|车|整车|全车|一辆车|报价|价格|行前|预估|预计|估价|估算|约为|大约|约|区间|"
    r"为|是|的|在|之间|费用|这次|目前|这只是|这是|参考|实际|最终|以叫车页面为准|以平台为准|"
    r"不是最终扣款|不按人数乘算|并非按人收费|不是每人|未下单|没有下单|尚未叫车|还没叫车|"
    r"我建议|我会|推荐|优先|先看|考虑|可选|选|如果|想|看重|预算|控制预算|省钱|更省钱|"
    r"只看车费|比较|对比|更划算|更便宜|更低|最低|较低|更贵|较高|"
    r"再|可以|你|您|的话|而|或|和|另一个选择|另外|则|每辆|按|计价|计费|"
    r"[\s，、。;；:：,（）()‘’“”「」*\-])"
)


def taxi_text(text, data):
    """Admit a natural quote or repair a single unambiguous vehicle's numeric range."""
    origin, destination = data.get("from_label"), data.get("to_label")
    if not origin or not destination:
        return None
    connection = r"(?:出发|上车)?[，,\s]*(?:前往|到|去|→)\s*"
    if (not re.search(re.escape(origin) + connection + re.escape(destination), text)
            or re.search(re.escape(destination) + connection + re.escape(origin), text)):
        return None
    qualified = re.sub(r"不是最终扣款|(?:实际|最终)(?:价格|费用|车费|扣款)?以(?:叫车页面|平台)为准", "", text)
    if re.search(r"实际|最终", qualified):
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
            if tuple(Decimal(v) * 100 for v in price.groups()) != verified:
                interval = "–".join(f"{v / 100:g}" for v in verified) + " 元"
                segment = segment.replace(price[0], interval, 1)
            rest = rest[:price.start()] + rest[price.end():]
        if re.search("省钱|划算|便宜|更低|最低|较低|更贵|较高", rest):
            if len(named) != 1:
                return None
            offer = offers[named[0]]
            higher = bool(re.search("更贵|较高", rest))
            if any((offer[k] < row[k] if higher else offer[k] > row[k])
                   for row in offers.values() for k in ("min_fen", "max_fen")):
                return None
        for name in named:
            rest = rest.replace(name, "")
        if _WORDS.sub("", rest):
            return None
        output.append(segment)
    if seen != set(offers) or not re.search(r"整车|全车|一辆车", text):
        return None
    natural = "".join(output)
    if not re.search(r"预估|估价|估算|预计|参考", natural):
        natural += "\n这是整车预估价，实际以叫车页面为准。"
    return natural
