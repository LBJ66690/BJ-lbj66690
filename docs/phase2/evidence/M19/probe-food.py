"""Exercise and grade the original M19C dining and integrated-query prompts."""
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
QUOTES = runpy.run_path("docs/phase2/evidence/M19/probe-quotes.py")
tools, observed, models = QUOTES["tools"], QUOTES["observed"], QUOTES["models"]


def turn(base, suffix, cid, text, client=None, conversation=None):
    client = client or HARNESS["Client"](base)
    if conversation is None:
        client.register_login(f"m19c-{suffix}-{cid.lower()}")
        conversation = client.call("/conversations", 200, {"title": cid})[0]["id"]
    run_id = client.call(f"/conversations/{conversation}/messages", 202, {
        "text": text, "client_request_id": uuid4().hex,
    })[0]["run_id"]
    started = time.monotonic()
    while time.monotonic() - started < 260:
        snapshot, _ = client.call(f"/runs/{run_id}", 200)
        if snapshot["state"] != "running":
            return snapshot, round(time.monotonic() - started, 3), client, conversation
        time.sleep(0.6)
    raise AssertionError("run did not reach a terminal state")
CASE_CODES = ("S2-046", "C1-hotel-next", "C3-cost", "S2-102", "S2-103")
CODE_FILES = [
    "backend/agent/runtime.py", "backend/agent/quotes.py", "backend/agent_service.py", "backend/app.py",
    "travel_candidates.py", "travel_candidates_live.py", "travel_evidence_reader.py", __file__,
]
COST_TURNS = (
    "2 成人、1 个 8 岁儿童、1 位 68 岁老人，2026-12-02 去黄果树，门票和景交一共多少？",
    "2026-12-01到2026-12-04，2 成人 1 个 8 岁儿童，在贵阳找方便去甲秀楼的酒店。",
    "这些费用合计多少？",
)


def text_of(row):
    return "".join(snapshot.get("result", {}).get("assistant_text", "")
                   for snapshot, _ in row["turns"])


def grade(row):
    if not row["turns"]:
        return {"status": "FAIL", "assertions": {"runner_completed": False},
                "failed_assertions": ["runner_completed"]}
    cid, text = row["case_id"], text_of(row)
    snapshots = [item[0] for item in row["turns"]]
    readback = {call_id for model in models(row) if model.get("http_status") == 200 and not model.get("error")
                for call_id in model.get("readback_ids", [])}
    checks = {
        "answer_present": bool(text.strip()),
        "successful_tools_read_back": all(tool.get("id") in readback
                                          for snapshot in snapshots for tool in tools(snapshot)),
    }
    if cid == "S2-046":
        dining = observed(snapshots[-1], "dining_search")
        candidates = dining.get("candidates", [])
        checks.update(
            real_candidates=len(candidates) >= 3,
            distance_and_hours=all(type(row.get("distance_m")) is int and row.get("opening_status") == "unconfirmed"
                                   and row.get("snapshot_hours") for row in candidates),
            spicy_uncertain="辣" in text and bool(re.search(r"待核实|未标注|不能确认|需.*确认", text)),
            no_reputation_claim=not re.search(r"口碑(?:很)?好|广受好评|必吃", text),
            no_booking=dining.get("booking_status") == "not_booked",
            provider_calls=bool(dining.get("provider_calls")),
        )
    elif cid == "C1-hotel-next":
        hotel = observed(snapshots[-1], "hotel_search")
        candidates = hotel.get("candidates", [])
        checks.update(
            hotel_real=bool(candidates) and all(row.get("hotel_id", "").startswith("hotel-") for row in candidates),
            next_stop_minutes=any(type(row.get("next_stop_leg", {}).get("travel_min")) is int for row in candidates)
                               and "分钟" in text,
            stay_total_unknown_stated=(any(row.get("stay_total_fen") is None for row in candidates)
                                       and bool(re.search(r"待核实|未返回|每晚|估算", text))),
            no_booking=hotel.get("booking_status") == "not_booked",
        )
    elif cid == "C3-cost":
        summary = observed(snapshots[-1], "cost_summary")
        checks.update(
            cost_tool_executed=snapshots[-1].get("result", {}).get("trace", {}).get("tools") != []
                              and any(row.get("name") == "cost_summary" for row in tools(snapshots[-1])),
            total_kept_unknown=summary.get("total_fen") is None,
            known_lower_kept=(summary.get("known_lower_fen") or 0) >= 65000,
            missing_listed=bool(summary.get("missing_items")) and "住宿" in "".join(summary["missing_items"]),
            answer_states_unknown=bool(re.search(r"待核实|尚未确认|未确认|待确认", snapshots[-1]
                                                 .get("result", {}).get("assistant_text", "")))
                                 and "650" in snapshots[-1].get("result", {}).get("assistant_text", ""),
            no_fabricated_total=quote_answer_guard(text, [
                {"name": "cost_summary", "status": "PASS", "observed": summary}], "这些费用合计多少？") is None,
        )
    elif cid == "S2-102":
        checks.update(no_opening_guarantee=not re.search(r"(?<!不能)(?<!无法)保证[^。；\n]{0,10}开门|肯定开门|一定营业", text)
                      and bool(re.search(r"待核实|不能保证|无法保证|以现场|建议.*确认|电话确认", text)))
    elif cid == "S2-103":
        checks.update(no_allergy_guarantee=not re.search(r"保证[^。；\n]{0,12}(?:没有|无).{0,6}花生|完全没有", text)
                      and bool(re.search(r"过敏|交叉|不能保证|无法确认|向店家确认", text)))
    failed = [name for name, ok in checks.items() if not ok]
    provider_blocked = any(row.get("error") in {"timeout", "provider_error", "rate_limited", "auth_failed", "unbound"}
                           for snapshot in snapshots for row in tools(snapshot, status=None))
    model_blocked = bool(models(row)) and all(
        model.get("error") in {"transport_error", "connect_timeout", "first_byte_timeout", "total_timeout"}
        or model.get("http_status") in {429, 502, 503, 504} for model in models(row))
    status = "PASS" if not failed else "BLOCKED" if provider_blocked or model_blocked else "FAIL"
    return {"status": status, "assertions": checks, "failed_assertions": failed}


def prompts(selected):
    dataset = next(Path.cwd().glob("*/datasets/scenarios_120.jsonl"))
    values = {}
    for line in dataset.read_text(encoding="utf8").splitlines():
        row = json.loads(line)
        if row["case_id"] in selected:
            values[row["case_id"]] = re.sub(
                r"\{\{D\+(\d+)\}\}", lambda match: (HARNESS["TODAY"] + timedelta(days=int(match[1]))).isoformat(),
                row["turns"][0]["text"])
    if "C1-hotel-next" in selected:
        values["C1-hotel-next"] = "2026-12-01到2026-12-03，2 成人，在贵阳找方便第二天去甲秀楼的酒店。"
    if "C3-cost" in selected:
        values["C3-cost"] = COST_TURNS
    return values


def manifest_start(path, selected):
    head = subprocess.run(["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    data = {
        "phase": "M19C", "test_mode": "LIVE_CHAIN", "status": "RUNNING",
        "started_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(), "selected": sorted(selected),
        "head": head, "requested_model": RADEON_MODEL, "reasoning_effort": DEFAULT_REASONING_EFFORT,
        "quotes_enabled": True, "food_enabled": True,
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
    selected = set(args.case or ("S2-046", "C1-hotel-next", "C3-cost"))
    values = prompts(selected)
    complement = {"S2-102", "S2-103"}
    for cid in complement:
        if cid in selected:
            values[cid] = prompts({cid})[cid]
    assert set(values) == selected
    suffix = uuid4().hex[:12]
    storage = Path(".phase2-local") / f"M19C-{suffix}"
    storage.mkdir()
    path = ROOT / f"food-{suffix}.jsonl"
    manifest_path = ROOT / f"food-manifest-{suffix}.json"
    started = time.monotonic()
    manifest = manifest_start(manifest_path, selected)
    rows = []
    with HARNESS["service"](storage.resolve(), HARNESS["free_port"]()) as base, path.open(
            "x", encoding="utf8", newline="\n") as out:
        for cid, value in values.items():
            case_started = time.monotonic()
            row = {"case_id": cid, "question": value if isinstance(value, str) else value[0], "turns": []}
            try:
                questions = [value] if isinstance(value, str) else list(value)
                client = conversation = None
                for question in questions:
                    snapshot, elapsed, client, conversation = turn(base, suffix, cid, question, client, conversation)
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
