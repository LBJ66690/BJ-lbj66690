"""Shared dispatch ceilings, local stdio diagnostics and deadline handling."""
import asyncio
from contextlib import asynccontextmanager
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from backend.tools.registry import MCPRegistry, MCPRegistryError


class BudgetTests(unittest.IsolatedAsyncioTestCase):
    async def test_t03_09_nested_retries_share_one_dispatch_cap(self):
        from backend.dispatch_budget import ACTIVE_BUDGET, DispatchBudget, dispatch
        budget = DispatchBudget(deadline=time.monotonic()+10, max_external_requests=2)
        token = ACTIVE_BUDGET.set(budget)
        self.addCleanup(ACTIVE_BUDGET.reset, token)
        registry = MCPRegistry({}, {"test":{"route"}}, reuse=False)
        client = SimpleNamespace(call_tool=AsyncMock(side_effect=TimeoutError))
        @asynccontextmanager
        async def session(_):
            yield client
        registry._session = session
        client.list_tools = AsyncMock(return_value=SimpleNamespace(tools=[
            SimpleNamespace(name="route",input_schema={"type":"object"},description="local")
        ],next_cursor=None))
        alias = (await registry.discover("test"))[0]["alias"]
        with dispatch("fixture_direct_http"):
            pass
        with self.assertRaises(MCPRegistryError) as raised:
            await registry.call(alias, {})
        self.assertEqual(raised.exception.code,"budget_exhausted")
        self.assertEqual(client.call_tool.await_count,1)
        self.assertEqual(budget.summary()["external_requests"],2)

    async def test_t03_10_stderr_is_bounded_and_has_no_raw_secrets(self):
        from backend.tools.registry import StdioDiagnostics
        capture = StdioDiagnostics()
        with capture as writer:
            writer.write(b"Authorization: Bearer SHOULD_NOT_ESCAPE\nconnection reset\n")
            writer.flush()
        result = capture.summary()
        self.assertNotIn("SHOULD_NOT_ESCAPE",repr(result))
        self.assertEqual(result["categories"],["connection"])
        self.assertLessEqual(result["prefix_bytes_checked"],2048)

    async def test_t03_11_expired_or_cancelled_work_stops_waiting(self):
        from backend.dispatch_budget import ACTIVE_BUDGET, DispatchBudget, DispatchLimit, dispatch
        budget = DispatchBudget(deadline=time.monotonic()+.065, max_external_requests=4)
        token = ACTIVE_BUDGET.set(budget)
        self.addCleanup(ACTIVE_BUDGET.reset,token)

        async def pending():
            with dispatch("hanging_fixture"):
                await asyncio.sleep(20)

        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(pending(),budget.remaining())
        with self.assertRaises(DispatchLimit):
            with dispatch("after_deadline"):
                self.fail("expired request dispatched")
        budget = DispatchBudget(deadline=time.monotonic()+5, max_external_requests=4)
        ACTIVE_BUDGET.set(budget)
        task = asyncio.create_task(pending())
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(budget.summary()["results"]["cancelled"],1)
