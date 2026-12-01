"""Authenticated chat life cycle and replay through the production event handler."""
import asyncio
import json
import subprocess
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

import test_r04_conditions as cases


class ChatLifecycle(unittest.TestCase):
    setUp = cases.fixture.setUp
    discover = cases.fixture.discover
    provider = cases.fixture.provider
    ask = cases.fixture.ask
    answer = cases.fixture.answer
    model_packet = staticmethod(cases.fixture.model_packet)
    root = Path(__file__).resolve().parents[3]

    def post_message(self, text):
        response = self.client.post(f"/api/v2/conversations/{self.cid}/messages", json={
            "text": text, "client_request_id": uuid4().hex,
        })
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["run_id"]

    def events(self, run_id, *, after=0):
        response = self.client.get(f"/api/v2/runs/{run_id}/events", headers={"Last-Event-ID": str(after)})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("text/event-stream", response.headers["content-type"])
        result = []
        for item in response.text.strip().split("\n\n"):
            if item:
                ident, kind, data = item.splitlines()
                packet = json.loads(data.removeprefix("data: "))
                self.assertEqual(packet["seq"], int(ident.removeprefix("id: ")))
                self.assertEqual(packet["type"], kind.removeprefix("event: "))
                self.assertEqual(packet["run_id"], run_id)
                result.append(packet)
        self.assertEqual([row["seq"] for row in result], sorted({row["seq"] for row in result}))
        return result

    def apply_frontend(self, **script_input):
        result = subprocess.run(
            ["node", str(self.root / "tests/travel_agent/repair/r11_event_stream.cjs"),
             str(self.root / "frontend/chat/chat.js")],
            input=json.dumps(script_input, ensure_ascii=False), encoding="utf-8", cwd=self.root,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_t11_14_cancelled_run_events_cannot_replace_new_pending_answer(self):
        entered, released = Event(), Event()
        original_answer = self.answer

        def model(messages, **kwargs):
            if any("旧轮" in row["content"] for row in messages if row["role"] == "user"):
                return self.model_packet(tool_calls=[{"id": "old-weather", "type": "function",
                    "function": {"name": "weather_forecast", "arguments": json.dumps(
                        {"place": "贵阳", "date": cases.DAY}, ensure_ascii=False)}}])
            return original_answer(messages, **kwargs)

        async def slow_provider(name, arguments):
            entered.set()
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                await asyncio.sleep(.15)
                released.set()
                return self.provider(name, arguments)

        self.chat.model.turn.side_effect = model
        self.chat.registry.call.side_effect = slow_provider
        old_id = self.post_message("旧轮只查贵阳明天天气。")
        self.assertTrue(entered.wait(4), "旧供应商未进入在途状态")
        stop = self.client.post(f"/api/v2/runs/{old_id}/cancel")
        self.assertEqual((stop.status_code, stop.json()["state"]), (200, "cancelled"))
        fresh = self.ask("贵州位于中国哪个地区？")
        self.assertEqual(fresh["state"], "completed", fresh)
        self.assertTrue(released.wait(3), "旧供应商需要模拟取消后晚到")
        old = self.client.get(f"/api/v2/runs/{old_id}").json()
        self.assertEqual((old["state"], old["result"]), ("cancelled", None))
        old_events, fresh_events = self.events(old_id), self.events(fresh["run_id"])
        self.assertIn("tool.started", [row["type"] for row in old_events])
        self.assertEqual(old_events[-1]["type"], "run.cancelled")
        self.assertEqual(fresh_events[-1]["type"], "run.completed")
        self.assertEqual(self.events(old_id, after=old_events[-1]["seq"]), [])
        self.apply_frontend(old=old_events, current=fresh_events)

    def test_t11_14_clarification_resume_and_candidate_events(self):
        hotel = {"place_id": "guiyang", "check_in": cases.DAY, "nights": 1, "adults": 2,
                 "children": 1, "child_ages": [8], "rooms": 1}
        waiting = self.ask("明天两大一小在贵阳市区住一晚，一间房，请帮忙查酒店。")
        self.assertEqual(waiting["result"]["result"]["kind"], "task_suggestion")
        self.assertIn("child_ages", waiting["result"]["result"]["missing_inputs"])
        resumed = self.ask("提交酒店表单", task_request={"task_type": "hotel_search", "parameters": hotel})
        self.assertIn(resumed["state"], {"completed", "partial"})
        self.assertIn("喷水池酒店", resumed["result"]["assistant_text"])
        first, second = self.events(waiting["run_id"]), self.events(resumed["run_id"])
        self.assertEqual(first[-1]["type"], "run.completed")
        self.assertIn("tool.finished", [row["type"] for row in second])
        self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
        taxi = self.ask("从贵阳北站打车去青岩古镇北门，让我选上下车点。",
                        call=("taxi_points", {"origin": "贵阳北站", "destination": "青岩古镇北门"}))
        choices = self.events(taxi["run_id"])
        self.assertEqual(choices[-1]["type"], "run.needs_input")
        data = choices[-1]["payload"]["result"]["result"]
        self.assertEqual(data["kind"], "candidate_choices", data)
        self.assertEqual(len(data["options"]), 2)
        self.apply_frontend(current=choices)

    def test_t11_14_partial_and_failure_are_terminal_with_distinct_events(self):
        from backend.tools.registry import MCPRegistryError

        def failure(messages, **kwargs):
            raise RuntimeError("fixture model failure")
        with patch.object(self.chat.model.turn, "side_effect", failure):
            failed = self.ask("贵州位于中国哪个地区？")
        self.assertEqual(failed["state"], "failed")
        self.assertEqual(self.events(failed["run_id"])[-1]["type"], "run.failed")
        def unavailable(service):
            if service == "rollinggo":
                raise MCPRegistryError("timeout")
            return self.discover(service)

        self.chat.catalog_cache.pop("rollinggo", None)
        self.chat.registry.discover.side_effect = unavailable
        partial = self.ask("提交酒店表单", task_request={"task_type": "hotel_search",
            "parameters": {"place_id": "guiyang", "check_in": cases.DAY, "adults": 2, "rooms": 1, "nights": 1}})
        self.assertEqual(partial["state"], "partial", partial["result"]["assistant_text"])
        self.assertIn("酒店", partial["result"]["assistant_text"])
        self.assertFalse(partial["result"]["evidence_ids"])
        self.assertEqual(self.events(partial["run_id"])[-1]["type"], "run.partial")
