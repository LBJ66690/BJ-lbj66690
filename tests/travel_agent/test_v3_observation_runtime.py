"""Trace the difference between observations served and evidence cited."""
import json
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from backend.agent.knowledge import TOOL
from backend.agent.observations import READ_OBSERVATION
from backend.agent.runtime import run_agent
from backend.dispatch_budget import DispatchBudget
from tests.travel_agent.test_v3_final_delivery import completion
from tests.travel_agent.test_v3_runtime_disclosure import call, tools


class ObservationReadback(unittest.IsolatedAsyncioTestCase):
    async def test_compact_then_read_then_cite_in_no_tool_final(self):
        source_url = "https://example.org/park-note"
        text = "游览者先到桥边，再沿步道离开。"
        original = text + "此前曾歇脚。" * 100
        registry = AsyncMock(return_value={
            "retrieval_status": "hits_found",
            "evidence_status": "historical_only",
            "historical_only": True,
            "hits": [{"source_url": source_url, "title": "游览记录", "doc_id": "d1",
                      "chunk_id": "c1", "excerpt": text, "material": {"text": original}}],
        })
        requests = []
        first_receipt = {}

        async def turn(messages, **options):
            offered = {schema["function"]["name"] for schema in options["tools"] or ()}
            requests.append(offered)
            if len(requests) == 1:
                self.assertNotIn(READ_OBSERVATION, offered)
                return tools(call(TOOL["alias"], {"query": "桥边步道体验"}, "lookup"))
            packets = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
            if len(requests) == 2:
                first_receipt.update(packets[0])
                self.assertEqual(first_receipt["page_kind"], "summary")
                self.assertIn(READ_OBSERVATION, offered)
                self.assertNotIn(original, json.dumps(first_receipt, ensure_ascii=False))
                return tools(call(READ_OBSERVATION, {
                    "observation_id": first_receipt["observation_id"], "cursor": first_receipt["next_cursor"],
                }, "read-detail"))
            self.assertNotIn(READ_OBSERVATION, offered)
            detail = packets[1]
            self.assertEqual(detail["page_kind"], "detail")
            self.assertIn("此前曾歇脚。", detail["data"]["hits"][0]["material"]["text"])
            reply = {"kind": "answer", "text": "参考这篇游览记录，可把桥边和步道放在同一段安排。",
                     "uncertainties": [], "evidence_ids": [detail["evidence_id"]]}
            return completion({"content": json.dumps(reply, ensure_ascii=False)}, "stop")

        events = AsyncMock()
        result = await run_agent("查找桥边步道的游览经验。", SimpleNamespace(turn=turn),
                                 SimpleNamespace(call=registry), [TOOL], emit=events, free_chat=True, run_id="paged")
        self.assertEqual(result["state"], "completed")
        self.assertFalse(requests[-1])
        self.assertEqual(len(requests), 4)
        registry.assert_awaited_once_with(TOOL["alias"], {"query": "桥边步道体验"})
        read_events = [e.args[1] for e in events.await_args_list if e.args[0] == "observation.page.read"]
        self.assertEqual(len(read_events), 1)
        self.assertEqual(read_events[0]["observation_id"], first_receipt["observation_id"])
        self.assertTrue(read_events[0]["bytes"] > 0)
        delivery = result["trace"]["answer_delivery"]
        self.assertEqual(delivery["cited_evidence_ids"], [first_receipt["evidence_id"]])
        self.assertEqual([page["page_kind"] for page in delivery["evidence_readback"]], ["summary", "detail"])

    async def test_default_four_hits_fit_two_real_page_actions(self):
        hits = [
            {"source_url": f"https://example.org/note/{i}", "title": f"游览记录 {i}",
             "doc_id": f"doc-{i}", "chunk_id": f"chunk-{i}", "excerpt": "桥边步道。",
             "material": {"text": "旅客从桥边进出并选择步行。"}}
            for i in range(4)
        ]
        registry = AsyncMock(return_value={"hits": hits, "retrieval_status": "hits_found"})
        budget = DispatchBudget(deadline=monotonic() + 10, max_model_requests=6, max_logical_tool_calls=4,
                                max_external_requests=0)
        details = []

        async def turn(messages, **options):
            offered = {schema["function"]["name"] for schema in options["tools"] or ()}
            packets = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
            if not packets:
                return tools(call(TOOL["alias"], {"query": "桥边步道体验"}, "lookup"))
            last = packets[-1]
            if last.get("next_cursor"):
                self.assertIn(READ_OBSERVATION, offered)
                return tools(call(READ_OBSERVATION, {
                    "observation_id": last["observation_id"], "cursor": last["next_cursor"],
                }, f"read-{len(packets)}"))
            self.assertNotIn(READ_OBSERVATION, offered)
            details[:] = [hit["chunk_id"] for packet in packets if packet.get("page_kind") == "detail"
                          for hit in packet["data"]["hits"]]
            return completion({"content": json.dumps({
                "kind": "answer", "text": "可以把桥边和步道放在同一段安排。",
                "uncertainties": [], "evidence_ids": [last["evidence_id"]],
            }, ensure_ascii=False)}, "stop")

        result = await run_agent("查找桥边步道的游览经验。", SimpleNamespace(turn=turn),
                                 SimpleNamespace(call=registry), [TOOL], free_chat=True, run_id="page-budget",
                                 budget=budget)
        self.assertEqual(result["state"], "completed")
        self.assertEqual(details, [hit["chunk_id"] for hit in hits])
        self.assertEqual(budget.summary()["local_actions"][READ_OBSERVATION], 2)
        registry.assert_awaited_once()
