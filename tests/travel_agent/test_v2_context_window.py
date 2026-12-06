import unittest

from backend.agent.context import context
from backend.agent.reply_composer import ReplyComposer


class ConversationWindow(unittest.TestCase):
    def test_expired_candidate_keeps_original_conversation(self):
        rows = [{"id": "u", "role": "user", "content": "青岩古镇和花溪公园"},
                {"id": "a", "role": "assistant", "content": "第二个是花溪公园"}]
        messages, _, _ = context("第二个放最后一天", rows, {"candidate_resolution": "missing_or_expired"})
        self.assertEqual([m["content"] for m in messages[1:-1]], [r["content"] for r in rows])

    def test_short_history_is_not_cut_by_character_or_message_count(self):
        rows = [{"id": str(i), "role": ["user", "assistant"][i % 2], "content": str(i)} for i in range(18)]
        rows[0]["content"] = "prefix" + "a" * 4500
        messages, _, _ = context("第一个上午去", rows)
        self.assertEqual([m["content"] for m in messages[1:-1]], [r["content"] for r in rows])

    def test_original_request_reaches_user_role(self):
        composer = ReplyComposer("想去黄果树。明天上午能去吗？", [], {})
        messages, _, _ = composer.messages("想去黄果树", {}, {})
        self.assertEqual(messages[-1]["content"], composer.question)

    def test_page_boundary_and_tool_exchange_survive_repacking(self):
        from backend.agent.context_manager import ContextManager, estimated_tokens
        rows = [{"id": str(i), "role": ["user", "assistant"][i % 2], "content": "行程" + str(i)}
                for i in range(6)]
        def page(cursor):
            return (rows[3:], 3) if cursor is None else (rows[:3], None)
        manager = ContextManager((), page)
        current = [{"role": "system", "content": "规则"}, {"role": "user", "content": "最后一天"},
                   {"role": "assistant", "tool_calls": [{"id": "tool1"}]},
                   {"role": "tool", "tool_call_id": "tool1", "content": "收到"}]
        manager.history_target = sum(estimated_tokens({"role": r["role"], "content": r["content"]})
                                     for r in rows[2:])
        packed, info, fits = manager.pack(current, [], 1600)
        self.assertTrue(fits)
        self.assertEqual(info["history_message_ids"], ["2", "3", "4", "5"])
        self.assertEqual(packed[-3:], current[-3:])
        self.assertEqual([m["content"] for m in packed[1:-3]], [r["content"] for r in rows[2:]])

    def test_tool_schema_and_observations_reduce_available_history(self):
        from backend.agent.context_manager import ContextManager
        manager = ContextManager([{"role": "user", "content": "旧问题", "id": "old"}])
        manager.context_limit = 2200
        current = [{"role": "user", "content": "新问题"}]
        _, before, _ = manager.pack(current, [], 100)
        _, after, _ = manager.pack(current, [{"description": "说明" * 100}], 100)
        self.assertLess(after["history_budget_estimate"], before["history_budget_estimate"])
        packed, _, fits = manager.pack(current + [{"role": "tool", "content": "回执" * 1000}], [], 100)
        self.assertFalse(fits)
        self.assertEqual(packed[0], current[0])

    def test_final_trace_counts_only_the_actual_serialized_schemas(self):
        from backend.agent.context_manager import ContextManager
        manager = ContextManager([{"role": "user", "content": "旧的约束", "id": "old"}])
        current = [{"role": "system", "content": "有效约束与锁定项"}, {"role": "user", "content": "确认单写西门"},
                   {"role": "assistant", "tool_calls": [{"id": "c"}]},
                   {"role": "tool", "tool_call_id": "c", "content": "已核实西门"}]
        specs = [{"function": {"name": "lookup", "description": "工具定义" * 300}}]
        _, decision, _ = manager.pack(current, specs, 5696)
        manager.observe_usage({"prompt_tokens": decision["raw_input_token_estimate"]},
                              decision["input_token_estimate"])
        packed, final, fits = manager.pack(current, [], 5696)

        self.assertTrue(fits)
        self.assertEqual(packed[-3:], current[-3:])
        self.assertEqual((decision["tool_schema_count"], final["tool_schema_count"]), (1, 0))
        self.assertGreater(decision["tool_schema_tokens_estimated"], 0)
        self.assertEqual(final["tool_schema_tokens_estimated"], 0)
        parts = final["token_estimates"]
        self.assertTrue(all(parts[name] > 0 for name in ("prompt", "history", "evidence", "current")))
        self.assertEqual(parts["output_reserve"], 5696)
        self.assertEqual(sum(parts.values()), final["input_token_estimate"] + 5696 + parts["safety_margin"])
        self.assertAlmostEqual(sum(final["input_token_shares"].values()), 1.0)
        self.assertLess(final["input_token_estimate"], decision["input_token_estimate"])

    def test_usage_from_a_different_schema_is_not_reused(self):
        from backend.agent.context_manager import ContextManager
        manager = ContextManager([])
        current = [{"role": "user", "content": "核对西门"}]
        specs = [{"function": {"name": "lookup", "description": "工具定义" * 100}}]
        _, first, _ = manager.pack(current, specs, 1600)
        manager.observe_usage({"prompt_tokens": 100}, first["input_token_estimate"])
        _, same, _ = manager.pack(current, specs, 1600)
        changed = [{"function": {"name": "other", "description": "工具定义" * 100}}]
        _, different, _ = manager.pack(current, changed, 1600)
        self.assertEqual(same["input_token_estimate"], 100)
        self.assertEqual(different["input_token_estimate"], different["raw_input_token_estimate"])

    def test_oversize_turn_excerpts_are_traceable(self):
        from backend.agent.context_manager import ContextManager
        rows = [{"role": "user", "id": "long", "content": "字" * 1800 + "青岩古镇门票" * 25},
                {"role": "assistant", "id": "answer", "content": "记下了"}]
        manager = ContextManager(rows)
        manager.history_target = 600
        packed, info, fits = manager.pack([{"role": "user", "content": "青岩古镇门票"}], [], 1600)
        self.assertTrue(fits)
        excerpt = info["history_excerpt_ranges"][0]
        self.assertEqual(excerpt["message_id"], "long")
        self.assertIn("青岩古镇门票", packed[0]["content"])
        self.assertIn(rows[0]["content"][excerpt["start"]:excerpt["end"]], packed[0]["content"])

    def test_oversized_older_turn_keeps_a_scoped_reference_after_short_recent_turn(self):
        from backend.agent.context_manager import ContextManager
        rows = [{"role": "user", "id": "old", "content": "字" * 2000 + "黄果树门票已买" * 25},
                {"role": "assistant", "id": "ack", "content": "知道了"},
                {"role": "user", "id": "new", "content": "好"}, {"role": "assistant", "id": "ok", "content": "好"}]
        manager = ContextManager(rows)
        manager.history_target = 650
        packed, info, _ = manager.pack([{"role": "user", "content": "黄果树门票"}], [], 1600)
        self.assertIn("黄果树门票已买", str(packed[:-1]))
        self.assertIn("old", info["history_message_ids"])
        manager.history_target = 5
        packed, info, _ = manager.pack([{"role": "user", "content": "黄果树门票"}], [], 1600)
        self.assertIn("聊天记录", str(packed[:-1]))
        self.assertIn("new", str(packed[:-1]))

    def test_tool_free_final_reuses_measured_prefix_without_dropping_history(self):
        from backend.agent.context_manager import ContextManager

        conditions = [
            "我们一家三口第一次来贵州，周一到周五共五天，从贵阳进出。",
            "孩子才五岁，午饭后通常得睡一个半小时，爸妈不会另外跟来。",
            "第一天下午才到，我只想入住、附近吃顿饭。",
            "第二天想带孩子看黄果树，走不完的可以舍。",
            "第二、第三晚想住同一家酒店，第三天别叫我们搬箱子。",
        ]
        history = [{"role": "user", "content": text, "id": str(i)} for i, text in enumerate(conditions)]
        manager = ContextManager(history)
        manager.context_limit = 32 * 1024  # Reproduce the original 32K boundary.
        system = "来源核对与用户条件须保留。" * 625
        exchange = [
            {"role": "user", "content": "先按天给个能休息的草案，周五下午要回贵阳出发，不用订。"},
            {"role": "assistant", "tool_calls": [{"id": "search"}]},
            {"role": "tool", "tool_call_id": "search", "content": "知识库的已有回执" * 550},
        ]
        before = [{"role": "system", "content": system + "可按需回读。"}, *exchange]
        tools = [{"function": {"name": "read_observation"}}]
        with_tools, previous, fits = manager.pack(before, tools, 5696)
        self.assertTrue(fits)
        self.assertEqual([row["content"] for row in with_tools[1:6]], conditions)
        manager.observe_usage({"prompt_tokens": 12904}, previous["input_token_estimate"])

        details = [
            {"role": "assistant", "tool_calls": [{"id": "read"}]},
            {"role": "tool", "tool_call_id": "read", "content": "已读的黄果树游览详情" * 550},
        ]
        after = [{"role": "system", "content": system + "本次只输出终稿。"}, *exchange, *details]
        packed, info, fits = manager.pack(after, [], 5696)
        self.assertGreater(info["raw_input_token_estimate"] + 5696 + 512, manager.context_limit)
        self.assertTrue(fits)
        self.assertEqual(packed[0], after[0])
        self.assertEqual([row["content"] for row in packed[1:6]], conditions)
        self.assertEqual(packed[6:], after[1:])
        self.assertEqual(info["tool_schema_count"], 0)
        self.assertLessEqual(info["input_token_estimate"] + 5696 + 512, manager.context_limit)

        # A genuinely large new response must still fail under the same window.
        details[-1] = {**details[-1], "content": "超长新资料" * 3000}
        self.assertFalse(manager.pack(after[:-2] + details, [], 5696)[2])

    def test_reported_usage_calibrates_only_repeated_input(self):
        from backend.agent.context_manager import ContextManager
        manager = ContextManager([])
        manager.context_limit = 7500
        current = [{"role": "system", "content": "常规系统提示" * 420}, {"role": "user", "content": "继续"}]
        tools = [{"function": {"name": "lookup", "description": "常规工具描述" * 190}}]
        _, info, first_fits = manager.pack(current, tools, 700)
        self.assertTrue(first_fits)
        manager.observe_usage({"prompt_tokens": 2100}, info["input_token_estimate"])
        chain = [{"role": "assistant", "tool_calls": [{"id": "x", "function": {"name": "lookup"}}]},
                 {"role": "tool", "tool_call_id": "x", "content": "贵阳结果" * 420}]
        packed, next_info, fits = manager.pack(current + chain, tools, 700)
        self.assertTrue(fits)
        self.assertEqual(packed[-2:], chain)
        self.assertGreater(next_info["input_token_estimate"], 2100)
        self.assertFalse(manager.pack(current + chain + [{"role": "user", "content": "甲" * 10000}], tools, 700)[2])


class QuoteWindow(unittest.IsolatedAsyncioTestCase):
    async def test_final_quote_data_counts_towards_limit(self):
        from unittest.mock import AsyncMock, Mock
        composer = ReplyComposer("选这个", [], {})
        composer.context_manager.context_limit = 20000
        model = Mock(effective_max_tokens=Mock(return_value=650), turn=AsyncMock())
        budget = Mock(can_model=Mock(return_value=True), remaining=Mock(return_value=60))
        packet = {"evidence_ids": ["quote-1"], "trace": {"model": [], "tools": [{"id": "q"}]},
                  "result": {"from_label": "很长的地点" * 3500, "to_label": "终点",
                             "options": [{"vehicle_class": "经济", "min_fen": 1000, "max_fen": 2000}]}}
        await composer.quote_draft(model, packet, "max", budget, AsyncMock())
        model.turn.assert_not_awaited()
        self.assertEqual(packet["trace"]["quote_draft_skip_reason"], "context_limit")
        self.assertEqual(packet["result"]["options"][0]["min_fen"], 1000)

class FinalWindow(unittest.TestCase):
    def test_rechecks_calibrated_request_after_inserting_history(self):
        from backend.agent.context_manager import ContextManager
        rows = [{"role": "user", "id": "u", "content": "旧问题" * 300},
                {"role": "assistant", "id": "a", "content": "答复"}]
        manager = ContextManager(rows)
        manager.context_limit = 12000
        current = [{"role": "system", "content": "规则"}, {"role": "user", "content": "继续"},
                   {"role": "assistant", "tool_calls": [{"id": "c"}]},
                   {"role": "tool", "tool_call_id": "c", "content": "原有回执" * 1600}]
        _, info, fits = manager.pack(current, [], 1000, core_tokens=8000)
        self.assertTrue(fits)
        manager.observe_usage({"prompt_tokens": 4200}, info["input_token_estimate"])
        packed, info, fits = manager.pack(current, [], 1000)
        self.assertTrue(fits)
        self.assertLessEqual(info["input_token_estimate"] + info["output_reserve"] + 512, manager.context_limit)
        self.assertEqual(packed[-2:], current[-2:])
