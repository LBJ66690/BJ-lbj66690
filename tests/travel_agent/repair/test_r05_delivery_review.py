"""R05 delivery regressions through the authenticated chat API."""
import asyncio
import json
import time
import unittest
from unittest.mock import patch

import test_r04_conditions as cases

DAY = cases.DAY


class DeliveryReview(unittest.TestCase):
    setUp = cases.fixture.setUp
    discover = cases.fixture.discover
    provider = cases.fixture.provider
    ask = cases.fixture.ask
    session_state = cases.fixture.session_state
    model_packet = staticmethod(cases.fixture.model_packet)

    def answer(self, messages, **kwargs):
        observations = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
        if len(observations) < len(self.sequence):
            name, args = self.sequence[len(observations)]
            return self.model_packet(tool_calls=[{"id": f"review-{len(observations)}", "type": "function",
                                                  "function": {"name": name, "arguments": json.dumps(args)}}])
        return self.model_packet(content=json.dumps({
            "kind": "answer", "text": "已查看，今天是 40 ℃。", "uncertainties": [],
            "evidence_ids": [o["evidence_id"] for o in observations if "evidence_id" in o]}))

    def weather(self):
        return ("weather_forecast", {"place": "贵阳", "date": DAY})

    def test_weather_cited_but_incorrect(self):
        self.sequence = [self.weather()]
        result = self.ask("查明天贵阳的天气和下雨概率。")["result"]
        self.assertIn("8.1–16.3 ℃", result["assistant_text"])
        self.assertIn("70%", result["assistant_text"])
        self.assertNotIn("40 ℃", result["assistant_text"])

    def with_timeout(self):
        original = self.chat._run

        async def short_deadline(*args, **kwargs):
            kwargs["deadline"] = time.monotonic() + 1.5
            return await original(*args, **kwargs)

        async def stall(messages, **kwargs):
            if sum(m["role"] == "tool" for m in messages) == len(self.sequence):
                await asyncio.Future()
            return self.answer(messages, **kwargs)

        self.chat.model.turn.side_effect = stall
        with patch.object(self.chat, "_run", short_deadline):
            return self.ask("查明天贵阳的天气和下雨概率。")["result"]

    def test_timeout_with_only_skill(self):
        self.sequence = [("read_skill", {"skill_id": "S5"})]
        result = self.with_timeout()
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["evidence_ids"], [])
        self.assertEqual(result["trace"]["loaded_skill_ids"], ["S5"])
        self.assertEqual(result["trace"]["skill_load_counts"]["model_requested"], 1)

    def test_timeout_with_weather_observation(self):
        self.sequence = [("read_skill", {"skill_id": "S5"}), self.weather()]
        result = self.with_timeout()
        self.assertEqual(result["state"], "partial")
        self.assertIn("70%", result["assistant_text"])
        evidence = next(t["observation_evidence_id"] for t in result["trace"]["tools"]
                        if t.get("name") == "weather_forecast")
        self.assertEqual(result["evidence_ids"], [evidence])
        self.assertEqual(result["trace"]["loaded_skill_ids"], ["S5"])

    def test_hotel_cancellation_delivery(self):
        self.sequence = [("read_skill", {"skill_id": "E3"}), ("hotel_search", {
            "place_id": "guiyang", "check_in": DAY, "nights": 1, "adults": 2, "rooms": 1})]
        result = self.ask("明天两位成人在贵阳市区住一晚，一间房，查酒店的入住总价和退订条件。")["result"]
        self.assertIn("免费取消", result["assistant_text"])
        self.assertIn("入住总价待核实", result["assistant_text"])
        with self.chat.repo.connection() as db:
            state = json.loads(db.execute("SELECT state_json FROM conversation_state WHERE conversation_id=?",
                                          (self.cid,)).fetchone()["state_json"])
        goal = next(g for g in state["task_state"]["goals"] if "hotel.search" in g["capability_ids"])
        self.assertEqual(goal["status"], "partial")
