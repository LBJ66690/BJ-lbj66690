"""Project private P0 browser evidence into metadata-only V3 release reports."""

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
from statistics import median


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def integer_values(values):
    return [value for value in values if type(value) is int]


def counts_by(records, field):
    return dict(Counter(row[field] for row in records if row.get(field) is not None))


def estimate_cost(req, usage, rates):
    if usage is None:
        return None
    hour = datetime.fromisoformat(req["at_utc"]).astimezone(timezone(timedelta(hours=8))).hour
    tariff = rates["day" if 8 <= hour < 21 else "night"]
    cached = usage["cached_prompt_tokens"] or 0
    total = ((usage["prompt_tokens"] - cached) * Decimal(str(tariff["input"]))
             + cached * Decimal(str(tariff["cached_input"]))
             + usage["completion_tokens"] * Decimal(str(tariff["output"])))
    return float(total / 1_000_000)


def project(source):
    browser = read_json(source / "browser-summary.json")
    server = read_json(source / "server-summary.json")
    if browser["mode"] != "live" or server["mode"] != "live":
        raise ValueError("Only a live batch belongs in the ModelArts release evidence")
    raw = [json.loads(line) for line in (source / "model-requests.jsonl").read_text(encoding="utf-8").splitlines()]
    requests = [row for row in raw if row["kind"] == "model_request"]
    request_by_id = {row["request_id"]: row for row in requests}
    if len(request_by_id) != len(requests) or len(requests) != server["model_http"]["physical_requests"]:
        raise ValueError("Physical request ledger and server counts differ")
    headers = {row["request_id"]: row for row in raw if row["kind"] == "response_headers"}
    responses = {row["request_id"]: row for row in raw if row["kind"] == "model_response"}
    models = []
    groups = {}
    assigned = set()
    for path in sorted(source.glob("P0-*/run.json")):
        case = read_json(path)
        test_id = case["test_id"]
        turns = []
        for turn in case["turns"]:
            run_id = turn.get("run_id")
            selected = [row for row in requests if run_id is not None and row["run_id"] == run_id]
            joined = []
            for req in selected:
                key = req["request_id"]
                if key in assigned or req["conversation_id"] != turn["conversation_id"]:
                    raise ValueError("Physical request has inconsistent browser scope")
                assigned.add(key)
                res = responses.get(key, {})
                status = headers.get(key, {}).get("http_status")
                usage = res.get("usage")
                joined.append({
                    "test_id": test_id, "turn": turn["number"], "conversation_id": test_id,
                    "run_id": f"{test_id}-turn-{turn['number']:02d}",
                    "request_id": key, "physical_http_count": 1, "model_id": req["model"],
                    "http_status": status, "finish_reason": res.get("finish_reason"),
                    "max_tokens": req["provider_max_tokens"], "reasoning_effort": req["reasoning_effort"],
                    "tool_schema_count": req["tool_schema_count"],
                    "tool_schema_tokens_estimated": req["tool_schema_tokens_estimated"],
                    "prompt_tokens": usage["prompt_tokens"] if usage else None,
                    "completion_tokens": usage["completion_tokens"] if usage else None,
                    "cached_prompt_tokens": usage["cached_prompt_tokens"] if usage else None,
                    "estimated_cost": estimate_cost(req, usage, server["model_http"]["price_cny_per_million"]),
                    "actual_cost": None, "authorized_by": "user",
                    "authorization_reference": server["model_http"]["authorization_reference"],
                    "timestamp": req["at_utc"],
                })
            models.extend(joined)
            events = turn.get("events", ())
            traces = turn.get("trace", {})
            tool_rows = traces.get("tools", ())
            turns.append({
                "turn": turn["number"], "state": turn.get("state"), "stop_reason": traces.get("stop_reason"),
                "first_visible_text_ms": turn.get("first_visible_text_ms"), "elapsed_ms": turn.get("elapsed_ms"),
                "request_count": len(joined),
                "initial_schema_count": joined[0]["tool_schema_count"] if joined else None,
                "initial_schema_tokens_estimated": joined[0]["tool_schema_tokens_estimated"] if joined else None,
                "initial_system_tokens_estimated": (turn.get("model_steps") or [{}])[0].get("system_tokens_estimated"),
                "final_schema_count": joined[-1]["tool_schema_count"] if joined else None,
                "prompt_tokens": sum(integer_values(row["prompt_tokens"] for row in joined)),
                "completion_tokens": sum(integer_values(row["completion_tokens"] for row in joined)),
                "finish_reasons": counts_by(joined, "finish_reason"),
                "capabilities_discovered": sum(evt["type"] == "capability.discovered" for evt in events),
                "schema_exposure_tokens_estimated": sum(integer_values(
                    evt["payload"].get("estimated_tokens") for evt in events if evt["type"] == "tool.schema.exposed")),
                "skill_reads": len(traces.get("skill_reads", ())),
                "skill_read_bytes": sum(integer_values(row.get("bytes") for row in traces.get("skill_read_metrics", ()))),
                "local_knowledge_first_bytes": sum(integer_values(
                    row.get("observation_bytes") for row in tool_rows if row.get("name") == "search_guizhou_knowledge")),
                "observation_pages_read": sum(evt["type"] == "observation.page.read" for evt in events),
                "history_reads": sum(row.get("name") == "read_conversation_history" and row.get("status") == "PASS"
                                     for row in tool_rows),
            })
        visible = integer_values(turn["first_visible_text_ms"] for turn in turns)
        total = integer_values(turn["elapsed_ms"] for turn in turns)
        groups[test_id] = {
            "browser_execution": case.get("browser_execution"), "turns": turns,
            "first_visible_text_median_ms": median(visible) if visible else None,
            "elapsed_total_ms": sum(total), "formal_trip_counts": browser.get("final_formal_trip_counts"),
        }
    if len(assigned) != len(requests):
        raise ValueError("A physical request could not be linked to an original browser case and turn")
    batch = {
        "browser_execution": browser.get("browser_execution"), "ledgers": server["model_http"],
        "initial_formal_trip_counts": browser.get("initial_formal_trip_counts"),
        "final_formal_trip_counts": browser.get("final_formal_trip_counts"),
        "external_supplier_dispatches": server["dispatch"]["external_requests"],
        "blocked_supplier_attempts": server["blocked_supplier_attempts"],
        "started_at": browser.get("started_at"), "finished_at": browser.get("finished_at"),
        "estimated_cost_cny": round(sum(row["estimated_cost"] or 0 for row in models), 6),
        "actual_cost_cny": None,
        "groups": groups,
    }
    return batch, models


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("summary", type=Path)
    parser.add_argument("ledger", type=Path)
    args = parser.parse_args()
    summary, requests = project(args.source)
    write_json(args.summary, summary)
    write_json(args.ledger, {"requests": requests})


if __name__ == "__main__":
    main()
