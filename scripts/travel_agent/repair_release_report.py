"""Render R12 evidence without treating local injections as successful live trials."""
from datetime import datetime
from pathlib import Path
import argparse
import json
from math import ceil

from scripts.travel_agent.repair_batch_plan import build_batch_plan


SUCCESS = "PASS"
STATES = ("PASS", "FAIL", "BLOCKED", "SKIPPED", "NOT_RUN")
TOOL_NAMES = {
    "weather_forecast": "天气", "hotel_search": "酒店", "get-tickets": "铁路",
    "search_flights": "航班", "route": "地图接驳", "verify_travel_notice": "公告核验",
    "web_fetch": "公开原文读取", "taxi_quote": "打车报价", "dining_search": "餐饮",
}


def read(path):
    return json.loads(Path(path).read_bytes())


def percentile(values, fraction):
    if not values:
        return None
    return sorted(values)[ceil(fraction * len(values)) - 1]


def _trial_rows(plan, files):
    trials = {case["scenario_id"]: {
        "scenario_id": case["scenario_id"], "expected_goals": case["expected_goals"], "model_mode": case["model_mode"],
        "tool_mode": case["tool_mode"], "status": "NOT_RUN", "executed": False, "goals_satisfied": 0,
    } for case in plan["scenarios"]}
    attempts = []
    for path in files:
        summary = read(path)
        if (summary.get("gate"), summary.get("mode"), summary.get("run_id")) != ("R12", "business_live", path.parent.name):
            continue
        candidate_plan = read(path.parent / "plan.json")
        if (candidate_plan["dates"] != plan["dates"]
                or candidate_plan["case_fixture_sha256"] != plan["case_fixture_sha256"]):
            continue
        attempts.append((path, summary))
        for row in summary["results"]:
            trial = trials.get(row["scenario_id"])
            if trial is None:
                continue
            if not row.get("executed"):
                if not trial["executed"] and row["status"] in {"BLOCKED", "SKIPPED"}:
                    trial.update(status=row["status"], reason=row.get("reason"), evidence=path.as_posix())
                continue
            allowed = set(trial["expected_goals"])
            checks = row.get("goal_checks") or {}
            passed = sum(checks.get(goal) is True for goal in allowed)
            status = row["status"]
            if status == "PASS" and passed != len(allowed):
                status = "FAIL"
            trial.update(status=status, executed=True, goals_satisfied=passed, evidence=path.as_posix(),
                         run_id=summary["run_id"], goal_checks=checks, reason=row.get("reason"),
                         runs=row.get("evidence", {}).get("runs", []))
    return trials, attempts


def _trace_metrics(trials):
    timings = {"queue_ms": [], "model_ms": [], "tool_ms": [], "total_ms": []}
    matrix = {name: {"capability": label, "dispatched": 0, "observed": 0,
                     "read_back": 0, "read_back_and_cited": 0}
              for name, label in TOOL_NAMES.items()}
    exhausted = 0
    outcomes = {}
    for trial in trials.values():
        for run in trial.pop("runs", []):
            result = run.get("result") or {}
            trace = result.get("trace", {})
            model, tools = trace.get("model", []), trace.get("tools", [])
            time = trace.get("timings", {})
            if type(time.get("queue_ms")) is int:
                timings["queue_ms"].append(time["queue_ms"])
                if type(time.get("execution_ms")) is int:
                    timings["total_ms"].append(time["queue_ms"] + time["execution_ms"])
            for label, span in (("model_ms", model), ("tool_ms", tools)):
                values = [row["elapsed_ms"] for row in span if type(row.get("elapsed_ms")) is int]
                if values:
                    timings[label].append(sum(values))
            readbacks = {i for row in model if not row.get("error") for i in row.get("readback_ids", ())}
            citations = set(result.get("evidence_ids", ()))
            if trace.get("stop_reason") == "budget_exhausted":
                exhausted += 1
            if trial["tool_mode"] != "live":
                continue
            for dispatch in trace.get("provider_attempts", ()):
                provider = dispatch.get("service")
                if not provider:
                    continue
                key = dispatch.get("error") or dispatch.get("status") or "unknown"
                bucket = outcomes.setdefault(provider, {})
                bucket[key] = bucket.get(key, 0) + 1
            for row in tools:
                usage = matrix.get(row.get("name"))
                if usage is None:
                    continue
                usage["dispatched"] += 1
                accepted = row.get("status") == "PASS" and bool(row.get("observation_evidence_id"))
                seen = accepted and row.get("id") in readbacks
                usage["observed"] += int(accepted)
                usage["read_back"] += int(seen)
                usage["read_back_and_cited"] += int(seen and row.get("observation_evidence_id") in citations)
    latency = {key: {"samples": len(values), "p50": percentile(values, .5), "p95": percentile(values, .95)}
               for key, values in timings.items()}
    return matrix, latency, outcomes, exhausted


def build_report(root, pilot, offline, browser_fixture, browser_live=None, business_evidence=()):
    by_location = {}
    for path in [*sorted(pilot.glob("attempt-*/*/summary.json")), *business_evidence]:
        by_location.setdefault(path.resolve(), path)
    files = list(by_location.values())
    if not files:
        raise ValueError("pilot evidence missing")
    frozen = read(files[0].parent / "plan.json")
    plan = build_batch_plan(root, mode="business_live", case_set="all",
                            now=datetime.fromisoformat(frozen["reference_time"]))
    trials, attempts = _trial_rows(plan, files)
    statuses = {key: sum(row["status"] == key for row in trials.values()) for key in STATES}
    matrix, latency, outcomes, exhausted = _trace_metrics(trials)
    observed = [data for _, data in attempts] + [read(path) for path in pilot.glob("official-*-diagnostic.json")]
    amount = lambda key: sum(row.get(key, 0) for row in observed)
    usage = lambda key: sum(row.get("usage", {}).get(key, 0) for row in observed)
    offline_result = read(offline)
    fixture = read(browser_fixture)
    live = read(browser_live) if browser_live else {"status": "NOT_RUN"}
    complete = (statuses["PASS"] == plan["planned"] and offline_result["status"] == SUCCESS
                and fixture["status"] == SUCCESS and live["status"] == SUCCESS)
    return {
        "status": "PASS" if complete else "BLOCKED",
        "planned": plan["planned"], "expected_goal_count": plan["expected_goal_count"], "scenarios": list(trials.values()),
        "executed": sum(row["executed"] for row in trials.values()), "case_counts": statuses,
        "goals_satisfied": sum(row["goals_satisfied"] for row in trials.values()),
        "model_http_requests": amount("model_http_requests"),
        "observable_external_requests": amount("observable_external_requests"),
        "actual_output_tokens_observed": usage("observed_output_tokens"),
        "reserved_output_tokens": usage("reserved_output_tokens"), "cost_amount": None, "remote_internal_requests": None,
        "attempt_evidence": [path.as_posix() for path, _ in attempts],
        "tool_delivery_counts": matrix, "latency_ms": latency, "provider_status_counts": outcomes,
        "budget_exhaustion_runs": exhausted,
        "offline": {"status": offline_result["status"], "tests_run": offline_result["tests_run"], "evidence": offline.as_posix()},
        "ui_fixture": {"status": fixture["status"], "evidence": browser_fixture.as_posix()},
        "ui_live": {"status": live["status"], "evidence": browser_live.as_posix() if browser_live else None},
    }


def render(report):
    stats = report["case_counts"]
    rows = ["# R12 总验收", "",
            f'**{report["status"]}**。计划 {report["planned"]} 次，已执行 {report["executed"]} 次。'
            f'通过 {stats["PASS"]}，失败 {stats["FAIL"]}，逐例阻塞 {stats["BLOCKED"]}，'
            f'跳过 {stats["SKIPPED"]}，尚未运行 {stats["NOT_RUN"]}。',
            f'已满足 {report["goals_satisfied"]}/{report["expected_goal_count"]} 个固定目标。', '',
            f'实际发出 {report["model_http_requests"]} 次模型 HTTP 请求和 '
            f'{report["observable_external_requests"]} 次可观测外部派发。供应商内部派发和实际扣费未知。', '',
            '| 能力 | 工具执行记录 | 有效观察 | 模型回读 | 回读且引用 |',
            '| --- | ---: | ---: | ---: | ---: |']
    for entry in report["tool_delivery_counts"].values():
        rows.append(f'| {entry["capability"]} | {entry["dispatched"]} | {entry["observed"]} | '
                    f'{entry["read_back"]} | {entry["read_back_and_cited"]} |')
    rows += ['', f'离线回归 {report["offline"]["status"]}，共 {report["offline"]["tests_run"]} 个用例。'
             f'浏览器注入层 {report["ui_fixture"]["status"]}，真实界面层 {report["ui_live"]["status"]}。', '',
             '逐例结果、证据位置和阶段耗时见 [机器可读报告](evidence/R12/release-status.json)。',
             '代码范围、验证方式和局部回滚见 [R12 接续记录](r12-continuation.md)。', '']
    return "\n".join(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", type=Path, required=True)
    parser.add_argument("--browser-fixture", type=Path, required=True)
    parser.add_argument("--browser-live", type=Path)
    parser.add_argument("--business-evidence", action="append", type=Path, default=[])
    args = parser.parse_args()
    root = Path.cwd()
    evidence = Path("docs/repair/evidence/R12")
    report = build_report(root, evidence / "pilot-authorized", args.offline, args.browser_fixture, args.browser_live,
                          args.business_evidence)
    (evidence / "release-status.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    Path("docs/repair/final_report.md").write_text(render(report), encoding="utf8")
    print(report["status"], report["case_counts"])
    return 0 if report["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
