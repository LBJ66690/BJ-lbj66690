"""R12 ordinary lodging wording through the official chat entry point."""
from datetime import datetime
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts.travel_agent.repair_batch_plan import build_batch_plan

import test_r04_conditions as fixture


NOW = datetime.fromisoformat("2026-12-04T10:00:00+08:00")
ROOT = Path(__file__).resolve().parents[3]


class PilotLodgingWording(unittest.TestCase):
    setUp = fixture.fixture.setUp
    discover = fixture.fixture.discover
    ask = fixture.fixture.ask
    answer = fixture.GoalSelection.answer
    providers = fixture.GoalSelection.providers
    model_packet = staticmethod(fixture.fixture.model_packet)

    def provider(self, name, arguments):
        data = fixture.fixture.provider(self, name, arguments)
        if name == "weather_forecast":
            data["daily"]["time"] = [arguments["start_date"]]
        return data

    def test_a04_implied_hotel_and_explicit_weather_both_dispatch(self):
        plan = build_batch_plan(ROOT, mode="business_live", now=NOW, case_set="smoke")
        case = next(row for row in plan["scenarios"] if row["id"] == "A04")
        day = plan["dates"]["D1"]
        self.calls = [
            ("weather_forecast", {"place": "贵阳", "date": day}),
            ("hotel_search", {"place_id": "guiyang", "check_in": day, "nights": 1, "adults": 1, "rooms": 1}),
        ]

        with patch("backend.agent.dates._system_now", return_value=NOW):
            run = self.ask(case["steps"][0]["text"])
        provider_calls = self.providers()
        self.assertIn("weather_forecast", provider_calls)
        self.assertEqual(provider_calls["weather_forecast"]["start_date"], day)
        text = run["result"]["assistant_text"]
        self.assertIn("℃", text)
        self.assertIn("getHotelDetail", provider_calls, {
            "input": case["steps"][0]["text"], "executed_tools": list(provider_calls),
            "offered_tools": run["result"]["trace"].get("exposed_tools"), "assistant_text": text,
        })
        parameters = provider_calls["getHotelDetail"]
        self.assertEqual(parameters["dateParam"]["checkInDate"], day)
        self.assertEqual(parameters["occupancyParam"]["adultCount"], 1)
        self.assertEqual(parameters["occupancyParam"]["roomCount"], 1)
        self.assertIn("喷水池酒店", text)
        self.assertEqual(len(run["result"]["evidence_ids"]), 2)

    def test_booked_stay_context_does_not_turn_weather_into_hotel_search(self):
        day = "2026-12-05"
        self.calls = [
            ("weather_forecast", {"place": "贵阳", "date": day}),
            ("hotel_search", {"place_id": "guiyang", "check_in": day, "nights": 1, "adults": 1, "rooms": 1}),
        ]
        with patch("backend.agent.dates._system_now", return_value=NOW):
            run = self.ask("已经订好一间房了，明天在贵阳住一晚，顺便帮我查天气。")
        self.assertEqual(set(self.providers()), {"weather_forecast"}, run["result"]["trace"])
        self.assertIn("℃", run["result"]["assistant_text"])
