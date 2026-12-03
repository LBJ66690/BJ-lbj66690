import asyncio
from datetime import datetime
import unittest

from backend.agent.quotes import QuoteCalls
from backend.agent.runtime import quote_answer_guard
from backend.tools.registry import MCPRegistryError
from travel_candidates import FoodOriginal, food_evidence

CLOCK = datetime.fromisoformat("2026-11-29T12:00:00+08:00")
QUESTION = "今晚在甲秀楼附近吃饭，2 人，不吃辣，尽量步行 15 分钟内。"


def calls(ledger=None):
    return QuoteCalls(None, [], owner="owner-a", conversation="conv-a", store=None,
                      clock=lambda: CLOCK, ledger_state=ledger if ledger is not None else {})


class Module19C(unittest.TestCase):
    def test_dining_candidates_are_not_a_fixed_pair(self):
        calls_obj = calls()

        async def places(_anchor, _keywords):
            return ([{"id": f"A{index}", "name": f"餐厅{index}", "location": f"0.00{index}0,0.0000",
                      "address": f"路{index}", "business": {"cost": str(20 + index),
                      "opentime_week": "10:00-22:00"}} for index in range(1, 6)], (0.0, 0.0))
        calls_obj._amap_places = places
        result = asyncio.run(calls_obj.dining_search({"place_id": "甲秀楼", "meal_at": "2026-12-01T19:00",
                                                      "party_size": 2, "preferences": ["不吃辣"]}))
        self.assertEqual(len(result["candidates"]), 5)
        self.assertEqual(result["place_id"], "jiaxiu-entry")
        self.assertTrue(all(row["opening_status"] == "unconfirmed" for row in result["candidates"]))
        self.assertTrue(all(row["sponsored_claims"] == [] for row in result["candidates"]))

    def test_advertising_and_independent_visits_are_tagged_separately(self):
        point = {"id": "food-A1", "label": "吴记豆花面"}
        originals = [
            FoodOriginal("https://www.gzstv.com/a/promo", "本店推广合作，吴记豆花面全新升级。", CLOCK),
            FoodOriginal("https://www.thepaper.cn/a/visit", "作者：张三。2026年11月20日我们到访吴记豆花面，点了豆花面。",
                         CLOCK, author="张三", visit_date=datetime.fromisoformat("2026-11-20").date()),
        ]
        inspected = dict((role, item) for item, role in food_evidence(originals, point, CLOCK, CLOCK, "live"))
        self.assertIn("sponsored_claims", inspected)
        self.assertIn("independent_reviews", inspected)
        self.assertNotEqual(inspected["sponsored_claims"]["evidence_id"],
                            inspected["independent_reviews"]["evidence_id"])

    def test_cost_summary_keeps_unknown_total_and_known_lower_bound(self):
        ledger = {}
        fare = calls(ledger)
        asyncio.run(fare.family_fare({"park_id": "huangguoshu", "date": "2026-12-02", "adults": 2,
                                      "child_ages": [8], "older_ages": [68]}))
        hotel = calls(ledger)
        hotel._record("hotel", "hotel:demo", "missing", {
            "category": "hotel", "label": "住宿（示例酒店）", "currency": "CNY", "amount_fen": None})
        summary = asyncio.run(calls(ledger).cost_summary({}))
        self.assertEqual(summary["known_lower_fen"], 65000)
        self.assertIsNone(summary["total_fen"])
        self.assertIn("住宿（示例酒店）", summary["missing_items"])

    def test_requested_costs_distinguish_per_person_from_group_and_missing_quotes(self):
        quote = calls()
        asyncio.run(quote.family_fare(dict(park_id="huangguoshu", date="2026-12-08", adults=2)))
        async def places(*args):
            return ([{"id": "A", "name": "面馆", "location": "106.7000,26.5700",
                      "business": {"cost": "25"}}], (26.57, 106.70))

        async def originals(*args):
            return []

        quote._amap_places, quote._originals = places, originals
        asyncio.run(quote.dining_search(dict(place_id="jiaxiu-entry", meal_at="2026-12-08T18:00")))
        summary = asyncio.run(quote.cost_summary({"categories": ["fare", "dining", "taxi", "hotel"]}))
        self.assertIsNone(summary["total_fen"])
        self.assertEqual(summary["known_lower_fen"], 40000)
        food = next(row for row in summary["items"] if row["kind"] == "dining")
        self.assertEqual(food["per_person_options"], [{"label": "面馆", "price_per_person_fen": 2500}])
        self.assertEqual(set(summary["missing_items"]), {"全团餐费", "打车整车估价", "整段住宿费"})
        tickets = asyncio.run(quote.cost_summary({"categories": ["fare"]}))
        self.assertEqual(tickets["total_fen"], 40000)
        self.assertFalse(tickets["missing_items"])

    def test_matching_confirmed_hotel_guests_keep_their_quote(self):
        from backend.agent.chat_conditions import quote_changes

        party = dict(adults=2, children=0, child_ages=[], travelers_total=2)
        state = {"slots": {k: {"value": v} for k, v in party.items()}, "structured_results": {
            "hotel": {"task_type": "hotel_search", "parameters": dict(adults=2, children=0, child_ages=[]),
                      "trip_context_id": 1}}}
        question = "我们这两位成人去黄果树，查门票和观光车。"
        self.assertNotIn("hotel", quote_changes(question, state, None, CLOCK, {}))
        state["slots"]["adults"]["value"] = 3
        self.assertIn("hotel", quote_changes("改成三位成人", state, None, CLOCK, party))

    def test_ticket_unit_does_not_turn_the_same_vehicle_amount_into_a_per_person_price(self):
        observed = [{"status": "PASS", "observed": {"kind": "taxi_quote"}},
                    {"status": "PASS", "observed": {"kind": "family_fare", "totals": {"total_fen": 30000},
                                                     "lines": [{"unit_fen": 15000}]}}]
        self.assertIsNone(quote_answer_guard("门票每人150元，打车整车估价150元。", observed, "门票和打车"))
        self.assertEqual(quote_answer_guard("门票每人150元，打车每人150元。", observed, "门票和打车"),
                         "per_person_vehicle_quote")

    def test_dining_provider_failure_leaves_other_results(self):
        ledger = {}
        fare = calls(ledger)
        asyncio.run(fare.family_fare({"park_id": "huangguoshu", "date": "2026-12-02", "adults": 1}))
        dining = calls(ledger)

        async def broken(_anchor, _keywords):
            raise MCPRegistryError("timeout")
        dining._amap_places = broken
        with self.assertRaises(MCPRegistryError):
            asyncio.run(dining.call({"original_name": "dining_search", "input_schema": {
                "type": "object", "additionalProperties": False,
                "properties": {"place_id": {"type": "string"}, "meal_at": {"type": "string"}},
                "required": ["place_id", "meal_at"]}},
                {"place_id": "jiaxiu-entry", "meal_at": "2026-12-01T19:00"}))
        summary = asyncio.run(calls(ledger).cost_summary({}))
        self.assertEqual(summary["known_lower_fen"], 20000)

    def test_opening_and_allergy_claims_are_rejected_by_guard(self):
        dining = {"name": "dining_search", "status": "PASS", "observed": {
            "kind": "dining_candidates", "candidates": [{"opening_status": "unconfirmed"}]}}
        self.assertIsNone(quote_answer_guard("营业时间待核实。", [dining], QUESTION))
        self.assertIsNone(quote_answer_guard("不能保证没有花生交叉接触。", [dining], QUESTION))


if __name__ == "__main__":
    unittest.main()
