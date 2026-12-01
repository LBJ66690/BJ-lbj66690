"""Offline checks of final delivery through the authenticated chat API."""
import json
import unittest

import test_r04_conditions as cases
from backend.tools.registry import MCPRegistryError


class ComposerAPI(unittest.TestCase):
    setUp = cases.fixture.setUp
    discover = cases.fixture.discover
    ask = cases.fixture.ask
    session_state = cases.fixture.session_state
    model_packet = staticmethod(cases.fixture.model_packet)
    weather = cases.GoalSelection.weather
    hotel = cases.GoalSelection.hotel

    def provider(self, name, arguments):
        if getattr(self, "hotel_offline", False) and name == "searchHotels":
            raise MCPRegistryError("timeout")
        return cases.fixture.provider(self, name, arguments)

    def answer(self, messages, **kwargs):
        packet = cases.GoalSelection.answer(self, messages, **kwargs)
        message = packet[1]["choices"][0]["message"]
        if "content" in message:
            obj = json.loads(message["content"])
            obj["text"] = self.prose
            message["content"] = json.dumps(obj, ensure_ascii=False)
        return packet

    def check(self, question, prose, strategy, *, calls=(), source=None):
        self.prose, self.calls = prose, calls
        result = self.ask(question)["result"]
        meta = result["trace"]["reply_composer"]
        self.assertEqual(meta["strategy"], strategy, result["assistant_text"])
        if source:
            self.assertEqual(meta["source"], source, result["assistant_text"])
        self.assertEqual(result["schema_version"], "2.0")
        self.assertNotIn("【资料", result["assistant_text"])
        return result

    def test_chat_and_definition(self):
        for question, text, strategy in [
            ("你好呀！", "你好！今天想聊聊贵州的什么？", "chat"),
            ("门到门时间是什么意思？", "从你离开出发地到抵达目的地的全部用时。", "simple"),
        ]:
            with self.subTest(question=question):
                self.chat.registry.discover.reset_mock()
                result = self.check(question, text, strategy, source="agent")
                self.assertEqual(result["assistant_text"], text)
                self.chat.registry.discover.assert_not_awaited()
                self.assertEqual(len(result["trace"]["model"]), 1)

    def test_weather_keeps_advice_with_bound_observation(self):
        result = self.check("查贵阳明天的天气预报。", "把户外活动安排得灵活一些。\n【资料1】",
                            "query", calls=[self.weather()], source="agent")
        self.assertTrue(result["assistant_text"].startswith("把户外活动安排得灵活一些。"))
        self.assertEqual(result["assistant_text"].count("70%"), 1)
        self.assertEqual(len(result["evidence_ids"]), 1)

    def test_two_tools_keep_model_order(self):
        result = self.check("明天两位成人在贵阳市区住一晚，一间房，请找酒店并查贵阳天气。",
                            "先看天气，再决定住哪里。\n【资料2】\n【资料1】", "query",
                            calls=[self.hotel(), self.weather()], source="agent")
        self.assertLess(result["assistant_text"].index("70%"), result["assistant_text"].index("喷水池"))
        self.assertEqual(len(result["evidence_ids"]), 2)

    def test_partial_failure_keeps_weather(self):
        self.hotel_offline = True
        result = self.check("明天两位成人在贵阳市区住一晚，一间房，请找酒店并查贵阳天气。",
                            "查到了。", "partial", calls=[self.weather(), self.hotel()])
        self.assertIn("70%", result["assistant_text"])
        self.assertIn("酒店", result["assistant_text"])
        self.assertNotIn("timeout", result["assistant_text"])
        self.assertNotIn("喷水池酒店", result["assistant_text"])

    def test_partial_failure_preserves_explanation_and_next_step(self):
        self.hotel_offline = True
        prose = "户外行程先按这份预报准备。\n【资料1】\n酒店这次查询超时，可以稍后再查房型。"
        result = self.check("明天两位成人在贵阳市区住一晚，一间房，请找酒店并查贵阳天气。",
                            prose, "partial", calls=[self.weather(), self.hotel()], source="agent")
        self.assertIn("可以稍后再查房型", result["assistant_text"])
        self.assertEqual(result["assistant_text"].count("超时"), 1)

    def test_plain_forecast_and_mismatched_forecast(self):
        prose = (f"出门带把伞。{cases.DAY} 贵阳市区预计8.1到16.3度，下雨概率为70%。"
                 "Open-Meteo 的预报覆盖甲秀楼附近参考点的预报网格。")
        for body, source in [(prose, "agent"), (prose.replace("70%", "17%"), "verified_fallback")]:
            self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
            result = self.check("查贵阳明天的天气预报。", body, "query", calls=[self.weather()], source=source)
            self.assertIn("70%", result["assistant_text"])
            self.assertNotIn("17%", result["assistant_text"])

    def test_clarification_delivered_once(self):
        result = self.check("两大一小，明天在贵阳市区住一晚，一间房，查酒店。", "", "clarification")
        self.assertEqual(result["assistant_text"], result["result"]["question"])
        self.assertEqual(result["assistant_text"].count("？"), 1)
        self.assertEqual(result["result"]["field"], "child_ages")

    def test_plan_uses_composer_and_keeps_itinerary(self):
        from unittest.mock import patch
        planner_reply = self.model_packet(content=json.dumps({"plans": [["jiaxiulou"], ["qingyan"]]}))
        with patch.object(self.chat.model, "turn", return_value=planner_reply):
            run = self.ask(f"{cases.DAY}开始，在贵阳玩两天，我们两个人，必去甲秀楼，全团预算1500元，安排一下行程。")
        result = run["result"]
        self.assertEqual(result["trace"]["reply_composer"]["strategy"], "planning")
        self.assertEqual(result["result"]["kind"], "itinerary")
        self.assertIn("timeline", result["result"])

    def test_comparison_keeps_conditional_advice(self):
        result = self.check("步行和打车哪个好？简单比较舒适程度。", "行李多时我倾向打车；想沿路逛逛，可以步行。",
                            "comparison", source="agent")
        self.assertIn("行李多", result["assistant_text"])

    def test_candidate_then_scoped_quote(self):
        self.calls = [("taxi_points", {"origin": "贵阳北站", "destination": "青岩古镇北门"})]
        self.prose = "你想在哪边上车？"
        first = self.ask("我从贵阳北站打车去青岩古镇北门，先让我选上下车点。")["result"]
        self.assertEqual(first["trace"]["reply_composer"]["strategy"], "clarification")
        self.assertEqual(first["result"]["kind"], "candidate_choices")
        quote = self.ask("2")["result"]
        self.assertEqual(quote["trace"]["reply_composer"]["strategy"], "query")
        self.assertEqual(quote["result"]["kind"], "taxi_quote")
        self.assertIn("西广场", quote["assistant_text"])
        self.assertIn("整车预估", quote["assistant_text"])

    def test_unknown_slot_or_internal_code_never_shown(self):
        for attempt in ("【资料2】", "内部状态为 unverified_stay_total。", "工具状态为 FAIL。"):
            with self.subTest(attempt=attempt):
                self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
                result = self.check("查贵阳明天的天气预报。", attempt, "partial", calls=[self.weather()])
                self.assertNotIn(attempt, result["assistant_text"])
                self.assertIn("70%", result["assistant_text"])
