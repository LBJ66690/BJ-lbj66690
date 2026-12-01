"""One Beijing date reference through the formal message and supplier path."""
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import test_r04_conditions as cases

FROZEN = datetime.fromisoformat("2026-12-04T10:00:00+08:00")


class BeijingDates(unittest.TestCase):
    def test_t10_02_weekdays_and_structured_interval(self):
        from backend.agent.dates import date_spans, question_dates
        self.assertEqual(question_dates("明天去贵阳，下周一再去青岩", now=FROZEN),
                         {"2026-12-05", "2026-12-07"})
        spans = date_spans("2026年12月30日至2027年1月2日", now=FROZEN)
        span, = spans
        self.assertEqual((span.start.isoformat(), span.end.isoformat()), ("2026-12-30", "2027-01-02"))
        self.assertEqual(question_dates("12月4日至7日", now=FROZEN), {"2026-12-04", "2026-12-07"})
        self.assertEqual(question_dates("12月31日至1月2日", now=FROZEN), {"2026-12-31", "2027-01-02"})
        self.assertEqual(question_dates("本周一", now=FROZEN), {"2026-11-30"})
        sunday = FROZEN + timedelta(days=2)
        self.assertEqual(question_dates("周六", now=sunday), {"2026-12-12"})
        self.assertEqual(question_dates("2025年12月3日的记录", now=FROZEN), {"2025-12-03"})

    def test_t10_03_new_year_boundary(self):
        from backend.agent.notice_verification import question_dates
        end = datetime.fromisoformat("2026-12-31T23:59:00+08:00")
        self.assertEqual(question_dates("明天", now=end), {"2027-01-01"})
        self.assertEqual(question_dates("下周一", now=end), {"2027-01-04"})

    def test_t10_04_query_conditions_uses_supplied_instant(self):
        from backend.agent.chat_conditions import query_conditions
        from backend.agent.memory import empty_state
        instant = datetime(2026, 12, 4, 17, tzinfo=timezone.utc)
        query, _, _, _ = query_conditions("明天在贵阳市区找酒店住一晚，一间房。", empty_state(), None, instant)
        self.assertEqual(query["hotel_fields"]["check_in"], "2026-12-06")


class ChatDates(unittest.TestCase):
    setUp = cases.fixture.setUp
    discover = cases.fixture.discover
    ask = cases.fixture.ask
    model_packet = staticmethod(cases.fixture.model_packet)
    providers = cases.GoalConditions.providers

    def provider(self, name, args):
        result = cases.fixture.provider(self, name, args)
        if name == "weather_forecast":
            result["daily"]["time"] = [args["start_date"]]
        return result

    def answer(self, messages, **kwargs):
        self.prompt = messages[0]["content"]
        reads = [json.loads(row["content"]) for row in messages if row["role"] == "tool"]
        offered = {spec["function"]["name"] for spec in kwargs.get("tools") or []}
        if len(reads) < len(self.actions):
            name, args = self.actions[len(reads)]
            if name in offered and kwargs["tool_choice"] != "none":
                return self.model_packet(tool_calls=[{"id": f"date-{len(reads)}", "type": "function",
                                                       "function": {"name": name, "arguments": json.dumps(args)}}])
        return self.model_packet(content=json.dumps({"kind": "answer", "text": "查好了。",
                 "uncertainties": [], "evidence_ids": [r["evidence_id"] for r in reads if r.get("evidence_id")]}))

    def test_t10_01_confirmed_date_is_sent_unmodified(self):
        self.actions = [("weather_forecast", {"place": "贵阳", "date": "2026-12-05"})]
        with patch("backend.agent.dates._system_now", return_value=FROZEN.astimezone(timezone.utc)):
            result = self.ask("请查2026年12月5日贵阳天气。")["result"]
        self.assertEqual(result["state"], "completed")
        self.assertEqual(self.providers()["weather_forecast"]["start_date"], "2026-12-05")
        self.assertIn("2026-12-04T10:00:00+08:00", self.prompt)
        self.assertIn("2026-12-05", result["assistant_text"])

    def test_t10_02_formal_weather_request_retains_both_days(self):
        self.actions = [("weather_forecast", {"place": "贵阳", "date": "2026-12-05"}),
                        ("weather_forecast", {"place": "青岩古镇", "date": "2026-12-07"})]
        with patch("backend.agent.dates._system_now", return_value=FROZEN):
            result = self.ask("明天去贵阳，下周一再去青岩古镇，分别查天气。")["result"]
        calls = [row["parameters"]["start_date"] for row in self.turn_calls if row.get("provider") == "weather_forecast"]
        self.assertEqual(calls, ["2026-12-05", "2026-12-07"])
        self.assertIn("2026-12-05", result["assistant_text"])
        self.assertIn("2026-12-07", result["assistant_text"])

    def test_t10_05_weather_and_rail_window_do_not_dispatch(self):
        with patch("backend.agent.dates._system_now", return_value=FROZEN):
            for name, question, args in (
                ("weather_forecast", "请查2027年1月20日贵阳天气。", {"place": "贵阳", "date": "2027-01-20"}),
                ("get-tickets", "查2027年1月20日上海虹桥站到贵阳北站的高铁，2位成人。", {
                    "origin": "上海虹桥站", "destination": "贵阳北站", "date": "2027-01-20"}),
            ):
                with self.subTest(tool=name):
                    self.actions = [(name, args)]
                    result = self.ask(question)["result"]
                    self.assertFalse(self.providers())
                    self.assertIn("窗口", result["assistant_text"])
                    self.assertEqual(result["evidence_ids"], [])
