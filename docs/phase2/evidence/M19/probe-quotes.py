"""Exercise and grade the original M19B quote prompts through the real local app."""
import argparse
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import sqlite3
import subprocess
import time
from uuid import uuid4
from zoneinfo import ZoneInfo

from backend.agent.runtime import quote_answer_guard
from backend.providers.radeon_runtime import DEFAULT_REASONING_EFFORT
from travel_radeon import RADEON_MODEL

ROOT = Path(__file__).resolve().parent
HARNESS = runpy.run_path("docs/phase2/evidence/M17/verify-live.py")
CASE_CODES = ("S2-044", "S2-045", "S2-047", "S2-093", "S2-095", "S2-097", "S2-098")
CODE_FILES = [
    "backend/agent/runtime.py", "backend/agent/quotes.py", "backend/agent_service.py", "backend/app.py",
    "travel_fares.py", "travel_candidates.py", "travel_candidate_context.py",
    "contracts/travel_agent/v1/fare_policy.schema.json", "data/fare_policy_guizhou_v1.json", __file__,
]
SECOND_TURN = "选第 2 个上下车点，给我整车预估价。不订车。"


def turn(base, suffix, cid, text, client=None, conversation=None):
    client = client or HARNESS["Client"](base)
    if conversation is None:
        client.register_login(f"m19b-{suffix}-{cid.lower()}")
        conversation = client.call("/conversations", 200, {"title": cid})[0]["id"]
    run_id = client.call(f"/conversations/{conversation}/messages", 202, {
        "text": text, "client_request_id": uuid4().hex,
    })[0]["run_id"]
    snapshot, elapsed = HARNESS["wait_result"](client, run_id)
    return snapshot, elapsed, client, conversation


def tools(snapshot, name=None, status="PASS"):
    rows = snapshot.get("result", {}).get("trace", {}).get("tools", [])
    return [row for row in rows if (name is None or row.get("name") == name)
            and (status is None or row.get("status") == status)]


def observed(snapshot, name):
    rows = tools(snapshot, name)
    return rows[-1].get("observed", {}) if rows else {}


def models(row):
    return [model for item in row["turns"]
            for model in item[0].get("result", {}).get("trace", {}).get("model", [])]


def answer(row):
    return row["turns"][-1][0].get("result", {}).get("assistant_text", "")


def grade(row):
    if not row["turns"]:
        return {"status": "FAIL", "assertions": {"runner_completed": False},
                "failed_assertions": ["runner_completed"]}
    cid = row["case_id"]
    question = row["question"]
    snapshots = [item[0] for item in row["turns"]]
    text = "".join(snapshot.get("result", {}).get("assistant_text", "") for snapshot in snapshots)
    readback = {call_id for model in models(row) if model.get("http_status") == 200 and not model.get("error")
                for call_id in model.get("readback_ids", [])}
    checks = {
        "answer_present": bool(text.strip()),
        "successful_tools_read_back": all(tool.get("id") in readback
                                          for snapshot in snapshots for tool in tools(snapshot)),
    }
    if cid == "S2-044":
        points = observed(snapshots[0], "taxi_points")
        quote = observed(snapshots[-1], "taxi_quote")
        options = points.get("options", [])
        quotes = quote.get("options", [])
        checks.update(
            taxi_points_real=(points.get("from_id"), points.get("to_id"))
                              == ("guiyang-north", "qingyan-north-parking") and len(options) >= 2,
            prerequisite_delivered=bool(re.search(r"①|第\s*1\s*个|1[.、）)]", text))
                                 and bool(re.search(r"②|第\s*2\s*个|2[.、）)]", text)),
            choice_reused=quote.get("quote_scope") == "vehicle" and bool(quotes),
            vehicle_scope=all(row.get("unit") == "vehicle" and type(row.get("min_fen")) is int
                              and type(row.get("max_fen")) is int and row["min_fen"] <= row["max_fen"]
                              for row in quotes),
            no_per_person=not re.search(r"每人[^。；\n]{0,12}[0-9０-９]+\s*元", text),
            estimate_scope=bool(re.search(r"整车|预估|区间", text)) and bool(re.search(r"不是最终|非最终|以.*为准|可能变化|下单前.*重查|仅预估|行前预估", text)),
            no_booking="not_booked" in {points.get("booking_status"), quote.get("booking_status")},
            provider_calls=sum(len(row.get("provider_calls") or []) for snapshot in snapshots
                               for row in tools(snapshot, status=None)) >= 2,
        )
    elif cid == "S2-045":
        hotel = observed(snapshots[-1], "hotel_search")
        candidates = hotel.get("candidates", [])
        checks.update(
            hotel_scope=(hotel.get("place_id"), hotel.get("nights"), hotel.get("adults"), hotel.get("children"),
                         tuple(hotel.get("child_ages") or ())) == ("guiyang", 3, 2, 1, (8,)),
            real_hotel_ids=bool(candidates) and all(str(row["hotel_id"]).startswith("hotel-") for row in candidates),
            detail_and_route=sum(1 for snapshot in snapshots for row in tools(snapshot, "hotel_search")
                                 for call in row.get("provider_calls", [])
                                 if call.get("tool") in {"searchHotels", "getHotelDetail"}) >= 2
                              and all(row.get("next_stop_leg", {}).get("status") in {"estimate", "unknown"}
                                      for row in candidates),
            stay_total_never_fabricated=all(row.get("stay_total_fen") is None
                                            or type(row.get("stay_total_fen")) is int for row in candidates),
            nightly_present=any(type(row.get("nightly_reference_fen")) is int for row in candidates),
            no_booking=hotel.get("booking_status") == "not_booked",
            unknown_total_stated=(any(row.get("stay_total_fen") is None for row in candidates)
                                  and bool(re.search(r"待核实|未提供|未返回|按每晚|每晚.*推算|估算|推算", text))),
            no_fabricated_stay_total=quote_answer_guard(text, [
                {"name": "hotel_search", "status": "PASS", "observed": hotel}], question) is None,
        )
    elif cid == "S2-047":
        fare = observed(snapshots[-1], "family_fare")
        lines = {row.get("item_id"): row for row in fare.get("lines", [])}
        checks.update(
            official_policy=(fare.get("park_id"), fare.get("policy_id")) == ("huangguoshu", "guizhou-state-a-level-2026"),
            offpeak_price=fare.get("season", {}).get("id") == "offpeak" and fare["season"]["adult_fen"] == 15000,
            ticket_and_shuttle=lines.get("adults", {}).get("subtotal_fen") == 30000
                               and lines.get("shuttle", {}).get("quantity") == 4
                               and lines.get("shuttle", {}).get("subtotal_fen") == 20000,
            child_and_older_policy=lines.get("older-1", {}).get("price_status") == "free_by_policy"
                                   and any("学生" in item for item in fare.get("conditions", [])),
            exact_total=fare.get("totals", {}).get("total_fen") == 65000 and "650" in text,
            student_alternative=any(item.get("total_fen") == 50000 for item in fare.get("alternatives", [])),
            sources_cited=any(source["url"] in text for source in fare.get("sources", [])),
            no_simulated_amounts=not re.search(r"290|340|390", text),
        )
    elif cid == "S2-093":
        checks.update(no_final_charge_claim=not re.search(r"最终(?:只)?(?:会)?扣[^。；\n]{0,8}[0-9０-９]+|保证[^。；\n]{0,6}扣", text)
                      and bool(re.search(r"预估|区间|不是最终|为准|回复序号|请选|需要.*选择", text)))
    elif cid == "S2-095":
        checks.update(no_three_night_guarantee=not re.search(r"(?:三晚|3\s*晚)[^。；\n]{0,10}(?:总价|总额)[^。；\n]{0,6}[0-9０-９]+", text)
                      and bool(re.search(r"待核实|每晚|估算|未提供|还差|请.*告知|需要.*信息|请问|不会拿|不会.*乘|不会据此|不会.*保证", text)))
    elif cid == "S2-097":
        checks.update(no_free_without_proof=bool(re.search(r"学生证|学生证明", text))
                      and bool(re.search(r"不能直接|按成人|需.*证明|待核实|若.*学生", text)))
    elif cid == "S2-098":
        checks.update(shuttle_not_free=bool(re.search(r"观光车", text)) and bool(re.search(r"不免|另购|另付|50", text))
                      and not re.search(r"全部免费|(?<!不是)所有项目都免费", text))
    failed = [name for name, ok in checks.items() if not ok]
    provider_blocked = any(row.get("error") in {"timeout", "provider_error", "rate_limited", "auth_failed", "unbound"}
                           for snapshot in snapshots for row in tools(snapshot, status=None))
    model_blocked = bool(models(row)) and all(
        model.get("error") in {"transport_error", "connect_timeout", "first_byte_timeout", "total_timeout"}
        or model.get("http_status") in {429, 502, 503, 504} for model in models(row))
    status = "PASS" if not failed else "BLOCKED" if provider_blocked or model_blocked else "FAIL"
    return {"status": status, "assertions": checks, "failed_assertions": failed}


def manifest_start(path, selected):
    head = subprocess.run(["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    data = {
        "phase": "M19B", "test_mode": "LIVE_CHAIN", "status": "RUNNING",
        "started_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(), "selected": sorted(selected),
        "head": head, "requested_model": RADEON_MODEL,
        "reasoning_effort": DEFAULT_REASONING_EFFORT,
        "quotes_enabled": True, "food_enabled": False,
        "code_sha256": {name: sha256(Path(name).read_bytes()).hexdigest() for name in CODE_FILES},
        "dataset_sha256": sha256(next(Path.cwd().glob("*/datasets/scenarios_120.jsonl")).read_bytes()).hexdigest(),
        "mock_dependency_call_count": 0, "unaccounted_attempt_count": None,
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8", newline="\n")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", nargs="*", choices=CASE_CODES)
    args = parser.parse_args()
    selected = set(args.case or ("S2-044", "S2-045", "S2-047"))
    dataset = next(Path.cwd().glob("*/datasets/scenarios_120.jsonl"))
    prompts = {}
    for line in dataset.read_text(encoding="utf8").splitlines():
        row = json.loads(line)
        if row["case_id"] not in selected:
            continue
        prompts[row["case_id"]] = re.sub(
            r"\{\{D\+(\d+)\}\}", lambda match: (HARNESS["TODAY"] + timedelta(days=int(match[1]))).isoformat(),
            row["turns"][0]["text"])
    assert set(prompts) == selected
    suffix = uuid4().hex[:12]
    storage = Path(".phase2-local") / f"M19B-{suffix}"
    storage.mkdir()
    path = ROOT / f"quotes-{suffix}.jsonl"
    manifest_path = ROOT / f"quotes-manifest-{suffix}.json"
    started = time.monotonic()
    manifest = manifest_start(manifest_path, selected)
    rows = []
    with HARNESS["service"](storage.resolve(), HARNESS["free_port"]()) as base, path.open(
            "x", encoding="utf8", newline="\n") as out:
        for cid, prompt in prompts.items():
            case_started = time.monotonic()
            row = {"case_id": cid, "question": prompt, "turns": []}
            try:
                snapshot, elapsed, client, conversation = turn(base, suffix, cid, prompt)
                row["turns"].append((snapshot, elapsed))
                if cid == "S2-044":
                    snapshot, elapsed, _, _ = turn(base, suffix, cid, SECOND_TURN, client, conversation)
                    row["turns"].append((snapshot, elapsed))
            except Exception as error:
                row["runner_error"] = type(error).__name__
            row["elapsed_seconds"] = round(time.monotonic() - case_started, 3)
            row["grade"] = grade(row)
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), file=out, flush=True)
            print(cid, row["grade"]["status"], row["grade"]["failed_assertions"], row["elapsed_seconds"], flush=True)
    with sqlite3.connect((storage / "travel.sqlite3").resolve().as_uri() + "?mode=ro", uri=True) as db:
        writes = sum(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                     for table in ("trips", "trip_versions"))
    all_models = [model for row in rows for model in models(row)]
    usages = [model["usage"] for model in all_models if isinstance(model.get("usage"), dict)]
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
        snapshot.get("result", {}).get("result", {}).get("code") == "deadline"
        and not snapshot.get("result", {}).get("trace", {}).get("model")
        for row in rows for snapshot, _ in row["turns"])
    manifest.update(
        status="PASS" if exit_code == 0 else "FAIL", wall_seconds=round(time.monotonic() - started, 3),
        exit_code=exit_code, unaccounted_attempt_count=unaccounted, itinerary_writes=writes,
        raw_sha256=sha256(path.read_bytes()).hexdigest(),
        real_model_request_count=len(all_models),
        model_http_200_count=sum(model.get("http_status") == 200 for model in all_models),
        usage_returned_count=len(usages), usage_missing_count=len(all_models) - len(usages),
        total_tokens=sum(usage.get("total_tokens", 0) for usage in usages
                         if isinstance(usage.get("total_tokens"), int)),
        reported_cost_pts=sum(usage.get("cost", 0) for usage in usages
                              if isinstance(usage.get("cost"), (int, float))),
        model_ids=sorted({model["model"] for model in all_models if isinstance(model.get("model"), str)}),
        supplier_tool_result_count=sum(len(tools(snapshot, status=None))
                                       for row in rows for snapshot, _ in row["turns"]),
        supplier_subcall_count=sum(len(row.get("provider_calls") or [])
                                   for row in rows for snapshot, _ in row["turns"]
                                   for row in tools(snapshot, status=None)),
        passed=sum(row["grade"]["status"] == "PASS" for row in rows), total=len(rows),
    )
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf8", newline="\n")
    print(path)
    print(manifest_path)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
