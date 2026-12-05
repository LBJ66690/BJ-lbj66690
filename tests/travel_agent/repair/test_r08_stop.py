"""Finite stopping and partial delivery through the authenticated message API."""
import asyncio
import json
from pathlib import Path
from threading import Event
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import test_r04_conditions as cases
from backend import agent_service
from backend.dispatch_budget import DispatchBudget

WEATHER = "weather_forecast"
NOTICE = "verify_travel_notice"
QUESTION = "查贵阳明天天气和两位成人在贵阳市区住一晚的酒店，一间房。"


class StopTests(unittest.TestCase):
    setUp = cases.fixture.setUp
    discover = cases.fixture.discover
    provider = cases.fixture.provider
    ask = cases.fixture.ask
    model_packet = staticmethod(cases.fixture.model_packet)
    goals = cases.GoalConditions.goals

    def new_tool_call(self, name, args, number):
        return self.model_packet(tool_calls=[{"id": f"decision-{number}", "type": "function",
                                             "function": {"name": name, "arguments": json.dumps(args)}}])

    def answer(self, messages, **kwargs):
        return self.model_packet(content=json.dumps({"kind": "answer", "text": "贵州位于中国西南地区。",
                                                    "uncertainties": [], "evidence_ids": []}))

    def test_t08_10_same_unavailable_action_stops_at_manifest_threshold(self):
        seen = []
        limit = json.loads(Path("docs/repair/gate_manifest.json").read_text(encoding="utf-8"))["no_progress_limit"]

        def repeat(messages, **kwargs):
            seen.append(kwargs["tool_choice"])
            return self.new_tool_call("unavailable_test_tool", {}, len(seen))

        self.chat.model.turn.side_effect = repeat
        result = self.ask(QUESTION)["result"]
        self.assertEqual(len(seen), limit)
        self.assertEqual(result["trace"]["stop_reason"], "no_progress")
        self.assertEqual(result["trace"]["no_progress_limit"], limit)
        self.assertFalse(any("provider" in row for row in self.turn_calls))

    def test_t08_10_early_final_stops_when_actionable_goals_still_unanswered(self):
        def model(messages, **kwargs):
            if not any(row["role"] == "tool" for row in messages):
                return self.new_tool_call("register_goals", {"goals": [
                    {"capability_id": "weather.forecast", "depends_on": []},
                    {"capability_id": "travel.form", "depends_on": [], "deliverable": "准备酒店查询",
                     "inputs": {"task_type": "hotel_search"}},
                ]}, "plan")
            return self.answer(messages, **kwargs)

        self.chat.model.turn.side_effect = model
        result = self.ask(QUESTION)["result"]
        trace = result["trace"]
        self.assertEqual(trace["stop_reason"], "no_progress")
        self.assertEqual(result["state"], "partial")
        expected = {"weather.forecast", "travel.form"}
        self.assertEqual({goal["capability_ids"][0] for goal in trace["unfinished_goals"]}, expected)
        self.assertEqual({key: goal["status"] for key, goal in self.goals().items()},
                         dict.fromkeys(expected, "pending"))
        self.assertIn("天气", result["assistant_text"])
        self.assertIn("酒店", result["assistant_text"])
        self.assertNotIn("贵州位于中国西南地区", result["assistant_text"])
        self.chat.registry.call.assert_not_awaited()

    def test_t08_10_configured_limit_is_used_by_formal_chat(self):
        from backend.config import RuntimeSettings
        self.chat.settings = RuntimeSettings({"TRAVEL_NO_PROGRESS_LIMIT": "3"}, {})
        attempts = []

        def repeat(messages, **kwargs):
            attempts.append(kwargs["tool_choice"])
            return self.new_tool_call("unavailable_test_tool", {}, len(attempts))

        self.chat.model.turn.side_effect = repeat
        result = self.ask(QUESTION)["result"]
        self.assertEqual(len(attempts), 3)
        self.assertEqual(len(result["trace"]["model"]), len(attempts))
        self.assertEqual(result["trace"]["stop_reason"], "no_progress")
        self.assertEqual(result["trace"]["no_progress_limit"], 3)
        self.assertEqual(result["trace"]["dispatch_budget"]["logical_tool_calls"], 0)
        self.assertEqual(result["trace"]["dispatch_budget"]["external_requests"], 0)
        self.chat.registry.call.assert_not_awaited()

    def test_t08_11_cancel_with_supplier_in_flight_and_reject_late_result(self):
        entered, cancelled, released = Event(), Event(), Event()
        old_model_turns = []
        old_provider_calls = []

        def model(messages, **kwargs):
            if any("旧轮" in row["content"] for row in messages if row["role"] == "user"):
                old_model_turns.append(kwargs["tool_choice"])
                return self.new_tool_call(WEATHER, {"place": "贵阳", "date": cases.DAY}, len(old_model_turns))
            return self.answer(messages, **kwargs)

        async def supplier(name, arguments):
            old_provider_calls.append(name)
            entered.set()
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                cancelled.set()
                await asyncio.sleep(.15)
                released.set()
                return self.provider(name, arguments)

        self.chat.model.turn.side_effect = model
        self.chat.registry.call.side_effect = supplier
        submission = self.client.post(f"/api/v2/conversations/{self.cid}/messages",
                                      json={"text": "旧轮只查贵阳明天天气。", "client_request_id": uuid4().hex})
        self.assertEqual(submission.status_code, 202, submission.text)
        run_id = submission.json()["run_id"]
        self.assertTrue(entered.wait(3), "供应商未进入测试预期的在途状态")
        stopped = self.client.post(f"/api/v2/runs/{run_id}/cancel")
        self.assertEqual(stopped.json()["state"], "cancelled")
        self.assertTrue(cancelled.wait(3), "停止后未取消在途供应商")
        fresh = self.ask("贵州位于中国哪个地区？")
        self.assertEqual(fresh["state"], "completed")
        self.assertTrue(released.wait(3))
        for _ in range(100):
            if run_id not in self.chat.tasks:
                break
            time.sleep(.01)
        self.assertNotIn(run_id, self.chat.tasks)
        self.assertEqual(len(old_model_turns), 1)
        self.assertEqual(old_provider_calls, [WEATHER])
        old = self.client.get(f"/api/v2/runs/{run_id}").json()
        self.assertEqual((old["state"], old["result"]), ("cancelled", None))
        with self.chat.repo.connection() as db:
            events = db.execute("SELECT type,payload FROM run_events WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
        self.assertEqual(events[-1]["type"], "run.cancelled")
        detail = json.loads(events[-1]["payload"])["trace"]
        self.assertEqual(detail["stop_reason"], "cancelled")
        self.assertEqual(detail["in_flight_cancelled"]["tool_call_ids"], ["decision-1"])

    def test_t08_12_budget_completion_keeps_two_confirmed_goals_and_lists_remaining(self):
        hotel_clause = "查两位成人在贵阳市区住一晚的酒店，一间房"
        calls = [
            ("register_goals", {"goals": [
                {"capability_id": "weather.forecast", "depends_on": []},
                {"capability_id": "notice.verify", "depends_on": []},
                {"capability_id": "travel.form", "depends_on": [], "deliverable": "准备酒店查询",
                 "inputs": {"task_type": "hotel_search"}},
            ]}),
            (WEATHER, {"place": "甲秀楼", "date": cases.DAY}),
            (NOTICE, {"subject": "甲秀楼", "claim_type": "opening", "target_date": cases.DAY}),
            ("offer_travel_form", {"task_type": "hotel_search", "clause": hotel_clause}),
        ]

        def model(messages, **kwargs):
            receipts = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
            names = {spec["function"]["name"] for spec in kwargs.get("tools") or []}
            if len(receipts) < len(calls) and kwargs["tool_choice"] != "none" and names:
                name, arguments = calls[len(receipts)]
                self.assertIn(name, names)
                return self.new_tool_call(name, arguments, len(receipts) + 1)
            return self.model_packet(content=json.dumps({
                "kind": "partial", "text": "已查甲秀楼天气和开放公告，酒店尚未查。",
                "uncertainties": ["酒店待查"], "evidence_ids": [r["evidence_id"] for r in receipts if r.get("evidence_id")],
            }, ensure_ascii=False))

        async def notice(*_args):
            return {"claim": {"status": "confirmed", "evidence_ids": ["fixture-original"], "uncertainties": []},
                    "evidence": [{"evidence_id": "fixture-original", "source_url": "https://example.org/notice",
                                  "excerpt": "开放公告"}]}

        self.chat.model.turn.side_effect = model
        question = f"{cases.DAY}请查甲秀楼天气，核对甲秀楼开放的官方公告，同时{hotel_clause}。"
        budget = DispatchBudget(deadline=time.monotonic() + 30, max_external_requests=6, max_logical_tool_calls=2)
        # Exercise the read-only budget boundary without the separately reserved itinerary action.
        with patch.object(self.chat, "application", None), \
                patch.object(agent_service, "budget_for_turn", return_value=budget), \
                patch("backend.agent.notice_verification.NoticeVerifier.verify", notice), \
                patch("backend.agent.runtime.safe_reply", return_value="甲秀楼开放公告已核对。"):
            result = self.ask(question)["result"]
        self.assertEqual(result["state"], "partial")
        trace = result["trace"]
        self.assertEqual(trace["stop_reason"], "budget_exhausted")
        self.assertEqual([g["capability_ids"] for g in trace["unfinished_goals"]], [["travel.form"]])
        self.assertEqual(trace["dispatch_budget"]["logical_tool_calls"], 2)
        self.assertIn("℃", result["assistant_text"])
        self.assertIn("甲秀楼开放公告已核对", result["assistant_text"])
        self.assertIn("酒店", result["assistant_text"])
        hits = {row["name"]: row["observation_evidence_id"]
                for row in trace["tools"] if "observation_evidence_id" in row}
        self.assertEqual(set(hits), {WEATHER, NOTICE})
        self.assertEqual(set(result["evidence_ids"]), set(hits.values()))
        goals = self.goals()
        self.assertEqual(goals["weather.forecast"]["evidence_ids"], [hits[WEATHER]])
        self.assertEqual(goals["notice.verify"]["evidence_ids"], [hits[NOTICE]])
        self.assertEqual(goals["travel.form"]["status"], "pending")
        self.assertFalse(any(row["name"] == "offer_travel_form" for row in trace["tools"]))
        self.assertFalse(any(row.get("provider") == "searchHotels" for row in self.turn_calls))
