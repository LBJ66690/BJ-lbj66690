"""Check one forecast against the observation that the visitor's question resolved to."""
import re

from .dates import date_spans


_NUMBER = r"-?\d+(?:\.\d+)?"
_RANGE = re.compile(rf"(?P<low>{_NUMBER})\s*(?:℃|°C|度)?\s*(?:至|到|[–—~～-])\s*(?P<high>{_NUMBER})\s*(?:℃|°C|摄氏度|度)", re.I)
_RAIN = re.compile(r"(?:最大|最高)?(?:降水|降雨|下雨)(?:的)?(?:概率|几率|可能性)(?:约为|大约|约|是|为|有|可达|达|：|:)?\s*(?P<pct>\d+(?:\.\d+)?)\s*[%％]")
# Once the actual data is masked, only connective language or non-factual advice may remain.
_WEATHER_WORDS = re.compile(r"预计会在|大概|大致在|预计在|一带|附近|当天的|天气预报|预报网格|天气|预报|气温|温度|预计|预测|摄氏|大约|上下|之间|左右|范围|覆盖|来源|显示|数据|提供|根据|来自|参考|这份|这次|当天|大致|为|约|在|的|是|由|从|到|和|至")
# Scan individual tokens once, without backtracking through repeated overlapping alternatives.
_ADVICE = re.compile(r"建议|最好|可以|记得|不妨|出门|出发|路上|随身|还是|你|您|先|时|带上|带把|带一把|"
                     r"带|一把|把|穿件|穿上|穿|件|薄外套|或|毛衣|即可|也合适|也可|也|合适|加件|外套|折叠伞|雨伞|雨具|"
                     r"备一件|一件|轻薄|防水|小伞|伞|备用|备着|以防下雨|比较稳妥|更稳妥|更踏实|更安心|比较安心|方便些|方便|会更|会|"
                     r"些|吧|哦|了|稳妥|保险|灵活一些|安排得|户外活动|给户外行程留点弹性|"
                     r"临出门再看一眼预报|临近出发再看一次预报")
_RAIN_LIKELY = re.compile(r"(?:下雨|降雨|降水|雨)(?:的)?(?:可能性|概率|几率|机会)(?:比较|相对|偏|较)?(?:大|高|不小|不低)")
_RAIN_UNLIKELY = re.compile(r"(?:下雨|降雨|降水)(?:的)?(?:可能性|概率|几率)(?:比较|相对|偏|较)?(?:低|小|不高)")
_TEMPERATURE = re.compile(rf"({_NUMBER})\s*(?:℃|°C|摄氏度)", re.I)


def forecast_claims_supported(text, forecasts):
    """Check weather values without removing unrelated clauses in a mixed reply."""
    if not forecasts:
        return True
    temperatures = {tuple(row["temperature_c"]) for row in forecasts}
    endpoints = {value for pair in temperatures for value in pair}
    probabilities = {row["rain_probability_pct"] for row in forecasts}
    if any(tuple(float(match[key]) for key in ("low", "high")) not in temperatures
           for match in _RANGE.finditer(text)):
        return False
    return (
        all(float(value) in endpoints for value in _TEMPERATURE.findall(_RANGE.sub("", text)))
        and all(float(match["pct"]) in probabilities for match in _RAIN.finditer(text))
    )


def forecast_text(draft, data, question):
    """Preserve a scoped forecast. Correct only unambiguous numbers with explicit units."""
    low, high = data["temperature_c"]
    ranges = list(_RANGE.finditer(draft))
    rains = list(_RAIN.finditer(draft))
    if len(ranges) != 1 or len(rains) != 1:
        return None
    replacements = []
    for match, key, value in ((ranges[0], "low", low), (ranges[0], "high", high),
                              (rains[0], "pct", data["rain_probability_pct"])):
        if float(match[key]) != value:
            replacements.append((*match.span(key), str(value)))
    corrected = draft
    for start, stop, value in sorted(replacements, reverse=True):
        corrected = corrected[:start] + value + corrected[stop:]

    # Keep clause boundaries so an unsupported aside does not erase an otherwise
    # grounded answer. An ambiguous date/place or a negated primary claim fails closed.
    place = data["location"]
    coverage = data.get("coverage") or ""
    labels = [place, "贵阳"] if place == "贵阳市区" else [place]
    if place == "浮玉桥南端步行口" and "甲秀楼" in question:
        labels.extend(("贵阳甲秀楼一带", "贵阳甲秀楼附近", "贵阳甲秀楼", "甲秀楼一带", "甲秀楼附近", "甲秀楼"))
    kept = []
    has_day = has_place = has_coverage = has_source = False
    for clause in re.findall(r"[^。，,！？!?；;\n]+[。，,！？!?；;\n]*", corrected):
        rest = _RAIN.sub("", _RANGE.sub("", clause))
        has_primary = rest != clause
        spans = date_spans(rest)
        if any(s.start.isoformat() != data["date"] or s.start != s.end for s in spans):
            return None
        for span in reversed(spans):
            rest = rest[:span.offset] + rest[span.stop:]
        covers = bool(coverage and coverage in rest)
        if covers:
            rest = rest.replace(coverage, "")
        located = any(label in rest for label in labels)
        for label in labels:
            rest = rest.replace(label, "")
        sourced = "open-meteo" in rest.lower()
        rest = re.sub("open-meteo", "", rest, flags=re.I)
        plain = re.sub(r"[\s。！？!?；;，,、：:（）()【】*]+", "", rest)
        likely = data["rain_probability_pct"] >= 60 and _RAIN_LIKELY.fullmatch(plain)
        unlikely = data["rain_probability_pct"] <= 30 and _RAIN_UNLIKELY.fullmatch(plain)
        if plain and _ADVICE.sub("", plain) and _WEATHER_WORDS.sub("", plain) and not (likely or unlikely):
            if not has_primary and not spans and re.match(r"(?:本次|这份|该)?(?:天气)?(?:预报)?(?:覆盖|来源|数据来源)", clause.strip()):
                # Keep the forecast, replace only this separate attribution with the tool's metadata.
                continue
            if (has_primary or spans or located or covers or sourced
                    or re.search(r"其实|而是|相反|不会下雨|不可能下雨|保证|一定|肯定", plain)):
                return None
            continue
        kept.append(clause)
        has_place |= located
        has_day |= bool(spans)
        has_coverage |= covers
        has_source |= sourced
    corrected = "".join(kept).strip().rstrip("，,；;")
    if not corrected:
        return None
    if corrected[-1] not in "。！？!?":
        corrected += "。"
    additions = []
    if not has_place or not has_day:
        additions.append(f"{place} {data['date']} 的预报")
    if coverage and not has_coverage:
        additions.append("覆盖" + coverage)
    if not has_source:
        additions.append("来源 Open-Meteo")
    if "伞" in question and "伞" not in corrected:
        additions.append("可以随身带把伞备用")
    return corrected + ("\n" + "，".join(additions) + "。" if additions else "")
