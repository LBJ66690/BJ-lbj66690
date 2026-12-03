import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from backend.agent.knowledge import KnowledgeBase, NAME
from backend.agent.observations import citation_scope
from backend.agent.runtime import partial_from_observations, web_verification_reply, with_notice_source


class WeatherAndKnowledge(unittest.TestCase):
    def test_old_travel_experience_remains_available_in_a_current_notice_question(self):
        path = Path(__file__).resolve().parents[3] / "data/guizhou_kb_snapshot.json"
        with patch("backend.agent.knowledge.load_vectors", return_value=None):
            knowledge = KnowledgeBase(path)
        question = "查黄果树明天是否开放、天气如何，再找以前游客安排游览顺序的经验。"
        query = {"query": "黄果树三个景区的游览顺序与返程"}
        self.assertFalse(knowledge.search(query, question)["hits"])
        result = knowledge.search({**query, "historical_only": True}, question)
        self.assertTrue(result["hits"])
        self.assertTrue(result["historical_only"])
        self.assertTrue(result["freshness_notice"])
        self.assertEqual(citation_scope(NAME, result, "ok", datetime.now(timezone.utc)), "document")
        current = knowledge.search({"query": "黄果树明天是否开放", "historical_only": True}, question)
        self.assertFalse(current["hits"])
        private = knowledge.search({**query, "historical_only": True}, "查询私人手机号")
        self.assertFalse(private["hits"])

    def test_notice_links_retain_their_source_and_verdict(self):
        url = "https://www.hgscn.com/test"
        for mode, kind, status, label in [
                ("live", "official", "confirmed", "已核实"),
                ("live", "official", "unconfirmed", "适用性待核实"),
                ("snapshot", "official", "unconfirmed", "历史快照"),
                ("snapshot", "provider_excerpt", "unconfirmed", "供应商摘录")]:
            with self.subTest(mode=mode, kind=kind, status=status):
                row = {"name": "verify_travel_notice", "status": "PASS", "observed": {
                    "claim": {"status": status, "evidence_ids": ["source1"] if status == "confirmed" else []},
                    "evidence": [{"source_url": url, "excerpt": "开园时间", "source_kind": kind,
                                  "data_mode": mode, "evidence_id": "source1"}]}}
                text = with_notice_source("查到这些资料。", [row])
                self.assertIn(label, text)
                self.assertEqual(text.count(url), 1)

    def test_read_notice_is_preserved_after_searching_for_a_source(self):
        report = {"claim": {"status": "confirmed", "evidence_ids": ["source1"]}, "evidence": [{
            "source_url": "https://www.hgscn.com/test", "excerpt": "开园时间", "source_kind": "official",
            "data_mode": "live", "evidence_id": "source1"}]}
        trace = {"tools": [{"name": "search_travel_sources", "status": "PASS", "observed": {}},
                           {"name": "verify_travel_notice", "status": "PASS", "observed": report,
                            "observation_evidence_id": "notice"}]}
        self.assertIsNone(web_verification_reply("核对黄果树官方原文，天气也查一下", "run", "completed",
                                                 trace, []))

    def test_missing_weather_and_empty_knowledge_are_identified_separately(self):
        rows = [{"name": "weather_forecast", "status": "FAIL", "error": "out_of_window",
                 "parameters": {"place": "贵阳", "date": "2027-03-01"}},
                {"name": NAME, "status": "PASS", "observed": {"hits": [], "reason": "库里没有相关游记"}}]
        text = partial_from_observations(rows, ending="")
        self.assertIn("预报范围", text)
        self.assertIn("贵阳", text)
        self.assertIn("2027-03-01", text)
        self.assertIn("库里没有相关游记", text)
