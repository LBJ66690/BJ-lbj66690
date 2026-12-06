"""Exercise V3 final delivery at the native model boundary."""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from backend.agent.knowledge import KnowledgeBase, TOOL
from backend.agent.runtime import run_agent


def completion(message, finish_reason):
    return 200, {"choices": [{"message": message, "finish_reason": finish_reason}]}


def final(text, finish_reason="stop"):
    return completion({"content": json.dumps({
        "kind": "answer", "text": text, "uncertainties": [], "evidence_ids": [],
    }, ensure_ascii=False)}, finish_reason)


def knowledge_call(finish_reason="tool_calls", *, query="甲秀楼 步行 游记"):
    return completion({"tool_calls": [{
        "id": "local-search", "type": "function", "function": {
            "name": TOOL["alias"], "arguments": json.dumps({"query": query}, ensure_ascii=False),
        },
    }]}, finish_reason)


class FinalDelivery(unittest.IsolatedAsyncioTestCase):
    question = "只查知识库里的甲秀楼步行资料。"

    async def run_with_model(self, responses, *, use_budget=False, knowledge_result=None):
        if knowledge_result is None:
            with patch("backend.agent.knowledge.load_vectors", return_value=None):
                knowledge = KnowledgeBase(Path("data/guizhou_kb_snapshot.json"))
            registry = AsyncMock(side_effect=lambda alias, args: knowledge.search(args, self.question))
        else:
            registry = AsyncMock(return_value=knowledge_result)
        turn = AsyncMock(side_effect=responses)
        runtime = SimpleNamespace(turn=turn)
        if use_budget:
            def completion_budget(visible, *, final_repair=False):
                return SimpleNamespace(
                    visible_tokens=3200 if final_repair else visible,
                    reasoning_reserve=2496 if final_repair else 4096,
                    provider_max_tokens=5696,
                    reasoning_effort="low" if final_repair else "max",
                )
            runtime.completion_budget = completion_budget
        result = await run_agent(self.question, runtime, SimpleNamespace(call=registry), [TOOL], run_id="v3-test")
        return result, turn.await_args_list, registry

    async def test_final_only_uses_the_same_empty_tool_set_to_pack_and_send(self):
        answer = "可以在甲秀楼周边步行，开放安排仍需核实。"
        result, requests, registry = await self.run_with_model(
            [knowledge_call(), final(answer)],
            knowledge_result={"hits": [{"source_url": "https://example.org/local",
                                        "title": "游览笔记", "excerpt": "可在甲秀楼周边散步。"}]})
        self.assertEqual(result["state"], "completed")
        self.assertIn(answer, result["assistant_text"])
        registry.assert_awaited_once()
        self.assertTrue(requests[0].kwargs["tools"])
        self.assertIsNone(requests[1].kwargs["tools"])
        self.assertIsNone(requests[1].kwargs["tool_choice"])
        record = result["trace"]["model"][1]
        self.assertEqual(record["tool_schema_hashes"], {})
        self.assertEqual(record["context_window"]["tool_schema_count"], 0)
        self.assertEqual(record["context_window"]["tool_schema_tokens_estimated"], 0)
        messages = requests[1].args[0]
        self.assertIn(self.question, [row["content"] for row in messages if row["role"] == "user"])
        self.assertIn("local-search", [row["tool_call_id"] for row in messages if row["role"] == "tool"])

    async def test_length_uses_one_no_tools_repair_with_rebalanced_budget(self):
        answer = "可以沿甲秀楼周边步行，开放安排仍需核实。"
        result, requests, registry = await self.run_with_model([
            knowledge_call(),
            completion({"content": '{"kind":"answer","text":"不完整'}, "length"),
            final(answer),
        ], use_budget=True)
        self.assertEqual(result["state"], "completed")
        self.assertIn(answer, result["assistant_text"])
        self.assertEqual(len(requests), 3)
        registry.assert_awaited_once()
        self.assertIsNone(requests[2].kwargs["tools"])
        repair = requests[2].kwargs["completion_budget"]
        self.assertEqual((repair.visible_tokens, repair.reasoning_effort, repair.provider_max_tokens),
                         (3200, "low", 5696))
        self.assertNotIn("不完整", json.dumps(requests[2].args[0], ensure_ascii=False))
        self.assertEqual(result["trace"]["model"][1]["output_truncation"],
                         {"visible_content": True, "tool_calls": False})

    async def test_tool_call_marked_length_is_never_executed(self):
        answer = "还没有核实步行安排。"
        result, requests, registry = await self.run_with_model([knowledge_call("length"), final(answer)])
        registry.assert_not_awaited()
        self.assertEqual(len(requests), 2)
        self.assertIsNone(requests[1].kwargs["tools"])
        self.assertEqual(result["trace"]["model"][0]["output_truncation"],
                         {"visible_content": False, "tool_calls": True})

    async def test_local_search_cannot_establish_official_absence(self):
        supported = "本轮本地资料里没查到辣度说明，具体可以向店家确认。"
        result, requests, registry = await self.run_with_model([
            knowledge_call(), final("官方没有任何口味说明。"), final(supported),
        ])
        self.assertIn(supported, result["assistant_text"])
        self.assertEqual(len(requests), 3)
        registry.assert_awaited_once()
        self.assertIsNone(requests[2].kwargs["tools"])

    async def test_current_price_gap_is_projected_and_historical_hits_cannot_verify_it(self):
        supported = "本轮没有查到今天的票价，需向景区核实。"
        result, requests, registry = await self.run_with_model([
            knowledge_call(query="甲秀楼今天票价"),
            final("甲秀楼今天开放，票价20元。"), final(supported),
        ])
        self.assertIn(supported, result["assistant_text"])
        registry.assert_awaited_once()
        first_reply = next(json.loads(row["content"])["data"] for row in requests[1].args[0]
                           if row["role"] == "tool")
        self.assertIn(first_reply["retrieval_status"], {"hits_found", "hits_insufficient", "queried_no_hits"})
        self.assertEqual(first_reply["evidence_status"], "current_data_requires_verification")
        self.assertIsNone(requests[2].kwargs["tools"])

    async def test_valid_knowledge_marker_preserves_the_model_synopsis(self):
        sentence = "参考游客游览记录，可以把桥边和步道放在同一段。"
        source = "https://example.org/walk-note"
        packet = completion({"content": json.dumps({
            "kind": "answer", "text": sentence + "【资料1】", "uncertainties": [],
            "evidence_ids": ["v3-test-e1"],
        }, ensure_ascii=False)}, "stop")
        result, requests, registry = await self.run_with_model(
            [knowledge_call(), packet, packet], knowledge_result={
                "hits": [{"doc_id": "note", "chunk_id": "first", "source_url": source,
                          "title": "步行游览笔记", "excerpt": "沿河走完后到桥边。"}],
            })
        self.assertEqual(result["state"], "completed")
        self.assertTrue(result["assistant_text"].startswith(sentence))
        self.assertIn(source, result["assistant_text"])
        self.assertNotIn("【资料", result["assistant_text"])
        self.assertEqual(len(requests), 2)
        registry.assert_awaited_once()
