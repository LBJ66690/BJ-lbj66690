"""Run-local projection of a verified memory change into planner and query inputs."""
from contextlib import closing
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

from backend.agent.planning import PlanInput, merge_planning_conditions
from backend.agent_service import memory_query_conditions


class MemoryServiceProjection(unittest.TestCase):
    def test_latest_place_party_and_date_apply_to_tool_query_view(self):
        query = {"kind": "route", "route": {"mode": "walk", "destination": {"text": "青岩古镇"}},
                 "dates": ["2026-12-05"], "hotel_fields": {}}
        state = {"slots": {"destination": {"value": "梵净山西门"}, "travelers_total": {"value": 3},
                           "start_date": {"value": "2026-12-06"}}}
        actual, party = memory_query_conditions(query, state, {"destination", "travelers_total", "start_date"})
        self.assertEqual(actual["route"]["destination"]["text"], "梵净山西门")
        self.assertEqual(actual["route"]["mode"], "walk")
        self.assertEqual(actual["dates"], ["2026-12-06"])
        self.assertEqual(party, {"travelers_total": 3})
        self.assertEqual(query["route"]["destination"]["text"], "青岩古镇")

    def test_confirmed_form_cannot_silently_override_model_selection(self):
        with self.assertRaisesRegex(PlanInput, "已确认表单"):
            merge_planning_conditions({"adults": 3}, {"adults": 2}, {"adults": "confirmed_form"})

    def test_only_new_validated_state_wins_over_stale_tool_arguments(self):
        selected = {"budget_fen": 950000, "destination": "梵净山西门"}
        old = {"budget_fen": 400000, "destination": "梵净山东门"}
        actual = merge_planning_conditions(selected, old, {"budget_fen": "current_message"})
        self.assertEqual(actual, {"budget_fen": 400000, "destination": "梵净山西门"})

    def test_memory_tool_then_forecast_share_current_message_provenance(self):
        case = case_fixture("GZ-TOOL-DECISION-008")
        text = "这趟改到12月4日。请按新日期查梵净山东门的降雨概率。"
        case = {**case, "conversation": [{"role": "user", "content": text}]}
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"MAAS_API_KEY": "offline-test-credential"}):
            root = Path(folder)
            journal = Journal(root / "events.jsonl")
            reviews = []

            def respond(req):
                body = json.loads(req.content)
                if not reviews:
                    reviews.append(body)
                    scope_text = body["messages"][0]["content"].split("下列范围由服务端绑定：", 1)[1]
                    scope, _ = json.JSONDecoder().raw_decode(scope_text)
                    patch_note = {"base_version": scope["base_version"], "operations": [
                        {"op": "set", "field": "start_date", "value": "2026-12-04", "quote": "这趟改到12月4日",
                         "source_message_id": scope["source_message_id"], "semantic_status": "explicit_correction"}]}
                    weather_tool = next(t["function"]["name"] for t in body["tools"]
                                        if "weather_forecast" in t["function"]["name"])
                    calls = [("change", "apply_memory_patch", patch_note),
                             ("forecast", weather_tool, {"place": "梵净山东门", "date": "2026-12-04"})]
                    message = {"tool_calls": [{"id": ident, "type": "function",
                              "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}
                              for ident, name, args in calls]}
                    reason = "tool_calls"
                else:
                    reviews.append(body)
                    receipts = [json.loads(m["content"]) for m in body["messages"] if m["role"] == "tool"]
                    self.assertEqual(receipts[0]["status"], "ok")
                    self.assertEqual(receipts[0]["confirmed"]["start_date"], "2026-12-04")
                    ref = receipts[1]["evidence_id"]
                    msg = {"kind": "answer", "text": "12月4日梵净山东门的降雨概率为73%。",
                           "evidence_ids": [ref], "uncertainties": []}
                    message, reason = {"content": json.dumps(msg, ensure_ascii=False)}, "stop"
                return httpx2.Response(200, json={"choices": [{"finish_reason": reason, "message": message}]})

            exercise_product(case, root / "instance", journal, 4, transport=httpx2.MockTransport(respond))
            events = journal.rows()
            done = next(row for row in events if row["kind"] == "turn_finished")
            self.assertEqual(done["record"]["result"]["state"], "completed")
            self.assertEqual(len(reviews), 3)
            self.assertFalse(reviews[-1].get("tools"))
            self.assertEqual(sum(row["kind"] == "supplier_result" for row in events), 1)
            self.assertTrue(all("_memory_patches" not in str(row) for row in events))
            with closing(sqlite3.connect(root / "instance" / "travel.sqlite3")) as db:
                state = json.loads(db.execute("SELECT state_json FROM conversation_state").fetchone()[0])
            entry = state["slots"]["start_date"]
            self.assertEqual((entry["value"], entry["quote"]), ("2026-12-04", "这趟改到12月4日"))
            self.assertEqual(entry["message_id"], done["record"]["message_id"])
