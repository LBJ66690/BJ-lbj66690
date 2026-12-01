"""Hotel recommendations through the real message endpoint using fixed model and supplier data."""
import unittest

import test_r12_positive_cases as r12
from backend.agent.hotel_delivery import grounded_hotel


class HotelDraftTests(unittest.TestCase):
    setUp = r12.FormalPositiveTests.setUp
    discover = r12.FormalPositiveTests.discover
    provider = r12.FormalPositiveTests.provider
    answer = r12.FormalPositiveTests.answer
    ask = r12.cases.fixture.ask
    model_packet = staticmethod(r12.cases.fixture.model_packet)

    def hotel_observation(self):
        self.hotel_rates = {
            11: [{"roomName": "双床房", "averagePrice": 240, "currency": "CNY", "cancelPolicy": "免费取消"}],
            12: [{"roomName": "大床房", "averagePrice": 310, "currency": "CNY", "cancelPolicy": "不可退"}],
        }
        _, params = r12.hotel(children=1)
        with r12.use_time(r12.NOW):
            run = self.ask("查询酒店", task_request={"task_type":"hotel_search", "parameters":params})
        packet = run["result"]
        self.assertEqual(packet["result"]["kind"], "structured_task")
        self.assertEqual(len(packet["evidence_ids"]), 1)
        self.assertEqual(len(packet["result"]["cards"]), 2)
        trace = packet["trace"]["tools"]
        self.assertEqual([(row["name"],row["status"]) for row in trace], [("hotel_search","PASS")])
        return trace[0]["observed"]

    def test_scoped_rates_and_local_total_repair(self):
        observed = self.hotel_observation()
        lead = "我更推荐酒店11，因为它的双床房每晚约240元，而且支持免费取消。"
        draft = lead + "入住总价480元。酒店12的大床房每晚报价310元，不可退。"
        text = grounded_hotel(draft, observed)
        self.assertIn(lead, text)
        self.assertIn("酒店12的大床房每晚报价310元，不可退。", text)
        self.assertIn(r12.DAY, text)
        self.assertNotIn("480", text)
        self.assertEqual(text.count("入住总价待核实"), 1)
        self.assertEqual([row["stay_total_fen"] for row in observed["candidates"]], [None, None])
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
        hotel = self.hotel_observation()
        draft = "我推荐酒店11，可以看看酒店12。"
        self.assertIn("酒店11、酒店12的入住总价待核实", grounded_hotel(draft, hotel))
        hotel["candidates"][0]["stay_total_fen"] = 25000
        updated = grounded_hotel(draft, hotel)
        self.assertIn("入住总价 250 元", updated)
        self.assertIn("酒店12的入住总价待核实", updated)
        self.assertNotIn("酒店11、酒店12的入住总价待核实", updated)
