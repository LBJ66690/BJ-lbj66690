"""Stock dispatch entry points enforce one evaluation cap across requests."""
import asyncio
import json
from contextlib import asynccontextmanager
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

import httpx2

from backend.dispatch_budget import (
    ACTIVE_BUDGET, DispatchBudget, DispatchLimit, batch_mcp_http_hooks, bounded_timeout, dispatch,
    use_batch_budget,
)
from backend.providers.modelarts_runtime import ModelArtsRuntime
from backend.tools.registry import MCPRegistry, MCPRegistryError
import test_r04_conditions as cases


def limits(*, models=3, external=4, tokens=18000, seconds=15):
    return {"max_model_requests": models, "max_external_requests": external,
            "max_output_token_allowance": tokens, "max_seconds": seconds}


class FormalBatch(unittest.TestCase):
    setUp = cases.fixture.setUp
    answer = cases.fixture.answer
    ask = cases.fixture.ask
    discover = cases.fixture.discover
    provider = cases.fixture.provider
    model_packet = staticmethod(cases.fixture.model_packet)

    def test_separate_runs_share_one_model_cap(self):
        async def send(request):
            return httpx2.Response(200, json={
                "choices": [{"message": {"content": json.dumps({
                    "kind": "answer", "text": "目的地位于中国西南地区。",
                    "uncertainties": [], "evidence_ids": [],
                })}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 20},
            })

        handler = AsyncMock(side_effect=send)
        runtime = ModelArtsRuntime("local-fixture", transport=httpx2.MockTransport(handler))
        with use_batch_budget(limits(models=1)) as batch:
            self.client.portal.call(runtime.__aenter__)
            self.addCleanup(self.client.portal.call, runtime.__aexit__, None, None, None)
            self.chat.model = runtime
            first = self.ask("什么是旅行目的地？")
            second = self.ask("什么是旅行出发地？")
            self.assertEqual(first["state"], "completed")
            self.assertNotEqual(second["state"], "completed")
            self.assertEqual(batch.summary()["model_requests"], 1)
            self.assertEqual(batch.summary()["output_tokens"], 20)
            self.assertEqual(batch.summary()["input_tokens"], 12)
        handler.assert_awaited_once()


class BatchDispatch(unittest.IsolatedAsyncioTestCase):
    async def test_model_retry_reserves_wire_allowance_before_send(self):
        handler = AsyncMock(side_effect=[
            httpx2.Response(429, headers={"Retry-After": "0"}),
            httpx2.Response(200, json={"usage": {"prompt_tokens": 40, "completion_tokens": 10}}),
        ])
        async with ModelArtsRuntime("local-fixture", transport=httpx2.MockTransport(handler)) as model:
            with use_batch_budget(limits(models=3,tokens=8300)) as batch:
                code, _ = await model.turn([], max_tokens=50)
                self.assertEqual(code, 200)
                with self.assertRaisesRegex(DispatchLimit, "budget_exhausted"):
                    await model.turn([], max_tokens=50)
                info = batch.summary()
        self.assertEqual(handler.await_count, 2)
        self.assertEqual((info["model_requests"], info["retry_requests"]), (2, 1))
        self.assertEqual(info["reserved_output_tokens"], 8292)
        self.assertEqual(info["output_tokens_consumed_or_held"], 4156)
        self.assertIsNone(info["output_tokens"])

    async def test_model_usage_is_reported_without_increasing_approved_allowance(self):
        handler = AsyncMock(return_value=httpx2.Response(200, json={
            "usage": {"prompt_tokens": 40, "completion_tokens": 10},
        }))
        async with ModelArtsRuntime("local-fixture", transport=httpx2.MockTransport(handler)) as model:
            with use_batch_budget(limits(models=3, tokens=5000)) as batch:
                code, _ = await model.turn([], max_tokens=50)
                self.assertEqual(code, 200)
                with self.assertRaisesRegex(DispatchLimit, "budget_exhausted"):
                    await model.turn([], max_tokens=50)
                self.assertEqual(batch.summary()["output_tokens"], 10)
                self.assertEqual(batch.summary()["reserved_output_tokens"], 4146)
        handler.assert_awaited_once()

    async def test_mcp_discovery_retries_and_reused_worker_share_external_cap(self):
        registry = MCPRegistry({}, {"fixture": {"weather_forecast"}})
        self.addAsyncCleanup(registry.aclose)
        tool = SimpleNamespace(name="weather_forecast", input_schema={"type": "object"}, description="fixture")
        payload = SimpleNamespace(is_error=False, structured_content={"value": 1}, content=[])
        peer = SimpleNamespace(
            list_tools=AsyncMock(return_value=SimpleNamespace(tools=[tool],next_cursor=None)),
            call_tool=AsyncMock(side_effect=[TimeoutError(), payload]),
        )

        @asynccontextmanager
        async def session(_):
            with dispatch("control"):
                pass
            yield peer

        registry._session = session
        with use_batch_budget(limits(external=5)) as batch:
            alias = (await registry.discover("fixture"))[0]["alias"]
            self.assertEqual(await registry.call(alias, {}), {"value": 1})
            with self.assertRaisesRegex(MCPRegistryError, "budget_exhausted"):
                await registry.call(alias, {})
            usage = batch.summary()
        peer.list_tools.assert_awaited_once()
        self.assertEqual(peer.call_tool.await_count, 2)
        self.assertEqual((usage["external_requests"], usage["mcp_control_requests"], usage["retry_requests"]),
                         (5, 3, 1))
        self.assertIsNone(usage["remote_internal_requests"])

    async def test_worker_created_before_batch_cannot_bypass_its_limit(self):
        registry = MCPRegistry({}, {"fixture": {"weather_forecast"}})
        self.addAsyncCleanup(registry.aclose)
        tool = SimpleNamespace(name="weather_forecast", input_schema={"type": "object"}, description="fixture")
        peer = SimpleNamespace(
            list_tools=AsyncMock(return_value=SimpleNamespace(tools=[tool],next_cursor=None)),
            call_tool=AsyncMock(),
        )

        @asynccontextmanager
        async def session(_):
            with dispatch("control"):
                pass
            yield peer

        registry._session = session
        alias = (await registry.discover("fixture"))[0]["alias"]
        with use_batch_budget(limits(external=0)):
            with self.assertRaisesRegex(MCPRegistryError, "budget_exhausted"):
                await registry.call(alias, {})
        peer.call_tool.assert_not_awaited()

    async def test_remote_mcp_counts_http_without_double_charging_rpc(self):
        handler = AsyncMock(return_value=httpx2.Response(200, json={}))
        turn = DispatchBudget(deadline=monotonic()+5, max_external_requests=2)
        marker = ACTIVE_BUDGET.set(turn)
        self.addCleanup(ACTIVE_BUDGET.reset, marker)
        with use_batch_budget(limits(external=2)) as batch:
            async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler),
                                          event_hooks=batch_mcp_http_hooks()) as client:
                with dispatch("control", remote_mcp=True):
                    await client.post("https://fixture.invalid/mcp")
                    await client.get("https://fixture.invalid/mcp")
                with self.assertRaisesRegex(DispatchLimit, "budget_exhausted"):
                    with dispatch("mcp", remote_mcp=True):
                        await client.post("https://fixture.invalid/mcp")
            self.assertEqual(turn.summary()["mcp_control_requests"], 1)
            self.assertEqual(batch.summary()["mcp_http_requests"], 2)
            self.assertEqual(batch.summary()["external_requests"], 2)
        self.assertEqual(handler.await_count, 2)

    async def test_zero_caps_and_batch_deadline_do_not_allow_dispatch(self):
        turn = DispatchBudget(deadline=monotonic()+30, max_external_requests=2)
        marker = ACTIVE_BUDGET.set(turn)
        self.addCleanup(ACTIVE_BUDGET.reset, marker)
        with use_batch_budget(limits(models=0, external=0, tokens=0, seconds=1)) as batch:
            self.assertGreater(bounded_timeout(9), 0)
            self.assertLessEqual(bounded_timeout(9), 1)
            for name in ("model","control","fixture_http"):
                with self.assertRaisesRegex(DispatchLimit, "budget_exhausted"):
                    with dispatch(name, tokens=1):
                        self.fail("denied dispatch was attempted")
            self.assertEqual(turn.summary()["external_requests"], 0)
            self.assertEqual(batch.summary()["external_requests"], 0)
        with use_batch_budget(limits(seconds=0)):
            with self.assertRaisesRegex(DispatchLimit, "deadline_exceeded"):
                bounded_timeout(4)

    async def test_batch_scope_revokes_copied_context_when_it_closes(self):
        wait = asyncio.Event()

        async def worker():
            await wait.wait()
            with dispatch("control"):
                self.fail("closed evaluation leaked external dispatch")

        with use_batch_budget(limits()):
            pending = asyncio.create_task(worker())
        wait.set()
        with self.assertRaisesRegex(DispatchLimit, "cancelled"):
            await pending
