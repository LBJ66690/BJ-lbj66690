"""Validate weather claims that bind to measurable fields of the tool's return."""
from functools import lru_cache, partial
from operator import eq, ge, gt, le, lt
import re

from travel_catalog import public_catalog

from .dates import date_spans


_NUMBER = r"-?\d+(?:\.\d+)?"
_UNIT = r"(?:℃|°C|摄氏度|度)"
_RANGE = re.compile(
    rf"(?P<low>{_NUMBER})\s*{_UNIT}?\s*(?:至|到|[–—~～-])\s*(?P<high>{_NUMBER})\s*{_UNIT}", re.I)
_RAIN_SUBJECT = r"(?:最大|最高)?(?:降水|降雨|下雨)(?:的)?(?:概率|几率|可能性)"
_RAIN = re.compile(
    rf"{_RAIN_SUBJECT}\s*(?:约为|大约|约|是|为|有|可达|达到|达|：|:)?\s*"
    r"(?P<compare>超过|高于|低于|少于|至少|至多|不超过|不到|[<>≤≥])?\s*"
    r"(?P<pct>\d+(?:\.\d+)?)\s*[%％]")
_RAIN_REVERSED = re.compile(rf"(?P<pct>\d+(?:\.\d+)?)\s*[%％]\s*(?:的)?{_RAIN_SUBJECT}")
_TEMPERATURE = re.compile(
    rf"(?:(?P<bound>最高|最低)(?:气温|温度)?|(?P<subject>气温|温度))?"
    r"\s*(?:(?P<approx>约为|大约|约)|是|为|有|：|:)?\s*"
    r"(?P<compare>超过|高于|低于|少于|至少|至多|不超过|不到|[<>≤≥])?\s*"
    rf"(?P<value>{_NUMBER})\s*(?P<unit>{_UNIT})(?P<around>\s*左右)?", re.I)
_CERTAINTY = re.compile(
    r"(?:肯定|一定|保证|绝对|确定)(?:不会下雨|不下雨|无雨|会下雨|下雨)|(?:基本)?不会下雨|不可能下雨|全天无雨")
_COVERAGE = re.compile(r"(?:预报|天气)(?:的)?覆盖范围\s*(?:是|为|：|:)\s*(?P<area>[^，,。；;\n]+)")
_MEASUREMENT_TIME = re.compile(
    r"(?P<period>凌晨|早晨|早上|上午|中午|下午|傍晚|晚上|夜间|全天|当日)(?:的)?\s*"
    r"(?:(?:气温|温度)(?:约为|介于|为|约|在|是|：|:)?\s*)?$")
_CLOCK = r"(?:[01]?\d|2[0-3]):[0-5]\d"
_CLOCK_INTERVAL = re.compile(rf"(?<!\d)({_CLOCK})\s*(?:至|到|[–—~～-])\s*({_CLOCK})(?!\d)")
_INTERVAL_LABELS = {"早晨": "上午", "早上": "上午"}
_RAIN_MEASUREMENTS = {"rain_probability_pct", "rain_certainty"}
_DAY_MEASUREMENTS = _RAIN_MEASUREMENTS | {"temperature_c", "temperature_low_c",
                     "temperature_high_c", "temperature_point_c"}
_SENTENCES = re.compile(r"[^。！？；;\n]+")
_HYPOTHESIS = re.compile(r"(?:^|[，,:：])\s*(?:如果|假设|若|假如|一旦)[^\n，,。；]{0,24}$")
_CMP = {"超过": gt, "高于": gt, ">": gt, "低于": lt, "少于": lt, "不到": lt, "<": lt,
        "至少": ge, "≥": ge, "至多": le, "不超过": le, "≤": le}


@lru_cache(maxsize=1)
def _directory():
    return public_catalog()


@lru_cache(maxsize=1)
def _directory_names():
    return {name for entry in _directory().entities.values()
            if entry.kind in {"poi", "entrance", "city"} for name in (entry.label, *entry.aliases)
            if len(name) >= 2}


def _scopes(forecasts, question):
    scopes = []
    for row in forecasts:
        data = row.get("observed", row)
        location = data["location"]
        aliases = _directory().resolve(location)
        labels = {location, re.sub(r"(?:坐标周边|座标点|坐标点|市区)$", "", location)}
        if len(aliases) == 1:
            labels.update(name for name in aliases[0].aliases if len(_directory().resolve(name)) == 1)
        if place := row.get("parameters", {}).get("place"):
            labels.add(place)
        if location == "浮玉桥南端步行口" and "甲秀楼" in question:
            labels.add("甲秀楼")
        scopes.append((data, labels - {""}, row.get("observation_evidence_id")))
    return scopes


def _rounded_equals(expected, actual, *, places):
    return round(float(expected), places) == actual


def _measurements(sentence):
    matches = []
    for match in _RAIN.finditer(sentence):
        matches.append((match, "rain_probability_pct", float(match["pct"]), _CMP.get(match["compare"], eq)))
    for match in _RAIN_REVERSED.finditer(sentence):
        # A percent between two mentions is already accounted for by the leading mention.
        if not any(first.start("pct") == match.start("pct") for first, *_ in matches):
            matches.append((match, "rain_probability_pct", float(match["pct"]), eq))
    ranges = list(_RANGE.finditer(sentence))
    for match in ranges:
        matches.append((match, "temperature_c", [float(match["low"]), float(match["high"])], eq))
    for match in _TEMPERATURE.finditer(sentence):
        if any(pair.start() <= match.start() < pair.end() for pair in ranges):
            continue
        if match["unit"] == "度" and not (match["subject"] or match["bound"]):
            continue  # A bare degree may describe slope, direction or another non-weather dimension.
        field = {"最高": "temperature_high_c", "最低": "temperature_low_c"}.get(match["bound"], "temperature_point_c")
        compare = _CMP.get(match["compare"], eq)
        if compare is eq and (match["approx"] or match["around"]):
            compare = partial(_rounded_equals, places=len(match["value"].partition(".")[2]))
        matches.append((match, field, float(match["value"]), compare))
    for match in _CERTAINTY.finditer(sentence):
        denied = r"(?:不代表|不等于|不能保证|无法保证|并非|并不意味着)[^，,]{0,12}$|(?:不能|无法|不)\s*$"
        if not re.search(denied, sentence[:match.start()]):
            matches.append((match, "rain_certainty", match[0], eq))
    matches.extend((match, "coverage", match["area"].strip(), eq) for match in _COVERAGE.finditer(sentence))
    return sorted((item for item in matches if not _HYPOTHESIS.search(sentence[:item[0].start()])),
                  key=lambda item: item[0].start())


def _expected(data, field):
    if field == "temperature_low_c":
        return data["temperature_c"][0]
    if field == "temperature_high_c":
        return data["temperature_c"][1]
    if field == "temperature_point_c":
        return data["temperature_c"]
    if field == "rain_certainty":
        return {"rain_probability_pct": data["rain_probability_pct"]}
    return data.get(field)


def _matches(field, actual, expected, compare):
    if field == "temperature_point_c":
        return any(compare(endpoint, actual) for endpoint in expected)
    if field == "rain_certainty":
        return actual == "基本不会下雨" and expected["rain_probability_pct"] == 0
    if field == "coverage":
        return expected is not None and expected in actual
    if field in {"rain_probability_pct", "temperature_low_c", "temperature_high_c"}:
        return expected is not None and compare(float(expected), actual)
    return actual == expected


def _diagnostic(field, expected, actual, evidence_id):
    return {"code": "claim_conflict", "field": field, "expected": expected, "actual": actual,
            "evidence_id": evidence_id}


def _period_reading(data, period, interval):
    periods = data.get("weather_periods", {})
    label = _INTERVAL_LABELS.get(period, period) if interval else period
    reading = periods.get(label)
    if reading and (interval is None or (reading["from"], reading["through"]) == interval):
        return reading
    return None


def forecast_claim_conflicts(text, forecasts, question=""):
    """Return field conflicts with the available observations. Advice is left intact."""
    if not forecasts:
        return []
    scopes = _scopes(forecasts, question)
    names = _directory_names().union(*(labels for _, labels, _ in scopes))
    place_pattern = re.compile("|".join(re.escape(name) for name in sorted(names, key=lambda n: (-len(n), n))))
    issues = []
    for sentence_match in _SENTENCES.finditer(text):
        sentence = sentence_match[0]
        previous = 0
        date_label = None
        place_label = None
        period, interval = None, None
        for match, field, actual, compare in _measurements(sentence):
            # Bind only the metadata leading into this claim, not unrelated dates or places
            # which appear later in advice or around another forecast.
            segment = sentence[previous:match.start()]
            previous = match.end()
            if spans := date_spans(segment):
                span = spans[-1]
                date_label = (span.start.isoformat(), span.end.isoformat())
                period, interval = None, None
            if places := list(place_pattern.finditer(segment)):
                place_label = places[-1][0]
                period, interval = None, None
            if time_scope := _MEASUREMENT_TIME.search(segment):
                period, interval = time_scope["period"], None
            elif (clock_scope := _CLOCK_INTERVAL.search(segment)) and (
                    time_scope := _MEASUREMENT_TIME.search(segment[:clock_scope.start()].rstrip(" （("))):
                period = time_scope["period"]
                interval = tuple(value.zfill(5) for value in clock_scope.groups())
            candidates = scopes
            if place_label and field != "coverage":
                candidates = [scope for scope in scopes if place_label in scope[1]]
                if not candidates:
                    # A named reference point in a coverage/source clause does not retarget
                    # the forecast applied to the previously stated area.
                    candidates = [scope for scope in scopes if place_label in (scope[0].get("coverage") or "")]
                if not candidates:
                    issues.append(_diagnostic("location", scopes[0][0]["location"], place_label, scopes[0][2]))
                    continue
            if date_label:
                dated = [scope for scope in candidates if date_label[0] == date_label[1] == scope[0]["date"]]
                if not dated:
                    expected, _, ref = candidates[0]
                    actual_date = date_label[0] if date_label[0] == date_label[1] else list(date_label)
                    issues.append(_diagnostic("date", expected["date"], actual_date, ref))
                    continue
                candidates = dated
            if field in _DAY_MEASUREMENTS and (interval or period not in (None, "全天", "当日")):
                timed = [(reading, labels, ref) for data, labels, ref in candidates
                         if (reading := _period_reading(data, period, interval))]
                if timed:
                    candidates = timed
                else:
                    data, _, ref = candidates[0]
                    field = "rain_probability_period" if field in _RAIN_MEASUREMENTS else "temperature_period"
                    issues.append(_diagnostic(field, {"scope": "day", "date": data["date"]},
                                              interval or period, ref))
                    continue
            values = [(_expected(data, field), ref) for data, _, ref in candidates]
            if not any(_matches(field, actual, expected, compare) for expected, _ in values):
                expected, ref = values[0]
                issues.append(_diagnostic(field, expected, actual, ref))
    return issues


def forecast_unverified_claims(text):
    """Report specific factual weather statements when this run lacks a usable forecast."""
    return [{"code": "unverified_weather_claim", "field": field, "expected": None, "actual": actual,
             "evidence_id": None}
            for sentence in _SENTENCES.finditer(text) for _, field, actual, _ in _measurements(sentence[0])]


def forecast_measurement_fields(text):
    """Identify explicit weather evidence already present alongside a citation placeholder."""
    return {field for sentence in _SENTENCES.finditer(text) for _, field, _, _ in _measurements(sentence[0])}


def forecast_claims_supported(text, forecasts):
    """Compatibility check for callers that need a yes/no decision."""
    return not forecast_claim_conflicts(text, forecasts)


def forecast_text(draft, data, question):
    """Keep a valid model draft and append only missing forecast attribution."""
    if not draft.strip() or forecast_claim_conflicts(draft, [data], question):
        return None
    additions = []
    if data["location"] not in draft or data["date"] not in draft:
        additions.append(f"{data['location']} {data['date']} 的预报")
    if data.get("coverage") and data["coverage"] not in draft:
        additions.append("覆盖" + data["coverage"])
    if "open-meteo" not in draft.casefold():
        additions.append("来源 Open-Meteo")
    return draft + ("\n" + "，".join(additions) + "。" if additions else "")
