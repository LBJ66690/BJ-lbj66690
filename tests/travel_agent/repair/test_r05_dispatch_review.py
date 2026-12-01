"""Native skill dispatch boundaries through the authenticated message API."""
import json
import unittest
from datetime import date, timedelta

from test_r04_conditions import DAY
import test_chat_tourist as fixture


class DispatchReview(unittest.TestCase):
    setUp = fixture.TouristPhrasing.setUp
    discover = fixture.TouristPhrasing.discover
    provider = fixture.TouristPhrasing.provider
    ask = fixture.TouristPhrasing.ask
    session_state = fixture.TouristPhrasing.session_state
    model_packet = staticmethod(fixture.TouristPhrasing.model_packet)

    def answer(self, messages, **kwargs):
        reads = [m for m in messages if m["role"] == "tool"]
        offered = [s["function"]["name"] for s in kwargs.get("tools") or ()]
        self.rounds.append((offered, kwargs.get("tool_choice")))
        choice = kwargs.get("tool_choice")
        next_skill = ["E3", "S5", "S3"][min(len(reads), 2)]
        if "read_skill" in offered and choice != "none" and len(reads) < self.reads_to_request:
            return self.model_packet(tool_calls=[{"id": f"read-{len(reads)}", "type": "function",
                "function": {"name": "read_skill", "arguments": json.dumps({"skill_id": next_skill})}}])
        if isinstance(choice, dict) and choice["function"]["name"] == "hotel_search":
            return self.model_packet(tool_calls=[{"id": "hotel", "type": "function",
                "function": {"name": "hotel_search", "arguments": json.dumps({"place_id": "guiyang",
                    "check_in": DAY, "nights": 1, "adults": 2, "rooms": 1})}}])
        return self.model_packet(content=json.dumps({"kind": "answer", "text": "已查看。",
                                                    "evidence_ids": [], "uncertainties": []}))

    def test_memory_request_stays_tool_free(self):
        self.rounds, self.reads_to_request = [], 1
        result = self.ask("只记一下我喜欢慢游，不用查询。")["result"]
        self.assertTrue(self.rounds)
        self.assertTrue(all(not offered for offered, choice in self.rounds), self.rounds)
        self.assertEqual(result["trace"].get("skill_reads", []), [])

    def test_weather_outside_window_stays_tool_free(self):
        self.rounds, self.reads_to_request = [], 1
        target = (date.fromisoformat(DAY) + timedelta(days=40)).isoformat()
        result = self.ask(f"查{target}贵阳的天气预报。")["result"]
        self.assertTrue(self.rounds)
        self.assertTrue(all(not offered for offered, choice in self.rounds), self.rounds)
        self.assertEqual(result["trace"]["skill_reads"], [])

    def test_exhausted_read_budget_removes_spec(self):
        self.rounds, self.reads_to_request = [], 3
        result = self.ask("明天两位成人在贵阳市区住一晚，一间房，请查酒店和贵阳天气。")["result"]
        self.assertEqual(len(result["trace"]["skill_reads"]), 2)
        self.assertTrue(self.rounds[2:])
        self.assertTrue(all("read_skill" not in names for names, choice in self.rounds[2:]), self.rounds)

    def test_named_hotel_step_only_offers_hotel(self):
        self.rounds, self.reads_to_request = [], 2
        result = self.ask("明天两位成人在贵阳市区住一晚，一间房，查酒店。")["result"]
        forced = [names for names, choice in self.rounds
                  if isinstance(choice, dict) and choice["function"]["name"] == "hotel_search"]
        self.assertTrue(forced)
        self.assertTrue(all(names == ["hotel_search"] for names in forced), forced)
        self.assertEqual([r["skill_id"] for r in result["trace"]["skill_reads"]], ["E3"])
        self.assertIn("getHotelDetail", [r.get("provider") for r in self.turn_calls])
