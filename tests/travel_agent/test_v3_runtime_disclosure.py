"""Verify visible and dispatched tools at the native model boundary."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from backend.agent import saved_trip
from backend.agent.context_manager import ContextManager
from backend.agent.runtime import run_agent
from tests.travel_agent.test_v2_parallel_reads import CATALOG, ROUTE
from tests.travel_agent.test_v3_final_delivery import completion, final


def call(alias, arguments, identifier):
    return {"id": identifier, "type": "function", "function": {
        "name": alias, "arguments": json.dumps(arguments),
    }}


def tools(*calls):
    return completion({"tool_calls": list(calls)}, "tool_calls")


def offered(request):
    return {spec["function"]["name"] for spec in request.kwargs["tools"] or ()}


ROUTE_ARGS = {"origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "walk"}
ROUTE_RESULT = {**ROUTE_ARGS, "distance_m": 1300, "duration_s": 1080}


class CapabilityVisibility(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, responses, *, question="想了解从贵阳北站到甲秀楼的步行路线。", catalog=CATALOG, registry_result=ROUTE_RESULT, **options):
        turn = AsyncMock(side_effect=responses)
        registry = AsyncMock(return_value=registry_result)
        emit = AsyncMock()
        result = await run_agent(question, SimpleNamespace(turn=turn),
                                 SimpleNamespace(call=registry), catalog, run_id="v3-disclosure",
                                 free_chat=True, emit=emit, **options)
        return result, turn.await_args_list, registry, emit.await_args_list

    async def test_discovery_exposes_next_request_only_then_delivers_tool_free(self):
        answer = "可以从贵阳北站安排到甲秀楼的步行段。"
        result, requests, registry, events = await self.exercise([
            tools(call("discover_capabilities", {"capability_ids": ["map.route"]}, "discover-route")),
            tools(call(ROUTE, ROUTE_ARGS, "route")),
            tools(call("finish_answer", {}, "finished-evidence")), final(answer),
        ])
        self.assertIn(answer, result["assistant_text"])
        self.assertTrue({"discover_capabilities", "search_guizhou_knowledge", "weather_forecast"} <= offered(requests[0]))
        self.assertNotIn(ROUTE, offered(requests[0]))
        self.assertIn("map.route", requests[0].args[0][0]["content"])
        self.assertIn(ROUTE, offered(requests[1]))
        self.assertNotIn("finish_answer", offered(requests[0]))
        self.assertIn("finish_answer", offered(requests[2]))
        self.assertEqual(requests[2].kwargs["tool_choice"], "required")
        self.assertFalse(offered(requests[-1]))
        self.assertIsNone(requests[-1].kwargs["tool_choice"])
        final_messages = requests[-1].args[0]
        self.assertEqual([message["role"] for message in final_messages[-2:]], ["tool", "user"])
        self.assertIn("只输出一个合法 JSON 对象", final_messages[-1]["content"])
        self.assertTrue(any(message["content"] == "想了解从贵阳北站到甲秀楼的步行路线。"
                            for message in final_messages if message["role"] == "user"))
        self.assertNotIn(answer, json.dumps(final_messages, ensure_ascii=False))
        self.assertEqual(result["trace"]["answer_phase_transition"],
                         {"decision_step": 3, "reason": "model_selected_finish", "decision_content_chars": 0})
        self.assertEqual(len(requests), 4)
        registry.assert_awaited_once_with(ROUTE, ROUTE_ARGS)
        self.assertEqual(result["trace"]["model"][0]["schema_exposure"].get(ROUTE), None)
        self.assertEqual(result["trace"]["model"][1]["schema_exposure"][ROUTE]["exposure_origin"], "model_discovered")
        self.assertEqual(sum(e.args[0] == "capability.discovered" for e in events), 1)

    async def test_guess_in_same_request_cannot_dispatch_hidden_tool(self):
        result, requests, registry, _ = await self.exercise([
            tools(call("discover_capabilities", {"capability_ids": ["map.route"]}, "discover-route"),
                  call(ROUTE, ROUTE_ARGS, "forged-route")),
            final("暂时无法核实步行时间。"),
        ])
        self.assertNotIn(ROUTE, offered(requests[0]))
        registry.assert_not_awaited()
        self.assertIn("暂时无法核实", result["assistant_text"])

    async def test_restricted_capability_is_omitted_and_cannot_be_discovered(self):
        allowed = {"search_guizhou_knowledge", "weather_forecast", "discover_capabilities"}
        _, requests, registry, _ = await self.exercise([
            final("我可以先根据已有资料介绍。"),
        ], allowed_tool_aliases=allowed)
        self.assertNotIn(ROUTE, offered(requests[0]))
        self.assertNotIn("map.route", requests[0].args[0][0]["content"])
        registry.assert_not_awaited()

    async def test_repeated_discovery_does_not_duplicate_exposure_or_extend_limit(self):
        args = {"capability_ids": ["map.route"]}
        result, requests, registry, events = await self.exercise([
            tools(call("discover_capabilities", args, "first")),
            tools(call("discover_capabilities", args, "repeat")),
            final("路程仍待核实。"),
        ])
        self.assertIn("discover_capabilities", offered(requests[0]))
        self.assertIn("discover_capabilities", offered(requests[1]))
        self.assertNotIn("discover_capabilities", offered(requests[2]))
        self.assertIn(ROUTE, offered(requests[2]))
        registry.assert_not_awaited()
        self.assertEqual([r["capability_discovery"] for r in result["trace"]["tools"]], [
            {"added": ["map.route"], "existing": []}, {"added": [], "existing": ["map.route"]},
        ])
        self.assertEqual(sum(e.args[0] == "tool.schema.exposed" for e in events), 1)

    async def test_direct_greeting_uses_one_l0_request_and_discovers_nothing(self):
        result, requests, registry, events = await self.exercise([final("你好。")], question="你好")
        self.assertEqual(result["assistant_text"], "你好。")
        self.assertEqual(len(requests), 1)
        self.assertNotIn(ROUTE, offered(requests[0]))
        registry.assert_not_awaited()
        self.assertNotIn("capability.discovered", [event.args[0] for event in events])

    async def test_tool_free_overflow_compaction_removes_catalog_and_schema(self):
        existing_pack = ContextManager.pack

        def pack(manager, current, specs, *args, **kwargs):
            messages, metadata, fits = existing_pack(manager, current, specs, *args, **kwargs)
            # Force the constrained branch after measuring the full request.
            return messages, metadata, fits and not specs

        with patch.object(ContextManager, "pack", pack):
            result, requests, registry, _ = await self.exercise([final("步行路线需要另外核实。")])
        self.assertEqual(len(requests), 1)
        self.assertFalse(offered(requests[0]))
        self.assertNotIn("专业能力目录", requests[0].args[0][0]["content"])
        self.assertEqual(result["trace"]["model"][0]["context_window"]["tool_schema_count"], 0)
        registry.assert_not_awaited()

    async def test_overflow_with_only_discovery_can_still_deliver_without_tools(self):
        existing_pack = ContextManager.pack

        def pack(manager, current, specs, *args, **kwargs):
            messages, metadata, fits = existing_pack(manager, current, specs, *args, **kwargs)
            return messages, metadata, fits and not specs

        only_route = [tool for tool in CATALOG if tool["original_name"] == ROUTE]
        with patch.object(ContextManager, "pack", pack), patch("backend.agent.runtime.load_runtime_registry", return_value={}):
            result, requests, registry, _ = await self.exercise([final("具体步行时间待核实。")], catalog=only_route)
        self.assertEqual(result["assistant_text"], "具体步行时间待核实。")
        self.assertEqual(len(requests), 1)
        self.assertFalse(offered(requests[0]))
        registry.assert_not_awaited()

    async def test_discovered_saved_trip_executes_without_a_task_goal(self):
        reply = "当前行程有一个地点。"
        result, requests, registry, _ = await self.exercise([
            tools(call("discover_capabilities", {"capability_ids": ["trip.saved"]}, "discover-trip")),
            tools(call(saved_trip.NAME, {}, "saved-trip")), final(reply), final(reply),
        ], catalog=[saved_trip.TOOL], registry_result={
            "status": "found", "trip_id": "test-trip", "revision": 1, "poi_ids": ["jiaxiu"],
        })
        self.assertEqual(result["assistant_text"], reply)
        self.assertNotIn(saved_trip.NAME, offered(requests[0]))
        self.assertIn(saved_trip.NAME, offered(requests[1]))
        registry.assert_awaited_once_with(saved_trip.NAME, {})
        trace = next(row for row in result["trace"]["tools"] if row["id"] == "saved-trip")
        self.assertEqual(trace["capability_id"], "trip.saved")
        self.assertNotIn("goal_capability_id", trace)

    async def test_premature_prose_is_not_replayed_or_validated_as_final(self):
        discarded = "这句话只能出现在工具决策阶段的错误输出中。"
        delivered = "具体步行安排可参考已经查到的路线。"
        result, requests, registry, _ = await self.exercise([
            tools(call("discover_capabilities", {"capability_ids": ["map.route"]}, "discover-route")),
            tools(call(ROUTE, ROUTE_ARGS, "route")), final(discarded), final(delivered),
        ])
        self.assertEqual(result["assistant_text"], delivered)
        self.assertNotIn(discarded, json.dumps(requests[-1].args[0], ensure_ascii=False))
        self.assertFalse(offered(requests[-1]))
        self.assertEqual(result["trace"]["answer_phase_transition"]["reason"], "decision_returned_text")
        registry.assert_awaited_once_with(ROUTE, ROUTE_ARGS)
