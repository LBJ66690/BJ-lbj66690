import asyncio
from dataclasses import replace
import json
from time import monotonic
from types import SimpleNamespace
import unittest

from backend.agent.query_cache import SessionReadCache
from backend.agent.parallel_reads import PreparedRead, execute_independent_reads
from backend.agent.runtime import run_agent
from backend.agent_service import budget_for_turn
from backend.dispatch_budget import ACTIVE_BUDGET, dispatch
from tests.travel_agent import test_v2_parallel_reads as fixture
from tests.travel_agent.repair.test_r02_loop import call, message


class ControlledCachePair(unittest.IsolatedAsyncioTestCase):
    async def test_same_route_cold_warm_refresh_and_bad_cache_use_distinct_receipts(self):
        cache = SessionReadCache()
        outbound = []
        samples = []
        origin, destination = "guiyang-north", "jiaxiu-entry"

        async def supplier(name, arguments):
            with dispatch("fixture_route"):
                outbound.append((name, arguments))
                return {"origin_id": origin, "destination_id": destination, "origin": "贵阳北站",
                        "destination": "甲秀楼", "mode": "walk", "distance_m": 1400, "duration_s": 900}

        async def turn(run_id, reuse, *, repeat=False):
            question = "继续核对贵阳北站到甲秀楼入口的步行路线。"
            budget = budget_for_turn(question, {}, queued_at=monotonic())

            async def model(messages, **options):
                read = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
                with dispatch("model", tokens=options["max_tokens"]):
                    if not read or repeat:
                        arguments = {"origin": origin, "destination": destination, "mode": "walk", "reuse_recent": reuse}
                        return message(call(f"route-{run_id}-{len(read)}", "route", raw=json.dumps(arguments)))
                    return message(text=json.dumps({"kind": "answer", "text": "步行约15分钟。",
                        "evidence_ids": [read[0]["evidence_id"]], "uncertainties": []}, ensure_ascii=False))

            token = ACTIVE_BUDGET.set(budget)
            try:
                result = await run_agent(question, SimpleNamespace(turn=model), SimpleNamespace(call=supplier),
                    fixture.CATALOG, run_id=run_id, free_chat=True, budget=budget, permission_scope=("owner", "chat", run_id),
                    observation_sanitizer=lambda payload: payload,
                    session_reads=cache, session_read_versions={"route": "fixture-v1"})
            finally:
                ACTIVE_BUDGET.reset(token)
            counts = budget.summary()
            if repeat:
                self.assertEqual(result["trace"]["stop_reason"], "no_progress")
                self.assertEqual((counts["model_requests"], counts["logical_tool_calls"], counts["external_requests"]),
                                 (3, 3, 0))
                return
            self.assertEqual(result["state"], "completed",
                             (result["trace"].get("stop_reason"), result["trace"]["error_history"],
                              [row.get("error") for row in result["trace"]["model"]]))
            self.assertEqual((counts["model_requests"], counts["logical_tool_calls"]), (2, 1))
            samples.append((counts["external_requests"], result["trace"]["tools"][0]))

        for run_id, reuse in (("cold", True), ("warm", True), ("refresh", False)):
            await turn(run_id, reuse)
        self.assertEqual([count for count, _ in samples], [1, 0, 1])
        cold, warm, refreshed = [row for _, row in samples]
        self.assertTrue(warm["cache_reuse"]["cache_hit"])
        self.assertNotIn("cache_reuse", cold)
        self.assertNotIn("cache_reuse", refreshed)
        self.assertEqual(len({row["observation_evidence_id"] for _, row in samples}), 3)
        self.assertEqual(len(outbound), 2)
        await turn("duplicates", True, repeat=True)
        key, row = next(iter(cache.entries.items()))
        cache.entries[key] = replace(row, data_json=b"corrupted")
        await turn("recovered", True)
        self.assertEqual(samples[-1][0], 1)
        self.assertNotIn("cache_reuse", samples[-1][1])
        self.assertEqual(len(outbound), 3)

    async def test_cancelled_read_waiting_for_provider_slot_does_not_dispatch(self):
        slot = asyncio.Semaphore(0)
        queued = asyncio.Event()
        provider_calls, events = [], []
        budget = budget_for_turn("", {}, queued_at=monotonic())
        read = PreparedRead("r", "route", "route", {}, "query", "schema")

        async def supplier(name, arguments):
            queued.set()
            async with slot:
                with dispatch("fixture_route", budget=budget):
                    provider_calls.append(name)

        async def emit(kind, payload):
            events.append((kind, payload.get("status")))

        work = asyncio.create_task(execute_independent_reads(
            [read], SimpleNamespace(call=supplier), emit, None, budget))
        try:
            await asyncio.wait_for(queued.wait(), 1)
        finally:
            budget.cancel()
            work.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await work
            slot.release()
        self.assertEqual(provider_calls, [])
        self.assertEqual(budget.summary()["external_requests"], 0)
        self.assertEqual(events, [("tool.started", None)])
