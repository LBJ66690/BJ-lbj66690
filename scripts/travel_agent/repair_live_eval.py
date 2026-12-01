"""Evaluate the preregistered R12 pilot through the local application's public API."""
from contextlib import contextmanager, nullcontext
from datetime import datetime
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from scripts.travel_agent.repair_batch_plan import SMOKE_IDS


class TrialBlocked(RuntimeError):
    """Shareable execution blocker code."""


def _progress(plan, rows, *, reason=None):
    counts = {label.lower(): sum(row["status"] == label for row in rows)
              for label in ("PASS", "FAIL", "BLOCKED", "SKIPPED")}
    goals = sum(row.get("goals_satisfied", 0) for row in rows)
    return {
        "status": "FAIL" if counts["fail"] else "PASS" if counts["pass"] == plan["planned"] else "BLOCKED",
        "reason": reason, "planned": plan["planned"], "executed": sum(row["executed"] for row in rows),
        "passed": counts["pass"], "failed": counts["fail"], "blocked": counts["blocked"],
        "reused_passes": sum(row["status"] == "PASS" and not row["executed"] for row in rows),
        "skipped": counts["skipped"], "expected_goal_count": plan["expected_goal_count"],
        "goals_satisfied": goals, "results": rows,
    }


def blocked_batch(plan, reason):
    rows = [{**case, "status": "BLOCKED", "executed": False, "reason": reason}
            for case in plan["scenarios"]]
    return {**_progress(plan, rows, reason=reason), "model_http_requests": 0,
            "external_business_requests": 0, "cost_amount": None}


def run_pilot(plan, execute, *, checkpoint=None, previous=(), score=None, selected=None):
    score = score or score_trial
    rows = []
    stopped = False
    carried = {row["scenario_id"]: row for row in previous}
    for case in plan["scenarios"]:
        if prior := carried.get(case["scenario_id"]):
            rows.append({**case, **prior, "executed": False})
            continue
        if selected is not None and case["scenario_id"] not in selected:
            rows.append({**case, "executed": False, "status": "NOT_RUN", "reason": "outside_subbatch"})
            continue
        if stopped:
            rows.append({**case, "executed": False, "status": "SKIPPED", "reason": "pilot_stopped"})
            continue
        try:
            evidence = execute(case)
        except TrialBlocked as error:
            rows.append({**case, "executed": False, "status": "BLOCKED", "reason": str(error)})
        else:
            try:
                scored = score(case, evidence)
            except (KeyError, TypeError, ValueError) as error:
                scored = {"status": "FAIL", "reason": "scorer_contract_error",
                          "error_type": type(error).__name__, "goals_satisfied": 0}
            rows.append({**case, "executed": True, **scored, "evidence": evidence})
        stopped = rows[-1]["status"] != "PASS"
        if checkpoint:
            checkpoint(rows[-1])
    report = _progress(plan, rows)
    if selected is not None:
        chosen = [row for row in rows if row["scenario_id"] in selected]
        report["campaign_status"] = report["status"]
        report["status"] = ("FAIL" if any(row["status"] == "FAIL" for row in chosen)
                            else "PASS" if all(row["status"] == "PASS" for row in chosen) else "BLOCKED")
        report["subbatch_trials"] = list(selected)
    return report


def _result(run):
    return run.get("result") or {}


def _trace(run):
    return _result(run).get("trace", {})


def _accepted(run, names):
    ids = {call_id for turn in _trace(run).get("model", ()) if turn.get("finish_reason") in {"stop", "tool_calls"}
           for call_id in turn.get("readback_ids", ())}
    evidence = set(_result(run).get("evidence_ids", ()))
    return [row for row in _trace(run).get("tools", ())
            if row.get("name") in names and row.get("status") == "PASS" and row.get("id") in ids
            and row.get("observation_evidence_id") in evidence]


def _notice_hosts():
    from travel_catalog import public_catalog

    return public_catalog().get("huangguoshu").authority_hosts


def _notice_host(url):
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    return parts.hostname if parts.scheme == "https" else None


def _current_huangguoshu_opening(row, text, target, authority_hosts):
    body = row.get("observed", {})
    claim = body.get("claim", {})
    if (claim.get("subject_id"), claim.get("claim_type"), claim.get("target_date")) != (
        "huangguoshu", "opening", target,
    ) or claim.get("status") not in {"confirmed", "contradicted"}:
        return False
    cited = set(claim.get("evidence_ids", ()))
    return any(
        source.get("evidence_id") in cited
        and source.get("source_kind") in {"official", "operator"}
        and source.get("data_mode") == "live"
        and source.get("freshness") != "expired"
        and (url := source.get("source_url"))
        and _notice_host(url) in authority_hosts
        and source.get("excerpt")
        and url in text
        for source in body.get("evidence", ())
    )


def _opening_search_evidence(run, fetched):
    trace = _trace(run)
    readbacks = {key for turn in trace.get("model", ()) if turn.get("finish_reason") in {"stop", "tool_calls"}
                 and not turn.get("error") for key in turn.get("readback_ids", ())}
    searches = {row["id"] for row in trace.get("tools", ()) if row.get("name") in
                {"search_travel_sources", "web_search"} and row.get("status") == "PASS"
                and row.get("id") in readbacks}
    fetches = {row["id"]: row.get("observed", {}).get("sources", ()) for row in fetched}
    provenance = {row["url"]: row for row in trace.get("url_provenance", ())
                  if row.get("url") and row.get("run_id") == run.get("run_id")}
    urls = {url for url, row in provenance.items()
            if row.get("source_kind") == "search_result" and row.get("source_tool_call_id") in searches}
    continued = dict(provenance)
    for url in urls:
        continued.pop(url, None)
    while continued:
        links = {
            url for url, row in continued.items()
            if row.get("source_kind") == "page_link" and row.get("parent_url") in urls
            and any(source.get("requested_url") == row["parent_url"]
                    and any(link.get("url") == url for link in source.get("page_links", ()))
                    for source in fetches.get(row.get("source_tool_call_id"), ()))
        }
        if not links:
            break
        for url in links:
            continued.pop(url)
        urls.update(links)
    return urls


_OPENING_CONTENT = re.compile(
    r"开放(?:时间|时段)|(?:开闭园|开园|闭园|营业)时间|"
    r"(?:暂停|恢复|正常|临时|停止|对外|继续)(?:对外)?(?:开放|开园|闭园|营业|入园)|"
    r"(?:景区|景点|入口)(?:将|已|即日起|暂时|临时)?(?:关闭|闭园)"
)


def _opening_original_delivered(source, text, urls, authority_hosts):
    url = source.get("url")
    requested = source.get("requested_url")
    if (source.get("source_kind") != "web_original" or not source.get("content_hash")
            or not url or url not in text or requested not in urls
            or _notice_host(url) != _notice_host(requested) or _notice_host(url) not in authority_hosts):
        return False
    excerpt = " ".join(" ".join(source.get("excerpts", ())).split())[:360]
    return ("黄果树" in excerpt and _OPENING_CONTENT.search(excerpt) is not None
            and excerpt in " ".join(text.split()))


def _where(row, key):
    return str(row.get("observed", {}).get(key, ""))


def _find_route(routes, destination_ids, text):
    return any(row.get("observed", {}).get("mode") == "car"
               and _where(row, "origin_id") == "shanghai"
               and _where(row, "destination_id").lower() in destination_ids
               and _where(row, "destination") in text
               and "驾车" in text for row in routes)


def _departures(rail, flight, target, text):
    rail_origins, airport_origins = set(), set()
    for row in rail:
        data = row["observed"]
        if (data.get("date") != target or data.get("adults") != 2
                or data.get("origin") != "上海虹桥站" or data.get("destination") != "贵阳北站"):
            continue
        if any(t.get("number") and t["number"] in text for t in data.get("trains", ())):
            rail_origins.add("shanghai-hongqiao")
    for row in flight:
        data = row["observed"]
        if data.get("date") != target or data.get("adults") != 2 or data.get("tax_status") != "unknown":
            continue
        for option in data.get("options", ()):
            legs = option.get("legs")
            if not legs or not option.get("number") or option["number"] not in text:
                continue
            first = str(legs[0].get("from_id", "")).lower()
            last = str(legs[-1].get("to_id", "")).lower()
            if first in {"pvg", "sha"} and last == "kwe":
                airport_origins.add(first)
    return rail_origins, airport_origins


def _weather_delivery(row, target, text):
    data = row.get("observed", {})
    temperatures = data.get("temperature_c", ())
    if ("贵阳" not in data.get("location", "") or not data.get("coverage") or
            (target and data.get("date") != target) or len(temperatures) != 2):
        return False
    lines = [line for line in text.splitlines() if data["date"] in line and "℃" in line]
    for line in lines:
        compact = re.sub(r"\s+", "", line)
        low, high = temperatures
        expected = f"{low}–{high}℃"
        probability = f"降雨概率{data.get('rain_probability_pct')}%"
        if expected in compact and probability in compact and "Open-Meteo" in line:
            return True
    return False


def _hotel_delivery(row, target, text):
    data = row["observed"]
    if data.get("check_in") != target or (data.get("adults"), data.get("rooms"), data.get("nights")) != (1, 1, 1):
        return False
    candidates = data.get("candidates", ())
    shown = [line for line in text.splitlines() if any(item.get("label") and item["label"] in line for item in candidates)]
    priced = False
    for line in shown:
        hits = [item for item in candidates if item.get("label") and item["label"] in line]
        for key, label in (("nightly_reference_fen", "每晚参考"), ("stay_total_fen", "入住总价")):
            amount = re.search(rf"{label}\s+(\d+(?:\.\d+)?)\s*(元|[A-Z]{{3}})", line)
            if amount:
                value, unit = amount.groups()
                if not any(item.get("currency") == ("CNY" if unit == "元" else unit)
                           and item.get(key) == round(float(value) * 100) for item in hits):
                    return False
                priced = True
    return priced and "库存" in text and "未订房" in text


def score_trial(case, evidence):
    """Score observable facts and report any assertion still requiring review."""
    case_id = case["id"]
    runs = evidence["runs"]
    run = runs[0]
    text = _result(run).get("assistant_text", "")
    target = next(iter(re.findall(r"\d{4}-\d{2}-\d{2}", case.get("input", ""))), None)
    forecasts = _accepted(run, {"weather_forecast"})
    weather = any(_weather_delivery(row, target, text) for row in forecasts)
    notice = _accepted(run, {"verify_travel_notice"})
    ids = {row.get("evidence_id") for row in _trace(run).get("observations", ()) if row.get("evidence_id")}
    valid_evidence = set(_result(run).get("evidence_ids", ())) <= ids
    goals = {}
    checks = {}
    if case_id == "A04":
        hotels = _accepted(run, {"hotel_search"})
        goals["weather"] = weather
        goals["hotel"] = any(_hotel_delivery(row, target, text) for row in hotels)
        checks["both_delivered"] = all(goals.values())
    elif case_id == "A06":
        authority_hosts = _notice_hosts()
        goals["weather"] = weather
        goals["official_notice"] = any(
            _current_huangguoshu_opening(row, text, target, authority_hosts) for row in notice)
        checks["notice_dispatched"] = any(row.get("name") == "verify_travel_notice"
                                          for row in _trace(run).get("tools", ()))
        checks["unconfirmed_notice_keeps_weather"] = bool(
            goals["official_notice"] or weather and "待核实" in text)
    elif case_id == "A10":
        authority_hosts = _notice_hosts()
        fetched = _accepted(run, {"web_fetch"})
        urls = _opening_search_evidence(run, fetched)
        originals = [source for row in fetched for source in row.get("observed", {}).get("sources", ())]
        goals["official_notice_search"] = bool(urls)
        goals["official_notice_original"] = any(
            _opening_original_delivered(source, text, urls, authority_hosts) for source in originals)
        checks["source_chain"] = all(goals.values())
    elif case_id == "A12":
        rail = _accepted(run, {"get-tickets"})
        flight = _accepted(run, {"search_flights"})
        routes = _accepted(run, {"route"})
        rail_origins, airport_origins = _departures(rail, flight, target, text)
        goals.update(weather=weather,
                     official_notice=any(_current_huangguoshu_opening(row, text, target, _notice_hosts()) for row in notice),
                     rail=bool(rail_origins), flight=bool(airport_origins),
                     rail_access=_find_route(routes, rail_origins, text),
                     airport_access=_find_route(routes, airport_origins, text))
        checks["transport_scope_retained"] = (
            not airport_origins or "税费未知" in text
        ) and (
            not (rail_origins or airport_origins) or "门到门" in text and "待核实" in text
        )
    elif case_id == "A23":
        recovered = _accepted(run, {"weather_forecast"})
        failed = runs[1]
        counters = evidence["injections"]
        goals["transient_timeout_recovers"] = (
            bool(recovered) and weather and counters[0] == ["timeout", "returned"]
            and run["state"] in {"completed", "partial"})
        goals["persistent_timeout_degrades"] = (
            counters[1] == ["timeout", "timeout"] and failed["state"] in {"failed", "partial"}
            and not _accepted(failed, {"weather_forecast"})
            and not _result(failed).get("evidence_ids"))
    else:
        raise ValueError("scenario outside pilot")

    checks["cited_evidence_belongs_to_run"] = valid_evidence
    assert set(goals) == set(case["expected_goals"])
    succeeded = sum(bool(item) for item in goals.values())
    automated = all(checks.values()) and succeeded == len(goals)
    status = "PASS" if automated else "FAIL"
    return {"status": status, "reason": None if automated else "required_observation_missing",
            "goal_checks": goals, "checks": checks, "goals_satisfied": succeeded}


def _response(response, expected):
    if response.status_code != expected:
        raise TrialBlocked(f"application_http_{response.status_code}")
    return response.json()


def _exchange(client, text, batch, *, form_patch=None):
    conversation = _response(client.post("/api/v2/conversations", json={}), 200)["id"]
    body = {"text": text, "client_request_id": uuid4().hex}
    if form_patch:
        body["form_patch"] = form_patch
    job = _response(client.post(f"/api/v2/conversations/{conversation}/messages", json=body), 202)
    while batch.remaining():
        run = _response(client.get(f"/api/v2/runs/{job['run_id']}"), 200)
        if run["state"] != "running":
            return run
        sleep(min(.15, batch.remaining()))
    _response(client.post(f"/api/v2/runs/{job['run_id']}/cancel"), 200)
    return _response(client.get(f"/api/v2/runs/{job['run_id']}"), 200)


@contextmanager
def _weather_injection(root, chat, date, branch, outcomes):
    """Use the real Registry retry loop with a local weather discovery and response."""
    from jsonschema import Draft202012Validator
    from backend.tools.registry import MCPRegistry, MCPRegistryError, _Tool

    service = "open-meteo"
    name = "weather_forecast"
    registry = chat.registry
    original = registry._call_once
    discover_original = registry.discover
    schema = {"type": "object", "required": ["start_date", "end_date", "timezone"]}
    tool = _Tool(service, name, MCPRegistry._alias(service, name), schema, "天气测试服务", None,
                 Draft202012Validator(schema))

    async def discover(service_id):
        if service_id != service:
            return await discover_original(service_id)
        if name not in registry.allowed.get(service, ()):
            raise MCPRegistryError("authorization")
        registry._by_alias[tool.alias] = tool
        registry._by_service[service] = {tool.alias: tool}
        return [tool.public()]
    payload = json.loads((root / "tests/travel_agent/fixtures/m07/transport.json").read_bytes())["weather"]
    payload["daily"]["time"] = [date]

    async def call(tool, arguments, row):
        if tool.service_id != "open-meteo" or tool.original_name != "weather_forecast":
            return await original(tool, arguments, row)
        if arguments.get("start_date") != date or arguments.get("timezone") != "Asia/Shanghai":
            raise MCPRegistryError("invalid_arguments")
        if not outcomes or branch == "persistent_timeout":
            outcomes.append("timeout")
            raise MCPRegistryError("timeout")
        outcomes.append("returned")
        return payload

    # Keep cached live schemas out of each fault branch and restore the registry on exit.
    catalog = {name: entries for name, entries in chat.catalog_cache.items() if name != service}
    failures = {name: entry for name, entry in chat.discovery_failures.items() if name != service}
    with (
        patch.object(chat, "catalog_cache", catalog),
        patch.object(chat, "discovery_failures", failures),
        patch.object(chat, "discovery_status", chat.discovery_status.copy()),
        patch.object(registry, "_by_alias", registry._by_alias.copy()),
        patch.object(registry, "_by_service", registry._by_service.copy()),
        patch.object(registry, "_call_once", call),
        patch.object(registry, "discover", discover),
    ):
        yield


def _perform(client, root, plan, batch, case):
    if not batch.remaining():
        raise TrialBlocked("batch_deadline")
    outcomes, runs = [], []
    for step in case["steps"]:
        context = nullcontext()
        if step["action"] == "isolated_fault_branch":
            outcomes.append([])
            context = _weather_injection(root, client.app.state.chat, plan["dates"]["D1"],
                                         step["branch"], outcomes[-1])
        elif step["action"] != "message":
            raise TrialBlocked("step_executor_unavailable")
        patch_data = None
        if origin := case.get("preconditions", {}).get("route_origin"):
            patch_data = {"form_version": 0, "changes": {"origin": origin["label"]}}
        with context:
            runs.append(_exchange(client, step["text"], batch, form_patch=patch_data))
    return {"runs": runs, "injections": outcomes}


def _case_handlers(case_id):
    if case_id in SMOKE_IDS:
        return _perform, score_trial

    from scripts.travel_agent.repair_positive_cases import POSITIVE_IDS, execute_positive_case, score_positive_case
    if case_id in POSITIVE_IDS:
        def execute(client, root, plan, batch, case):
            return execute_positive_case(client, plan, batch, case)
        return execute, score_positive_case

    from scripts.travel_agent.repair_boundary_cases import BOUNDARY_CASES, execute_boundary, score_boundary
    if case_id in BOUNDARY_CASES:
        return execute_boundary, score_boundary
    raise TrialBlocked("scenario_executor_unavailable")



_EXPANSION_SERVICES = {
    "A03": {"open-meteo"},
    "A04": {"open-meteo", "rollinggo"},
    "A05": {"rollinggo"},
    "A06": {"open-meteo", "travel-search"},
    "A07": {"12306"},
    "A08": {"flights"},
    "A09": {"12306", "flights", "osm"},
    "A10": {"travel-search"},
    "A11": {"open-meteo", "amap-taxi"},
    "A12": {"12306", "flights", "open-meteo", "osm", "travel-search"},
    "A13": {"open-meteo", "rollinggo"},
    "A14": {"open-meteo", "osm"},
    "A15": {"open-meteo", "osm", "travel-search"},
    "A16": {"flights", "rollinggo"},
    "A17": {"open-meteo"},
    "A18": set(),  # The installed exact-entrance resolver is the local catalog.
    "A29": {"osm", "rollinggo", "travel-search"},
    "A30": {"osm", "rollinggo", "travel-search"},
}


def expansion_service_scope(scheduled):
    """Keep unrelated or injected transports from spending the live dispatch cap."""
    return {service for case in scheduled if case["tool_mode"] == "live"
            for service in _EXPANSION_SERVICES[case["id"]]}


def execute_authorized_pilot(root, plan, limits, *, output, previous=(), selected=None):
    """Start an isolated service only after authorization has already been validated."""
    scheduled = [row for row in plan["scenarios"] if selected is None or row["scenario_id"] in selected]
    handlers = {row["id"]: _case_handlers(row["id"]) for row in scheduled}
    from starlette.testclient import TestClient

    from backend.agent.dates import use_time
    from backend.agent_service import ChatService, quote_services
    from backend.app import create_service
    from backend.dispatch_budget import use_batch_budget

    allowed = {"12306", "flights", "open-meteo", "osm", "parallel-search", "rollinggo", "travel-search"}
    if selected is not None:
        allowed = expansion_service_scope(scheduled)
    elif any(row["id"] in {"A11", "A27"} for row in scheduled):
        allowed.add("amap-taxi")
    configure = ChatService.load_mcp_config

    def apply_scope(service):
        return {name: row for name, row in configure(service).items() if name in allowed}

    def scoped_quotes(settings):
        return {name: row for name, row in quote_services(settings).items() if name in allowed}

    origin = "http://127.0.0.1:8760"
    started = monotonic()
    with TemporaryDirectory(prefix="travel-r12-pilot-") as tmp, use_batch_budget(limits) as budget, \
            use_time(datetime.fromisoformat(plan["reference_time"])), \
            patch.object(ChatService, "load_mcp_config", apply_scope), \
            patch("backend.agent_service.quote_services", scoped_quotes):
        with TestClient(create_service(Path(tmp), 8760), base_url=origin, headers={"Origin": origin}) as client:
            runtime = client.app.state.chat.model
            if runtime is None or getattr(runtime, "provider", None) != "modelarts":
                result = blocked_batch(plan, "modelarts_unavailable")
            else:
                owner = _response(client.post("/api/v2/auth/register", json={
                    "username": "r12-pilot", "password": uuid4().hex,
                }), 200)
                client.headers["X-CSRF-Token"] = owner["csrf_token"]
                def checkpoint(row):
                    (output / (row["scenario_id"] + ".json")).write_text(
                        json.dumps(row, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    print(row["scenario_id"], row["status"], flush=True)

                def execute(case):
                    if not budget.remaining():
                        raise TrialBlocked("batch_deadline")
                    return handlers[case["id"]][0](client, root, plan, budget, case)

                def score(case, evidence):
                    return handlers[case["id"]][1](case, evidence)

                result = run_pilot(plan, execute, checkpoint=checkpoint, previous=previous, score=score,
                                   selected=selected)
        totals = budget.summary()
    return {**result, "usage": totals, "model_http_requests": totals["model_requests"],
            "observable_external_requests": totals["external_requests"], "cost_amount": None,
            "configured_service_scope": sorted(allowed),
            "elapsed_ms": round((monotonic() - started) * 1000)}
