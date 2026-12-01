"""Parameter recovery and HTTP failure handling in the R09.1 gate."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx2

import test_r04_conditions as fixture
from backend.providers.modelarts_runtime import ModelArtsRuntime
from backend.tools.registry import MCPRegistryError

QUESTION = "查明天从上海虹桥站到贵阳北站的高铁，2位成人，二等座多少钱？"
RAIL = "get-tickets"


class ParameterRepair(unittest.TestCase):
    setUp = fixture.fixture.setUp
    discover = fixture.fixture.discover
    provider = fixture.fixture.provider
    ask = fixture.fixture.ask
    session_state = fixture.fixture.session_state
    model_packet = staticmethod(fixture.fixture.model_packet)
    goals = fixture.GoalConditions.goals

    def answer(self, messages, **kwargs):
        self.reads = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
        offered = {item["function"]["name"] for item in kwargs.get("tools") or []}
        if (len(self.reads) < len(self.dates) and RAIL in offered and kwargs["tool_choice"] != "none"):
            args = {"origin": "上海虹桥站", "destination": "贵阳北站", "date": self.dates[len(self.reads)]}
            return self.model_packet(tool_calls=[{"id": f"rail-{len(self.reads)}", "type": "function",
                                                   "function": {"name": RAIL, "arguments": json.dumps(args)}}])
        return self.model_packet(content=json.dumps({"kind": "answer", "text": "查询结束。",
            "uncertainties": [], "evidence_ids": [r["evidence_id"] for r in self.reads if r.get("evidence_id")]}))

    def test_t09_01_invalid_date_then_valid(self):
        self.dates = ["明天", fixture.DAY]
        result = self.ask(QUESTION)["result"]
        self.assertEqual(result["state"], "completed")
        self.assertIn("G1321", result["assistant_text"])
        self.assertEqual(self.reads[0]["feedback"]["field"], "date")
        self.assertEqual(self.reads[0]["feedback"]["expected"], "YYYY-MM-DD")
        self.assertEqual(self.reads[0]["feedback"]["remaining_repairs"], 1)
        self.assertEqual(self.goals()["rail.tickets"]["status"], "satisfied")
        tickets = [row["parameters"] for row in self.turn_calls if row.get("provider") == RAIL]
        self.assertEqual([row["date"] for row in tickets], [fixture.DAY])

    def test_t09_01_weather_calendar_error_is_reported_as_date(self):
        sends = []

        def weather_model(messages, **kwargs):
            reads = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
            if len(reads) < 2 and kwargs["tool_choice"] != "none":
                day = ("2026-13-02", fixture.DAY)[len(reads)]
                sends.append(day)
                return self.model_packet(tool_calls=[{"id": "weather-" + str(len(reads)), "type": "function",
                    "function": {"name": "weather_forecast", "arguments": json.dumps({"place": "贵阳", "date": day})}}])
            self.reads = reads
            return self.model_packet(content=json.dumps({"kind": "answer", "text": "天气查询结束。",
                "uncertainties": [], "evidence_ids": [r["evidence_id"] for r in reads if r.get("evidence_id")]}))

        self.chat.model.turn.side_effect = weather_model
        result = self.ask("请查明天贵阳天气。")["result"]
        self.assertEqual(sends, ["2026-13-02", fixture.DAY])
        self.assertEqual(self.reads[0]["feedback"]["field"], "date")
        self.assertEqual(self.reads[0]["feedback"]["expected"], "YYYY-MM-DD")
        self.assertEqual(result["state"], "completed")

    def test_t09_02_second_invalid_submission_stops_that_action(self):
        self.dates = ["明天", "12月2日", fixture.DAY]
        result = self.ask(QUESTION)["result"]
        trace = result["trace"]
        self.assertEqual([r["error"] for r in trace["tools"]],
                         ["invalid_arguments", "parameter_repair_exhausted"])
        self.assertFalse(any(row.get("provider") in {RAIL, "get-station-code-by-names"} for row in self.turn_calls))
        self.assertNotEqual(result["state"], "completed")
        self.assertEqual(self.goals()["rail.tickets"]["blocked_reason"], "parameter_repair_exhausted")

    def test_t09_03_supplier_auth_failure_never_retries(self):
        self.dates = [fixture.DAY]
        attempts = []

        def denied(name, args):
            if name == RAIL:
                attempts.append(args)
                raise MCPRegistryError("auth_failed")
            return self.provider(name, args)

        self.chat.registry.call.side_effect = denied
        result = self.ask(QUESTION)["result"]
        self.assertEqual(len(attempts), 1)
        self.assertEqual(result["trace"]["tools"][-1]["error"], "auth_failed")
        self.assertEqual(self.goals()["rail.tickets"]["status"], "unavailable")


class Backoff(unittest.IsolatedAsyncioTestCase):
    async def test_t09_03_provider_401_is_not_retried_or_exposed(self):
        sender = AsyncMock(return_value=httpx2.Response(401, json={"error": {"message": "fixture-private-detail"}}))
        async with ModelArtsRuntime("fixture", transport=httpx2.MockTransport(sender)) as model:
            status, payload = await model.turn([], max_tokens=100)
        self.assertEqual(status, 401)
        self.assertEqual(payload["error"]["code"], "auth_failed")
        self.assertNotIn("fixture-private-detail", str(payload))
        sender.assert_awaited_once()

    async def exercise(self, header, remaining):
        send = AsyncMock(side_effect=[httpx2.Response(429, headers={"Retry-After": header}),
                                      httpx2.Response(200, json={})])
        slept = []

        async def no_wait(delay):
            slept.append(delay)

        async with ModelArtsRuntime("fixture", transport=httpx2.MockTransport(send)) as model:
            clock = asyncio.get_running_loop().time
            with patch.object(model, "_deadline", side_effect=lambda: clock() + remaining), \
                    patch("backend.providers.radeon_runtime.asyncio.sleep", side_effect=no_wait):
                status, payload = await model.turn([], max_tokens=100)
        return status, payload, send.await_count, slept

    async def test_t09_04_retry_after_respected_without_real_sleep(self):
        from datetime import datetime, timedelta, timezone
        from email.utils import format_datetime
        target = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=16), usegmt=True)
        for header, expected in (("8", 8), (target, 16), ("0", 0)):
            with self.subTest(header=header):
                status, _, count, waits = await self.exercise(header, 30)
                self.assertEqual((status, count), (200, 2))
                self.assertEqual(len(waits), 1)
                self.assertAlmostEqual(waits[0], expected, delta=1 if header == target else .001)

    async def test_t09_04_retry_after_beyond_deadline_returns_429_without_sleep(self):
        status, payload, count, waits = await self.exercise("120", 20)
        self.assertEqual((status, count, waits), (429, 1, []))
        self.assertEqual(payload["error"]["retry_after"], 120)
