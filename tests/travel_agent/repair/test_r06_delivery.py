"""R06 delivery and refresh tests through the authenticated message endpoint."""
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from backend.config import RuntimeSettings
from travel_evidence import Material, ToolResult
import test_r04_conditions as cases

URL = "https://www.guiyang.gov.cn/test-notice"
NOTICE = "verify_travel_notice"
WEATHER = "weather_forecast"


class NoticeDelivery(unittest.TestCase):
    discover = cases.fixture.discover
    provider = cases.fixture.provider
    ask = cases.fixture.ask
    answer = cases.GoalSelection.answer
    model_packet = staticmethod(cases.fixture.model_packet)
    goals = cases.GoalConditions.goals

    def setUp(self):
        cases.fixture.setUp(self)
        self.chat.settings = RuntimeSettings({"TRAVEL_EVIDENCE_MODE": "cache_first"}, {})
        self.now = datetime.now(ZoneInfo("Asia/Shanghai"))
        self.reader = AsyncMock()
        self.enterContext(patch("backend.agent.notice_verification.PublicOriginalReader", return_value=self.reader))

    def material(self, day, timestamp, text):
        return ToolResult("success", Material(URL, f"甲秀楼{day}{text}。", timestamp, "live"), provider="fixture")

    def query(self, *, weather, refresh=False, day=cases.DAY, notice_first=False):
        question = f"{day}甲秀楼开放吗？请核对官方公告"
        if refresh:
            question += "，重新查最新原文"
        if weather:
            question += "，同时查甲秀楼的天气"
        self.calls = [(NOTICE, {"subject": "甲秀楼", "claim_type": "opening", "target_date": day,
                                "known_urls": [URL]})]
        if weather:
            self.calls.insert(1 if notice_first else 0, (WEATHER, {"place": "甲秀楼", "date": day}))
        return self.ask(question + "。" + URL)["result"]

    @staticmethod
    def trace(result, name):
        return next(row for row in result["trace"]["tools"] if row.get("name") == name)

    def test_t06_09_timeout_preserves_weather(self):
        self.reader.return_value = ToolResult("timeout", provider="fixture")
        result = self.query(weather=True)
        self.reader.assert_awaited_once_with(URL)
        self.assertEqual(result["state"], "partial")
        self.assertIn("8.1–16.3 ℃", result["assistant_text"])
        self.assertIn("甲秀楼", result["assistant_text"])
        self.assertIn("超时", result["assistant_text"])
        self.assertIn("待核实", result["assistant_text"])
        self.assertEqual(result["evidence_ids"], [self.trace(result, WEATHER)["observation_evidence_id"]])
        goals = self.goals()
        self.assertEqual(goals["weather.forecast"]["status"], "satisfied")
        self.assertIn(goals["notice.verify"]["status"], {"unavailable", "unconfirmed"})
        self.assertIn("timeout", goals["notice.verify"]["blocked_reason"])
        self.assertEqual(goals["notice.verify"]["evidence_ids"], [])

    def test_t06_09_timeout_retains_historical_original(self):
        earlier = (date.fromisoformat(cases.DAY) - timedelta(days=1)).isoformat()
        old_at = (self.now - timedelta(minutes=5)).isoformat()
        self.reader.side_effect = [self.material(earlier, old_at, "正常开放"), ToolResult("timeout", provider="fixture")]
        self.query(weather=False, day=earlier)
        result = self.query(weather=True, refresh=True)
        self.assertEqual(self.reader.await_count, 2)
        self.assertEqual(result["state"], "partial")
        self.assertIn("8.1–16.3 ℃", result["assistant_text"])
        self.assertIn(earlier, result["assistant_text"])
        self.assertIn("正常开放", result["assistant_text"])
        self.assertIn("超时", result["assistant_text"])
        self.assertIn("待核实", result["assistant_text"])
        self.assertIn(URL, result["assistant_text"])
        report = self.trace(result, NOTICE)["observed"]
        self.assertEqual(report["claim"]["status"], "unconfirmed")
        self.assertEqual(report["evidence"][0]["retrieved_at"], old_at)
        goals = self.goals()
        self.assertEqual(goals["weather.forecast"]["status"], "satisfied")
        self.assertIn(goals["notice.verify"]["status"], {"unavailable", "unconfirmed"})

    def test_t06_10_notice_then_weather(self):
        stamp = (self.now - timedelta(minutes=1)).isoformat()
        self.reader.return_value = self.material(cases.DAY, stamp, "正常开放")
        result = self.query(weather=True, notice_first=True)
        self.reader.assert_awaited_once_with(URL)
        traces = [r for r in result["trace"]["tools"] if r.get("status") == "PASS"]
        self.assertEqual([r["name"] for r in traces], [NOTICE, WEATHER])
        self.assertIn("开放", result["assistant_text"])
        self.assertIn(URL, result["assistant_text"])
        self.assertIn("8.1–16.3 ℃", result["assistant_text"])
        self.assertEqual(set(result["evidence_ids"]), {r["observation_evidence_id"] for r in traces})
        self.assertEqual({g["status"] for g in self.goals().values()}, {"satisfied"})

    def test_t06_10_malformed_final_preserves_citation(self):
        initial_answer = self.answer

        def malformed_after_read(messages, **kwargs):
            if any(row["role"] == "tool" for row in messages):
                return self.model_packet(content="format-error")
            return initial_answer(messages, **kwargs)

        self.chat.model.turn.side_effect = malformed_after_read
        stamp = (self.now - timedelta(minutes=1)).isoformat()
        self.reader.return_value = self.material(cases.DAY, stamp, "正常开放")
        result = self.query(weather=False)
        self.reader.assert_awaited_once_with(URL)
        self.assertEqual(result["state"], "partial")
        self.assertIn(URL, result["assistant_text"])
        self.assertIn("开放", result["assistant_text"])
        evidence = self.trace(result, NOTICE)["observation_evidence_id"]
        self.assertEqual(result["evidence_ids"], [evidence])

    def test_t06_11_refresh_updates_source(self):
        earlier = (date.fromisoformat(cases.DAY) - timedelta(days=1)).isoformat()
        first = (self.now - timedelta(minutes=5)).isoformat()
        second = (self.now - timedelta(seconds=1)).isoformat()
        self.reader.side_effect = [self.material(earlier, first, "正常开放"),
                                   self.material(cases.DAY, second, "暂停开放")]
        initial = self.trace(self.query(weather=False, day=earlier), NOTICE)["observed"]
        self.assertEqual(initial["claim"]["status"], "confirmed")
        self.assertEqual(initial["evidence"][0]["retrieved_at"], first)
        refreshed = self.query(weather=False, refresh=True)
        report = self.trace(refreshed, NOTICE)["observed"]
        self.assertEqual(self.reader.await_count, 2)
        self.assertEqual(report["claim"]["status"], "contradicted")
        self.assertEqual((report["source_mode"], report["data_mode"]), ("cache_first", "live"))
        self.assertEqual(report["evidence"][0]["read_at"], second)
        self.assertEqual(report["evidence"][0]["retrieved_at"], second)
        self.assertIn("暂停开放", refreshed["assistant_text"])
        self.assertIn(URL, refreshed["assistant_text"])
