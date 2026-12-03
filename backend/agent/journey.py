"""Resolve the directed endpoints of a travel request and retain explicit corrections."""
import re

from travel_catalog import public_catalog

MAP_REQUEST = re.compile(r"怎么(?:走|去|到)|如何(?:走|去|到)|路线|步行|走路|走到|驾车")
TAXI_REQUEST = re.compile(r"打车|网约车|出租车|上下车点")
PAIR = re.compile(r"([^，。！？；,\n]{1,55}?)\s*(?:到|至|前往|去|飞往|飞(?!常准)(?=[\u4e00-\u9fff]))\s*([^，。！？；,\n]{1,55})")
ORIGIN = re.compile(r"(?:从|由)\s*([^，。！？；,\n]{1,55}?)\s*(?:出发|启程)")
DESTINATION = re.compile(
    r"(?:^|[，。！？；,])\s*(?:(?:改(?:成|为)?)?(?:到|去|前往)|(?:目的地|终点)(?:改成|改为|是))\s*([^，。！？；,\n]{1,55})")
MODIFIERS = re.compile(r"怎么|如何|步行|走路|驾车|打车|网约车|出租车|高铁(?!站)|动车|火车(?!站)|机票|航班|飞机|的(?:票|铁路|高铁)|(?:的)?[一二]等座|大概(?:要)?多久|要多久|需要多久|多少钱|出发|[?？]")


def endpoint(directory, raw, *, origin=False):
    raw = raw.strip()
    if not origin:
        raw = MODIFIERS.split(raw, maxsplit=1)[0].strip()
    if not raw:
        return None
    normalized = raw.replace("国际机场", "机场")
    direct = directory.resolve(raw) or directory.resolve(normalized) or directory.resolve(normalized.lower())
    if not direct:
        anchors = [(len(name), item) for item in directory.entities.values()
                   if item.kind != "line_direction" for name in (item.label, *item.aliases)
                   if (normalized.endswith(name) if origin else normalized.startswith(name))
                   or normalized.startswith((item.region or "") + name)
                   or normalized.startswith((item.county or "") + name)]
        longest = max((length for length, _ in anchors), default=0)
        direct = list({item.id: item for length, item in anchors if length == longest}.values())
        if not origin and re.search(r"(?:东|西|南|北|入口|停车场|出站口|站台|航站楼)", normalized):
            # A qualified endpoint needs a matching qualified catalog name.
            direct = [item for item in direct if any(normalized.endswith(name)
                      or re.match(re.escape(name) + r"(?:的|，|$)", normalized)
                      for name in (item.label, *item.aliases))]
    # The canonical label of a POI can also be an alias for several of its entrances.
    exact = [item for item in direct if item.label in (raw, normalized)]
    if len(exact) == 1:
        direct = exact
    if len(direct) > 1:
        parents = [item for item in direct if all(x.id == item.id or x.parent_id == item.id for x in direct)]
        direct = parents or direct
    if "甲秀楼" in raw and "附近" in raw:
        direct = [directory.get("jiaxiulou")]
    return {"text": raw, "ids": [item.id for item in direct]}


def parse_route(text, directory=None):
    directory = directory or public_catalog()
    values = {}
    start = ORIGIN.search(text)
    if start:
        values["origin"] = endpoint(directory, start[1], origin=True)
        if text[start.end():].lstrip().startswith(("到", "去", "至", "前往")):
            values["destination"] = endpoint(directory, re.sub(
                r"^\s*(?:到|去|至|前往)", "", text[start.end():]).split("，")[0])
    arrived = re.search(r"(?:刚到|已到|现在在|目前在)\s*([^，。！？；,\n]+)[，,]\s*(?:步行|走路|走)到\s*([^，。！？；,\n]+)", text)
    if arrived:
        values.setdefault("origin", endpoint(directory, arrived[1], origin=True))
        values.setdefault("destination", endpoint(directory, arrived[2]))
    for clause in re.split(r"[，。！？；,\n]", text):
        candidate = PAIR.search(clause)
        if not candidate or re.search(r"\d$|出发$", candidate[1]):
            continue
        first = re.sub(r"^.*(?:从|由)\s*", "", candidate[1]).strip()
        first = re.sub(r"(?:步行|驾车|打车|坐车|开车|乘车|坐高铁|乘高铁)$", "", first)
        last = candidate[2].strip()
        if not first or re.fullmatch(r"(?:改(?:成|为)?|想|我要|我要先|我想|准备|计划|打算)", first):
            continue
        # Ignore date ranges and incidental uses of 到 without a place on either side.
        a, b = endpoint(directory, first, origin=True), endpoint(directory, last)
        if a and b and (a["ids"] or b["ids"]):
            values.setdefault("origin", a)
            values.setdefault("destination", b)
            break
    if "destination" not in values and (target := DESTINATION.search(text)):
        values["destination"] = endpoint(directory, target[1])
    if re.search(r"步行|走路|走到", text):
        values["mode"] = "walk"
    elif re.search(r"驾车|开车|自驾", text):
        values["mode"] = "car"
    return {key: value for key, value in values.items() if value is not None}


def location(directory, route, side):
    ids = route.get(side, {}).get("ids", [])
    return directory.get(ids[0]) if len(ids) == 1 else None


def route_point(directory, point):
    if point is not None and point.id == "jiaxiulou":
        return directory.get("jiaxiu-entry")
    return point if point and point.coordinates else None


def route_matches(directory, asked, point, reference=None):
    if point is None:
        return False
    matches = directory.resolve(asked) or directory.resolve(asked.replace("国际机场", "机场"))
    if point in matches or (reference is not None and reference in matches):
        return True
    return point.id == "jiaxiulou" and "甲秀楼" in asked and "附近" in asked


def selection_index(text, waiting_choice=None):
    if waiting_choice and waiting_choice.get("options"):
        label = text.strip().rstrip("。！!").strip()
        labels = [row["label"] for row in waiting_choice.get("options", ())]
        for candidate in (label, label.removeprefix("选择").strip(), label.removeprefix("选").strip()):
            if labels.count(candidate) == 1:
                return labels.index(candidate) + 1
    matches = re.fullmatch(r"\s*(?:选(?:择)?\s*)?(?:第\s*)?([0-9零一二两三四五六七八九十]+)\s*(?:个|项)?[。！!]?\s*", text)
    if matches:
        from .memory import number
        return number(matches[1])
    return None


NUMERIC_INPUT_FIELDS = frozenset({"adults", "children", "travelers_total", "days", "child_ages"})


def numeric_answer(text):
    if re.fullmatch(r"\s*[0-9零一二两三四五六七八九十]+[。！!]?\s*", text):
        return selection_index(text)
    return None

