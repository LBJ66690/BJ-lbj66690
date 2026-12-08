"""Recalculate the released Qianyou test figures using only local records."""

from collections import Counter, defaultdict
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
EVIDENCE = ROOT / "evidence"
CASES = ROOT / "cases"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def verify_offline():
    rows = [
        json.loads(line)
        for line in (EVIDENCE / "offline-replay.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    summary = load(EVIDENCE / "offline-summary.json")
    assert len(rows) == len({row["case_id"] for row in rows}) == summary["cases"] == 48
    assert Counter(row["split"] for row in rows) == {"dev": 12, "acceptance": 36}
    assert all(row["mode"] == "fixture" and row["model"] is None for row in rows)
    assert all(row["passed"] == all(row["checks"].values()) for row in rows)
    passed = sum(row["passed"] for row in rows)
    checks = [value for row in rows for value in row["checks"].values()]
    assert (passed, sum(checks), len(checks)) == (
        summary["passed"], summary["passed_checks"], summary["checks"]
    ) == (48, 299, 299)
    assert summary["model_calls"] == summary["network_attempts"] == 0
    return {"cases": f"{passed}/{len(rows)}", "checks": f"{sum(checks)}/{len(checks)}"}


def verify_browser():
    data = load(EVIDENCE / "live-runs.json")
    protocol = load(CASES / "live-protocol.json")
    cases = {case["id"]: case for case in protocol["cases"]}
    by_round = defaultdict(list)
    all_checks = []
    images = set()
    assert len(cases) == 3 and len({row["turn"] for row in data["turns"]}) == 6
    for row in data["turns"]:
        expected = cases[row["case_id"]]
        offset = row["round"] - 1
        assert row["prompt"] == expected["prompts"][offset]
        assert [check["criterion"] for check in row["checks"]] == expected["checks"][offset]
        flags = [check["pass"] for check in row["checks"]]
        assert len(flags) == 5 and all(isinstance(flag, bool) for flag in flags)
        all_checks.extend(flags)
        by_round[row["round"]].append(all(flags))
        if "screenshot" in row:
            screenshot = EVIDENCE / row["screenshot"]
            assert screenshot.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
            images.add(screenshot)
    assert len(images) == 3
    assert (sum(by_round[1]), len(by_round[1])) == (1, 3)
    assert (sum(by_round[2]), len(by_round[2])) == (1, 3)
    assert (sum(all_checks), len(all_checks)) == (18, 30)
    return {"first_turn": "1/3", "constraints": "18/30", "revision": "1/3"}


def verify_langchain():
    run = load(EVIDENCE / "langchain-pilot.json")
    scoring = load(EVIDENCE / "langchain-scoring.json")
    fixtures = load(CASES / "pilot-fixtures.json")
    prompts = {case["id"]: case["turns"] for case in fixtures["cases"]}
    case_totals = defaultdict(list)
    calls_by_system = defaultdict(list)
    turn_keys = set()
    for row in run["turns"]:
        assert row["prompt"] == prompts[row["case_id"]][row["round"] - 1]
        turn_keys.add((row["system"], row["case_id"], row["round"]))
        for call in row["model_calls"]:
            assert call["http"] == 200 and call["provider_model"] == run["config"]["model"]
            calls_by_system[row["system"]].append(call)
    assert len(turn_keys) == len(run["turns"]) == 6
    for pair in scoring["pairs"]:
        flags = [check["pass"] for check in pair["checks"]]
        assert len(flags) == 4 and pair["passed"] == sum(flags)
        assert pair["task_status"] == ("PASS" if all(flags) else "PARTIAL" if any(flags) else "FAIL")
        assert all((row["system"], row["case_id"], row["round"]) in turn_keys for row in pair["record"])
        case_totals[pair["system"]].append(sum(flags))
    assert sorted(case_totals["qianyou"]) == [0, 2] and case_totals["langchain"] == [4, 4]
    usage = {
        system: (
            len(calls), sum(call["input_tokens"] for call in calls), sum(call["output_tokens"] for call in calls)
        )
        for system, calls in calls_by_system.items()
    }
    assert usage == {"qianyou": (12, 187713, 14716), "langchain": (7, 30039, 8776)}
    return {"task_pass": {"qianyou": "0/2", "langchain": "2/2"}, "model_usage": usage}


def verify_design():
    benchmark = load(CASES / "benchmark-v1.2.json")
    cases = benchmark["cases"]
    assert len({case["id"] for case in cases}) == len(cases) == 24
    assert sum(len(case["checks"]) for case in cases) == 96
    assert Counter(case["split"] for case in cases) == {"pilot": 6, "formal": 18}
    product = benchmark["comparisons"]["consumer_product_benchmark"]
    pilot = product["pilot"]
    assert {row["name"] for row in product["products"]} == {
        "黔游 Agent", "AI游贵州", "黄小西带你游贵州", "飞猪帮帮"
    }
    assert set(pilot["case_ids"]) <= {case["id"] for case in product["cases"]}
    assert len(product["products"]) * len(pilot["case_ids"]) * pilot["repeats"] == pilot["planned_attempts"] == 8
    assert product["status"] == "NOT_RUN"
    return {"cases": len(cases), "planned_competitor_pilot": 8, "status": product["status"]}


if __name__ == "__main__":
    print(json.dumps({
        "offline": verify_offline(),
        "browser": verify_browser(),
        "langchain": verify_langchain(),
        "design": verify_design(),
    }, ensure_ascii=False, indent=2))
