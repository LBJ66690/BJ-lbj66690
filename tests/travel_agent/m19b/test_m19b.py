import asyncio
from datetime import datetime
import json
from pathlib import Path
import unittest

from backend.agent.quotes import QuoteCalls, build_quote_tools, quote_services
from backend.agent.runtime import quote_answer_guard, with_quote_source
from backend.tools.registry import MCPRegistryError
from travel_candidate_context import ToolContextStore
from travel_fares import FARE_POLICY, check

DAY = "2026-12-01"
QUESTION = f"{DAY}从贵阳北站到青岩古镇北门，4 个成人，帮我看打车价格。"
HOTEL_QUESTION = "2026-12-01到2026-12-04，2 成人 1 个 8 岁儿童，在贵阳找安静、方便去甲秀楼的酒店，住宿总预算 1500 元。"
FARE_QUESTION = "2 成人、1 个 8 岁儿童、1 位 68 岁老人，2026-12-02 去黄果树，门票和景交一共多少？"

CATALOG = [
    {"service_id": "amap-taxi", "original_name": "get_taxi_service", "alias": "taxi"},
    {"service_id": "rollinggo", "original_name": "searchHotels", "alias": "hotel-search"},
    {"service_id": "rollinggo", "original_name": "getHotelDetail", "alias": "hotel-detail"},
    {"service_id": "osm", "original_name": "route", "alias": "osm-route"},
    {"service_id": "osm", "original_name": "find_nearby_pois", "alias": "osm-near"},
    {"service_id": "travel-search", "original_name": "search_travel_sources", "alias": "web"},
]

POINTS = {"entities": [{
    "cardScene": "amap_car_point", "cardSubScene": "start_point", "businessData": "opaque-token",
    "modelInput": {"points": [{"name": "贵阳北站东广场网约车候车区"}, {"name": "贵阳北站西广场"}]},
}]}
PLAN = {"entities": [{
    "cardScene": "amap_car_plan",
    "modelInput": {"transportTypeInfoList": [
        {"transportTypeName": "经济", "minPrice": "58.4", "maxPrice": "100"},
        {"transportTypeName": "商务", "minPrice": "150", "maxPrice": "200"},
    ]},
}]}
HOTEL_SEARCH = {"success": True, "hotelInformationList": [{
    "hotelId": 1430738, "name": "测试酒店（甲秀楼店）", "address": "贵阳市南明区",
    "coordinates": {"system": "WGS84", "latitude": 26.57, "longitude": 106.71},
    "price": {"hasPrice": True, "lowestPrice": 240, "currency": "CNY"},
}]}
HOTEL_DETAIL = {"success": True, "hotelId": 1430738, "roomRatePlans": [{
    "roomName": "景致大床房", "averagePrice": 240, "totalPrice": None, "currency": "CNY",
    "cancelPolicy": "免费取消", "isOnRequest": False,
}]}
HOTEL_DETAIL_TOTAL = {"success": True, "hotelId": 1430738, "roomRatePlans": [{
    "roomName": "景致大床房", "averagePrice": 240, "totalPrice": 720, "currency": "CNY",
    "cancelPolicy": "免费取消", "isOnRequest": False,
}]}
ROUTE = {"profile": "car", "distance_m": 4200, "duration_s": 600}


class FakeRegistry:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def call(self, alias, arguments):
        self.calls.append((alias, arguments))
        value = self.responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


def quote_calls(responses, question=QUESTION):
    clock = lambda: datetime.fromisoformat("2026-11-29T12:00:00+08:00")
    store = ToolContextStore(clock)
    registry = FakeRegistry(responses)
    calls = QuoteCalls(registry, CATALOG, owner="owner-a", conversation="conv-a", store=store, clock=clock)
    calls.bind_question(question)
    return calls, registry, store


def run(action):
    return asyncio.run(action)


class Module19B(unittest.TestCase):
    def test_group_estimate_from_single_traveler_base_fare(self):
        tools = [{"status": "PASS", "observed": {"price_scope": "per_traveler_base_fare"}}]
        self.assertEqual(quote_answer_guard("2位成人按基础票价2倍估算为¥620。", tools, ""),
                         "unverified_flight_total")
        self.assertIsNone(quote_answer_guard("9C8885 单人裸票310元，多人总价待核实。", tools, ""))

    def test_policy_file_matches_contract_and_real_arithmetic(self):
        document = json.loads((Path(__file__).resolve().parents[3] / "data/fare_policy_guizhou_v1.json")
                              .read_text(encoding="utf-8"))
        check(FARE_POLICY, document["policy"])
        calls, _, _ = quote_calls([])
        result = run(calls.family_fare({
            "park_id": "huangguoshu", "date": "2026-12-02", "adults": 2,
            "child_ages": [8], "older_ages": [68],
        }))
        self.assertEqual(result["season"], {"id": "offpeak", "label": "淡季", "adult_fen": 15000})
        self.assertEqual(result["totals"]["total_fen"], 65000)
        self.assertEqual(result["lines"][1]["price_status"], "known")
        self.assertEqual(result["lines"][2]["price_status"], "free_by_policy")
        self.assertEqual(result["alternatives"][0]["total_fen"], 50000)
        self.assertEqual(result["missing_fields"], [])
        student = run(quote_calls([])[0].family_fare({
            "park_id": "huangguoshu", "date": "2026-12-02", "adults": 2,
            "child_ages": [8], "children_students": [True], "older_ages": [68],
        }))
        self.assertEqual(student["totals"]["total_fen"], 50000)
        self.assertEqual(student["lines"][1]["price_status"], "free_by_policy")

    def test_peak_season_and_missing_child_proof_stay_explicit(self):
        calls, _, _ = quote_calls([])
        result = run(calls.family_fare({
            "park_id": "huangguoshu", "date": "2026-07-02", "adults": 1,
            "child_ages": [8], "children_students": [False], "older_ages": [60],
        }))
        self.assertEqual(result["season"]["id"], "peak")
        self.assertEqual(result["totals"]["total_fen"], 63000)
        statuses = {line["item_id"]: line["price_status"] for line in result["lines"]}
        self.assertEqual(statuses["child-1"], "known")
        self.assertEqual(statuses["older-1"], "known")
        self.assertTrue(any("无学生证明" in text for text in result["conditions"]))

    def test_taxi_points_and_quote_keep_vehicle_scope(self):
        clock = lambda: datetime.fromisoformat("2026-11-29T12:00:00+08:00")
        store = ToolContextStore(clock)
        state = {}
        first = QuoteCalls(FakeRegistry([POINTS]), CATALOG, owner="owner-a", conversation="conv-a",
                           store=store, clock=clock, state=state)
        first.bind_question(QUESTION)
        departure = "2026-11-30T20:00:00+08:00"
        points = run(first.taxi_points({"origin": "贵阳北站", "destination": "青岩古镇北门",
                                        "departure_at": departure, "vehicle_class": "经济型"}))
        self.assertEqual(points["from_id"], "guiyang-north")
        self.assertTrue(points["context_id"])
        self.assertNotIn("min_fen", points["options"][0])
        with self.assertRaises(MCPRegistryError) as caught:
            run(first.taxi_quote({"choice_index": 1}))
        self.assertEqual(caught.exception.code, "user_choice_required")
        second = QuoteCalls(FakeRegistry([PLAN]), CATALOG, owner="owner-a", conversation="conv-a",
                            store=store, clock=clock, state=state)
        second.bind_question(QUESTION)
        quote = run(second.taxi_quote({"context_id": points["context_id"],
                                       "choice_id": points["options"][0]["id"]}))
        for call in (first.registry.calls[0], second.registry.calls[0]):
            self.assertEqual(call[1]["departure_time"], "2026-11-30 20:00")
            self.assertEqual(call[1]["vehicle_type"], ["经济"])
        self.assertEqual(points["departure_at"], departure)
        self.assertEqual(quote["departure_at"], departure)
        self.assertEqual([row["vehicle_class"] for row in quote["options"]], ["经济"])
        self.assertEqual(quote["quote_scope"], "vehicle")
        self.assertEqual(quote["options"][0]["min_fen"], 5840)
        self.assertEqual(quote["options"][0]["unit"], "vehicle")
        self.assertEqual(quote["booking_status"], "not_booked")
        self.assertNotIn("opaque-token", json.dumps(quote["provider_calls"], ensure_ascii=False))
        self.assertTrue(all(len(row.get("response_sha256", "")) == 64
                            for row in quote["provider_calls"] if row["transport_status"] == "returned"))

    def test_taxi_choice_index_resolves_the_last_context_of_the_same_conversation(self):
        clock = lambda: datetime.fromisoformat("2026-11-29T12:00:00+08:00")
        store = ToolContextStore(clock)
        state = {}
        registry = FakeRegistry([POINTS])
        first = QuoteCalls(registry, CATALOG, owner="owner-a", conversation="conv-a", store=store,
                           clock=clock, state=state)
        first.bind_question(QUESTION)
        points = run(first.taxi_points({"origin": "贵阳北站", "destination": "青岩古镇北门"}))
        second = QuoteCalls(FakeRegistry([PLAN]), CATALOG, owner="owner-a", conversation="conv-a",
                            store=store, clock=clock, state=state)
        second.bind_question(QUESTION)
        quote = run(second.taxi_quote({"choice_index": 2}))
        self.assertEqual(quote["options"][0]["vehicle_class"], "经济")
        other = QuoteCalls(FakeRegistry([]), CATALOG, owner="owner-b", conversation="conv-a",
                           store=store, clock=clock, state=state)
        other.bind_question(QUESTION)
        with self.assertRaises(MCPRegistryError) as caught:
            run(other.taxi_quote({"choice_index": 1}))
        self.assertEqual(caught.exception.code, "context_expired")
        self.assertEqual(points["options"][1]["label"], "贵阳北站西广场")

    def test_reversed_taxi_direction_is_blocked_before_provider(self):
        calls, registry, _ = quote_calls([], "从青岩古镇北门到贵阳北站，打车多少钱？")
        with self.assertRaises(MCPRegistryError) as caught:
            run(calls.taxi_points({"origin": "贵阳北站", "destination": "青岩古镇北门"}))
        self.assertEqual(caught.exception.code, "origin_mismatch")
        self.assertEqual(registry.calls, [])

    def test_hotel_without_total_price_keeps_null_and_route(self):
        calls, registry, _ = quote_calls([HOTEL_SEARCH, HOTEL_DETAIL, ROUTE], HOTEL_QUESTION)
        result = run(calls.hotel_search({
            "place_id": "guiyang", "check_in": "2026-12-01", "nights": 3, "adults": 2,
            "rooms": 1, "children": 1, "child_ages": [8], "next_stop_id": "jiaxiu-entry",
        }))
        candidate = result["candidates"][0]
        self.assertEqual(candidate["hotel_id"], "hotel-1430738")
        self.assertEqual(candidate["nightly_reference_fen"], 24000)
        self.assertIsNone(candidate["stay_total_fen"])
        self.assertEqual(candidate["next_stop_leg"]["travel_min"], 10)
        self.assertEqual(result["booking_status"], "not_booked")
        self.assertEqual([call[0] for call in registry.calls],
                         ["hotel-search", "hotel-detail", "osm-route"])
        summary = run(calls.cost_summary({}))
        self.assertIsNone(summary["total_fen"])
        self.assertIn("住宿（测试酒店（甲秀楼店））", summary["missing_items"])

    def test_hotel_total_price_is_not_multiplied_by_nights(self):
        calls, _, _ = quote_calls([HOTEL_SEARCH, HOTEL_DETAIL_TOTAL, ROUTE], HOTEL_QUESTION)
        result = run(calls.hotel_search({
            "place_id": "guiyang", "check_in": "2026-12-01", "nights": 3, "adults": 2,
            "rooms": 1, "children": 1, "child_ages": [8], "next_stop_id": "jiaxiu-entry",
        }))
        self.assertEqual(result["candidates"][0]["stay_total_fen"], 72000)
        summary = run(calls.cost_summary({}))
        self.assertEqual(summary["total_fen"], 72000)

    def test_hotel_scope_defaults_to_the_city_and_named_next_stop(self):
        calls, _, _ = quote_calls([HOTEL_SEARCH, HOTEL_DETAIL, ROUTE], HOTEL_QUESTION)
        result = run(calls.hotel_search({
            "place_id": "jiaxiulou", "check_in": "2026-12-01", "nights": 3, "adults": 2,
            "rooms": 1, "children": 1, "child_ages": [8],
        }))
        self.assertEqual(result["place_id"], "guiyang")
        self.assertEqual(result["next_stop_id"], "jiaxiu-entry")
        self.assertEqual(result["candidates"][0]["next_stop_leg"]["travel_min"], 10)

    def test_hotel_child_age_is_required(self):
        calls, registry, _ = quote_calls([], HOTEL_QUESTION)
        with self.assertRaises(MCPRegistryError):
            run(calls.hotel_search({
                "place_id": "guiyang", "check_in": "2026-12-01", "nights": 3, "adults": 2,
                "rooms": 1, "children": 1,
            }))
        self.assertEqual(registry.calls, [])

    def test_cost_ledger_persists_across_turns_of_the_same_conversation(self):
        clock = lambda: datetime.fromisoformat("2026-11-29T12:00:00+08:00")
        ledger = {}
        first = QuoteCalls(None, [], owner="owner-a", conversation="conv-a", store=None,
                           clock=clock, ledger_state=ledger)
        run(first.family_fare({"park_id": "huangguoshu", "date": "2026-12-02", "adults": 2,
                               "child_ages": [8], "older_ages": [68]}))
        second = QuoteCalls(None, [], owner="owner-a", conversation="conv-a", store=None,
                            clock=clock, ledger_state=ledger)
        summary = run(second.cost_summary({}))
        self.assertEqual(summary["total_fen"], 65000)
        other = QuoteCalls(None, [], owner="owner-b", conversation="conv-a", store=None,
                           clock=clock, ledger_state=ledger)
        self.assertIsNone(run(other.cost_summary({}))["total_fen"])

    def test_taxi_range_is_not_counted_as_a_confirmed_total(self):
        clock = lambda: datetime.fromisoformat("2026-11-29T12:00:00+08:00")
        store = ToolContextStore(clock)
        state = {}
        first = QuoteCalls(FakeRegistry([POINTS]), CATALOG, owner="owner-a", conversation="conv-a",
                           store=store, clock=clock, state=state)
        first.bind_question(QUESTION)
        points = run(first.taxi_points({"origin": "贵阳北站", "destination": "青岩古镇北门"}))
        second = QuoteCalls(FakeRegistry([PLAN]), CATALOG, owner="owner-a", conversation="conv-a",
                            store=store, clock=clock, state=state)
        second.bind_question(QUESTION)
        run(second.taxi_quote({"context_id": points["context_id"], "choice_id": points["options"][0]["id"]}))
        summary = run(second.cost_summary({}))
        self.assertIsNone(summary["total_fen"])
        self.assertEqual(summary["known_lower_fen"], 0)
        self.assertEqual(len(summary["range_items"]), 2)

    def test_quote_tools_only_when_provider_is_bound(self):
        names = {entry["original_name"] for entry in build_quote_tools([])}
        self.assertEqual(names, {"family_fare", "cost_summary"})
        self.assertEqual(quote_services(), {})

    def test_dining_candidates_are_distance_sorted_and_unconfirmed(self):
        calls, _, _ = quote_calls([])

        async def places(_anchor, _keywords):
            return ([
                {"id": "A1", "name": "远餐厅", "location": "0.0080,0.0000",
                 "address": "远路", "business": {"cost": "60", "opentime_week": "10:00-21:00"}},
                {"id": "A2", "name": "近餐厅", "location": "0.0030,0.0000",
                 "address": "近路", "business": {"cost": "30", "opentime_week": "09:00-22:00"}},
                {"id": "A3", "name": "中餐厅", "location": "0.0050,0.0000",
                 "address": "中路", "business": {}},
            ], (0.0, 0.0))
        calls._amap_places = places
        result = run(calls.dining_search({"place_id": "jiaxiu-entry", "meal_at": "2026-12-01T19:00",
                                          "party_size": 2, "preferences": ["不吃辣"]}))
        self.assertEqual([row["label"] for row in result["candidates"]], ["近餐厅", "中餐厅", "远餐厅"])
        self.assertEqual(result["candidates"][0]["price_per_person_fen"], 3000)
        self.assertEqual(result["candidates"][0]["opening_status"], "unconfirmed")
        self.assertEqual(result["candidates"][0]["sponsored_claims"], [])
        self.assertEqual(result["booking_status"], "not_booked")
        self.assertIsNone(result["candidates"][0]["walk_min"])

    def test_dining_tool_is_exposed_when_sources_are_bound(self):
        catalog = CATALOG
        names = {entry["original_name"] for entry in build_quote_tools(catalog, food=True)}
        self.assertIn("dining_search", names)

    def test_invalid_quote_arguments_are_converted_to_registry_errors(self):
        calls, registry, _ = quote_calls([])
        tool = next(entry for entry in build_quote_tools([]) if entry["original_name"] == "family_fare")
        with self.assertRaises(MCPRegistryError) as caught:
            run(calls.call(tool, {}))
        self.assertEqual(caught.exception.code, "invalid_arguments")
        self.assertEqual(registry.calls, [])

    def test_quote_source_is_added_once(self):
        url = "https://whhly.guizhou.gov.cn/policy"
        tools = [{"name": "family_fare", "status": "PASS", "observed": {"sources": [{"url": url}]}}]
        self.assertIn(url, with_quote_source("合计 500 元。", tools))
        self.assertEqual(with_quote_source(f"依据 {url}", tools).count(url), 1)

    def test_answer_guard_rejects_unverified_totals(self):
        hotel = {"name": "hotel_search", "status": "PASS", "observed": {
            "kind": "hotel_candidates", "candidates": [{"stay_total_fen": None}]}}
        self.assertEqual(quote_answer_guard("三晚住宿总价 720 元。", [hotel], HOTEL_QUESTION), "unverified_stay_total")
        self.assertIsNone(quote_answer_guard("入住总价待核实。", [hotel], HOTEL_QUESTION))
        fare = {"name": "family_fare", "status": "PASS", "observed": {"kind": "family_fare",
                "totals": {"total_fen": None}, "lines": [{"price_status": "known"}]}}
        self.assertEqual(quote_answer_guard("门票合计 500 元。", [fare], FARE_QUESTION), "unverified_family_total")
        self.assertEqual(quote_answer_guard("门票免费。", [fare], FARE_QUESTION), "unverified_free_claim")
        taxi = {"name": "taxi_quote", "status": "PASS", "observed": {"kind": "taxi_quote"}}
        self.assertEqual(quote_answer_guard("每人 30 元。", [taxi], QUESTION), "per_person_vehicle_quote")


if __name__ == "__main__":
    unittest.main()
