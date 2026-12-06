"""Trace the difference between observations served and evidence cited."""
import json
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from backend.agent.context_manager import ContextManager
from backend.agent.knowledge import TOOL
from backend.agent.observations import READ_OBSERVATION
from backend.agent.runtime import run_agent
from backend.dispatch_budget import DispatchBudget
from tests.travel_agent.test_v2_parallel_reads import CATALOG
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

    async def test_compaction_after_readback_delivers_one_tool_free_answer(self):
        question = "只查本地知识库，不要联网。黄果树今天门票多少钱？以前出票和游览从哪里开始？"
        answer = "游客记录里从游客中心开始；今天的票价仍待核实。"
        registry = AsyncMock(side_effect=[
            {"hits": [{"source_url": f"https://example.org/note/{i}", "title": "游览记录",
                       "excerpt": "当时从游客中心开始。", "material": {"text": "当时从游客中心开始。"}}],
             "retrieval_status": "hits_found", "evidence_status": "historical_only"}
            for i in range(2)
        ])
        requests = []
        cited_ids = []
        original_pack = ContextManager.pack

        def pack(manager, messages, specs, reserved, **options):
            packed, details, fits = original_pack(manager, messages, specs, reserved, **options)
            names = {spec["function"]["name"] for spec in specs}
            detail_pages = [row for row in messages if row["role"] == "tool" and row.get("name") == READ_OBSERVATION]
            # Recreate the recorded budget miss with both details already in hand.
            return packed, details, fits and not (len(detail_pages) == 2 and TOOL["alias"] in names)

        async def turn(messages, **options):
            requests.append(options)
            packets = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
            if not packets:
                return tools(call(TOOL["alias"], {"query": "黄果树 今天门票"}, "price"),
                             call(TOOL["alias"], {"query": "黄果树 以前游览"}, "history"))
            if len(packets) == 2:
                return tools(*(call(READ_OBSERVATION, {
                    "observation_id": packet["observation_id"], "cursor": packet["next_cursor"],
                }, f"read-{i}") for i, packet in enumerate(packets)))
            self.assertFalse(options["tools"], "Budget compaction should reach the zero-tool answer request")
            self.assertIsNone(options["tool_choice"])
            self.assertIn("只输出一个合法 JSON 对象", messages[-1]["content"])
            self.assertTrue(any(row["role"] == "user" and row["content"] == question for row in messages))
            self.assertEqual([packet["page_kind"] for packet in packets], ["summary", "summary", "detail", "detail"])
            cited_ids.append(packets[-1]["evidence_id"])
            return completion({"content": json.dumps({
                "kind": "answer", "text": answer, "uncertainties": [], "evidence_ids": cited_ids,
            }, ensure_ascii=False)}, "stop")

        budget = DispatchBudget(deadline=monotonic() + 10, max_model_requests=6,
                                max_logical_tool_calls=4, max_external_requests=0)
        with patch.object(ContextManager, "pack", pack):
            result = await run_agent(question, SimpleNamespace(turn=turn), SimpleNamespace(call=registry),
                                     CATALOG, free_chat=True, run_id="compacted-readback", budget=budget)
        self.assertIn(answer, result["assistant_text"])
        self.assertEqual(len(requests), 3)
        self.assertEqual(registry.await_count, 2)
        delivery = result["trace"]["answer_delivery"]
        self.assertEqual(delivery["repair_count"], 0)
        self.assertEqual(delivery["cited_evidence_ids"], cited_ids)

    async def test_budget_stop_keeps_valid_non_knowledge_answer(self):
        trace = {"tools": [], "model": []}
        answer = "地图给出驾车路线可作为接驳参考，具体路况待核实。"
        response = {"origin": "贵阳北站", "destination": "浮玉桥南端步行口",
                    "mode": "car", "distance_m": 12050, "duration_s": 832, "estimated": True,
                    "provider": "OSM", "source_url": "https://www.openstreetmap.org/"}
        registry = AsyncMock(return_value=response)
        route = next(tool for tool in CATALOG if tool["original_name"] == "route")

        async def turn(messages, **options):
            packets = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
            if not packets:
                return tools(call("route", {"origin": "guiyang-north", "destination": "jiaxiu-entry",
                                            "mode": "car"}, "actual-route"))
            trace["stop_reason"] = "budget_exhausted"
            return completion({"content": json.dumps({
                "kind": "answer", "text": answer, "uncertainties": [],
                "evidence_ids": [packets[-1]["evidence_id"]],
            }, ensure_ascii=False)}, "stop")

        result = await run_agent("贵阳北站到甲秀楼怎么走？", SimpleNamespace(turn=turn),
                                 SimpleNamespace(call=registry), [route], run_id="route-budget", trace=trace)
        self.assertEqual(result["state"], "partial")
        self.assertEqual(result["assistant_text"], answer)
        self.assertEqual(result["evidence_ids"], ["route-budget-e1"])
        registry.assert_awaited_once()

    def test_route_readback_identifies_measured_distance_type(self):
        from backend.agent.observations import ObservationStore

        store = ObservationStore("route-basis", {})
        packet = store.accept("route", "r1", {"mode": "car", "distance_m": 12050, "duration_s": 832},
                              {}, {}, "ok")
        self.assertEqual(packet["data"]["distance_basis"], "road_route")
        self.assertNotIn("straight_line_distance_m", packet["data"])

    async def test_last_two_model_slots_allow_one_format_repair_after_local_readback(self):
        question = "接着只查本地知识库。贵阳甲秀楼、护国路一带有什么本地小吃？我吃不了辣，给我三个好点单的建议。"
        answer = "可以询问店家能否做清汤、清蒸或少调味，实际辣度要先确认。"
        registry = AsyncMock(return_value={"hits": [{
            "source_url": "https://example.org/local", "title": "本地饮食", "excerpt": "一份饮食笔记。",
            "material": {"text": "当地有菜品可以与店家沟通做法。"}
        }]})
        budget = DispatchBudget(deadline=monotonic() + 10, max_model_requests=4,
                                max_logical_tool_calls=4, max_external_requests=0)
        requests = []

        async def turn(messages, **options):
            requests.append(options["tools"])
            packets = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
            if not packets:
                return tools(call(TOOL["alias"], {"query": "护国路 小吃 口味"}, "local-food"))
            if len(packets) == 1:
                return tools(call(READ_OBSERVATION, {"observation_id": packets[0]["observation_id"],
                                    "cursor": packets[0]["next_cursor"]}, "food-page"))
            if len(requests) == 3:
                self.assertIsNone(options["tools"])
                return completion({"content": "{ broken"}, "stop")
            return completion({"content": json.dumps({
                "kind": "answer", "text": answer, "uncertainties": [],
                "evidence_ids": [packets[-1]["evidence_id"]],
            }, ensure_ascii=False)}, "stop")

        result = await run_agent(question, SimpleNamespace(turn=turn), SimpleNamespace(call=registry),
                                 [TOOL], budget=budget, free_chat=True, run_id="last-two")
        self.assertEqual(result["trace"]["answer_delivery"]["repair_count"], 1)
        self.assertEqual(result["assistant_text"], answer)
        self.assertEqual(requests[-2:], [None, None])
        registry.assert_awaited_once()
