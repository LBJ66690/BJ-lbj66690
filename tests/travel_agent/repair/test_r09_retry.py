"""R09.2 retry ownership and wire counts with offline transports."""
import asyncio
import json
import time
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx2

from backend.agent.runtime import run_agent
from backend.dispatch_budget import ACTIVE_BUDGET, DispatchBudget
from backend.providers.modelarts_runtime import ModelArtsRuntime
from backend.tools.registry import MCPRegistry, MCPRegistryError, PROVIDER_TRACE


def returned():
    return SimpleNamespace(is_error=False, structured_content={"minutes": 17}, content=[])


def http_error(status, **headers):
    request = httpx2.Request("POST", "https://fixture.example.invalid")
    return httpx2.HTTPStatusError("fixture", request=request,
                                  response=httpx2.Response(status, headers=headers, request=request))


class RetryOwnership(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.budget = DispatchBudget(deadline=time.monotonic() + 10, max_external_requests=6,
                                     max_model_requests=6, max_output_tokens=34176)
        token = ACTIVE_BUDGET.set(self.budget)
        self.addCleanup(ACTIVE_BUDGET.reset, token)
        self.trace = []
        trace_token = PROVIDER_TRACE.set(self.trace)
        self.addCleanup(PROVIDER_TRACE.reset, trace_token)

    async def registry(self, name, side_effect, *, reuse=True):
        registry = MCPRegistry({}, {"fixture": {name}}, reuse=reuse)
        self.addAsyncCleanup(registry.aclose)
        tool = SimpleNamespace(name=name, input_schema={"type": "object"}, description="fixture")
        client = SimpleNamespace(call_tool=AsyncMock(side_effect=side_effect),
                                 list_tools=AsyncMock(return_value=SimpleNamespace(tools=[tool], next_cursor=None)))
        sessions = []

        @asynccontextmanager
        async def open_session(_):
            sessions.append("opened")
            yield client

        registry._session = open_session
        alias = (await registry.discover("fixture"))[0]["alias"]
        return registry, alias, client, sessions

    async def test_t09_05_timeout_next_attempt_succeeds(self):
        registry, alias, client, sessions = await self.registry("route", [TimeoutError(), returned()])
        self.assertEqual(await registry.call(alias, {}), {"minutes": 17})
        self.assertEqual(client.call_tool.await_count, 2)
        self.assertEqual(len(sessions), 2)
        self.assertEqual(self.budget.summary()["retry_requests"], 1)
        self.assertEqual([(row["attempt"], row["status"]) for row in self.trace], [(1, "failed"), (2, "returned")])
        self.assertEqual(self.trace[0]["retry_policy"], {
            "retryable": True, "remaining_attempts": 1, "next_delay": 0.0,
        })
        self.assertTrue(self.trace[1]["connection_recovered"])

    async def test_t09_06_model_provider_and_outer_loop_share_two_requests(self):
        sent = []

        async def send(_):
            sent.append(len(sent) + 1)
            if len(sent) == 1:
                return httpx2.Response(429, headers={"Retry-After": "0"})
            if len(sent) == 2:
                return httpx2.Response(503)
            return httpx2.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
                "content": json.dumps({"kind": "answer", "text": "fixture", "uncertainties": [], "evidence_ids": []})
            }}]})

        async with ModelArtsRuntime("fixture", transport=httpx2.MockTransport(send)) as model:
            await run_agent("你好", model, None, [], run_id="fixture", budget=self.budget)
        self.assertEqual(sent, [1, 2])
        self.assertEqual(self.budget.summary()["retry_requests"], 1)

    async def test_t09_06_wrapper_and_mcp_share_two_requests(self):
        from backend.retry_policy import RetryPolicy, retry_chain

        registry, alias, client, _ = await self.registry("route", [TimeoutError(), TimeoutError(), returned()])
        policy = RetryPolicy(read_only=True)
        with retry_chain():
            with self.assertRaises(MCPRegistryError) as first:
                await registry.call(alias, {})
            self.assertEqual(first.exception.code, "timeout")
            await policy.wait(policy.decide(first.exception.code, 1))
            with self.assertRaises(MCPRegistryError) as second:
                await registry.call(alias, {})
            self.assertFalse(policy.decide(second.exception.code, 2).retryable)
        self.assertEqual(client.call_tool.await_count, 2)
        self.assertEqual(self.budget.summary()["external_requests"], 2)

    async def test_t09_07_cancellation_during_retry_after_stops_dispatch(self):
        registry, alias, client, _ = await self.registry("route", [
            http_error(429, **{"Retry-After": "2"}), returned()])
        waiting = []
        entered = asyncio.Event()

        async def wait(seconds):
            waiting.append(seconds)
            entered.set()
            await asyncio.Future()

        with patch("backend.retry_policy._sleep", wait):
            task = asyncio.create_task(registry.call(alias, {}))
            try:
                await asyncio.wait_for(entered.wait(), 0.5)
                self.assertEqual(waiting, [2.0])
            finally:
                task.cancel()
                outcomes = await asyncio.gather(task, return_exceptions=True)
        self.assertIsInstance(outcomes[0], asyncio.CancelledError)
        self.assertTrue(self.trace[-1]["retry_wait_cancelled"])
        self.assertEqual(client.call_tool.await_count, 1)
        self.assertEqual(self.budget.summary()["retry_requests"], 0)

    async def test_t09_08_only_read_operations_replay(self):
        for name, count in (("route", 2), ("fixture_reserve_booking", 1)):
            registry, alias, client, _ = await self.registry(name, [http_error(503), returned()])
            if count == 2:
                self.assertEqual(await registry.call(alias, {}), {"minutes": 17})
            else:
                with self.assertRaises(MCPRegistryError) as failure:
                    await registry.call(alias, {})
                self.assertEqual(failure.exception.code, "service_unavailable")
            self.assertEqual(client.call_tool.await_count, count)

    async def test_t09_08_unclassified_failure_does_not_replay_a_read(self):
        registry, alias, client, _ = await self.registry("route", [TypeError("fixture"), returned()])
        with self.assertRaises(MCPRegistryError) as failure:
            await registry.call(alias, {})
        self.assertEqual(failure.exception.code, "protocol")
        self.assertEqual(client.call_tool.await_count, 1)
        self.assertFalse(self.trace[0]["retry_policy"]["retryable"])
