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

    async def test_qualified_knowledge_answer_is_delivered_without_word_based_repair(self):
        answer = "本轮本地资料里没查到辣度说明，不能据此断言官方没有相关说明。"
        result, requests, registry = await self.run_with_model([
            knowledge_call(), final(answer), final("本轮本地资料里没找到辣度说明。"),
        ], knowledge_result={"hits": [{"source_url": "https://example.org/local", "title": "步行游记",
                                       "excerpt": "甲秀楼到护国路可以步行。"}]})
        self.assertIn(answer, result["assistant_text"])
        self.assertEqual(len(requests), 2)
        self.assertIsNone(requests[-1].kwargs["tools"])
        self.assertIn("不能据此断言官方未发布", requests[-1].args[0][0]["content"])
        registry.assert_awaited_once()

    async def test_current_price_gap_reaches_model_without_forcing_prose_repair(self):
        answer = "今天的票价请向景区售票处询问，这份资料只够了解以前的游览方式。"
        result, requests, registry = await self.run_with_model([
            knowledge_call(query="甲秀楼今天票价"), final(answer), final("今天的票价待核实。"),
        ])
        self.assertIn(answer, result["assistant_text"])
        self.assertEqual(len(requests), 2)
        self.assertIsNone(requests[-1].kwargs["tools"])
        first_reply = next(json.loads(row["content"])["data"] for row in requests[1].args[0]
                           if row["role"] == "tool")
        self.assertIn(first_reply["retrieval_status"], {"hits_found", "hits_insufficient", "queried_no_hits"})
        self.assertEqual(first_reply["evidence_status"], "current_data_requires_verification")
        self.assertIn("其他事项的当前回执不能补足证据缺口", requests[-1].args[0][0]["content"])
        registry.assert_awaited_once()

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
        self.assertEqual(result["assistant_text"], sentence)
        self.assertEqual([item["url"] for item in result["sources"]], [source])
        self.assertNotIn("【资料", result["assistant_text"])
        self.assertEqual(len(requests), 2)
        registry.assert_awaited_once()

    async def test_malformed_final_reports_decode_position_without_leaking_response(self):
        answer = "本地资料支持在甲秀楼周边散步。"
        result, requests, registry = await self.run_with_model([
            knowledge_call(),
            completion({"content": '{"kind":"answer","private fixture sample"'}, "stop"),
            final(answer),
        ], knowledge_result={"hits": [{"source_url": "https://example.org/local",
                                        "title": "游览笔记", "excerpt": "可在甲秀楼周边散步。"}]})
        record = result["trace"]["model"][1]
        self.assertEqual(record["format_stage"], "decode")
        self.assertGreater(record["json_error_position"], 0)
        self.assertNotIn("private fixture sample", json.dumps(record))
        self.assertEqual(result["trace"]["answer_delivery"]["repair_count"], 1)
        self.assertEqual([req.kwargs["tools"] for req in requests[1:]], [None, None])
        self.assertEqual(result["assistant_text"], answer)
        registry.assert_awaited_once()

    async def test_empty_truncated_control_reaches_one_unrepaired_zero_tool_final(self):
        from tests.travel_agent.test_v3_runtime_disclosure import call, tools

        requests = []

        async def turn(messages, **options):
            requests.append([row["function"]["name"] for row in options["tools"] or []])
            if len(requests) == 1:
                return tools(call(TOOL["alias"], {"query": "甲秀楼 步行"}, "source"))
            if len(requests) == 2:
                self.assertIn("finish_answer", requests[-1])
                return completion({}, "length")
            return final("可在甲秀楼周边步行。")

        registry = AsyncMock(return_value={"hits": [{"source_url": "https://example.org/notes",
                                                      "excerpt": "可在甲秀楼周边散步。"}]})
        result = await run_agent("了解甲秀楼周边步行体验。", SimpleNamespace(turn=turn),
                                 SimpleNamespace(call=registry), [TOOL], free_chat=True, run_id="control-length")
        self.assertEqual(result["assistant_text"], "可在甲秀楼周边步行。")
        self.assertEqual(len(requests), 3)
        self.assertFalse(requests[-1])
        self.assertEqual(result["trace"]["answer_delivery"]["repair_count"], 0)
        self.assertEqual(result["trace"]["answer_phase_transition"]["reason"], "decision_truncated")
        registry.assert_awaited_once()

    async def test_blank_initial_tool_turn_preserves_existing_format_recovery(self):
        result, requests, registry = await self.run_with_model([
            completion({}, "length"),
            completion({"content": "{ malformed"}, "stop"),
            final("甲秀楼附近适合散步，开放安排待核实。"),
        ], use_budget=True)
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["trace"]["answer_phase_transition"]["reason"], "decision_truncated")
        self.assertEqual(result["trace"]["answer_delivery"]["repair_reason"], "invalid_json")
        self.assertIsNone(requests[1].kwargs["tools"])
        self.assertIsNone(requests[2].kwargs["tools"])
        registry.assert_not_awaited()

    async def test_initial_modelarts_truncation_preserves_hotel_form_choice(self):
        from backend.providers.modelarts_runtime import ModelArtsRuntime
        from tests.travel_agent.test_v3_runtime_disclosure import call, tools

        question = ("先看 12 月 7 日入住、8 日退房的贵阳市区酒店，甲秀楼一带或附近，每晚 400 元以内。"
                    "给我两家备选，先按两位成人看参考价，儿童入住条件待核实，只查不订。")
        answer = "可以先核对酒店查询表单，确认后按每晚 400 元以内查参考价。这一步没有预订。"
        requests = []
        async def turn(messages, **options):
            schemas = {spec["function"]["name"] for spec in options.get("tools") or []}
            allocation = options["completion_budget"]
            requests.append((schemas, allocation))
            if len(requests) == 1:
                return completion({}, "length")
            if len(requests) == 2:
                self.assertIn("offer_travel_form", schemas)
                self.assertEqual(allocation.reasoning_effort, "none")
                self.assertEqual(options["tool_choice"], "auto")
                return tools(call("offer_travel_form",
                                  {"task_type": "hotel_search", "clause": question}, "offer"))
            if "finish_answer" in schemas:
                return tools(call("finish_answer", {}, "finish"))
            return final(answer)

        model = ModelArtsRuntime("offline-fixture", reasoning_effort="max")
        prepare = unittest.mock.Mock(return_value={"kind": "task_suggestion", "task_type": "hotel_search",
                                                  "availability": "ready"})
        registry = AsyncMock()
        with patch.object(model, "turn", turn):
            result = await run_agent(question, model, SimpleNamespace(call=registry), [TOOL],
                                     free_chat=True, run_id="hotel-decision", prepare_form=prepare)
        prepare.assert_called_once_with("hotel_search", question)
        registry.assert_not_awaited()
        self.assertEqual(requests[0][0], requests[1][0])
        self.assertEqual(requests[0][1].reasoning_effort, "max")
        self.assertFalse(requests[-1][0], requests)
        self.assertEqual(sum(not schemas for schemas, _ in requests), 1)
        self.assertEqual(result["trace"]["answer_delivery"]["repair_count"], 0)
        self.assertIn(answer, result["assistant_text"])

    async def test_initial_continuation_decision_cannot_spend_output_on_reasoning(self):
        from backend.agent.memory_patch import MemoryPatch
        from backend.providers.modelarts_runtime import ModelArtsRuntime
        from tests.travel_agent.test_v3_runtime_disclosure import call, tools

        created = "2026-12-06T05:00:00+00:00"
        previous = {"id": "m_prev", "role": "user", "content": "午饭后要休息一个半小时。",
                    "created_at": created}
        state = {"version": 4, "summary_version": 1, "slots": {"pace": {"value": "午饭后要休息一个半小时。",
                                                     "source": "message", "message_id": "m_prev"}}}
        question = "先按天给个能休息的草案，周五下午要回贵阳出发，不用订。"
        session = MemoryPatch(state, source_message_id="m_new", source_text=question, created_at=created)
        requests = []

        async def turn(messages, **options):
            schemas = [row["function"]["name"] for row in options["tools"] or []]
            choice = options["tool_choice"]
            budget = options["completion_budget"]
            requests.append((schemas, choice, budget))
            if len(requests) == 1 and budget.reasoning_effort == "none":
                return tools(call("finish_answer", {}, "finish"))
            if len(requests) == 1:
                return completion({}, "length")
            self.assertTrue(any(row["content"] == previous["content"] for row in messages))
            self.assertIn("返程日先排完整的午休", messages[-1]["content"])
            return final("周五午饭后 12:00–13:30 午休，再前往贵阳的出发点，具体车站待定。")

        model = ModelArtsRuntime("offline-fixture", reasoning_effort="max")
        registry = AsyncMock()
        with patch.object(model, "turn", turn):
            result = await run_agent(question, model, SimpleNamespace(call=registry), [TOOL],
                                     free_chat=True, run_id="first-action", memory_session=session,
                                     memory_state=state, prior_messages=[previous])
        schemas, choice, decision = requests[0]
        self.assertIn("finish_answer", schemas)
        self.assertEqual((choice, decision.reasoning_effort, decision.provider_max_tokens), ("required", "none", 1600))
        self.assertEqual((requests[1][0], requests[1][2].reasoning_effort), ([], "low"))
        self.assertEqual(result["trace"]["model"][0]["context_window"]["output_reserve"], 1600)
        self.assertEqual(result["trace"]["model"][0]["finish_reason"], "tool_calls")
        self.assertEqual(result["trace"]["answer_delivery"]["repair_count"], 0)
        self.assertIn("12:00–13:30", result["assistant_text"])
        registry.assert_not_awaited()
