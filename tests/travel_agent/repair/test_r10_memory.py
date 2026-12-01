"""R10.2 condition updates and quote isolation through authenticated messages."""
import json
from datetime import datetime, timedelta
import unittest
from unittest.mock import patch

import test_r04_conditions as fixture


FROZEN = datetime.fromisoformat("2026-12-04T10:00:00+08:00")
DAY = "2026-12-05"
LATER = "2026-12-06"
TAXI = "我从贵阳北站打车去青岩古镇北门，先让我选上下车点。"
HOTEL = "明天两位成人在贵阳市区找间酒店，住一晚，一间房。"


class ScopedCorrections(unittest.TestCase):
    discover = fixture.fixture.discover
    session_state = fixture.fixture.session_state
    ask = fixture.fixture.ask
    model_packet = staticmethod(fixture.fixture.model_packet)
    taxi = fixture.GoalSelection.taxi
    new_chat = fixture.GoalSelection.new_chat
    goals = fixture.GoalConditions.goals
    providers = fixture.GoalConditions.providers

    def setUp(self):
        from backend.agent.dates import clock
        fixture.fixture.setUp(self)
        self.turn_clock = FROZEN
        self.chat.candidate_store.clock = clock

    def weather(self):
        return "weather_forecast", {"place": "贵阳", "date": DAY}

    def hotel(self):
        return "hotel_search", {"place_id": "guiyang", "check_in": DAY, "nights": 1, "adults": 2, "rooms": 1}

    def answer(self, messages, **kwargs):
        self.model_calls = getattr(self, "model_calls", 0) + 1
        self.calls = getattr(self, "steps", [])
        return fixture.GoalSelection.answer(self, messages, **kwargs)

    def provider(self, name, args):
        output = fixture.fixture.provider(self, name, args)
        if name == "weather_forecast":
            output["daily"]["time"] = [args["start_date"]]
        if name == "getHotelDetail":
            output["roomRatePlans"][0]["totalPrice"] = 360
        return output

    def step(self, question, *actions, **request):
        self.steps = actions
        with patch("backend.agent.dates._system_now", return_value=self.turn_clock):
            return self.ask(question, **request)["result"]

    def assert_conditions(self, day):
        details = self.providers()["getHotelDetail"]
        self.assertEqual(details["dateParam"]["checkInDate"], day)
        search = self.providers()["searchHotels"]
        self.assertIn(day, json.dumps(search["checkInParam"]))

    def test_t10_06_latest_date_reaches_both_suppliers_and_discards_old_evidence(self):
        first = self.step(HOTEL + "也查明天贵阳天气。", self.hotel(), self.weather())
        self.assert_conditions(DAY)
        self.assertEqual(self.providers()["weather_forecast"]["start_date"], DAY)
        self.assertEqual(len(first["evidence_ids"]), 2)

        corrected = self.step("其他不变，改成后天。", self.hotel(), self.weather())
        self.assert_conditions(LATER)
        self.assertEqual(self.providers()["weather_forecast"]["start_date"], LATER)
        self.assertEqual(len(corrected["evidence_ids"]), 2)
        self.assertTrue(set(first["evidence_ids"]).isdisjoint(corrected["evidence_ids"]))
        self.assertEqual(self.goals()["weather.forecast"]["known_slots"]["dates"], [LATER])

    def test_t10_06_weather_followup_retains_the_resolved_day_across_midnight(self):
        before = datetime.fromisoformat("2026-12-04T23:50:00+08:00")
        after = before + timedelta(minutes=20)
        stale = ("weather_forecast", {"place": "贵阳", "date": "2026-12-06"})
        self.turn_clock = before
        self.step("查明天贵阳天气。", stale)
        self.assertEqual(self.providers()["weather_forecast"]["start_date"], "2026-12-05")
        self.turn_clock = after
        self.step("那贵阳的天气呢？", stale)
        self.assertEqual(self.providers()["weather_forecast"]["start_date"], "2026-12-05")
        self.step("那改查后天贵阳天气。", stale)
        self.assertEqual(self.providers()["weather_forecast"]["start_date"], "2026-12-07")

    def test_t10_07_child_removed_without_implicit_lookup(self):
        first = self.step("两大一小，孩子8岁，明天贵阳市区找间酒店，住一晚，一间房。", self.hotel())
        self.assertTrue(first["evidence_ids"])
        self.assertEqual(self.providers()["getHotelDetail"]["occupancyParam"]["childAgeDetails"], [8])

        self.step("孩子不去了，只记一下，先不用查。", self.hotel())
        self.assertFalse(self.providers())
        slots = self.session_state()["slots"]
        self.assertEqual([slots[k]["value"] for k in ("adults", "children", "child_ages", "travelers_total")],
                         [2, 0, [], 2])

        result = self.step("按更新后的条件重新查明天贵阳市区酒店，住一晚，一间房。", self.hotel())
        self.assertNotEqual(result.get("result", {}).get("field"), "child_ages")
        self.assertEqual(self.providers()["getHotelDetail"]["occupancyParam"],
                         {"adultCount": 2, "roomCount": 1})

    def test_t10_08_date_change_and_taxi_selection_are_atomic(self):
        start_version = self.session_state()["version"]
        first = self.step(TAXI, self.taxi(), form_patch={
            "form_version": start_version, "changes": {"start_date": DAY},
        })
        self.assertEqual(first["result"]["kind"], "candidate_choices")
        change_version = self.session_state()["version"]
        changed = self.step("2", form_patch={
            "form_version": change_version, "changes": {"start_date": LATER},
        })
        self.assertNotIn("get_taxi_service", self.providers())
        self.assertEqual(changed["state"], "needs_input")
        self.assertIn("重新查询", changed["assistant_text"])
        self.assertEqual(self.session_state()["waiting_choice"]["status"], "invalidated")

    def test_t10_08_explicit_date_update_invalidates_previous_hotel_cost(self):
        hotel = self.step(HOTEL, self.hotel())
        self.assertTrue(hotel["evidence_ids"])
        first_summary = self.step("费用合计", ("cost_summary", {}))
        before = next(r["observed"] for r in first_summary["trace"]["tools"] if r.get("name") == "cost_summary")
        self.assertEqual(before["total_fen"], 36000)

        self.step("其他不变，日期改成后天，只记一下，先不用查询。")
        second_summary = self.step("费用合计", ("cost_summary", {}))
        after = next(r["observed"] for r in second_summary["trace"]["tools"] if r.get("name") == "cost_summary")
        self.assertIsNone(after["total_fen"])
        self.assertFalse(after["items"])
        self.assertNotIn("360 元", second_summary["assistant_text"])

    def test_t10_09_dates_and_choice_scopes_are_independent(self):
        first = self.cid
        a = self.session_state()["version"]
        self.step(TAXI, self.taxi(), form_patch={"form_version": a, "changes": {"start_date": DAY}})
        self.new_chat()
        self.step("日期是后天，只记一下。")
        cross = self.step("2")
        self.assertEqual(cross["state"], "needs_input")
        self.assertFalse(self.providers())
        self.assertEqual(self.session_state()["slots"]["start_date"]["value"], LATER)

        self.cid = first
        self.assertEqual(self.session_state()["slots"]["start_date"]["value"], DAY)
        selected = self.step("2")
        self.assertEqual(selected["result"]["kind"], "taxi_quote")
        self.assertEqual(self.providers()["get_taxi_service"]["origin"], "贵阳北站西广场")
