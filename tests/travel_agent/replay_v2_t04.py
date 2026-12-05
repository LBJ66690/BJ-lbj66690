"""Replay T04 at the HTTP entry point using local recorded responses and two recovery variants."""
import argparse
from contextlib import closing
from copy import deepcopy
import json
import os
from pathlib import Path
import sqlite3
from unittest.mock import patch

import httpx2

from benchmark.evidence import Journal
from benchmark.product import exercise_product
from benchmark.test_product import case_fixture


CASE = "GZ-MULTI-TURN-008"
ANSWER = "从印江方向去梵净山西门，取消江口东门接驳。按确认单的入园时段倒推出发时间，西门车程和接驳班次待核实。"


def recorded(path):
    return [row["payload"] for line in path.read_text(encoding="utf-8").splitlines()
            if (row := json.loads(line))["kind"] == "model_response"]


def replay(output, recordings, *, oversized):
    latest = recorded(recordings / "v2-retest" / "attempts" / (CASE + ".B5.1") / "events.jsonl")
    first = recorded(recordings / "v2" / "attempts" / (CASE + ".B5.1") / "events.jsonl")
    assert len(latest) == 5 and len(first) == 6
    tail = latest[4:] if oversized else first[3:]
    queue = [*latest[:4], None, *tail, None]
    output.mkdir()
    journal = Journal(output / "events.jsonl")
    case = deepcopy(case_fixture(CASE))
    case["fixtures"].pop("variant", None)  # Disable even local supplier discovery in this replay.
    requests = []

    def send(request):
        body = json.loads(request.content)
        messages = body["messages"]
        step = len(requests)
        requests.append(body)
        if step == 4:
            assert not body.get("tools") and "memory_choice_conflict" in messages[-1]["content"]
        if step == 5:
            assert "单批最多提交 4 个工具调用" in messages[0]["content"]
            assert "确认单写西门" in messages[0]["content"]
            assert "按确认单" in messages[-1]["content"]
        if step == len(queue) - 1:
            if oversized:
                assert not body.get("tools") and "全部未执行" in messages[-1]["content"]
            else:
                names = {spec["function"]["name"] for spec in body["tools"]}
                assert "resolve_guizhou_place" not in names
                active_list = messages[0]["content"].split("本轮已启用的工具如下：\n", 1)[1].splitlines()[0]
                assert set(active_list.split("、")) == names
        observed = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
        refs = [row["evidence_id"] for row in observed if row.get("evidence_id")]
        if packet := deepcopy(queue[step]):
            message = packet["choices"][0]["message"]
            if message.get("content"):
                final = json.loads(message["content"])
                if memory := final.get("memory_patch"):
                    snapshot = next(e["snapshot"] for e in reversed(journal.rows()) if e["kind"] == "product_context")
                    memory["base_version"] = snapshot["state"]["version"]
                    for op in memory["operations"]:
                        op["source_message_id"] = snapshot["message_id"]
                final["evidence_ids"] = refs[:len(final.get("evidence_ids", ()))]
                message["content"] = json.dumps(final, ensure_ascii=False)
        else:
            text = "按确认单上的梵净山西门继续，原江口东门安排取消。" if step == 4 else ANSWER
            final = {"kind": "answer", "text": text, "uncertainties": [], "evidence_ids": refs if step != 4 else []}
            packet = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(final, ensure_ascii=False)}}]}
        return httpx2.Response(200, json=packet)

    with patch.dict(os.environ, {"MAAS_API_KEY": "offline-test-credential", "TRAVEL_DEMO_DEFAULTS": "1"}):
        exercise_product(case, output / "instance", journal, len(queue), transport=httpx2.MockTransport(send))

    events = journal.rows()
    contexts = [row["snapshot"] for row in events if row["kind"] == "product_context"]
    rounds = [row for row in events if row["kind"] == "turn_finished"]
    traces = [row["record"]["result"]["trace"] for row in rounds]
    assert len(requests) == len(queue) and len(contexts) == len(rounds) == 3
    assert all(row["record"]["state"] == "completed" for row in rounds)
    assert not contexts[0]["state"]["slots"].get("destination")
    east = contexts[1]["state"]["slots"]["destination"]
    west = contexts[2]["state"]["slots"]["destination"]
    assert (east["value"], east["state_version"], east["message_id"]) == (
        "梵净山（江口东门）", 1, contexts[0]["message_id"])
    assert (west["value"], west["state_version"], west["message_id"], west["quote"], west["semantic_status"]) == (
        "梵净山（西门）", 2, contexts[1]["message_id"], "确认单写西门", "explicit_correction")
    assert east["quote"] in rounds[0]["input"]
    assert all(trace["memory_commit"]["status"] == "committed" for trace in traces[:2])
    prose = "".join(row["answer"].split("\n\n", 1)[0] for row in rounds[1:])
    assert "？" not in prose and "?" not in prose
    assert rounds[2]["answer"].startswith(ANSWER)
    assert all(trace.get("stop_reason") != "context_limit" for trace in traces)
    if oversized:
        trace = traces[2]
        assert (trace["tool_batch_rejection"]["limit"], trace["tool_batch_rejection"]["received"]) == (4, 5)
        assert not trace["tools"]
    else:
        trace = traces[2]
        place = next(row for row in trace["tools"] if row["name"] == "resolve_guizhou_place")
        assert place["observed"]["matches"][0]["id"] == "fanjing-west"
        assert trace["model"][-1]["context_window"]["reduced_tool_schema_count"] == 2
        assert place["observation_evidence_id"] in rounds[2]["record"]["result"]["evidence_ids"]
        assert len(trace["model"][-1]["readback_ids"]) == 6
    assert all(row["mode"] == "scripted_model" for row in events if row["kind"] == "model_request")
    assert not any(row["kind"] in {"supplier_result", "supplier_request"} for row in events)
    with closing(sqlite3.connect(output / "instance" / "travel.sqlite3")) as db:
        version, state = db.execute("SELECT version, state_json FROM conversation_state").fetchone()
        assert version == 3 and json.loads(state)["slots"]["destination"] == west
        for table in ("trips", "trip_versions", "planning_drafts"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    print(f"{output.name}: PASS; 3 turns; {len(queue) - 2} recorded + 2 scripted; real model/supplier/trip writes 0")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recordings", type=Path)
    parser.add_argument("output", type=Path, help="New directory for offline evidence")
    args = parser.parse_args()
    args.output.mkdir()
    replay(args.output / "batch-rejection", args.recordings, oversized=True)
    replay(args.output / "context-recovery", args.recordings, oversized=False)
