"""R08 budget boundaries with isolated chat and provider transports."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import json
from threading import Barrier
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx2

from backend.dispatch_budget import ACTIVE_BUDGET, DispatchBudget, DispatchLimit, dispatch
from backend.providers.modelarts_runtime import ModelArtsRuntime
from backend.tools.registry import MCPRegistry

import test_r04_conditions as fixture


class ChatBudget(unittest.TestCase):
    setUp = fixture.GoalSelection.setUp
    ask = fixture.GoalSelection.ask
    model_packet = staticmethod(fixture.GoalSelection.model_packet)
    weather = fixture.GoalSelection.weather
    hotel = fixture.GoalSelection.hotel

    def answer(self, messages, **kwargs):
        offered = {entry["function"]["name"] for entry in kwargs.get("tools") or []}
        observations = {row["tool_call_id"]: json.loads(row["content"])
                        for row in messages if row["role"] == "tool"}
        for i, (name, args) in enumerate(self.calls):
            ident = f"fixture-{i}"
            if name in offered and ident not in observations and kwargs.get("tool_choice") != "none":
                return self.model_packet(tool_calls=[{"id": ident, "type": "function",
                                         "function": {"name": name, "arguments": json.dumps(args)}}])
        evidence = [row["evidence_id"] for row in observations.values() if row.get("evidence_id")]
        return self.model_packet(content=json.dumps({"kind": "answer", "text": "已完成。",
                                                    "uncertainties": [], "evidence_ids": evidence}))

    def discover(self, service):
        if service == "travel-search":
            return [{"alias": "search_travel_sources", "original_name": "search_travel_sources",
                     "service_id": service, "description": "find sources",
                     "input_schema": {"type": "object"}}]
        return fixture.GoalSelection.discover(self, service)

    def provider(self, name, args):
        with dispatch("fixture_business"):
            if name == "search_travel_sources":
                self.observed.append({"provider": name, "parameters": args})
                return {"status": "candidates", "sources": [{"url": "https://public.example.org/archive",
                                                               "excerpt": args["query"]}]}
            return fixture.GoalSelection.provider(self, name, args)

    def test_t08_05_five_distinct_actions_in_composite_budget(self):
        self.chat.limits["travel-search"] = asyncio.Semaphore(1)
        self.calls = [
            ("search_travel_sources", {"subject": "Guiyang", "query": "Guiyang old town"}),
            ("search_travel_sources", {"subject": "Guiyang", "query": "Guiyang public notice"}),
            self.weather(), self.hotel(),
            ("verify_travel_notice", {"subject": "甲秀楼", "claim_type": "opening"}),
        ]
        async def verify(*_):
            with dispatch("fixture_public_original"):
                return {"claim": {"status": "confirmed", "evidence_ids": ["local"], "uncertainties": []},
                        "evidence": [{"source_url": "https://public.example.org/notice", "excerpt": "开放公告"}]}
        with patch("backend.agent.notice_verification.NoticeVerifier.verify", verify), \
                patch("backend.agent.runtime.safe_reply", return_value="甲秀楼开放公告。"):
            packet = self.ask("明天查贵阳天气、贵阳市区两位成人一间酒店住一晚，并核对甲秀楼开放的官方公告。")
        trace = packet["result"]["trace"]
        self.assertEqual([row["name"] for row in trace["tools"] if row["status"] == "PASS"],
                         [name for name, _ in self.calls])
        budget = trace["dispatch_budget"]
        self.assertEqual(budget["logical_tool_calls"], 5)
        self.assertEqual(budget["limits"]["logical_tool_calls"], 8)
        self.assertEqual(budget["external_requests"], 6)
        self.assertEqual(budget["model_requests"], 0)
        self.assertIn("℃", packet["result"]["assistant_text"])
        self.assertIn("喷水池酒店", packet["result"]["assistant_text"])
        self.assertIn("开放公告", packet["result"]["assistant_text"])

    def test_t08_09_quote_uses_existing_wait_only_after_admission(self):
        from backend.agent.memory import empty_state
        from backend.agent_service import budget_for_turn

        accepted = time.monotonic()
        question = "查明天贵阳市区两位成人一间房住一晚的酒店。"
        snapshot = {"state": empty_state()}
        budget = budget_for_turn(question, snapshot, queued_at=accepted)
        self.assertEqual(budget.deadline, accepted + 120)
        budget.admit(reason="bound_quote_provider", quote=True)
        self.assertEqual(budget.deadline, accepted + 240)
        self.assertEqual((budget.max_model_requests, budget.max_logical_tool_calls, budget.max_external_requests),
                         (6, 4, 6))
        earlier = accepted + 42
        short = budget_for_turn(question, snapshot, queued_at=accepted, deadline=earlier)
        short.admit(reason="bound_quote_provider", quote=True)
        self.assertEqual(short.deadline, earlier)

    def test_t08_09_queue_consumes_deadline_without_dispatch(self):
        self.calls = [self.weather()]
        self.chat.run_slots = asyncio.Semaphore(0)
        run = self.chat._run

        async def expire_while_queued(*args, **kwargs):
            kwargs["deadline"] = time.monotonic() + .07
            return await run(*args, **kwargs)

        with patch.object(self.chat, "_run", expire_while_queued):
            result = self.ask("明天贵阳天气怎么样？")["result"]
        self.assertEqual(result["result"]["code"], "deadline")
        trace = result["trace"]
        self.assertGreaterEqual(trace["timings"]["queue_ms"], 50)
        self.assertEqual(trace["timings"]["execution_ms"], 0)
        self.assertEqual(trace["dispatch_budget"]["model_requests"], 0)
        self.assertEqual(trace["dispatch_budget"]["external_requests"], 0)
        self.chat.model.turn.assert_not_awaited()
        self.chat.registry.call.assert_not_awaited()

    def test_t08_09_waited_turn_uses_remaining_time(self):
        self.calls = [self.weather()]
        sent_budget = []
        run = self.chat._run
        stamped = []

        def provider(name, args):
            budget = ACTIVE_BUDGET.get()
            sent_budget.append((budget.deadline, budget.remaining()))
            return self.provider(name, args)

        async def short_queue(*args, **kwargs):
            self.chat.run_slots = asyncio.Semaphore(0)
            asyncio.get_running_loop().call_later(.055, self.chat.run_slots.release)
            deadline = time.monotonic() + 2.0
            stamped.append(deadline)
            kwargs["deadline"] = deadline
            return await run(*args, **kwargs)

        with patch.object(self.chat, "_run", short_queue):
            self.chat.registry.call.side_effect = provider
            result = self.ask("明天贵阳天气怎么样？")["result"]
        deadline, remaining = sent_budget.pop()
        self.assertEqual(deadline, stamped[0])
        self.assertLess(remaining, 1.95)
        self.assertGreaterEqual(result["trace"]["timings"]["queue_ms"], 45)
        self.assertGreater(result["trace"]["timings"]["execution_ms"], 0)


class DispatchTests(unittest.IsolatedAsyncioTestCase):
    def activate(self, budget):
        value = ACTIVE_BUDGET.set(budget)
        self.addCleanup(ACTIVE_BUDGET.reset, value)

    async def test_t08_06_external_cap_keeps_one_model_finish(self):
        from backend.dispatch_budget import model_dispatch_scope
        send = AsyncMock(return_value=httpx2.Response(200, json={}))
        budget = DispatchBudget(deadline=time.monotonic()+10, max_external_requests=2,
                                max_model_requests=2, max_output_tokens=11392,
                                final_output_tokens=5696)
        self.activate(budget)
        actual = []
        for i in range(3):
            try:
                with dispatch("fixture_http"):
                    actual.append(i)
            except DispatchLimit as error:
                self.assertEqual(error.code, "budget_exhausted")
        self.assertEqual(actual, [0, 1])

        async with ModelArtsRuntime("fixture", transport=httpx2.MockTransport(send)) as model:
            with model_dispatch_scope(final=False):
                await model.turn([], max_tokens=1600)
                with self.assertRaises(DispatchLimit):
                    await model.turn([], max_tokens=1600)
            with model_dispatch_scope(final=True):
                await model.turn([], max_tokens=1600)
        self.assertEqual(send.await_count, 2)
        trace = budget.summary()
        self.assertEqual((trace["model_requests"], trace["external_requests"]), (2, 2))
        self.assertEqual(trace["reserved_output_tokens"], 11392)
        self.assertIsNone(trace["output_tokens"])

    async def test_t08_06_denied_stream_never_reaches_transport(self):
        sender = AsyncMock(return_value=httpx2.Response(200, content=b""))
        budget = DispatchBudget(deadline=time.monotonic()+10, max_external_requests=2,
                                max_model_requests=0)
        self.activate(budget)
        async with ModelArtsRuntime("fixture", transport=httpx2.MockTransport(sender)) as model:
            with self.assertRaises(DispatchLimit):
                async for _ in model.events([], max_tokens=100):
                    self.fail("denied stream yielded content")
        sender.assert_not_awaited()
        self.assertEqual(budget.summary()["model_requests"], 0)

    async def test_t08_07_session_worker_uses_current_call_retry_marker(self):
        from backend.dispatch_budget import retry_dispatch_scope

        for initial_retry in (False, True):
            with self.subTest(initial_retry=initial_retry):
                budget = DispatchBudget(deadline=time.monotonic()+10, max_external_requests=2)
                token = ACTIVE_BUDGET.set(budget)
                registry = MCPRegistry({}, {"test": {"route"}}, reuse=True)
                definition = SimpleNamespace(name="route", input_schema={"type": "object"}, description="fixture")
                client = SimpleNamespace(call_tool=AsyncMock(return_value=SimpleNamespace(
                     is_error=False, structured_content={"minutes": 10}, content=[])),
                     list_tools=AsyncMock(return_value=SimpleNamespace(tools=[definition], next_cursor=None)))

                @asynccontextmanager
                async def session(_):
                    yield client

                registry._session = session
                try:
                    with retry_dispatch_scope(enabled=initial_retry):
                        alias = (await registry.discover("test"))[0]["alias"]
                        await registry.call(alias, {})
                    with retry_dispatch_scope(enabled=not initial_retry):
                        await registry.call(alias, {})
                finally:
                    await registry.aclose()
                    ACTIVE_BUDGET.reset(token)
                summary = budget.summary()
                self.assertEqual(client.call_tool.await_count, 2)
                self.assertEqual((summary["external_requests"], summary["retry_requests"]), (2, 1))

    async def test_t08_07_nested_supplier_retries_are_charged_once_each(self):
        budget = DispatchBudget(deadline=time.monotonic()+10, max_external_requests=2)
        self.activate(budget)
        registry = MCPRegistry({}, {"test": {"route"}}, reuse=False)
        definition = SimpleNamespace(name="route", input_schema={"type": "object"}, description="fixture")
        client = SimpleNamespace(call_tool=AsyncMock(side_effect=[
            TimeoutError(), SimpleNamespace(is_error=False, structured_content={"minutes": 10}, content=[])]),
            list_tools=AsyncMock(return_value=SimpleNamespace(tools=[definition], next_cursor=None)))

        @asynccontextmanager
        async def session(_):
            yield client

        registry._session = session
        alias = (await registry.discover("test"))[0]["alias"]
        self.assertEqual(await registry.call(alias, {}), {"minutes": 10})
        self.assertEqual(client.call_tool.await_count, 2)
        summary = budget.summary()
        self.assertEqual((summary["external_requests"], summary["retry_requests"]), (2, 1))
        self.assertGreaterEqual(summary["mcp_control_requests"], 1)

    async def test_t08_07_model_retry_charges_actual_wire_and_separates_usage(self):
        observed = []
        async def send(request):
            observed.append(json.loads(request.content)["max_tokens"])
            if len(observed) == 1:
                return httpx2.Response(429, headers={"Retry-After": "0"})
            return httpx2.Response(200, json={"usage": {"prompt_tokens": 111, "completion_tokens": 500,
                                      "completion_tokens_details": {"reasoning_tokens": 300}}})
        budget = DispatchBudget(deadline=time.monotonic()+10, max_external_requests=2,
                                max_model_requests=3, max_output_tokens=17088)
        self.activate(budget)
        async with ModelArtsRuntime("fixture", transport=httpx2.MockTransport(send)) as model:
            status, _ = await model.turn([], max_tokens=1600)
        self.assertEqual(status, 200)
        self.assertEqual(observed, [5696, 5696])
        data = budget.summary()
        self.assertEqual((data["model_requests"], data["retry_requests"]), (2, 1))
        self.assertEqual(data["reserved_output_tokens"], 11392)
        self.assertEqual(data["observed_output_tokens"], 500)
        self.assertEqual(data["observed_input_tokens"], 111)
        self.assertEqual(data["output_tokens_consumed_or_held"], 6196)
        self.assertIsNone(data["output_tokens"])

    async def test_t08_08_only_one_concurrent_reservation_succeeds(self):
        budget = DispatchBudget(deadline=time.monotonic()+10, max_external_requests=1)
        start = Barrier(2)

        def compete():
            start.wait(timeout=3)
            try:
                with dispatch("fixture_nested", budget=budget):
                    return "sent"
            except DispatchLimit as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(compete) for _ in range(2)]
            self.assertEqual(sorted(result.result() for result in results), ["budget_exhausted", "sent"])
        self.assertEqual(budget.summary()["external_requests"], 1)
