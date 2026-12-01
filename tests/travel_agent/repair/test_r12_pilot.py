"""Checks for the opt-in real evaluation before any application starts."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.travel_agent import run_repair_gate as gate


class PilotGate(unittest.TestCase):
    def run_without_budget(self, case_set):
        with TemporaryDirectory() as directory:
            out = Path(directory)
            code = gate.main(["--gate", "R12", "--mode", "business_live", "--case-set", case_set,
                              "--out", str(out)])
            self.assertEqual(code, 2)
            item, = out.glob("*/summary.json")
            return json.loads(item.read_bytes())

    def test_missing_live_budget_keeps_all_trials_in_denominator(self):
        result = self.run_without_budget("all")
        self.assertEqual((result["planned"], result["executed"], result["blocked"]), (42, 0, 42))
        self.assertEqual(result["model_http_requests"], 0)
        self.assertEqual(result["external_business_requests"], 0)
        self.assertGreater(result["expected_goal_count"], 42)
        self.assertEqual(result["goals_satisfied"], 0)
        self.assertEqual(len(result["results"]), 42)
        self.assertTrue(all(row["status"] == "BLOCKED" for row in result["results"]))

    def test_missing_pilot_budget_preserves_five_ordered_trials(self):
        result = self.run_without_budget("smoke")
        self.assertEqual((result["planned"], result["executed"], result["blocked"]), (5, 0, 5))
        self.assertEqual([row["id"] for row in result["results"]], ["A04", "A06", "A10", "A12", "A23"])

    def test_failure_leaves_every_unattempted_trial_visible(self):
        from scripts.travel_agent.repair_live_eval import run_pilot

        plan = {"scenarios": [
            {"id": case, "scenario_id": case + "-1", "expected_goals": ["weather"]}
            for case in ("A04", "A06", "A10", "A12", "A23")
        ], "planned": 5, "expected_goal_count": 5}
        with patch("scripts.travel_agent.repair_live_eval.score_trial",
                   side_effect=[{"status": "PASS", "goals_satisfied": 1},
                                {"status": "FAIL", "goals_satisfied": 0}]) as score:
            result = run_pilot(plan, lambda case: {"trace": case["id"]})
        self.assertEqual(score.call_count, 2)
        self.assertEqual((result["executed"], result["passed"], result["failed"], result["skipped"]), (2, 1, 1, 3))
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["expected_goal_count"], 5)
        self.assertEqual(result["goals_satisfied"], 1)

    def test_hotel_price_matches_evidence(self):
        from scripts.travel_agent.repair_live_eval import _hotel_delivery
        row = {"observed":{"check_in":"2026-12-02","adults":1,"rooms":1,"nights":1,
                           "candidates":[{"label":"贵阳酒店","nightly_reference_fen":24000,"currency":"CNY"}]}}
        text = "贵阳酒店；每晚参考 240 元，入住总价待核实。\n库存待确认，未订房。"
        self.assertTrue(_hotel_delivery(row,"2026-12-02",text))
        self.assertFalse(_hotel_delivery(row,"2026-12-02",text.replace("240","9999")))

    def test_weather_value_matches_evidence(self):
        from scripts.travel_agent.repair_live_eval import _weather_delivery
        row = {"observed":{"location":"贵阳市区","date":"2026-12-02","coverage":"甲秀楼参考点",
                           "temperature_c":[12.4,21],"rain_probability_pct":74}}
        text = "2026-12-02 贵阳市区预报 12.4–21 ℃，最大降雨概率 74%。来源 Open-Meteo。"
        self.assertTrue(_weather_delivery(row,"2026-12-02",text))
        self.assertFalse(_weather_delivery(row,"2026-12-02",text.replace("74%","7%")))

    def test_resume_keeps_prior_pass_and_starts_at_failed_case(self):
        from scripts.travel_agent.repair_live_eval import run_pilot
        rows = [{"id": case, "scenario_id": case + "-1", "expected_goals": ["weather"]}
                for case in ("A04", "A06")]
        plan = {"scenarios":rows, "planned":2, "expected_goal_count":2}
        previous = [{"scenario_id":"A04-1","status":"PASS","goals_satisfied":1,"carried_from":"before"}]
        seen = []
        with patch("scripts.travel_agent.repair_live_eval.score_trial",
                   return_value={"status":"PASS","goals_satisfied":1}):
            result = run_pilot(plan, lambda case: seen.append(case["id"]) or {}, previous=previous)
        self.assertEqual(seen, ["A06"])
        self.assertEqual((result["passed"],result["executed"],result["reused_passes"]), (2,1,1))
        self.assertEqual(result["results"][0]["carried_from"],"before")

    def test_weather_fault_uses_registry_retry_without_connecting_to_provider(self):
        import asyncio
        from time import monotonic
        from backend.agent_service import ChatService
        from backend.tools.registry import MCPRegistry, MCPRegistryError
        from scripts.travel_agent.repair_live_eval import _weather_injection

        async def run(branch):
            service = "open-meteo"
            api = MCPRegistry({}, {service: {"weather_forecast"}})
            chat = ChatService(None, Path.cwd())
            chat.registry = api
            chat.limits = {service: asyncio.Semaphore(1)}
            alias = api._alias(service, "weather_forecast")
            signature = ("null", ("weather_forecast",))
            registered = object()
            api._by_alias[alias] = registered
            api._by_service[service] = {alias: registered}
            original = (signature, monotonic() + 60, [{"original_name": "stale"}])
            chat.catalog_cache[service] = original
            outcomes = []
            target = "2026-12-02"
            with patch.object(api, "_operate") as operation, _weather_injection(Path.cwd(), chat, target, branch, outcomes):
                tool, = await chat.catalog({service})
                self.assertEqual(tool["original_name"], "weather_forecast")
                self.assertEqual(chat.discovery_status[service]["status"], "discovered")
                args = {"start_date": target, "end_date": target, "timezone": "Asia/Shanghai"}
                if branch == "transient_timeout":
                    self.assertEqual((await api.call(tool["alias"],args))["daily"]["time"], [target])
                    self.assertEqual(outcomes, ["timeout", "returned"])
                else:
                    with self.assertRaises(MCPRegistryError) as raised:
                        await api.call(tool["alias"],args)
                    self.assertEqual(raised.exception.code, "timeout")
                    self.assertEqual(outcomes, ["timeout", "timeout"])
                operation.assert_not_called()
            self.assertIs(chat.catalog_cache[service], original)
            self.assertNotIn(service, chat.discovery_status)
            self.assertIs(api._by_alias[alias], registered)
            self.assertIs(api._by_service[service][alias], registered)

        for branch in ("transient_timeout","persistent_timeout"):
            with self.subTest(branch=branch):
                asyncio.run(run(branch))
