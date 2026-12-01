"""Hotel recommendations through the real message endpoint using fixed model and supplier data."""
import unittest

import test_r12_positive_cases as r12
from backend.agent.hotel_delivery import grounded_hotel


class HotelDraftTests(unittest.TestCase):
    setUp = r12.FormalPositiveTests.setUp
    discover = r12.FormalPositiveTests.discover
    provider = r12.FormalPositiveTests.provider
    answer = r12.FormalPositiveTests.answer
    execute = r12.FormalPositiveTests.execute
    model_packet = staticmethod(r12.cases.fixture.model_packet)

    def test_scoped_rates_and_local_total_repair(self):
        self.hotel_rates = {
            11: [{"roomName": "双床房", "averagePrice": 240, "currency": "CNY", "cancelPolicy": "免费取消"}],
            12: [{"roomName": "大床房", "averagePrice": 310, "currency": "CNY", "cancelPolicy": "不可退"}],
        }
        lead = "我更推荐酒店11，因为它的双床房每晚约240元，而且支持免费取消。"
        draft = lead + "入住总价480元。酒店12的大床房每晚报价310元，不可退。"
        evidence, outcome = self.execute("A05", [("酒店详情", [r12.hotel(children=1)])], answer=draft + "【资料1】")
        packet = evidence["runs"][0]["result"]
        text = packet["assistant_text"]
        self.assertIn(lead, text)
        self.assertEqual(outcome["status"], "PASS", outcome)
        self.assertIn("酒店12的大床房每晚报价310元，不可退。", text)
        self.assertIn(r12.DAY, text)
        self.assertNotIn("480", text)
        self.assertEqual(text.count("入住总价待核实"), 1)
        self.assertEqual(packet["result"]["kind"], "hotel_candidates")
        self.assertEqual([row["stay_total_fen"] for row in packet["result"]["candidates"]], [None, None])
        self.assertEqual(len(packet["evidence_ids"]), 1)
        self.assertEqual(packet["trace"]["business_readiness"]["hotel_search"], "available_with_data")
        observed = packet["result"]
        advice = "建议预订前向酒店确认房间是否临街。"
        self.assertIn(advice, grounded_hotel(draft + advice, observed))
        self.assertIsNone(grounded_hotel(draft + "房间安静。", observed))
        self.assertIsNone(grounded_hotel(draft + "确定有房。", observed))
        self.assertIsNone(grounded_hotel(draft.replace("不可退。", "免费取消。"), observed))
        self.assertIsNone(grounded_hotel(draft + "酒店12每晚更便宜。", observed))
        self.assertIsNone(grounded_hotel(draft + "酒店11最便宜。", observed))
        self.assertIsNone(grounded_hotel(draft.replace("不可退。", "不是不可退。"), observed))
        fixed = grounded_hotel(draft.replace("报价310", "报价240"), observed)
        self.assertIn("报价310元", fixed)

    def test_shared_unknown_needs_every_observed_total_to_be_unknown(self):
        evidence, outcome = self.execute("A05", [("酒店详情", [r12.hotel(children=1)])])
        self.assertEqual(outcome["status"], "PASS")
        run = evidence["runs"][0]["result"]
        self.assertEqual(run["assistant_text"].count("入住总价待核实"), 1)
        hotel = next(row["observed"] for row in run["trace"]["tools"] if row["name"] == "hotel_search")
        hotel["candidates"][0]["stay_total_fen"] = 25000
        self.assertEqual(r12.score_positive_case(r12.frozen("A05"), evidence)["status"], "FAIL")
