from copy import deepcopy
import json
import unittest

from tests.travel_agent.test_v2_memory_chat import MemoryThroughChat as _Chat
from benchmark.test_product import case_fixture


class DualEntryScope(unittest.TestCase):
    run_case = _Chat.run_case
    final = staticmethod(_Chat.final)

    def test_frozen_walking_draft_preserves_remaining_order_without_saving(self):
        def scripted(body, snapshot, bodies):
            if len(bodies) == 1:
                self.assertIn("对话草案", body["messages"][0]["content"])
                return self.final("步行草案：花溪公园 → 溪北路 → 花石路。")
            if len(bodies) == 2:
                return self.final("先保留这份步行草案，等你明确确认。")
            self.assertIn("花溪公园 → 溪北路 → 花石路", str(body["messages"]))
            self.assertIn("先别保存", str(body["messages"]))
            return self.final("修改后的步行草案：花溪公园 → 花石路。")

        case = case_fixture("GZ-MULTI-TURN-012")
        _, results, _, events = self.run_case(case, scripted, assert_no_trip_writes=True)
        self.assertEqual(results[-1]["assistant_text"], "修改后的步行草案：花溪公园 → 花石路。")
        self.assertTrue(all(re["result"]["kind"] == "answer" for re in results))
        self.assertFalse(any(ev["kind"] == "supplier_result" for ev in events))

    def test_main_model_opens_scope_before_tools_and_keeps_new_conditions_in_scope(self):
        case = deepcopy(case_fixture("GZ-MULTI-TURN-012"))
        case["conversation"] = [
            {"role": "user", "content": "第一趟总预算4000元。"},
            {"role": "user", "content": "新开一趟旅行，预算5500元。"},
            {"role": "user", "content": "现在这趟的预算是多少？"},
            {"role": "user", "content": "切回第一趟旅行。"},
        ]

        def budget_change(snapshot, amount, quote):
            return {"op": "set", "field": "budget_yuan", "value": amount, "quote": quote,
                    "source_message_id": snapshot["message_id"], "semantic_status": "explicit_statement"}

        def scripted(body, snapshot, bodies):
            version = snapshot["state"]["version"]
            if len(bodies) == 1:
                return self.final("第一趟预算4000元。", {"base_version": version, "operations": [
                    budget_change(snapshot, 4000, "总预算4000元")]})
            if len(bodies) == 2:
                self.assertEqual(snapshot["state"]["slots"]["budget_yuan"]["value"], 4000)
                patch = {"base_version": version, "operations": [
                    {"op": "start_trip", "source_message_id": snapshot["message_id"], "quote": "新开一趟旅行",
                     "semantic_status": "explicit_statement"},
                    budget_change(snapshot, 5500, "预算5500元")]}
                return {"tool_calls": [{"id": "scope-new", "type": "function", "function": {
                    "name": "apply_memory_patch", "arguments": json.dumps(patch, ensure_ascii=False)}}]}, "tool_calls"
            if len(bodies) == 3:
                raw = json.loads(next(m["content"] for m in body["messages"] if m["role"] == "tool"))
                self.assertTrue(raw["scope_changed"], raw)
                self.assertEqual(raw["confirmed"]["budget_yuan"], 5500)
                self.assertNotIn("第一趟总预算4000元。", str(body["messages"]))
                return self.final("新旅行的预算是5500元。")
            if len(bodies) == 4:
                self.assertEqual(snapshot["state"]["slots"]["budget_yuan"]["value"], 5500)
                self.assertEqual(snapshot["state"]["trip_context_id"], 2)
                return self.final("这趟的预算是5500元。")
            if len(bodies) == 5:
                marker = "下列范围由服务端绑定："
                scope, _ = json.JSONDecoder().raw_decode(body["messages"][0]["content"].split(marker, 1)[1])
                saved, = scope["trip_options"]
                selection = {"base_version": version, "operations": [
                    {"op": "select_trip", "trip_ref": saved["trip_ref"], "source_message_id": snapshot["message_id"],
                     "quote": "切回第一趟旅行", "semantic_status": "explicit_correction"}]}
                return {"tool_calls": [{"id": "scope-return", "type": "function", "function": {
                    "name": "apply_memory_patch", "arguments": json.dumps(selection, ensure_ascii=False)}}]}, "tool_calls"
            raw = json.loads(next(m["content"] for m in body["messages"] if m["role"] == "tool"))
            self.assertTrue(raw["scope_changed"], raw)
            self.assertEqual(raw["confirmed"]["budget_yuan"], 4000)
            self.assertIn("第一趟总预算4000元。", str(body["messages"]))
            self.assertNotIn("新开一趟旅行，预算5500元。", str(body["messages"]))
            return self.final("已切回第一趟，预算仍是4000元。")

        state, results, bodies, _ = self.run_case(case, scripted)
        self.assertEqual(len(bodies), 6)
        self.assertEqual(state["slots"]["budget_yuan"]["value"], 4000)
        self.assertEqual(state["trip_context_id"], 1)
        self.assertEqual(results[1]["trace"]["memory_commit"]["scope_operation"], "start_trip")
        self.assertEqual(results[-1]["trace"]["memory_commit"]["scope_operation"], "select_trip")


    def test_natural_cancel_and_continue_use_existing_goal_ids(self):
        case = deepcopy(case_fixture("GZ-MULTI-TURN-012"))
        case["conversation"] = [
            {"role": "user", "content": "帮我核对两个事项，地点名称和贵州游记，先列成待办。"},
            {"role": "user", "content": "取消查游记，只核对青岩古镇的地点。"},
            {"role": "user", "content": "还要查游记吗？"},
        ]
        def tool(call_id, name, params):
            return {"id": call_id, "type": "function", "function": {
                "name": name, "arguments": json.dumps(params, ensure_ascii=False)}}

        def scripted(body, snapshot, bodies):
            tools = {t["function"]["name"] for t in body.get("tools") or []}
            if len(bodies) == 1:
                return {"tool_calls": [tool("goals", "register_goals", {"goals": [
                    {"capability_id": "place.resolve", "depends_on": [], "missing_input": "具体地点"},
                    {"capability_id": "knowledge.search", "depends_on": [], "missing_input": "游记主题"},
                ]})]}, "tool_calls"
            if len(bodies) == 2:
                return self.final("两个事项已列为待办，等你提供地点和主题。")
            if len(bodies) == 3:
                former = {goal["capability_ids"][0]: goal["goal_id"]
                          for goal in snapshot["state"]["task_state"]["goals"]}
                self.assertTrue(all(i in body["messages"][0]["content"] for i in former.values()))
                return {"tool_calls": [tool("updates", "register_goals", {"goal_updates": [
                    {"goal_id": former["knowledge.search"], "op": "cancel", "source_message_id": snapshot["message_id"]},
                    {"goal_id": former["place.resolve"], "op": "continue", "source_message_id": snapshot["message_id"],
                     "inputs": {"query": "青岩古镇"}},
                ]})]}, "tool_calls"
            if len(bodies) == 4:
                self.assertNotIn("search_guizhou_knowledge", tools)
                return {"tool_calls": [tool("place", "resolve_guizhou_place", {"query": "青岩古镇"})]}, "tool_calls"
            if len(bodies) in {5, 6}:
                if len(bodies) == 6:
                    self.assertFalse(tools)
                return self.final("已核对青岩古镇，游记查询已取消。")
            self.assertNotIn("search_guizhou_knowledge", tools)
            self.assertIn('"retained_task_receipts"', body["messages"][0]["content"])
            self.assertIn("青岩古镇", body["messages"][0]["content"])
            return self.final("游记查询已经取消。")

        state, results, bodies, _ = self.run_case(case, scripted)
        self.assertEqual(len(bodies), 7)
        self.assertEqual(results[-1]["assistant_text"], "游记查询已经取消。")
        self.assertEqual(results[-1]["state"], "completed")
        goals = {goal["capability_ids"][0]: goal for goal in state["task_state"]["goals"]}
        self.assertEqual(goals["knowledge.search"]["status"], "cancelled")
        self.assertEqual([r["name"] for r in results[1]["trace"]["tools"]], ["register_goals", "resolve_guizhou_place"])


del _Chat
