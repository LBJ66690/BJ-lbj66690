"""Compound-turn regressions through the authenticated chat endpoint."""
import unittest
import test_r04_conditions as fixtures
import test_r13_reply_composer as existing


class CompoundTurns(unittest.TestCase):
    setUp = fixtures.fixture.setUp
    discover = fixtures.fixture.discover
    ask = fixtures.fixture.ask
    session_state = fixtures.fixture.session_state
    model_packet = staticmethod(fixtures.fixture.model_packet)
    weather = fixtures.GoalSelection.weather
    hotel = fixtures.GoalSelection.hotel
    provider = existing.ComposerAPI.provider

    answer = existing.ComposerAPI.answer
    replay_weather_and_form = existing.ComposerAPI.replay_weather_and_form

    def test_verified_weather_stays_with_pickup_choices(self):
        text = "出门带把伞。贵阳市区预计8.1到16.3度，下雨概率为70%。你在哪个点上车更方便？"
        taxi = ("taxi_points", {"origin": "贵阳北站", "destination": "青岩古镇北门"})
        self.prose, self.calls = text, [taxi, self.weather()]
        packet = self.ask("我从贵阳北站打车去青岩古镇北门，先让我选上下车点，也查一下贵阳明天天气。")["result"]
        self.assertEqual(packet["result"]["kind"], "candidate_choices")
        self.assertIn("出门带把伞。贵阳市区预计8.1到16.3度", packet["assistant_text"])
        self.assertIn(packet["result"]["options"][1]["label"], packet["assistant_text"])
        self.assertEqual(packet["assistant_text"].count("？"), 1)
        self.assertEqual(packet["assistant_text"].count("70%"), 1)

    def test_weather_and_hotel_timeout_keep_the_model_explanation(self):
        self.hotel_offline = True
        text = "出门带把伞。贵阳市区预计8.1到16.3度，下雨概率为70%。【资料1】酒店这次查询超时，可以稍后再查房型。"
        packet = self.replay_weather_and_form(text)
        self.assertEqual(packet["trace"]["reply_composer"], {"strategy": "partial", "source": "agent"})
        self.assertIn("贵阳市区预计8.1到16.3度，下雨概率为70%", packet["assistant_text"])
        self.assertIn("可以稍后再查房型", packet["assistant_text"])
        self.assertEqual(packet["assistant_text"].count("酒店"), 1)
        self.assertEqual(len(packet["evidence_ids"]), 1)

    def test_dated_forecast_and_only_required_age_question(self):
        self.prose = f"{fixtures.DAY}贵阳市区预计8.1到16.3度，下雨概率为70%。"
        self.calls = [self.weather()]
        packet = self.ask("查一下贵阳明天天气，两大一小在贵阳市区住一晚，找间酒店，一间房。")["result"]
        suggestion = packet["result"]["task_suggestion"]
        self.assertEqual(suggestion["task_type"], "hotel_search")
        self.assertEqual(suggestion["missing_inputs"].count("child_ages"), 1)
        self.assertNotIn("child_ages", suggestion["prefill"])
        self.assertIn("70%", packet["assistant_text"])
        self.assertIn(fixtures.DAY, packet["assistant_text"])
        self.assertEqual(len(packet["evidence_ids"]), 1)
        self.assertEqual([row["provider"] for row in self.turn_calls if "provider" in row], ["weather_forecast"])

    def test_both_successes_required_and_unverified_inventory_rejected(self):
        weather = "贵阳市区预计8.1到16.3度，下雨概率为70%。"
        hotel = "我更推荐喷水池酒店的大床房，每晚参考240元。"
        for draft, source, omit_refs in [
            (hotel + weather, "agent", False),
            (hotel + weather + "【资料1】\n【资料2】", "agent", False),
            (hotel + weather, "verified_fallback", True),
            (weather, "agent_repaired", False),
            ("【资料1】\n【资料2】\n附近餐馆都有空桌。", "agent_repaired", False),
        ]:
            self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
            packet = self.replay_weather_and_form(draft, omit_refs=omit_refs)
            self.assertEqual(packet["trace"]["reply_composer"], {"strategy": "query", "source": source})
            self.assertIn("70%", packet["assistant_text"])
            self.assertIn("喷水池", packet["assistant_text"])
            self.assertNotIn("空桌", packet["assistant_text"])
            self.assertEqual(len(packet["evidence_ids"]), 2)
            if source == "agent":
                self.assertIn(hotel, packet["assistant_text"])
                self.assertIn(weather, packet["assistant_text"])
                self.assertEqual(packet["assistant_text"].count("70%"), 1)

        self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
        packet = self.replay_weather_and_form(hotel + "入住总价999元。" + weather)
        self.assertIn(hotel, packet["assistant_text"])
        self.assertIn(weather, packet["assistant_text"])
        self.assertNotIn("999", packet["assistant_text"])
        self.assertEqual(packet["trace"]["reply_composer"]["source"], "agent_repaired")
