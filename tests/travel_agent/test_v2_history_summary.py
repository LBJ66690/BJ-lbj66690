"""Incremental summaries use the same model only after a short conversation overflows."""
import unittest
from unittest.mock import AsyncMock, Mock

from backend.agent.context_manager import ContextManager
from backend.agent.history_summary import prepare_history_summary, valid_summary
from backend.dispatch_budget import DispatchBudget
from time import monotonic


class SummaryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rows = [
            {"id": f"m{i}", "content": "住宿预算" + str(i) + "。" * 30,
             "role": "user" if i % 2 == 0 else "assistant", "created_at": str(i)}
            for i in range(20)
        ]
        self.manager = ContextManager(self.rows)
        self.manager.history_target = 700
        self.current = [{"role": "system", "content": "sys"}, {"role": "user", "content": "之前的住宿？"}]
        self.cache = {}
        self.store = Mock(can_generate_summary=True)
        self.store.load_summary.side_effect = lambda rows, version: self.cache.get((rows[0]["id"],version))
        def save(rows,version,summary):
            self.cache[(rows[0]["id"],version)] = summary
            return True
        self.store.save_summary.side_effect = save
        self.payload = {"items":[{"kind":"hypothesis","text":"住宿预算尚待确认","source_ids":["m0"],"order":0}]}
        import json
        self.model = AsyncMock()
        self.model.effective_max_tokens = lambda n:n
        self.model.turn.return_value = 200, {"choices":[{"finish_reason":"stop","message":{
            "content":json.dumps(self.payload)}}],"usage":{"prompt_tokens":101,"completion_tokens":23}}
        self.budget = DispatchBudget(deadline=monotonic()+180, max_external_requests=0,max_model_requests=4)
        self.trace = {"model":[]}
        self.event = AsyncMock()
        self.check = AsyncMock()

    async def prepare(self):
        _, details, _ = self.manager.pack(self.current, [], 512)
        return await prepare_history_summary(self.manager, self.store, details, self.model, self.budget,
                                             self.check, self.event, self.trace, model_tokens=512, question="住宿")

    async def test_long_history_source_checked_and_no_second_call(self):
        self.assertTrue(await self.prepare())
        packed, info, fits = self.manager.pack(self.current, [], 512)
        self.assertTrue(fits)
        self.assertTrue(any("住宿预算尚待确认" in message["content"] for message in packed))
        self.assertIn("m0", info["summary_source_ids"])
        self.assertTrue(set(info["history_message_ids"]).isdisjoint(info["summary_source_ids"]))
        self.assertTrue(await self.prepare())
        self.model.turn.assert_awaited_once()
        self.assertEqual(self.trace["model"][0]["purpose"], "history_summary")
        self.assertIsNone(self.model.turn.await_args.kwargs.get("tools"))

    async def test_short_history_never_generates(self):
        self.manager = ContextManager(self.rows[:2])
        self.assertFalse(await self.prepare())
        self.model.turn.assert_not_awaited()
        self.store.load_summary.assert_not_called()

    async def test_no_retry_after_invalid_output(self):
        self.model.turn.return_value = 500, {}
        self.assertFalse(await self.prepare())
        self.assertFalse(await self.prepare())
        self.model.turn.assert_awaited_once()
        self.store.save_summary.assert_not_called()

    async def test_replay_and_final_request_are_protected(self):
        self.store.can_generate_summary = False
        self.assertFalse(await self.prepare())
        self.store.can_generate_summary = True
        self.budget.max_model_requests=1
        self.assertFalse(await self.prepare())
        self.model.turn.assert_not_awaited()

    def test_invalid_ref_and_order(self):
        self.assertFalse(valid_summary(self.payload, self.rows[2:]))
        self.payload["items"][0]["order"]=2
        self.assertFalse(valid_summary(self.payload,self.rows))
    async def test_revoked_source_and_two_remaining_requests_do_not_generate(self):
        self.store.summary_sources_visible.return_value = False
        self.assertFalse(await self.prepare())
        self.model.turn.assert_not_awaited()
        self.store.summary_sources_visible.return_value = True
        self.budget.max_model_requests = 2
        self.assertFalse(await self.prepare())
        self.model.turn.assert_not_awaited()

    async def test_stable_source_blocks_across_runs_and_empty_blocks_cached(self):
        self.model.turn.return_value = 200, {"choices":[{"finish_reason":"stop","message":{
            "content":'{"items":[]}'}}]}
        self.assertFalse(await self.prepare())
        first = self.store.save_summary.call_args.args[0]
        newer = [dict(row, id="n" + row["id"]) for row in self.rows]
        self.manager = ContextManager([*self.rows, *newer])
        self.manager.history_target = 600
        self.assertFalse(await self.prepare())
        self.assertEqual(self.store.save_summary.call_count, 2)
        second = self.store.save_summary.call_args.args[0]
        self.assertFalse({row["id"] for row in first} & {row["id"] for row in second})
