import asyncio
import json
from time import monotonic
from types import SimpleNamespace
import unittest

from backend.agent.knowledge import NAME as KB_NAME, TOOL as KB_TOOL
from backend.agent.runtime import run_agent
from backend.agent.task_state import TaskState
from backend.agent.transport import adapt_catalog
from backend.dispatch_budget import DispatchBudget
from backend.tools.capabilities import DISCOVER
from backend.tools.registry import MCPRegistryError, PROVIDER_TRACE
from tests.travel_agent.repair.test_r02_loop import call, message


WEATHER = "weather_forecast"
DATE = "2026-12-05"
ROUTE = "route"
CATALOG = [KB_TOOL, *adapt_catalog([
    {"alias": WEATHER, "original_name": WEATHER, "service_id": "open-meteo", "input_schema": {"type": "object"}},
    {"alias": ROUTE, "original_name": ROUTE, "service_id": "osm", "input_schema": {"type": "object"}},
])]
GOALS = [
    {"capability_id": "weather.forecast", "depends_on": []},
    {"capability_id": "knowledge.search", "depends_on": []},
]
ARGS = {WEATHER: {"place": "甲秀楼", "date": DATE}, KB_NAME: {"query": "甲秀楼 游客游览经验"}}
RESULTS = {
    WEATHER: {"location": "甲秀楼", "date": DATE, "temperature_c": [8, 16], "rain_probability_pct": 73,
              "source_url": "https://open-meteo.com/"},
    KB_NAME: {"hits": [{"title": "游客游记", "source_url": "https://example.org/note", "excerpt": "留意步行安排"}]},
}


class IndependentBatch(unittest.IsolatedAsyncioTestCase):
    async def run_batch(self, registry, *, goals=GOALS, budget=None, emit=None, reads=None, weather_check=None):
        task = TaskState("chat", "run", 1, ())
        task.bind_scope(1, "m1")
        requests = []
        discover_route = any(goal["capability_id"] == "map.route" for goal in goals)
        setup_calls = [call("plan", "register_goals", raw=json.dumps({"goals": goals}))]
        if discover_route:
            setup_calls.append(call("discover-route", DISCOVER, raw=json.dumps({"capability_ids": ["map.route"]})))

        async def model(messages, **options):
            read = [(row["tool_call_id"], json.loads(row["content"]))
                    for row in messages if row["role"] == "tool"]
            requests.append(read)
            offered = {item["function"]["name"] for item in options.get("tools") or ()}
            if not read:
                if discover_route:
                    self.assertNotIn(ROUTE, offered)
                    self.assertIn(DISCOVER, offered)
                return message(*setup_calls)
            if len(read) == len(setup_calls):
                if discover_route:
                    self.assertIn(ROUTE, offered)
                calls = reads if reads is not None else [(name, name, args) for name, args in ARGS.items()]
                return message(*(call(identifier, name, raw=json.dumps(args)) for identifier, name, args in calls))
            final = {"kind": "answer", "text": "可以留时间慢慢走。", "uncertainties": [],
                     "evidence_ids": [row["evidence_id"] for _, row in read if row.get("evidence_id")]}
            return message(text=json.dumps(final))

        client = SimpleNamespace(call=registry)
        if weather_check is not None:
            class CheckedClient:
                def check_weather_input(self, args):
                    weather_check(args)

                async def call(self, name, args):
                    return await registry(name, args)

            client = CheckedClient()
        result = await run_agent("分别查甲秀楼的天气和游客游览经验。", SimpleNamespace(turn=model),
                                 client, CATALOG, run_id="run", free_chat=True,
                                 task_state=task, budget=budget, emit=emit)
        return result, requests

    async def test_independent_reads_overlap_and_are_committed_in_native_order(self):
        entered = {name: asyncio.Event() for name in ARGS}
        release_weather = asyncio.Event()
        events = []

        async def registry(name, arguments):
            self.assertEqual(arguments, ARGS[name])
            entered[name].set()
            if name == KB_NAME:
                await asyncio.wait_for(entered[WEATHER].wait(), 1)
            else:
                await asyncio.wait_for(release_weather.wait(), 1)
            PROVIDER_TRACE.get().append({"tool": name, "status": "returned"})
            return RESULTS[name]

        async def emit(kind, payload):
            if kind == "tool.finished" and payload.get("status") == "returned" and payload.get("id") in ARGS:
                events.append(payload["id"])
                if payload["id"] == KB_NAME:
                    release_weather.set()

        budget = DispatchBudget(deadline=monotonic() + 4, max_external_requests=0, max_logical_tool_calls=2)
        provider = []
        token = PROVIDER_TRACE.set(provider)
        try:
            result, requests = await self.run_batch(registry, budget=budget, emit=emit)
        finally:
            PROVIDER_TRACE.reset(token)
        self.assertEqual(events, [KB_NAME, WEATHER])
        self.assertEqual([name for name, _ in requests[-1]], ["plan", WEATHER, KB_NAME])
        self.assertEqual([row["id"] for row in result["trace"]["tools"]], ["plan", WEATHER, KB_NAME])
        self.assertEqual([row["tool"] for row in provider], [WEATHER, KB_NAME])
        self.assertEqual(budget.summary()["logical_tool_calls"], 2)

    async def test_three_read_only_adapters_can_overlap(self):
        entered = set()
        all_entered = asyncio.Event()
        route_args = {"origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "walk"}
        outcomes = {**RESULTS, ROUTE: {"origin": "贵阳北站", "destination": "甲秀楼", "mode": "walk",
                                      "distance_m": 8000, "duration_s": 7200}}

        async def registry(name, arguments):
            entered.add(name)
            if len(entered) == 3:
                all_entered.set()
            await asyncio.wait_for(all_entered.wait(), 1)
            return outcomes[name]

        goals = [*GOALS, {"capability_id": "map.route", "depends_on": []}]
        reads = [(name, name, args) for name, args in {**ARGS, ROUTE: route_args}.items()]
        result, requests = await self.run_batch(registry, goals=goals, reads=reads)
        self.assertEqual(result["trace"]["parallel_reads"], [[WEATHER, KB_NAME, ROUTE]])
        self.assertEqual([name for name, _ in requests[-1]], ["plan", "discover-route", WEATHER, KB_NAME, ROUTE])
        self.assertEqual(len({row["observation_id"] for _, row in requests[-1][2:]}), 3)

    async def test_same_provider_reads_stay_serial(self):
        active = 0
        peak = 0
        dispatched = []

        async def registry(name, arguments):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            dispatched.append(arguments["date"])
            await asyncio.sleep(0)
            active -= 1
            return {**RESULTS[name], "date": arguments["date"]}

        reads = [("one", WEATHER, ARGS[WEATHER]), ("two", WEATHER, {**ARGS[WEATHER], "date": "2026-12-06"})]
        result, requests = await self.run_batch(registry, reads=reads)
        self.assertNotIn("parallel_reads", result["trace"])
        self.assertEqual((peak, dispatched), (1, [DATE, "2026-12-06"]))
        self.assertEqual([name for name, _ in requests[-1]], ["plan", "one", "two"])

    async def test_weather_adapter_precheck_disables_parallelism_on_unbound_input(self):
        checked = []

        def weather_check(arguments):
            checked.append(arguments)
            raise MCPRegistryError("unverified_target_date")

        async def registry(name, _):
            if name == WEATHER:
                raise MCPRegistryError("unverified_target_date")
            return RESULTS[name]

        result, requests = await self.run_batch(registry, weather_check=weather_check)
        self.assertEqual(checked, [ARGS[WEATHER]])
        self.assertNotIn("parallel_reads", result["trace"])
        self.assertEqual(dict(requests[-1])[WEATHER]["code"], "unverified_target_date")

    async def test_dependency_waits_for_readback_even_in_same_batch(self):
        calls = []

        async def registry(name, _):
            calls.append(name)
            return RESULTS[name]

        goals = [GOALS[0], {**GOALS[1], "depends_on": ["weather.forecast"]}]
        result, requests = await self.run_batch(registry, goals=goals)
        self.assertEqual(calls, [WEATHER])
        self.assertEqual(dict(requests[-1])[KB_NAME]["code"], "invalid_call_alias")
        self.assertNotIn("parallel_reads", result["trace"])

    async def test_tool_failure_does_not_lose_independent_success(self):
        async def registry(name, _):
            if name == WEATHER:
                raise MCPRegistryError("timeout")
            return RESULTS[name]

        result, requests = await self.run_batch(registry)
        receipts = dict(requests[-1])
        self.assertEqual(receipts[WEATHER]["code"], "timeout")
        self.assertEqual(receipts[KB_NAME]["evidence_id"], "run-e1")
        self.assertEqual(result["state"], "partial")

    async def test_cancel_closes_both_in_flight_reads(self):
        entered = {name: asyncio.Event() for name in ARGS}
        closed = []

        async def registry(name, _):
            entered[name].set()
            try:
                await asyncio.Event().wait()
            finally:
                closed.append(name)

        task = asyncio.create_task(self.run_batch(registry))
        try:
            await asyncio.wait_for(asyncio.gather(*(event.wait() for event in entered.values())), 2)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertCountEqual(closed, ARGS)
