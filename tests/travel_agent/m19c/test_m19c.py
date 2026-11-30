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
