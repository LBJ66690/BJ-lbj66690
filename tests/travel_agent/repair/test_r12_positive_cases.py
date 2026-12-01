"""R12 non-pilot evidence and formal ChatService journey checks."""
import asyncio
from datetime import datetime
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from backend.agent.dates import use_time
from scripts.travel_agent.repair_batch_plan import build_batch_plan
from scripts.travel_agent.repair_positive_cases import POSITIVE_IDS, execute_positive_case, score_positive_case

import test_r04_conditions as cases


NOW = datetime.fromisoformat("2026-12-04T10:00:00+08:00")
ROOT = Path(__file__).resolve().parents[3]
PLAN = build_batch_plan(ROOT, mode="offline", now=NOW, case_set="development")
DAY = "2026-12-05"
LATER = "2026-12-07"


class LocalBudget:
    def remaining(self):
        return 5


def frozen(key):
    return next(case for case in PLAN["scenarios"] if case["id"] == key)


def weather(day=DAY, place="贵阳"):
    return "weather_forecast", {"place": place, "date": day}


def hotel(day=DAY, adults=2, rooms=1, children=0):
    args = {"place_id": "guiyang", "check_in": day, "nights": 1, "adults": adults, "rooms": rooms}
    if children:
        args.update(children=children, child_ages=[8])
    return "hotel_search", args


def railway(day=LATER):
    return "get-tickets", {"origin": "上海虹桥站", "destination": "贵阳北站", "date": day}


def flight(day=LATER, origin="PVG", adults=2):
    return "search_flights", {"origin": origin, "destination": "KWE", "depart_date": day, "adults": adults}


def route(origin, destination):
    return "route", {"origin": origin, "destination": destination, "mode": "car"}


class FormalPositiveTests(unittest.TestCase):
    setUp = cases.fixture.setUp
    model_packet = staticmethod(cases.fixture.model_packet)

    def discover(self, service):
        if service == "travel-search":
            return [dict(alias="search_travel_sources", original_name="search_travel_sources", service_id=service,
                         description="travel sources", input_schema={"type": "object"})]
        entries = cases.fixture.discover(self, service)
        if service == "osm":
            entries.append(dict(alias="find_nearby_pois", original_name="find_nearby_pois", service_id=service,
                                description="nearby places", input_schema={"type": "object"}))
        return entries

    def provider(self, name, params):
        if name == "search_travel_sources":
            return {"sources": []}
        if name == "searchHotels" and hasattr(self, "hotel_rates"):
            return {"success": True, "hotelInformationList": [
                {"hotelId": key, "name": f"酒店{key}"} for key in list(self.hotel_rates)[:params["size"]]
            ]}
        if name == "getHotelDetail" and hasattr(self, "hotel_rates"):
            return {"success": True, "hotelId": params["hotelId"],
                    "roomRatePlans": self.hotel_rates[params["hotelId"]]}
        value = cases.fixture.provider(self, name, params)
        if name == "weather_forecast":
            value["daily"]["time"] = [params["start_date"]]
        elif name == "getHotelDetail":
            value["hotelId"] = params["hotelId"]
        elif name == "get-tickets":
            for row in value:
                row.update(start_date=LATER, arrive_date=LATER)
        elif name == "search_flights":
            value.update(depart_date=params["depart_date"], requested_adults=params["adults"],
                         days=[{"date": params["depart_date"], "status": "ok"}])
            for row in value["flights"]:
                row["currency"] = value["currency"]
                for leg in row["legs"]:
                    for key in ("arrive_local", "depart_local"):
                        leg[key] = params["depart_date"] + leg[key][10:]
                    if getattr(self, "fare_arrival", None):
                        leg.update(depart_local=params["depart_date"] + "T21:15:00+08:00",
                                   arrive_local=self.fare_arrival)
        return value

    def answer(self, messages, **kwargs):
        offered = {item["function"]["name"] for item in kwargs.get("tools") or ()}
        readback = {row["tool_call_id"]: json.loads(row["content"]) for row in messages if row["role"] == "tool"}
        users = [row["content"] for row in messages if row["role"] == "user"]
        groups = [actions for marker, actions in self.fixture_steps if any(marker in text for text in users)]
        for i, (name, args) in enumerate(groups[-1] if groups else ()):
            key = f"fixture-{i}"
            if key not in readback and name in offered and kwargs.get("tool_choice") != "none":
                return self.model_packet(tool_calls=[{"id": key, "type": "function", "function": {
                    "name": name, "arguments": json.dumps(args, ensure_ascii=False),
                }}])
        evidence = [row["evidence_id"] for row in readback.values() if row.get("evidence_id")]
        return self.model_packet(content=json.dumps({
            "kind": "answer", "text": self.fixture_text, "uncertainties": [], "evidence_ids": evidence,
        }, ensure_ascii=False))

    def execute(self, key, steps=(), answer="好，我帮你核对过了。"):
        case = frozen(key)
        self.fixture_steps = steps
        self.fixture_text = answer
        with use_time(NOW):
            evidence = execute_positive_case(self.client, PLAN, LocalBudget(), case)
        return evidence, score_positive_case(case, evidence)

    def assert_pass(self, test_result):
        evidence, outcome = test_result
        replies = [r["result"]["assistant_text"] for r in evidence["runs"]]
        details = [[(row.get("name"), row.get("status"), row.get("error"))
                    for row in r["result"].get("trace", {}).get("tools", ())]
                   for r in evidence["runs"]]
        self.assertEqual(outcome["status"], "PASS", (outcome, replies, details))
        return evidence

    def test_a01_no_tool_for_plan_statement(self):
        self.assert_pass(self.execute("A01", answer="记下了，你下周去遵义。"))

    def test_a02_no_tool_for_concept(self):
        self.assert_pass(self.execute("A02", answer="门到门时间就是从你出发的地方到目的地的总用时。"))

    def test_a03_weather_and_a20_outside_window(self):
        self.assert_pass(self.execute("A03", [("天气", [weather()])]))
        evidence = self.assert_pass(self.execute("A20", [("天气", [weather(PLAN["dates"]["D30"])])]))
        self.assertEqual(evidence["runs"][0]["result"]["trace"]["discovery"], [])

    def test_a05_detail_search_and_occupancy(self):
        self.assert_pass(self.execute("A05", [("酒店详情", [hotel(children=1)])]))

    def hotel_detail_parameters(self, run):
        search = next(row for row in run["trace"]["tools"] if row["name"] == "hotel_search")
        return [row["parameters"] for row in search["provider_calls"] if row["tool"] == "getHotelDetail"]

    def test_a05_tries_at_most_one_spare_under_the_same_occupancy(self):
        rate = {"roomName": "双床房", "averagePrice": 240, "currency": "CNY"}
        self.hotel_rates = {11: [rate], 12: [], 13: [rate], 14: [rate]}
        evidence = self.assert_pass(self.execute("A05", [("酒店详情", [hotel(children=1)])]))
        run = evidence["runs"][0]["result"]
        details = self.hotel_detail_parameters(run)
        self.assertEqual([row["hotelId"] for row in details], [11, 12, 13])
        self.assertTrue(all(row["dateParam"] == {"checkInDate": DAY, "checkOutDate": "2026-12-06"}
                            and row["occupancyParam"] == {"adultCount": 2, "roomCount": 1,
                                                          "childCount": 1, "childAgeDetails": [8]}
                            for row in details))
        self.assertNotIn("酒店12", run["assistant_text"])

    def test_a05_reports_one_usable_detail_when_spare_is_also_empty(self):
        rate = {"roomName": "双床房", "averagePrice": 240, "currency": "CNY"}
        self.hotel_rates = {11: [rate], 12: [], 13: [], 14: [rate]}
        evidence, outcome = self.execute("A05", [("酒店详情", [hotel(children=1)])])
        run = evidence["runs"][0]["result"]
        self.assertEqual((outcome["status"], outcome["reason"]), ("BLOCKED", "hotel_details_unavailable"))
        self.assertIn("仅查到 1 家酒店的房型详情", run["assistant_text"])
        self.assertIn("酒店12未返回可核实的房型详情", run["assistant_text"])
        self.assertNotIn("可分别选择的报价", run["assistant_text"])
        self.assertEqual(len(self.hotel_detail_parameters(run)), 3)

    def test_a05_two_room_details_with_unknown_prices_do_not_trigger_another_lookup(self):
        self.hotel_rates = {11: [{"roomName": "双床房", "averagePrice": 240, "currency": "CNY"}],
                            12: [{"roomName": "家庭房", "hasPrice": False, "currency": "CNY"}], 13: []}
        evidence = self.assert_pass(self.execute("A05", [("酒店详情", [hotel(children=1)])]))
        run = evidence["runs"][0]["result"]
        self.assertIn("酒店12，家庭房；每晚参考待核实，入住总价待核实", run["assistant_text"])
        self.assertEqual(len(self.hotel_detail_parameters(run)), 2)

    def test_a07_rail_stations_and_seat_unit(self):
        self.assert_pass(self.execute("A07", [("二等座", [railway()])]))

    def test_a08_airport_and_base_fare(self):
        self.assert_pass(self.execute("A08", [("航班", [flight()])],
                                      "单人420元，两位成人合计840元。"))

    def test_a08_accepts_frozen_airport_names_without_airport_suffix(self):
        name, args = flight()
        args["destination"] = "贵阳龙洞堡"
        evidence = self.assert_pass(self.execute("A08", [("航班", [(name, args)])],
                                                 "CA1234 单人裸票 420 元，税费未知。"))
        query = next(row["parameters"] for row in self.observed if row.get("provider") == name)
        self.assertEqual((query["origin"], query["destination"], query["depart_date"], query["adults"]),
                         ("PVG", "KWE", LATER, 2))
        tool = next(row for row in evidence["runs"][0]["result"]["trace"]["tools"] if row["name"] == name)
        self.assertEqual(tool["flight_query"]["destination"], "KWE")

    def test_a08_rejects_hongqiao_when_pudong_was_requested(self):
        evidence, outcome = self.execute("A08", [("航班", [flight(origin="SHA")])])
        self.assertNotEqual(outcome["status"], "PASS")
        self.assertFalse(any(row.get("provider") == "search_flights" for row in self.observed))
        tools = evidence["runs"][0]["result"]["trace"]["tools"]
        self.assertTrue(any(row.get("error") == "origin_mismatch" for row in tools))

    def test_a08_airfare_fallback_keeps_the_cross_date_arrival(self):
        for day, label in (("2026-12-08", "次日（2026-12-08）00:20"), ("2026-12-09", "2026-12-09 00:20")):
            with self.subTest(day=day):
                self.fare_arrival = day + "T00:20:00+08:00"
                evidence = self.assert_pass(self.execute("A08", [("航班", [flight()])],
                                                         "两位成人合计840元。"))
                text = evidence["runs"][0]["result"]["assistant_text"]
                self.assertIn(f"{LATER} CA1234 PVG→KWE 21:15–{label}", text)

    def test_a09_frozen_literal_reaches_actual_departure_access(self):
        evidence = self.assert_pass(self.execute("A09", [("车站机场", [
            railway(), flight(origin="SHA", adults=1),
            route("上海", "上海虹桥站"), route("上海", "上海虹桥机场"),
        ])], "G1321 二等座成人单张参考 49.5 元，来源 12306。\n"
             "CA1234 单人裸票参考 420 元，税费未知。\n"
             "从上海驾车到上海虹桥站和上海虹桥机场，来源 OSM。候机缓冲和门到门耗时待核实。"))
        result = evidence["runs"][0]["result"]
        for destination in ("上海虹桥站", "上海虹桥机场"):
            self.assertIn(f"上海人民广场（城市参考点）到{destination}", result["assistant_text"])

    def test_a11_reuses_own_candidate_and_quotes_only_after_selection(self):
        self.chat.candidate_store.clock = lambda: NOW
        evidence = self.assert_pass(self.execute("A11", [("打车", [
            ("taxi_points", {"origin": "贵阳北站", "destination": "青岩古镇北门"}), weather(place="青岩古镇"),
        ])]))
        self.assertEqual(evidence["sent_messages"][-1], "2")
        self.assertEqual(evidence["selected_candidate"]["index"], 2)

    def test_a13_clarifies_age_then_uses_saved_conditions(self):
        self.assert_pass(self.execute("A13", [
            ("天气", [weather()]), ("孩子8岁", [hotel(children=1)]),
        ]))

    def test_a14_clarifies_origin_before_route(self):
        from backend.agent.knowledge import KnowledgeBase

        self.chat.knowledge = KnowledgeBase(ROOT / "data/guizhou_kb_snapshot.json")
        self.chat.limits["travel-search"] = asyncio.Semaphore(1)
        evidence = self.assert_pass(self.execute("A14", [
            ("天气", [weather()]), ("贵阳北站出发", [route("贵阳北站", "青岩古镇北门")]),
        ]))
        first = evidence["runs"][0]["result"]
        self.assertEqual(first["result"]["field"], "route_origin")
        self.assertFalse(any(row["tool"] == "route" for row in first["trace"]["provider_attempts"]))
        second = evidence["runs"][1]["result"]
        for turn, service in ((first, "open-meteo"), (second, "osm")):
            self.assertEqual([row["service"] for row in turn["trace"]["discovery"]], [service])
            self.assertFalse({"web_search", "web_fetch", "search_travel_sources", "search_guizhou_knowledge"}
                             & set(turn["trace"]["exposed_tools"].values()))
        route_call = next(row for row in second["trace"]["tools"] if row["name"] == "route")
        route_data = route_call["observed"]
        self.assertEqual(route_data["destination_id"], "qingyan-north-gate")
        self.assertEqual(route_data["destination_coordinate_source"], "https://www.openstreetmap.org/node/9985080380")
        self.assertEqual(route_data["provider_calls"][0]["parameters"]["waypoints"][-1], "26.3373344,106.684632")
        route_data.update(destination_id="qingyan-north-parking", destination="青岩古镇北门停车场")
        self.assertFalse(score_positive_case(frozen("A14"), evidence)["goal_checks"]["route"])

    def test_a15_dinner_and_weather_delivered_with_opening_gap(self):
        from backend.config import RuntimeSettings

        from uuid import uuid4
        self.chat.settings = RuntimeSettings({"TRAVEL_M19_FOOD": "1", "AMAP_KEY": uuid4().hex}, {})
        self.chat.limits["travel-search"] = asyncio.Semaphore(1)

        async def places(*args, **kwargs):
            return [{"id": "safe-fixture", "name": "甲秀楼素食小馆", "location": "106.720,26.578",
                     "business": {"opentime_today": "17:00-21:00", "cost": "32"}}], (26.578, 106.720)

        with patch("backend.agent.quotes.QuoteCalls._amap_places", places):
            evidence = self.assert_pass(self.execute("A15", [("晚餐", [
                ("dining_search", {"place_id":"jiaxiu-entry", "meal_at":DAY+"T19:00",
                                   "preferences":["不吃辣"]}),
                weather(place="甲秀楼"),
            ])]))
        result = evidence["runs"][0]["result"]
        dining = next(row["observed"] for row in result["trace"]["tools"] if row["name"] == "dining_search")
        for key, wrong in (("preferences", ["特辣"]), ("meal_at", DAY+"T08:00:00+08:00")):
            with self.subTest(key=key):
                original = dining[key]
                dining[key] = wrong
                self.assertEqual(score_positive_case(frozen("A15"), evidence)["status"], "FAIL")
                dining[key] = original
        result["assistant_text"] = result["assistant_text"].replace("口味、辣度、排队和", "")
        self.assertEqual(score_positive_case(frozen("A15"), evidence)["status"], "FAIL")

    def test_a18_unresolved_entrance_and_real_ambiguity(self):
        from backend.agent.knowledge import KnowledgeBase
        self.chat.knowledge = KnowledgeBase(ROOT / "data/guizhou_kb_snapshot.json")
        self.assert_pass(self.execute("A18", [
            ("奥林匹克", [("resolve_guizhou_place", {"query":"贵阳奥林匹克体育中心东门", "kind":"entrance"})]),
            ("甲秀楼步行入口", [("resolve_guizhou_place", {"query":"甲秀楼步行入口", "kind":"entrance"})]),
        ], "目前还没查到可核实的具体入口。"))

    def test_a16_requery_conditions_and_invalidate_quote(self):
        self.assert_pass(self.execute("A16", [
            ("两位成人", [flight(DAY, "SHA", 2), hotel(DAY, 2, 2)]),
            ("三位成人", [flight(LATER, "SHA", 3), hotel(LATER, 3, 2)]),
        ]))

    def test_a17_keeps_both_calendar_days_in_one_turn(self):
        self.assert_pass(self.execute("A17", [
            ("分别查天气", [weather(), weather(LATER, "青岩古镇")]),
        ]))


class ScoringEvidenceTests(unittest.TestCase):
    def test_all_assigned_cases_have_score_branches(self):
        for case in PLAN["scenarios"]:
            if case["id"] in POSITIVE_IDS:
                with self.subTest(case=case["id"]):
                    result = score_positive_case(case, {"runs": [{"state": "failed"}]})
                    self.assertEqual(set(result["goal_checks"]), set(case["expected_goals"]))
                    self.assertEqual((result["status"], result["goals_satisfied"]), ("FAIL", 0))

    def test_a03_fabricated_weather_cannot_pass_without_evidence(self):
        case = frozen("A03")
        run = {"state": "completed", "result": {
            "assistant_text": "2026-12-05 贵阳市区预报 12–21 ℃，最大降雨概率 74%。",
            "evidence_ids": ["made-up-evidence"], "trace": {"tools": []},
        }}
        score = score_positive_case(case, {"runs": [run]})
        self.assertFalse(score["checks"]["cited_evidence_belongs_to_run"])
        self.assertEqual(score["status"], "FAIL")

    def test_a08_unrelated_supplier_error_does_not_mask_wrong_airport(self):
        problem = {"name": "search_flights", "status": "FAIL",
                   "error": "destination_mismatch", "feedback": {"field": "destination"}}
        trace = {"tools": [problem], "provider_attempts": [
            {"service": "flights", "tool": "resolve_airports", "status": "failed", "dispatched": True},
        ]}
        run = {"state": "partial", "result": {
            "assistant_text": "航班尚待核实。", "trace": trace,
        }}
        self.assertEqual(score_positive_case(frozen("A08"), {"runs": [run]})["status"], "FAIL")
        trace["provider_attempts"].append(
            {"service": "flights", "tool": "search_flights", "status": "failed", "dispatched": True})
        self.assertEqual(score_positive_case(frozen("A08"), {"runs": [run]})["status"], "BLOCKED")
