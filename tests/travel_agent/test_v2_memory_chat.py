"""Verify source-bound memory through the standard authenticated chat endpoint."""
from contextlib import closing
from copy import deepcopy
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx2

from benchmark.evidence import Journal
from benchmark.product import exercise_product
from benchmark.test_product import case_fixture


class MemoryThroughChat(unittest.TestCase):
    def test_short_first_message_packs_with_many_available_tools(self):
        case = deepcopy(case_fixture("GZ-MULTI-TURN-008"))
        case["conversation"] = [{"role": "user", "content": "你好"}]

        def script(body, snapshot, sent):
            self.assertEqual(body["messages"][-1]["content"], "你好")
            return self.final("你好，我在。")

        with patch.dict(os.environ, {"TRAVEL_CONTEXT_WINDOW_TOKENS": "24000"}):
            _, results, bodies, _ = self.run_case(case, script)
        self.assertEqual(len(bodies), 1)
        self.assertEqual(results[0]["assistant_text"], "你好，我在。")
        self.assertIn("reduced_tool_schema_count", results[0]["trace"]["model"][0]["context_window"])

    def run_case(self, case, script, *, assert_no_trip_writes=False):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"MAAS_API_KEY": "offline-test-credential"}):
            episode = Path(folder)
            journal = Journal(episode / "events.jsonl")
            bodies = []

            def answer(request):
                body = json.loads(request.content)
                bodies.append(body)
                snapshot = next(e["snapshot"] for e in reversed(journal.rows()) if e["kind"] == "product_context")
                message, finish = script(body, snapshot, bodies)
                return httpx2.Response(200, json={"choices": [{"finish_reason": finish, "message": message}]})

            exercise_product(case, episode / "instance", journal, 8, transport=httpx2.MockTransport(answer))
            events = journal.rows()
            with closing(sqlite3.connect(episode / "instance" / "travel.sqlite3")) as db:
                state = json.loads(db.execute("SELECT state_json FROM conversation_state").fetchone()[0])
                results = [json.loads(r[0]) for r in db.execute("SELECT result_json FROM runs ORDER BY rowid")]
                if assert_no_trip_writes:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM trips").fetchone()[0], 0)
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM planning_drafts").fetchone()[0], 0)
        return state, results, bodies, events

    @staticmethod
    def patch_from(snapshot, value, quote, field="destination"):
        return {"base_version": snapshot["state"]["version"], "operations": [
            {"op": "set", "field": field, "value": value, "source_message_id": snapshot["message_id"],
             "quote": quote, "semantic_status": "explicit_correction"}
        ]}

    @staticmethod
    def final(text, memory_patch=None):
        body = {"kind": "answer", "text": text, "evidence_ids": [], "uncertainties": []}
        if memory_patch is not None:
            body["memory_patch"] = memory_patch
        return {"content": json.dumps(body, ensure_ascii=False)}, "stop"

    def test_actual_next_run_gets_correction_with_original_message_source(self):
        case = case_fixture("GZ-MULTI-TURN-008")
        def script(body, snapshot, bodies):
            if len(bodies) == 1:
                self.assertNotIn("destination", snapshot["state"]["slots"])
                return self.final("先按原约定讨论。", self.patch_from(snapshot, "梵净山东门", "江口东门"))
            if len(bodies) == 2:
                self.assertEqual(snapshot["state"]["slots"]["destination"]["value"], "梵净山东门")
                return self.final("按确认单改走西门。", self.patch_from(snapshot, "梵净山西门", "确认单写西门"))
            self.assertEqual(snapshot["state"]["slots"]["destination"]["value"], "梵净山西门")
            self.assertIn("确认单写西门", body["messages"][0]["content"])
            return self.final("改走梵净山西门，东门接驳不沿用，西门车程待查。")

        state, results, bodies, events = self.run_case(case, script)
        slot = state["slots"]["destination"]
        self.assertEqual((slot["value"], slot["quote"], slot["semantic_status"]),
                         ("梵净山西门", "确认单写西门", "explicit_correction"))
        accepted = [e for e in events if e["kind"] == "turn_finished"]
        self.assertEqual(slot["message_id"], accepted[1]["record"]["message_id"])
        self.assertEqual(len(bodies), 3)
        self.assertTrue(all("_memory_patches" not in r for r in results))
        self.assertEqual([len(r["trace"]["tools"]) for r in results], [0, 0, 0])

    def test_rejected_batch_cannot_invoke_following_tool_or_apply_false_source(self):
        case = deepcopy(case_fixture("GZ-MULTI-TURN-008"))
        case["conversation"] = case["conversation"][:1]

        def script(body, snapshot, bodies):
            if len(bodies) == 1:
                names = {s["function"]["name"] for s in body["tools"]}
                self.assertIn("apply_memory_patch", names)
                invalid = self.patch_from(snapshot, "梵净山西门", "这个源根本不存在")
                return {"tool_calls": [
                    {"id": "patch", "type": "function", "function": {
                        "name": "apply_memory_patch", "arguments": json.dumps(invalid, ensure_ascii=False)}},
                    {"id": "place", "type": "function", "function": {
                        "name": "resolve_guizhou_place", "arguments": '{"query":"梵净山"}'}}
                ]}, "tool_calls"
            receipts = [json.loads(m["content"]) for m in body["messages"] if m["role"] == "tool"]
            self.assertEqual(receipts[0]["feedback"]["code"], "invalid_memory_source")
            self.assertEqual(receipts[1]["code"], "memory_patch_dependency_failed")
            return self.final("条件尚未更新。")

        state, results, bodies, _ = self.run_case(case, script)
        self.assertNotIn("destination", state["slots"])
        self.assertEqual(len(bodies), 2)
        self.assertEqual([r["status"] for r in results[0]["trace"]["tools"]], ["FAIL", "FAIL"])
    def test_valid_batch_reads_new_condition_before_next_tool_and_commits_once(self):
        case = deepcopy(case_fixture("GZ-MULTI-TURN-008"))
        case["conversation"] = case["conversation"][1:2]

        def script(body, snapshot, bodies):
            proposed = self.patch_from(snapshot, "梵净山西门", "确认单写西门")
            if len(bodies) == 1:
                return {"tool_calls": [
                    {"id": "patch", "type": "function", "function": {
                        "name": "apply_memory_patch", "arguments": json.dumps(proposed, ensure_ascii=False)}},
                    {"id": "place", "type": "function", "function": {
                        "name": "resolve_guizhou_place", "arguments": '{"query":"梵净山西门"}'}}
                ]}, "tool_calls"
            receipts = [json.loads(m["content"]) for m in body["messages"] if m["role"] == "tool"]
            self.assertEqual(receipts[0]["confirmed"]["destination"], "梵净山西门")
            self.assertEqual(receipts[1]["status"], "ok")
            self.assertIn("梵净山西门", json.dumps(receipts[1], ensure_ascii=False))
            return self.final("按确认单用西门。", proposed)

        state, results, bodies, _ = self.run_case(case, script)
        self.assertIn("destination", state["slots"], (results[0]["result"], results[0]["trace"].get("memory_patch"), results[0]["trace"].get("tools")))
        self.assertEqual(state["slots"]["destination"]["value"], "梵净山西门")
        self.assertEqual(len(bodies), 3)
        self.assertFalse(bodies[-1].get("tools"))
        trace = results[0]["trace"]
        self.assertEqual([r["name"] for r in trace["tools"]], ["apply_memory_patch", "resolve_guizhou_place"])
        self.assertEqual(trace["memory_commit"]["changed_fields"], ["destination"])
        self.assertTrue(trace["memory_patch"][-1]["duplicate"])

    def test_rejected_optional_memory_keeps_independent_final_without_repair(self):
        case = deepcopy(case_fixture("GZ-MULTI-TURN-008"))
        case["conversation"] = case["conversation"][1:2]
        prose = "确认单写的是西门，接驳时刻仍待核实。"

        def script(body, snapshot, bodies):
            return self.final(prose, self.patch_from(snapshot, "梵净山西门", "不存在的原话"))

        state, results, bodies, _ = self.run_case(case, script)
        self.assertNotIn("destination", state["slots"])
        self.assertEqual(len(bodies), 1)
        self.assertTrue(results[0]["assistant_text"].startswith(prose))
        self.assertEqual(results[0]["trace"]["memory_commit"]["status"], "rejected")

    def test_final_repair_rejects_forged_quote_without_extra_tool_call(self):
        case = deepcopy(case_fixture("GZ-MULTI-TURN-008"))
        case["conversation"] = case["conversation"][1:2]

        def script(body, snapshot, bodies):
            proposed = self.patch_from(snapshot, "梵净山西门", "原话没有这句")
            if len(bodies) == 2:
                self.assertFalse(body.get("tools"))
                self.assertIn("invalid_memory_source", body["messages"][-1]["content"])
            return self.final("已经更新。", proposed)

        state, results, bodies, _ = self.run_case(case, script)
        self.assertNotIn("destination", state["slots"])
        self.assertEqual(len(bodies), 2)
        self.assertNotIn("已经更新", results[0]["assistant_text"])
        self.assertTrue(results[0]["trace"]["memory_patch_rejected"])

    def test_rejected_memory_does_not_allow_an_embedded_save_claim(self):
        case = deepcopy(case_fixture("GZ-MULTI-TURN-008"))
        case["conversation"] = case["conversation"][1:2]

        def script(body, snapshot, bodies):
            invalid = self.patch_from(snapshot, "梵净山西门", "不在消息中的原话")
            if len(bodies) == 1:
                return self.final("好的，西门我已经替你记住了。接驳时刻仍待核实。", invalid)
            self.assertFalse(body.get("tools"))
            return self.final("确认单写的是西门。接驳时刻仍待核实，本轮会话条件未更新。")

        state, results, bodies, _ = self.run_case(case, script)
        self.assertNotIn("destination", state["slots"])
        self.assertEqual(len(bodies), 2)
        self.assertIn("接驳时刻仍待核实", results[0]["assistant_text"])
        self.assertNotIn("替你记住了", results[0]["assistant_text"])

    def test_oversized_batch_runs_no_tools_and_allows_one_grounded_final(self):
        case = deepcopy(case_fixture("GZ-MULTI-TURN-008"))
        case["conversation"] = case["conversation"][1:2]

        def script(body, snapshot, bodies):
            if len(bodies) == 1:
                return {"tool_calls": [
                    {"id": f"oversize-{i}", "type": "function", "function": {
                        "name": "resolve_guizhou_place", "arguments": '{"query":"梵净山"}'}}
                    for i in range(9)
                ]}, "tool_calls"
            self.assertFalse(body.get("tools"))
            self.assertIn("未执行", body["messages"][-1]["content"])
            return self.final("按确认单改走西门，接驳时间待核实。",
                              self.patch_from(snapshot, "梵净山西门", "确认单写西门"))

        state, results, bodies, _ = self.run_case(case, script)
        self.assertEqual(len(bodies), 2)
        self.assertEqual(results[0]["trace"]["tools"], [])
        self.assertEqual(state["slots"]["destination"]["value"], "梵净山西门")

    def test_explicit_entrance_correction_does_not_reopen_entrance_choice(self):
        case = deepcopy(case_fixture("GZ-MULTI-TURN-008"))
        case["conversation"] = case["conversation"][1:2]

        def script(body, snapshot, bodies):
            if len(bodies) == 1:
                return {"tool_calls": [{"id": "place", "type": "function", "function": {
                    "name": "resolve_guizhou_place", "arguments": '{"query":"梵净山","kind":"poi"}'}}]}, "tool_calls"
            proposed = self.patch_from(snapshot, "梵净山（西门）", "确认单写西门")
            if len(bodies) == 2:
                self.assertEqual(body["tool_choice"], "required")
                return {"tool_calls": [{"id": "finish", "type": "function", "function": {
                    "name": "finish_answer", "arguments": "{}"}}]}, "tool_calls"
            if len(bodies) == 3:
                self.assertFalse(body.get("tools"))
                return {"content": json.dumps({"kind": "clarification", "text": "请选择东门还是西门？",
                        "uncertainties": [], "evidence_ids": [], "memory_patch": proposed,
                        "place_option_ids": ["fanjing-west", "fanjing-east"]}, ensure_ascii=False)}, "stop"
            self.assertIn("memory_choice_conflict", body["messages"][-1]["content"])
            return self.final("按确认单改走西门。")

        state, results, bodies, _ = self.run_case(case, script)
        self.assertEqual(state["slots"]["destination"]["value"], "梵净山（西门）")
        self.assertEqual(len(bodies), 4)
        self.assertEqual(results[0]["assistant_text"], "按确认单改走西门。")
