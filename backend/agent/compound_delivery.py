"""Assemble one model draft from independently verified parts of a compound request."""
import re

from .task_state import CAPABILITIES


def _gap_text(goal, clauses):
    """A failed search establishes no travel fact. Admit only a matching failure explanation."""
    subject = goal.deliverable.removeprefix("查")
    reason = goal.blocked_reason
    for index, clause in enumerate(clauses):
        if subject not in clause:
            continue
        plain = clause.strip().rstrip("。；！")
        match = re.fullmatch(re.escape(subject) +
                             r"(?:这次|本次|暂时|目前)?(?:的)?(?:服务|查询|结果)?(?:没查到|未查到|暂时查不到|超时)"
                             r"(?:[，,](?:可以|建议)?(?:稍后|晚点|过一会儿)再(?:查|看看)(?:房型|酒店|一下)?)?", plain)
        if match and ("超时" not in plain or reason == "timeout"):
            clauses[index] = ""
            return clause.strip()
    if reason == "timeout":
        return f"{subject}查询超时，可以稍后再查。"
    return f"这次还没查到{subject}的可用结果。"


def _single_question(field, expected, clauses):
    accepted = expected
    # These alternatives ask for exactly the server-bound slot; other fields use the
    # authoritative question until there is an equally precise equivalence check.
    alternatives = {"child_ages": r"(?:请问)?(?:同行的?)?(?:小朋友|孩子|儿童)(?:分别|今年)?(?:几岁|多大)(?:了|呢)?",
                    "route_origin": r"(?:请问)?(?:你们?|您)?(?:打算|准备|想)?从(?:哪里|哪儿|什么地方)出发"}
    for i, clause in enumerate(clauses):
        if "？" in clause or "?" in clause:
            if field in alternatives and re.fullmatch(alternatives[field], clause.strip().rstrip("？?")):
                accepted = clause.strip()
            clauses[i] = ""
    return accepted


def _bound_passage(clauses, row, question):
    """Find a contiguous model passage belonging to this single supplier observation."""
    from .forecast_delivery import forecast_text
    from .hotel_delivery import grounded_hotel

    data = row["observed"]
    weather = row["name"] == "weather_forecast"
    anchors = ["%", "％"] if weather else [r["label"] for r in data.get("candidates", []) if r.get("label")]
    other_topics = r"酒店|房型|机票|车次|路线|超时" if weather else r"降雨|气温|天气|航班|高铁|超时"
    for start, clause in enumerate(clauses):
        if not clause or "\x00" in clause:
            continue
        for end in range(min(start + 8, len(clauses)), start, -1):
            span = clauses[start:end]
            if any(not item or "\x00" in item for item in span):
                continue
            passage = "".join(span)
            if not any(anchor in passage for anchor in anchors) or re.search(other_topics, passage):
                continue
            checked = forecast_text(passage, data, question) if weather else grounded_hotel(passage, data)
            if checked:
                return start, end, checked
    return None


def compound_draft(composer, result, task):
    """Return a vetted packet or defer to existing domain-specific verification."""
    from .protocol import reply
    from .runtime import partial_from_observations

    draft, kind, refs = composer.draft
    trace = result["trace"]
    rows = [r for r in trace["tools"] if r.get("status") == "PASS" and r.get("observation_evidence_id")]
    ids = [r["observation_evidence_id"] for r in rows]
    if not ids or refs != set(ids):
        return None
    # Historical scope, evidence pagination and candidate identities have dedicated
    # delivery rules. A compound response must not generalize those scopes.
    eligible = {"weather.forecast", "hotel.search", "map.route", "rail.tickets", "flight.search"}
    choosing = result["result"]["kind"] == "candidate_choices"
    if choosing:
        if result["result"]["task"] != "taxi_quote":
            return None
        eligible.add("taxi.quote")
    if not task.goals.keys() <= eligible:
        return None
    active = {CAPABILITIES[name][1] for name in task.goals}
    if any(r["name"] not in active for r in rows):
        return None
    if choosing:
        # The card owns the numbered list, its scope and the single-use selection token.
        rows = [r for r in rows if r["name"] != "taxi_points"]

    # Keep already expanded/verified fact blocks intact, including punctuation
    # inside room terms or decimal amounts. Mark them before splitting free prose.
    blocks = {}
    checked_facts = []
    text = draft
    if "\x00" in text:
        return None
    for i, row in enumerate(rows):
        fact = partial_from_observations([row], ending="").strip()
        if not fact:
            return None
        checked_facts.append(fact)
        marker = f"\x00{i}\x00"
        if fact in text:
            text = text.replace(fact, marker, 1)
            blocks[marker] = fact
    clauses = [part.strip() for part in re.findall(r"\x00\d+\x00|[^。！？?；\n\x00]+[。！？?；]?", text) if part.strip()]
    if len(clauses) > 48:
        return None
    missing = ("choice", result["assistant_text"]) if choosing else task.clarification()
    inquiry = _single_question(*missing, clauses) if missing else ""
    if not missing and kind == "clarification":
        return None
    gaps = [_gap_text(goal, clauses) for goal in task.goals.values()
            if goal.status not in {"satisfied", "partial", "needs_input"}]
    supplements = []
    for i, row in enumerate(rows):
        marker = f"\x00{i}\x00"
        if row["name"] in {"route", "search_flights", "get-tickets"}:
            from .transport_delivery import checked_leg
            for pos, clause in enumerate(clauses):
                checked = checked_leg(clause, row, checked_facts[i])
                if checked:
                    if marker in blocks:
                        clauses[clauses.index(marker)] = ""
                    blocks[marker] = checked
                    clauses[pos] = marker
                    break
        if row["name"] in {"weather_forecast", "hotel_search"}:
            if sum(r["name"] == row["name"] for r in rows) != 1:
                # An unnamed rate or forecast cannot identify one of two dates or places.
                if marker not in blocks:
                    return None
                continue
            if bound := _bound_passage(clauses, row, composer.question):
                start, end, checked = bound
                if marker in blocks:
                    clauses[clauses.index(marker)] = ""
                clauses[start:end] = [marker]
                blocks[marker] = checked
        if marker not in blocks:
            supplements.append(checked_facts[i])
    # Only carry independent travel advice here. Any remaining factual prose or
    # unaccounted numeric claim defers to the stricter domain fallback.
    advice = re.compile(r"(?:(?:建议|可以|出门|先|再|决定|看|按|这份|预报|天气|住宿|住哪里|"
                        r"户外活动|户外行程|准备|带把伞|备把伞|把|安排得|灵活一些|[，、。！\s])+)")
    from .transport_delivery import checked_advice, checked_claims, checked_difference, service_items
    services = service_items(rows)
    recommendations = []
    ordered = []
    repaired = bool(supplements or trace.get("answer_guard"))
    for part in filter(None, clauses):
        if part in blocks:
            ordered.append(blocks[part])
        elif checked := checked_difference(part, services) or checked_claims(part, services):
            ordered.append(checked)
        elif checked_advice(part, rows):
            recommendations.append(part)
        elif advice.fullmatch(part) and any(r["name"] == "weather_forecast" for r in rows):
            ordered.append(part)
        else:
            # Unbound independent assertions are never shown alongside verified facts.
            repaired = True
    if not blocks and not (services and (recommendations or ordered)):
        return None
    body = "\n".join(filter(None, ["".join(recommendations), *ordered, *supplements, *gaps, inquiry]))
    if choosing:
        packet = result
        packet.update(assistant_text=body, evidence_ids=ids)
    else:
        state = result["state"]
        if missing:
            state = "needs_input"
        elif any(g.status != "satisfied" for g in task.goals.values()):
            state = "partial"
        packet = reply(result["run_id"], state, body, "clarification" if missing else "answer",
                       trace, result["uncertainties"], ids)
        if missing:
            packet["result"]["field"] = missing[0]
    packet["_composed_source"] = "agent_repaired" if repaired else "agent"
    return packet


def transport_packet(composer, result, task):
    from .protocol import reply
    from .runtime import partial_from_observations
    from .transport_delivery import GUARDS, TOOLS, transport_text

    trace = result["trace"]
    if (trace.get("answer_guard") not in GUARDS or result["result"]["kind"] != "answer"
            or task.clarification() or set(task.goals) - {"rail.tickets", "flight.search", "map.route"}):
        return None
    rows = [r for r in trace["tools"] if r.get("status") == "PASS" and r.get("observation_evidence_id")]
    if not rows or any(r["name"] not in TOOLS for r in rows):
        return None
    ids = [r["observation_evidence_id"] for r in rows]
    body = None
    if composer.draft:
        draft, kind, refs = composer.draft
        if kind in {"answer", "partial"} and refs == set(ids):
            body = transport_text(draft, rows)
    source = "agent_repaired" if body else "verified_fallback"
    if not body:
        body = partial_from_observations(rows, ending="").strip()
        if trace.get("answer_guard"):
            from .runtime import delivery_gap
            body = "\n".join(filter(None, (body, delivery_gap(trace["answer_guard"], body))))
    if not body:
        return None
    gaps = [("铁路实时查询尚未接入" if key == "rail.tickets" and
             trace.get("business_readiness", {}).get("get-tickets") == "not_configured" else goal.deliverable)
            for key, goal in task.goals.items() if goal.status not in {"satisfied", "partial"}]
    if gaps:
        body += "\n这次还没查到可用结果：" + "、".join(gaps) + "。"
    packet = reply(result["run_id"], "partial" if gaps else result["state"], body, "answer",
                   trace, result["uncertainties"], ids)
    packet["_composed_source"] = source
    return packet
