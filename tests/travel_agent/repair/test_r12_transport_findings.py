"""A12 formal discovery and scoring against the travel transport observations."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from backend.agent.dates import use_time
from scripts.travel_agent.repair_batch_plan import build_batch_plan
from scripts.travel_agent.repair_live_eval import score_trial

import test_r04_conditions as cases


def a12():
    now = datetime.fromisoformat("2026-12-01T12:00:00+08:00")
    plan = build_batch_plan(Path.cwd(), mode="business_live", now=now, case_set="smoke")
    return now, next(row for row in plan["scenarios"] if row["id"] == "A12")


class RailwayIntent(unittest.TestCase):
    setUp = cases.fixture.setUp
    discover = cases.fixture.discover
    provider = cases.fixture.provider
    ask = cases.fixture.ask
    model_packet = staticmethod(cases.fixture.model_packet)

    def answer(self, messages, **kwargs):
        self.first_prompt = getattr(self, "first_prompt", messages[0]["content"])
        readbacks = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
        if len(readbacks) < len(getattr(self, "calls", ())):
            index = len(readbacks)
            name, arguments = self.calls[index]
            offered = {item["function"]["name"] for item in kwargs.get("tools") or ()}
            if name in offered:
                return self.model_packet(tool_calls=[{
                    "id": f"fixture-{index}", "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }])
        return cases.fixture.answer(self, messages, **kwargs)

    def test_a12_frozen_wording_routes_to_real_comparison_entry(self):
        now, case = a12()
        origin = case["preconditions"]["route_origin"]
        with use_time(now):
            run = self.ask(case["steps"][0]["text"],
                           form_patch={"form_version": 0, "changes": {"origin": origin["label"]}})
        discovered = {args.args[0] for args in self.chat.registry.discover.await_args_list}
        self.assertIn("12306", discovered)
        self.assertTrue({"flights", "osm", "open-meteo"} <= discovered, discovered)
        self.assertIn("铁路首段 route 使用 origin=上海、destination=上海虹桥站、mode=car", self.first_prompt)
        self.assertEqual(run["result"]["trace"]["dispatch_budget"]["profile"], "dependent")

    def test_a12_reports_all_six_goals_from_formal_injected_observations(self):
        now, case = a12()
        origin = case["preconditions"]["route_origin"]
        day = "2026-12-04"
        link = "https://fgw.guizhou.gov.cn/fixture/opening.html"
        self.calls = (
            ("get-tickets", {"origin": "上海", "destination": "贵阳", "date": day}),
            ("search_flights", {"origin": "SHA", "destination": "KWE", "depart_date": day, "adults": 2}),
            ("route", {"origin": "上海", "destination": "上海虹桥站", "mode": "car"}),
            ("route", {"origin": "上海", "destination": "上海虹桥机场", "mode": "car"}),
            ("weather_forecast", {"place": "贵阳", "date": day}),
            ("verify_travel_notice", {"subject": "黄果树", "claim_type": "opening", "target_date": day}),
        )

        def provider(name, args):
            result = self.provider(name, args)
            if name == "get-tickets":
                for train in result:
                    train.update(start_date=day, arrive_date=day)
            elif name == "weather_forecast":
                result["daily"]["time"] = [day]
            elif name == "search_flights":
                result.update(depart_date=day, adults=2, dates_not_searched=[],
                              days=[{"date": day, "status": "ok"}])
                for option in result["flights"]:
                    option["currency"] = result["currency"]
                    for leg in option["legs"]:
                        for field in ("depart_local", "arrive_local"):
                            leg[field] = day + leg[field][10:]
            return result

        async def notice(*args, **kwargs):
            return TransportScoring.observations()[1]["runs"][0]["result"]["trace"]["tools"][1]["observed"]

        self.chat.registry.call.side_effect = provider
        with use_time(now), patch("backend.agent.notice_verification.NoticeVerifier.verify", notice), \
                patch("backend.agent.runtime.safe_reply", return_value=f"黄果树开放公告来源 {link}。"):
            run = self.ask(case["steps"][0]["text"],
                           form_patch={"form_version": 0, "changes": {"origin": origin["label"]}})
        outcome = score_trial(case, {"runs": [run]})
        summary = [(row.get("name"), row.get("status"), row.get("error"))
                   for row in run["result"]["trace"]["tools"]]
        self.assertEqual(outcome["status"], "PASS", (outcome, summary, run["result"]["assistant_text"]))


class TransportScoring(unittest.TestCase):
    @staticmethod
    def observations():
        _, case = a12()
        day = "2026-12-04"
        link = "https://fgw.guizhou.gov.cn/fixture/opening.html"
        transport_rows = [
            ("weather_forecast", {"location": "贵阳市区", "date": day, "coverage": "甲秀楼附近参考点预报网格",
                                  "temperature_c": [10, 19], "rain_probability_pct": 70}),
            ("verify_travel_notice", {
                "claim": {"status": "confirmed", "subject_id": "huangguoshu", "claim_type": "opening",
                          "target_date": day, "evidence_ids": ["fixture-original"]},
                "evidence": [{"excerpt": "公告", "source_url": link, "evidence_id": "fixture-original",
                              "source_kind": "official", "data_mode": "live", "freshness": "current"}],
            }),
            ("get-tickets", {"date": day, "origin": "上海虹桥站", "destination": "贵阳北站",
                             "adults": 2, "trains": [{"number": "G1321"}]}),
            ("search_flights", {"date": day, "origin": "SHA", "destination": "KWE", "adults": 2,
                                "tax_status": "unknown", "options": [{"number": "CA1234",
                                "legs": [{"from_id": "SHA", "to_id": "KWE"}]}]}),
            ("route", {"mode": "car", "origin": "上海", "origin_id": "shanghai",
                       "destination": "上海虹桥站", "destination_id": "shanghai-hongqiao"}),
            ("route", {"mode": "car", "origin": "上海", "origin_id": "shanghai",
                       "destination": "上海虹桥机场", "destination_id": "sha"}),
        ]
        tools = [{"name": name, "id": f"call-{index}", "status": "PASS", "observed": value,
                  "observation_evidence_id": f"evidence-{index}"}
                 for index, (name, value) in enumerate(transport_rows)]
        ids = [row["observation_evidence_id"] for row in tools]
        text = (f"{day} 贵阳市区预报 10–19 ℃，最大降雨概率 70%。来源 Open-Meteo。\n"
                f"黄果树开放公告来源 {link}。\n铁路 G1321，航班 CA1234 税费未知。"
                "到上海虹桥站和上海虹桥机场的驾车估时已查。门到门费用和耗时待核实。")
        result = {"assistant_text": text, "evidence_ids": ids,
                  "trace": {"tools": tools, "observations": [{"evidence_id": item} for item in ids],
                            "model": [{"finish_reason": "stop", "readback_ids": [row["id"] for row in tools]}]}}
        return case, {"runs": [{"state": "completed", "result": result}]}

    def test_a12_accepts_configured_shanghai_airport_and_matching_access(self):
        case, evidence = self.observations()
        outcome = score_trial(case, evidence)
        self.assertEqual(outcome["status"], "PASS", outcome)

    def test_a12_does_not_count_access_to_an_airport_missing_from_flight(self):
        case, evidence = deepcopy(self.observations())
        route = evidence["runs"][0]["result"]["trace"]["tools"][-1]["observed"]
        route.update(destination="上海浦东机场", destination_id="pvg")
        result = evidence["runs"][0]["result"]
        result["assistant_text"] = result["assistant_text"].replace("上海虹桥机场", "上海浦东机场")
        outcome = score_trial(case, evidence)
        self.assertFalse(outcome["goal_checks"]["airport_access"], outcome)
        self.assertEqual(outcome["status"], "FAIL", outcome)
