import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from backend.agent.knowledge import KnowledgeBase, NAME as KNOWLEDGE_NAME, PLACE_NAME, PLACE_TOOL, TOOL as KNOWLEDGE_TOOL
from backend.agent.memory import empty_state
from backend.agent.runtime import run_agent, stopped_result
from backend.agent.task_state import TaskState
from backend.agent.run_completion import finish_trace, missing_goal_text, unfinished_goals
from backend.tools.registry import MCPRegistryError
from tests.travel_agent.repair.test_r02_loop import call, message


class ModelPlan(unittest.TestCase):
    allowed = {"weather.forecast", "fare.family", "fare.summary", "map.route"}
    rows = [{"capability_id": "weather.forecast", "depends_on": []},
            {"capability_id": "fare.family", "depends_on": []},
            {"capability_id": "fare.summary", "depends_on": ["fare.family"]},
            {"capability_id": "map.route", "depends_on": [], "missing_input": "步行起点"}]

    def test_model_plan_waits_for_receipts_and_resumes_only_the_requested_step(self):
        task = TaskState("chat", "first", 1, ())
        task.register(self.rows, allowed=self.allowed)
        self.assertFalse(task.permits("cost_summary"))
        self.assertFalse(task.permits("route"))
        task.observe("family_fare", {"status": "ok", "evidence_id": "fare",
                                     "data": {"lines": [{"quantity": 2}]}})
        self.assertTrue(task.permits("cost_summary"))
        self.assertFalse(task.permits("cost_summary", seen_goals=set()))
        self.assertTrue(task.permits("cost_summary", seen_goals={task.goals["fare.family"].goal_id}))
        self.assertIn("步行起点", missing_goal_text(unfinished_goals(task)))
        for name in ("cost_summary", "weather_forecast"):
            task.observe(name, {"status": "ok", "evidence_id": name, "data": {}})
        partial = {"state": "partial"}
        finish_trace(partial, task)
        self.assertEqual(partial["trace"]["stop_reason"], "needs_user_input")
        old = task.snapshot()
        resumed = TaskState("chat", "second", 2, ())
        resumed.register([{"capability_id": "map.route", "depends_on": []}],
                         allowed=self.allowed, previous=resumed.continuation(old))
        self.assertTrue(resumed.permits("route"))
        self.assertFalse(resumed.permits("cost_summary"))
        self.assertEqual(resumed.goals["fare.family"].evidence_ids, ["fare"])
        self.assertEqual(old["goals"][-1]["missing_slots"], ["步行起点"])
        self.assertIsNone(TaskState("other", "second", 2, ()).continuation(old))
        self.assertIsNone(TaskState("chat", "later", 4, ()).continuation(old))

    def test_invalid_dependencies_never_leave_a_half_registered_plan(self):
        for deps in (["fare.family"], ["not.registered"]):
            task = TaskState("chat", "first", 1, ())
            with self.assertRaises(MCPRegistryError):
                task.register([{"capability_id": "fare.family", "depends_on": deps}], allowed=self.allowed)
            self.assertFalse(task.goals)

    def test_place_choice_preserves_only_applicable_completed_lookups(self):
        capabilities = {"place.resolve", "map.route", "weather.forecast", "knowledge.search"}
        first = TaskState("chat", "first", 1, ())
        first.register([{"capability_id": cap, "depends_on": ["place.resolve"] if cap == "map.route" else []}
                        for cap in sorted(capabilities)], allowed=capabilities)
        first.observe(PLACE_NAME, {"status": "ok", "evidence_id": "old-place",
                                   "data": {"status": "resolved", "matches": [{"id": "scenic", "label": "景区"}]}})
        for name, evidence_id in (("route", "old-route"), ("weather_forecast", "weather"),
                                  (KNOWLEDGE_NAME, "expired")):
            first.observe(name, {"status": "ok", "evidence_id": evidence_id, "data": {}})
        task, discarded = TaskState.for_place_choice("chat", "click", 2, first.snapshot(),
                                                     {"id": "entrance", "label": "景区入口"}, "place-choice",
                                                     {"place-choice", "old-place", "old-route", "weather"})
        self.assertEqual(task.goals["place.resolve"].known_slots["places"][0]["id"], "entrance")
        self.assertEqual(task.previously_satisfied, {"place.resolve", "weather.forecast"})
        self.assertEqual(discarded, {"old-route", "expired"})
        self.assertTrue(task.permits("route", seen_goals={task.goals["place.resolve"].goal_id}))
        self.assertFalse(task.permits("weather_forecast"))
        self.assertEqual(first.goals["map.route"].evidence_ids, ["old-route"])

    def test_knowledge_step_can_use_a_place_from_the_shared_directory(self):
        path = Path(__file__).resolve().parents[3] / "data/guizhou_kb_snapshot.json"
        with patch("backend.agent.knowledge.load_vectors", return_value=None):
            knowledge = KnowledgeBase(path)
        question = "找一条贵阳甲秀楼的游客步行游览经验，再查入口和天气。"
        poi = knowledge.resolve_place({"query": "甲秀楼"})["matches"][0]
        for scope in ({"poi_ids": [poi["id"]]}, {}):
            result = knowledge.search({"query": "甲秀楼 步行入口 游客经验", "historical_only": True, **scope}, question)
            self.assertTrue(result["hits"])
            self.assertTrue(all("甲秀楼" in hit["title"] and hit["city"] == poi["region"] for hit in result["hits"]))
        other_topic = {"query": "火星岩石成分", "poi_ids": [poi["id"]]}
        self.assertFalse(knowledge.search(other_topic, other_topic["query"])["hits"])

    def test_resuming_route_returns_the_real_named_entrances_from_its_prerequisite(self):
        allowed = {"place.resolve", "map.route"}
        plan = TaskState("chat", "first", 1, ())
        plan.register([{"capability_id": "place.resolve", "depends_on": []},
                       {"capability_id": "map.route", "depends_on": ["place.resolve"], "missing_input": "起点"}],
                      allowed=allowed)
        match = {"id": "jiaxiulou", "label": "甲秀楼",
                 "access_points": [{"id": "fuyu-north-foot", "label": "浮玉桥北端步行口"}]}
        plan.observe("resolve_guizhou_place", {"status": "ok", "evidence_id": "catalog-receipt",
                                               "data": {"status": "resolved", "matches": [match]}})
        trace = {"tools": [{"name": PLACE_NAME, "status": "PASS", "observation_evidence_id": "catalog-receipt",
                            "observed": {"status": "resolved", "matches": [match]}}]}
        partial = stopped_result("first", trace, plan, "deadline_exceeded")
        self.assertIn("浮玉桥北端步行口", partial["assistant_text"])
        self.assertIn("起点", partial["assistant_text"])
        followup = TaskState("chat", "second", 2, ())
        receipt = followup.register([{"capability_id": "map.route", "depends_on": ["place.resolve"]}],
                                    allowed=allowed, previous=plan.snapshot())
        self.assertEqual(receipt["prior_places"], [match])
        self.assertTrue(followup.permits(PLACE_NAME))  # The new origin can still need a directory lookup.
        followup.observe(PLACE_NAME, {"status": "ok", "evidence_id": "new-origin",
                                     "data": {"status": "resolved", "matches": [{"id": "guiyang-north", "label": "贵阳北站"}]}})
        self.assertEqual(followup.goals["place.resolve"].known_slots["places"], [match])


class NativePlan(unittest.IsolatedAsyncioTestCase):
    async def test_dependent_form_waits_for_place_readback_and_recovers(self):
        def call(identifier, name, arguments):
            return {"id": identifier, "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)}}

        task = TaskState("chat", "run", 1, ())
        place = {"id": "jiaxiulou", "label": "甲秀楼", "access_points": []}
        provider = AsyncMock(return_value={"status": "resolved", "matches": [place]})
        form = Mock(return_value={"availability": "ready"})
        form_args = {"task_type": "map_route", "clause": "打开地图"}

        async def model(messages, **options):
            read = {m["tool_call_id"]: json.loads(m["content"]) for m in messages if m["role"] == "tool"}
            if not read:
                self.assertIn("register_goals", [item["function"]["name"] for item in options["tools"]])
                calls = [call("plan", "register_goals", {"goals": [
                    {"capability_id": "place.resolve", "depends_on": []},
                    {"capability_id": "travel.form", "depends_on": ["place.resolve"]}]}),
                         call("lookup", PLACE_NAME, {"query": "甲秀楼"}),
                         call("early", "offer_travel_form", form_args)]
            elif "retry" not in read:
                form.assert_not_called()
                self.assertEqual(read["early"]["code"], "goal_blocked")
                self.assertEqual(read["lookup"]["data"]["matches"][0]["id"], place["id"])
                calls = [call("retry", "offer_travel_form", form_args)]
            else:
                final = {"kind": "answer", "text": "甲秀楼已查到，可以打开地图。", "uncertainties": [],
                         "evidence_ids": [read["lookup"]["evidence_id"]]}
                return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(final)}}]}
            return 200, {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": calls}}]}

        result = await run_agent("先核对甲秀楼，再打开地图", SimpleNamespace(turn=model),
                                 SimpleNamespace(call=provider), [PLACE_TOOL], run_id="run",
                                 free_chat=True, task_state=task, prepare_form=form)
        form.assert_called_once()
        provider.assert_awaited_once()
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["trace"]["unresolved_errors"], [])

    async def test_retained_results_are_citable_without_dispatching_old_queries(self):
        allowed = {"knowledge.search", "travel.form"}
        old = TaskState("chat", "first", 1, ())
        old.register([{"capability_id": "knowledge.search", "depends_on": []},
                      {"capability_id": "travel.form", "depends_on": ["knowledge.search"], "missing_input": "起点"}],
                     allowed=allowed)
        old.observe(KNOWLEDGE_NAME, {"status": "ok", "evidence_id": "first-e1", "data": {"hits": [{"title": "甲秀楼游记"}]}})
        new = TaskState("chat", "second", 2, ())
        register = {"resume_previous": True, "goals": [
            {"capability_id": "knowledge.search", "depends_on": []},
            {"capability_id": "travel.form", "depends_on": ["knowledge.search"]}]}
        provider = AsyncMock()
        form = Mock(return_value={"availability": "ready"})

        async def model(messages, **options):
            read = {m["tool_call_id"]: json.loads(m["content"]) for m in messages if m["role"] == "tool"}
            if not read:
                return message(call("resume", "register_goals", raw=json.dumps(register)),
                               call("same-batch", KNOWLEDGE_NAME, query="甲秀楼"))
            if "form" not in read:
                self.assertEqual(read["resume"]["data"]["retained_evidence"], {"knowledge.search": ["first-e1"]})
                self.assertEqual(read["same-batch"]["status"], "skipped")
                self.assertNotIn(KNOWLEDGE_NAME, [t["function"]["name"] for t in options["tools"]])
                return message(call("repeat", KNOWLEDGE_NAME, query="甲秀楼"),
                               call("form", "offer_travel_form", raw=json.dumps({"task_type": "map_route", "clause": "打开地图"})))
            self.assertEqual(read["repeat"]["status"], "skipped")
            return message(text=json.dumps({"kind": "answer", "text": "沿用上次核对的甲秀楼，现在可以打开地图。",
                                            "uncertainties": [], "evidence_ids": ["first-e1"]}))

        result = await run_agent("起点是贵阳北站，沿用刚才的入口，打开地图", SimpleNamespace(turn=model),
                                 SimpleNamespace(call=provider), [KNOWLEDGE_TOOL], run_id="second", task_state=new,
                                 memory_state={**empty_state(), "version": 2, "task_state": old.snapshot()},
                                 free_chat=True, prepare_form=form)
        provider.assert_not_awaited()
        form.assert_called_once()
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["trace"]["unresolved_errors"], [])
