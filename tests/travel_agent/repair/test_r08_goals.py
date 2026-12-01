"""R08 target-driven continuation through the formal message API."""
import json
import unittest
from unittest.mock import patch

import test_r04_conditions as support

NOTICE = "verify_travel_notice"
WEATHER = "weather_forecast"
HOTEL = "hotel_search"
BUNDLE = "明天两位成人在贵阳市区住一晚，一间房，请找酒店并查贵阳天气。"
CONTINUE = "未完成且可执行的目标"


class GoalLoop(unittest.TestCase):
    setUp = support.fixture.setUp
    discover = support.fixture.discover
    provider = support.fixture.provider
    ask = support.fixture.ask
    session_state = support.fixture.session_state
    model_packet = staticmethod(support.fixture.model_packet)
    goals = support.GoalConditions.goals
    providers = support.GoalConditions.providers
    weather = support.GoalSelection.weather
    hotel = support.GoalSelection.hotel
    taxi = support.GoalSelection.taxi

    def decision(self, messages, **kwargs):
        tools = {spec["function"]["name"] for spec in kwargs.get("tools") or []}
        seen = {row["name"] for row in messages if row["role"] == "tool" and row.get("name")}
        self.continued = any(CONTINUE in row["content"] for row in messages
                             if row["role"] == "user" and isinstance(row["content"], str))
        for name, args in self.calls:
            if name == self.pause_before and not self.continued:
                break
            if name not in seen and name in tools and kwargs.get("tool_choice") != "none":
                return self.model_packet(tool_calls=[{"id": "fixture-" + name, "type": "function",
                                                       "function": {"name": name, "arguments": json.dumps(args)}}])
        evidence = [o["evidence_id"] for row in messages if row["role"] == "tool"
                    if (o := json.loads(row["content"])).get("evidence_id")]
        return self.model_packet(content=json.dumps({"kind": "answer", "text": "这次先到这里。",
                                                    "uncertainties": [], "evidence_ids": evidence}))

    def answer(self, messages, **kwargs):
        return self.decision(messages, **kwargs)

    def test_t08_01_notice_does_not_stop_weather(self):
        self.pause_before = WEATHER
        self.calls = [(NOTICE, {"subject": "甲秀楼", "claim_type": "opening"}), self.weather("甲秀楼")]

        async def verify(*args):
            return {"claim": {"status": "confirmed", "evidence_ids": ["opening"], "uncertainties": []},
                    "evidence": [{"evidence_id": "opening", "source_url": "https://example.org/notice",
                                  "excerpt": "开放公告"}]}

        with patch("backend.agent.notice_verification.NoticeVerifier.verify", verify), \
                patch("backend.agent.runtime.safe_reply", return_value="甲秀楼开放公告已找到。"):
            result = self.ask("明天甲秀楼天气怎么样？也查甲秀楼开放的官方公告。")["result"]
        self.assertEqual([row["name"] for row in result["trace"]["tools"] if row["status"] == "PASS"],
                         [NOTICE, WEATHER])
        self.assertEqual({goal["status"] for goal in self.goals().values()}, {"satisfied"})
        self.assertIn("℃", result["assistant_text"])

    def test_t08_02_early_final_allows_hotel_to_finish(self):
        self.pause_before = HOTEL
        self.calls = [self.weather(), self.hotel()]
        result = self.ask(BUNDLE)["result"]
        self.assertTrue(self.continued)
        self.assertIn("getHotelDetail", self.providers())
        self.assertIn("喷水池酒店", result["assistant_text"])
        self.assertEqual(self.goals()["hotel.search"]["status"], "satisfied")

    def test_t08_03_empty_hotel_does_not_satisfy_goal(self):
        self.pause_before = None
        self.calls = [self.hotel(), self.weather()]

        def empty_search(name, args):
            if name == "searchHotels":
                self.observed.append({"provider": name, "parameters": args})
                return {"success": True, "hotelInformationList": []}
            return self.provider(name, args)

        self.chat.registry.call.side_effect = empty_search
        result = self.ask(BUNDLE)["result"]
        hotel = self.goals()["hotel.search"]
        self.assertEqual(hotel["status"], "empty")
        self.assertEqual(hotel["evidence_ids"], [])
        self.assertNotIn("getHotelDetail", self.providers())
        self.assertEqual(result["state"], "partial")
        self.assertIn("℃", result["assistant_text"])

    def test_t08_04_waiting_taxi_does_not_stop_weather(self):
        self.pause_before = WEATHER
        self.calls = [self.taxi(), self.weather()]
        result = self.ask("我从贵阳北站打车去青岩古镇北门，先让我选上下车点，也查一下贵阳明天天气。")["result"]
        self.assertEqual(result["result"]["kind"], "candidate_choices")
        self.assertIn("℃", result["assistant_text"])
        calls = [item["parameters"] for item in self.turn_calls if item.get("provider") == "get_taxi_service"]
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0].get("businessData"))
        goals = self.goals()
        self.assertEqual(goals["taxi.quote"]["status"], "needs_input")
        self.assertEqual(goals["weather.forecast"]["status"], "satisfied")
