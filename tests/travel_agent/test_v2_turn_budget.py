"""07C budgets follow checked execution on the formal chat endpoint."""
import asyncio
from copy import deepcopy
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from benchmark.test_product import case_fixture
import test_v2_memory_chat as chat_fixture
from backend.agent.memory import empty_state
from backend.agent.quotes import QuoteCalls
from backend.agent.runtime import run_agent
from backend.agent.task_state import TaskState
from backend.agent_service import budget_for_turn
from backend.dispatch_budget import ACTIVE_BUDGET, dispatch
from backend.tools.capabilities import DISCOVER
from tests.travel_agent import test_v2_parallel_reads as reads


class TurnBudget(unittest.TestCase):
    run_case = chat_fixture.MemoryThroughChat.run_case
    final = staticmethod(chat_fixture.MemoryThroughChat.final)

    def case(self, question):
        case = deepcopy(case_fixture("GZ-MULTI-TURN-008"))
        case["conversation"] = [{"role": "user", "content": question}]
        return case

    @staticmethod
    def call(name, arguments, identifier):
        return {"tool_calls": [{"id": identifier, "type": "function", "function": {
            "name": name, "arguments": json.dumps(arguments, ensure_ascii=False),
        }}]}, "tool_calls"

    def test_planning_comparison_and_quote_words_do_not_set_the_profile(self):
        base = time.monotonic()
        for question in ("规划贵阳三天行程", "比较上海到贵阳的高铁和飞机再查酒店", "查明天贵阳市区两位成人一间房住一晚的酒店"):
            with self.subTest(question=question):
                budget = budget_for_turn(question, {"state": empty_state()}, queued_at=base)
                self.assertEqual(budget.profile, "simple")
                self.assertEqual(budget.deadline, base + 120)
                self.assertEqual((budget.max_model_requests, budget.max_logical_tool_calls, budget.max_external_requests),
                                 (6, 4, 6))

    def test_ordinary_answer_uses_one_request_even_with_budget_words(self):
        def script(body, snapshot, bodies):
            return self.final("这是行程规划和旅行预算的常用术语。")

        _, packets, bodies, _ = self.run_case(self.case("请解释行程规划和酒店预算这两个概念。"), script)
        budget = packets[0]["trace"]["dispatch_budget"]
        self.assertEqual(len(bodies), 1)
        self.assertEqual((budget["profile"], budget["model_requests"], budget["external_requests"]), ("simple", 1, 0))
        self.assertEqual(budget["profile_changes"], [])

    def test_rejected_goal_graph_and_missing_input_have_no_workload_tier(self):
        task = TaskState("chat", "run", 1, ())
        allowed = {"map.route", "weather.forecast"}
        with self.assertRaisesRegex(reads.MCPRegistryError, "invalid_goal_dependencies"):
            task.register([{"capability_id": "weather.forecast", "depends_on": ["map.route"]},
                           {"capability_id": "map.route", "depends_on": ["weather.forecast"]}], allowed=allowed)
        self.assertIsNone(task.workload_tier(allowed))
        allowed |= {"knowledge.search", "place.resolve"}
        task.register([{"capability_id": "weather.forecast", "depends_on": ["map.route"]},
                       {"capability_id": "map.route", "depends_on": [], "missing_input": "出发地"},
                       {"capability_id": "knowledge.search", "depends_on": ["weather.forecast"]},
                       {"capability_id": "place.resolve", "depends_on": ["map.route"]}],
                      allowed=allowed)
        self.assertIsNone(task.workload_tier(allowed))


class CheckedWork(unittest.IsolatedAsyncioTestCase):
    async def test_quote_uses_existing_wait_from_acceptance_and_preserves_earlier_cutoff(self):
        accepted = time.monotonic()
        for cutoff in (None, accepted + 42):
            with self.subTest(cutoff=cutoff):
                budget = budget_for_turn("酒店查询", {"state": empty_state()}, queued_at=accepted, deadline=cutoff)
                quote = QuoteCalls(SimpleNamespace(call=AsyncMock(return_value={"price": 240})), [],
                                   owner="user", conversation="chat", store=None, limits={})
                quote.aliases[("rollinggo", "searchHotels")] = "fixture-hotel"
                token = ACTIVE_BUDGET.set(budget)
                try:
                    async with asyncio.timeout(None) as boundary:
                        with budget.enforce_deadline(boundary):
                            budget.reserve("logical_tool")
                            self.assertEqual(await quote._invoke("rollinggo", "searchHotels", {}), {"price": 240})
                finally:
                    ACTIVE_BUDGET.reset(token)
                self.assertEqual(budget.deadline, accepted + 240 if cutoff is None else cutoff)
                self.assertEqual(budget.summary()["logical_tool_calls"], 1)
                self.assertEqual(budget.summary()["limits"]["external_requests"], 6)

    async def test_expired_turn_cannot_reopen_or_grab_preserved_model_slot(self):
        accepted = time.monotonic()
        budget = budget_for_turn("", {}, queued_at=accepted)
        with patch("backend.dispatch_budget.monotonic", return_value=accepted + 121):
            budget.admit(profile="dependent", reason="validated_goals")
            self.assertFalse(budget.can_model(1, final=True))
            self.assertEqual(budget.stop_reason, "deadline_exceeded")
        self.assertEqual(budget.summary()["profile_changes"], [])

    async def test_planning_and_goal_tiers_do_not_pool_allowances(self):
        accepted = time.monotonic()
        for primary, later, expected in (("dependent", "planner", (16, 12, 24)),
                                          ("planner", "dependent", (6, 4, 64)),
                                          ("composite", "planner", (12, 8, 16))):
            with self.subTest(primary=primary, later=later):
                budget = budget_for_turn("", {}, queued_at=accepted)
                budget.reserve("model", tokens=1)
                budget.admit(profile=primary, reason="initial_checked_work")
                first_deadline = budget.deadline
                budget.admit(profile=later, reason="later_checked_work")
                self.assertEqual(budget.profile, primary)
                self.assertEqual(budget.deadline, first_deadline)
                self.assertEqual((budget.max_model_requests, budget.max_logical_tool_calls, budget.max_external_requests), expected)
                self.assertEqual(budget.summary()["model_requests"], 1)
                self.assertEqual(len(budget.summary()["profile_changes"]), 1)

    async def test_validated_dependency_reaches_final_under_existing_tier(self):
        accepted = time.monotonic()
        question = "这些事情分开看，每一项都请按真实资料核对。"
        budget = budget_for_turn(question, {"state": empty_state()}, queued_at=accepted)
        task = TaskState("chat", "run", 1, ())
        task.bind_scope(1, "visitor-message")
        route = {"origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "walk"}
        steps = [
            ("register_goals", {"goals": [*reads.GOALS, {
                "capability_id": "map.route", "depends_on": ["weather.forecast"],
            }]}),
            (reads.WEATHER, reads.ARGS[reads.WEATHER]),
            (reads.ROUTE, route),
            (reads.KB_NAME, {"query": "甲秀楼 贵阳 游记"}),
            (reads.KB_NAME, {"query": "甲秀楼 游客路线入口"}),
            (reads.ROUTE, {**route, "mode": "car"}),
            ("finish_answer", {}),
        ]
        requests = []

        async def model(messages, **options):
            with dispatch("model", tokens=options["max_tokens"]):
                step = len(requests)
                requests.append(options.get("tool_choice"))
                if step < len(steps) and options.get("tool_choice") != "none":
                    name, arguments = steps[step]
                    packet, reason = TurnBudget.call(name, arguments, f"step-{step}")
                    offered = {item["function"]["name"] for item in options.get("tools") or ()}
                    if step == 0:
                        self.assertNotIn(reads.ROUTE, offered)
                        self.assertIn(DISCOVER, offered)
                        discovery, _ = TurnBudget.call(DISCOVER, {"capability_ids": ["map.route"]}, "discover-route")
                        packet["tool_calls"].extend(discovery["tool_calls"])
                    elif name == reads.ROUTE:
                        self.assertIn(reads.ROUTE, offered)
                    elif name == "finish_answer":
                        self.assertIn(name, offered)
                        self.assertEqual(options["tool_choice"], "required")
                else:
                    packet, reason = TurnBudget.final("可以留出步行和休息的时间。")
                return 200, {"choices": [{"message": packet, "finish_reason": reason}]}

        async def registry(name, arguments):
            if name == reads.KB_NAME:
                return reads.RESULTS[name]
            with dispatch("fixture_provider"):
                if name == reads.ROUTE:
                    return {**arguments, "distance_m": 1400, "duration_s": 900}
                return reads.RESULTS[name]

        token = ACTIVE_BUDGET.set(budget)
        try:
            result = await run_agent(question, SimpleNamespace(turn=model), SimpleNamespace(call=registry),
                                     reads.CATALOG, run_id="run", free_chat=True, task_state=task, budget=budget)
        finally:
            ACTIVE_BUDGET.reset(token)
        counts = budget.summary()
        self.assertEqual(result["state"], "completed", result["trace"].get("stop_reason"))
        self.assertEqual(len(requests), 8)
        self.assertEqual(result["trace"]["answer_phase_transition"], {
            "decision_step": 7, "reason": "model_selected_finish", "decision_content_chars": 0,
        })
        self.assertEqual(result["trace"]["model"][-1]["context_window"]["tool_schema_count"], 0)
        self.assertEqual((counts["model_requests"], counts["logical_tool_calls"], counts["external_requests"]), (8, 5, 3))
        self.assertEqual(counts["local_actions"]["register_goals"], 1)
        self.assertEqual(counts["local_actions"]["discover_capabilities"], 1)
        self.assertEqual(counts["profile"], "dependent")
        self.assertEqual(counts["limits"]["model_requests"], 16)
        self.assertEqual(counts["limits"]["external_requests"], 24)
        self.assertEqual(counts["profile_changes"], [{
            "from": "simple", "to": "dependent", "reason": "validated_goals", "model_requests": 1,
            "logical_tool_calls": 0, "external_requests": 0, "deadline": accepted + 240,
        }])


if __name__ == "__main__":
    unittest.main()
