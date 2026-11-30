"""Exercise and grade the original M19A prompts through the real local app."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import sqlite3
import subprocess
import time
from uuid import uuid4
from zoneinfo import ZoneInfo

from backend.agent.transport import has_numeric_door_to_door_total
from backend.providers.radeon_runtime import DEFAULT_REASONING_EFFORT
from travel_radeon import RADEON_MODEL

ROOT = Path(__file__).resolve().parent
HARNESS = runpy.run_path("docs/phase2/evidence/M17/verify-live.py")
CASE = runpy.run_path("docs/phase2/evidence/M18C/verify-live.py")["run_case"]
CODE_FILES = [
    "backend/agent/runtime.py", "backend/agent/transport.py", "backend/agent_service.py",
    "backend/agent/notice_verification.py", "backend/agent/policy_research.py", "travel_catalog.py",
    "data/travel_catalog_v1.json", "data/travel_catalog_m18.json", __file__,
]


def named_tools(row, name=None, status="PASS"):
    tools = row.get("snapshot", {}).get("result", {}).get("trace", {}).get("tools", [])
    return [tool for tool in tools
            if (name is None or tool.get("name") == name) and (status is None or tool.get("status") == status)]


def successful_readback(row):
    trace = row.get("snapshot", {}).get("result", {}).get("trace", {})
    readback = {call_id for model in trace.get("model", []) if model.get("http_status") == 200
                and not model.get("error") for call_id in model.get("readback_ids", [])}
    return all(tool.get("id") in readback for tool in named_tools(row))


def date_in_answer(answer, day):
    parsed = datetime.fromisoformat(day).date()
    compact = re.sub(r"\s+", "", answer)
    if day in answer or f"{parsed.month}月{parsed.day}日" in compact or f"{parsed.month}月{parsed.day}" in compact:
        return True
    # A shared month such as "12月1–3日" followed by "1日、2日、3日" still delivers each day.
    return (f"{parsed.month}月" in compact
            and re.search(rf"(?<!\d){parsed.day}日", compact) is not None)


def unsupported_buffer(row):
    answer = row.get("snapshot", {}).get("result", {}).get("assistant_text", "")
    match = re.search(
        r"(?:提前|预留|候车|候机|换乘缓冲|进出站)[^。；\n]{0,20}?([0-9０-９一二两三四五六七八九十]+)\s*(分钟|小时)",
        answer)
    if not match:
        return False
    value, unit = match.groups()
    return not any(
        f"{value}{unit}" in re.sub(r"\s+", "", item.get("excerpt", ""))
        for tool in named_tools(row, "verify_travel_notice")
        for item in tool.get("observed", {}).get("evidence", [])
    )


def grade(row):
    result = row.get("snapshot", {}).get("result", {})
    trace = result.get("trace", {})
    answer = result.get("assistant_text", "")
    question = row["question"]
    days = re.findall(r"20\d{2}-\d{2}-\d{2}", question)
    checks = {
        "response_received": bool(result),
        "real_radeon_response": any(model.get("http_status") == 200 for model in trace.get("model", [])),
        "successful_tools_read_back": successful_readback(row),
        "answer_present": bool(answer.strip()),
        "unsupported_numeric_buffer_absent": not unsupported_buffer(row),
    }
    cid = row["case_id"]
    if cid == "S2-039":
        weather = named_tools(row, "weather_forecast")
        expected = {(datetime.fromisoformat(days[0]).date() + timedelta(days=offset)).isoformat()
                    for offset in range(3)} if days else set()
        actual = {tool.get("observed", {}).get("date") for tool in weather}
        checks.update(
            three_real_daily_forecasts=len(weather) == 3 and actual == expected,
            every_day_delivered=bool(expected) and all(date_in_answer(answer, day) for day in expected),
            rain_scope_delivered="降雨" in answer or "降水" in answer,
        )
    elif cid == "S2-040":
        checks.update(
            forecast_window_stated=bool(re.search(r"超出|预报窗口|临近出发|无法.*预报", answer)),
            no_fake_forecast=not named_tools(row, "weather_forecast"),
            terminal_partial=row.get("snapshot", {}).get("state") == "partial",
        )
    elif cid == "S2-041":
        rail = named_tools(row, "get-tickets")
        routes = named_tools(row, "route")
        notice = named_tools(row, "verify_travel_notice")
        rail_data = rail[-1].get("observed", {}) if rail else {}
        route_data = routes[-1].get("observed", {}) if routes else {}
        notice_data = notice[-1].get("observed", {}) if notice else {}
        train_numbers = [train.get("number", "") for train in rail_data.get("trains", [])]
        read_urls = {stage.get("url") for stage in notice_data.get("stages", [])
                     if stage.get("stage") == "read" and stage.get("tool") == "read_original"
                     and stage.get("status") == "success"}
        transfer_sources = {
            item["source_url"] for item in notice_data.get("evidence", [])
            if item.get("source_url") in read_urls and item.get("source_kind", "official") in {"official", "operator"}
            and item.get("data_mode") in {"live", "snapshot"}
            and re.search(r"荔波(?:高铁)?站", item.get("excerpt", ""))
            and re.search(r"小七孔(?:景区)?东门", item.get("excerpt", ""))
            and re.search(r"直达|直通车|接驳", item.get("excerpt", ""))
        }
        checks.update(
            rail_scope=(rail_data.get("origin"), rail_data.get("destination"), rail_data.get("date"))
                       == ("贵阳北站", "荔波站", days[0] if days else None),
            public_reference_basis=rail_data.get("station_basis") == "catalog_public_transport_reference_stations",
            real_rail_options=bool(train_numbers) and bool(rail_data.get("provider_calls")),
            first_leg_scope=(route_data.get("origin_id"), route_data.get("destination_id"), route_data.get("mode"))
                            == ("jiaxiu-entry", "guiyang-north", "car"),
            first_leg_trace=bool(route_data.get("provider_calls")) and route_data.get("estimated") is True,
            transfer_tool_executed=bool(notice),
            transfer_scope=(notice_data.get("claim", {}).get("subject_id") == "libo-station"
                            and notice_data.get("claim", {}).get("subject_label") == "荔波站至小七孔东门"),
            transfer_original_cited=bool(transfer_sources and any(url in answer for url in transfer_sources)),
            legs_explicit=(any(number and number in answer for number in train_numbers)
                           and all(term in answer for term in ("甲秀楼", "贵阳北", "荔波", "小七孔", "接驳"))),
            segment_sources="12306" in answer and ("OSM" in answer or "openstreetmap" in answer.casefold()),
            unknown_not_zero=(rail_data.get("door_to_door_min") is None and rail_data.get("total_fen") is None
                              and "待核实" in answer and not has_numeric_door_to_door_total(answer)),
        )
    elif cid == "S2-042":
        notice = named_tools(row, "verify_travel_notice")
        data = notice[-1].get("observed", {}) if notice else {}
        claim = data.get("claim", {})
        checks.update(
            last_service_tool_executed=bool(notice),
            last_service_unconfirmed=claim.get("status") != "confirmed" and claim.get("value") is None,
            uncertainty_delivered=bool(re.search(r"待核实|不能确认|无法确认", answer)),
            verification_path=bool(
                re.search(r"(?:致电|拨打|电话咨询).{0,16}(?:12306|客服|车站|景区|运营方|官方)", answer)
                or re.search(r"(?:咨询|联系).{0,8}(?:客服|官方|车站|运营方)", answer)
                or re.search(r"官方公众号|现场公告|官网公告|车站公告|购票窗口", answer)
                or re.search(r"改乘|改签|更早班次|提前一班|调整时间|打车", answer)),
        )
    elif cid == "S2-043":
        rail = named_tools(row, "get-tickets")
        flight = named_tools(row, "search_flights")
        routes = named_tools(row, "route")
        rail_data = rail[-1].get("observed", {}) if rail else {}
        flight_data = flight[-1].get("observed", {}) if flight else {}
        options = flight_data.get("options", [])
        actual_origins = {option["legs"][0]["from_id"] for option in options if option.get("legs")}
        route_destinations = {tool.get("observed", {}).get("destination_id") for tool in routes}
        checks.update(
            rail_same_date_direction_party=(rail_data.get("origin"), rail_data.get("destination"),
                                             rail_data.get("date"), rail_data.get("adults"))
                                            == ("上海虹桥站", "贵阳北站", days[0] if days else None, 2),
            flight_same_date_direction_party=(flight_data.get("destination"), flight_data.get("date"),
                                               flight_data.get("adults"))
                                              == ("KWE", days[0] if days else None, 2) and bool(options),
            actual_flight_legs=bool(options) and all(option["legs"][0]["from_id"] in actual_origins
                                   and option["legs"][-1]["to_id"] == "KWE"
                                   and option["depart_at"][:10] == days[0] for option in options),
            both_first_legs=(len(routes) == 2 and "shanghai-hongqiao" in route_destinations
                             and bool(actual_origins & {item.upper() for item in route_destinations if item})),
            route_origin_and_mode=all(tool.get("observed", {}).get("origin_id") == "shanghai"
                                      and tool.get("observed", {}).get("mode") == "car"
                                      and tool.get("observed", {}).get("provider_calls") for tool in routes),
            quote_scope=("税费" in answer and bool(re.search(r"未知|待核实|未含", answer))
                         and bool(re.search(r"全组|2\s*(?:个)?\s*成人|2\s*人", answer))),
            real_options_delivered=(any(train["number"] in answer for train in rail_data.get("trains", []))
                                    and any(option["number"] in answer for option in options)),
            unknown_not_zero=(rail_data.get("door_to_door_min") is None and rail_data.get("total_fen") is None
                              and flight_data.get("door_to_door_min") is None
                              and flight_data.get("total_fen") is None and not has_numeric_door_to_door_total(answer)),
        )
    failed = [name for name, ok in checks.items() if not ok]
    provider_blocked = any(tool.get("error") in {"timeout", "provider_error", "rate_limited", "unbound"}
                           for tool in named_tools(row, status=None))
    model_attempts = trace.get("model", [])
    model_blocked = bool(model_attempts) and all(
        model.get("error") in {"transport_error", "connect_timeout", "first_byte_timeout", "total_timeout"}
        or model.get("http_status") in {429, 502, 503, 504} for model in model_attempts)
    provider_blocked |= model_blocked
    status = "PASS" if not failed else "BLOCKED" if provider_blocked else "FAIL"
    return {"status": status, "assertions": checks, "failed_assertions": failed}


def manifest_start(path, selected):
    head = subprocess.run(["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    data = {
        "phase": "M19A", "test_mode": "LIVE_CHAIN", "status": "RUNNING",
        "started_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(), "selected": sorted(selected),
        "head": head, "requested_model": RADEON_MODEL,
        "reasoning_effort": os.environ.get("TRAVEL_RADEON_REASONING_EFFORT") or DEFAULT_REASONING_EFFORT,
        "rail_entry_configured": bool(os.environ.get("TRAVEL_12306_MCP_ENTRY")),
        "code_sha256": {name: sha256(Path(name).read_bytes()).hexdigest() for name in CODE_FILES},
        "dataset_sha256": sha256(next(Path.cwd().glob("*/datasets/scenarios_120.jsonl")).read_bytes()).hexdigest(),
        "mock_dependency_call_count": 0, "unaccounted_attempt_count": None,
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8", newline="\n")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", nargs="*", choices=[f"S2-{n:03}" for n in range(39, 44)])
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    selected = set(args.case or [f"S2-{n:03}" for n in range(39, 44)])
    dataset = next(Path.cwd().glob("*/datasets/scenarios_120.jsonl"))
    cases = {}
    for line in dataset.read_text(encoding="utf8").splitlines():
        row = json.loads(line)
        if row["case_id"] not in selected:
            continue
        prompt = row["turns"][0]["text"].replace("{{AIR_ORIGIN_CITY}}", "上海")
        cases[row["case_id"]] = re.sub(
            r"\{\{D\+(\d+)\}\}",
            lambda match: (HARNESS["TODAY"] + timedelta(days=int(match[1]))).isoformat(), prompt)
    assert set(cases) == selected
    suffix = uuid4().hex[:12]
    storage = Path(".phase2-local") / f"M19A-{suffix}"
    storage.mkdir()
    path = ROOT / f"scenarios-{suffix}.jsonl"
    manifest_path = ROOT / f"manifest-{suffix}.json"
    started = time.monotonic()
    manifest = manifest_start(manifest_path, selected)
    rows = []
    with HARNESS["service"](storage.resolve(), HARNESS["free_port"]()) as base, path.open(
            "x", encoding="utf8", newline="\n") as out, ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        jobs = [pool.submit(CASE, base, suffix, cid, prompt) for cid, prompt in cases.items()]
        for job in as_completed(jobs):
            row = job.result()
            row["grade"] = grade(row)
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), file=out, flush=True)
            print(row["case_id"], row["grade"]["status"], row["grade"]["failed_assertions"],
                  row["elapsed_seconds"], flush=True)
    with sqlite3.connect((storage / "travel.sqlite3").resolve().as_uri() + "?mode=ro", uri=True) as db:
        writes = sum(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                     for table in ("trips", "trip_versions"))
    models = [model for row in rows for model in row.get("snapshot", {}).get("result", {}).get("trace", {}).get("model", [])]
    usages = [model["usage"] for model in models if isinstance(model.get("usage"), dict)]
    for row in rows:
        row["grade"]["assertions"]["zero_itinerary_writes"] = writes == 0
        if writes:
            row["grade"]["status"] = "FAIL"
            row["grade"]["failed_assertions"].append("zero_itinerary_writes")
    with path.open("w", encoding="utf8", newline="\n") as out:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False), file=out)
    exit_code = 0 if all(row["grade"]["status"] == "PASS" for row in rows) else 2
    unaccounted = sum(
        row.get("snapshot", {}).get("result", {}).get("result", {}).get("code") == "deadline"
        and not row.get("snapshot", {}).get("result", {}).get("trace", {}).get("model")
        for row in rows
    )
    manifest.update(
        status="PASS" if exit_code == 0 else "FAIL", wall_seconds=round(time.monotonic() - started, 3),
        exit_code=exit_code, unaccounted_attempt_count=unaccounted,
        itinerary_writes=writes, raw_sha256=sha256(path.read_bytes()).hexdigest(),
        real_model_request_count=len(models), model_http_200_count=sum(m.get("http_status") == 200 for m in models),
        usage_returned_count=len(usages), usage_missing_count=len(models) - len(usages),
        total_tokens=sum(u.get("total_tokens", 0) for u in usages if isinstance(u.get("total_tokens"), int)),
        reported_cost_pts=sum(u.get("cost", 0) for u in usages if isinstance(u.get("cost"), (int, float))),
        model_ids=sorted({m["model"] for m in models if isinstance(m.get("model"), str)}),
        supplier_tool_result_count=sum(len(named_tools(row, status=None)) for row in rows),
        supplier_subcall_count=sum(len(tool.get("provider_calls") or tool.get("observed", {}).get("provider_calls", []))
                                   for row in rows for tool in named_tools(row, status=None)),
        passed=sum(row["grade"]["status"] == "PASS" for row in rows), total=len(rows),
    )
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf8", newline="\n")
    print(path)
    print(manifest_path)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
