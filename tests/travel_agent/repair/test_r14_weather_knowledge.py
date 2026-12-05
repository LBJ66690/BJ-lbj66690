import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from backend.agent.knowledge import KnowledgeBase, NAME
from backend.agent.observations import citation_scope
from backend.agent.runtime import partial_from_observations, web_verification_reply, with_notice_source


class WeatherAndKnowledge(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[3] / "data/guizhou_kb_snapshot.json"
        with patch("backend.agent.knowledge.load_vectors", return_value=None):
            self.knowledge = KnowledgeBase(path)

    def test_lookup_requested_now_still_searches_the_real_local_corpus(self):
        question = "现在请查一下本地知识库有没有甲秀楼几个步行入口的资料。"
        result = self.knowledge.search({"query": "甲秀楼步行"}, question)
        self.assertEqual(result["retrieval_mode"], "lexical_only")
        self.assertEqual(result.get("retrieval_status"), "hits_found")
        self.assertEqual(result.get("evidence_status"), "hits_available")
        self.assertTrue(result["hits"])
        self.assertFalse(result["historical_only"])

    def test_old_travel_experience_remains_available_in_a_current_notice_question(self):
        question = "查黄果树明天是否开放、天气如何，再找以前游客安排游览顺序的经验。"
        query = {"query": "黄果树三个景区的游览顺序与返程"}
        self.assertTrue(self.knowledge.search(query, question)["hits"])
        result = self.knowledge.search({**query, "historical_only": True}, question)
        self.assertTrue(result["hits"])
        self.assertTrue(result["historical_only"])
        self.assertEqual(result.get("evidence_status"), "historical_only")
        self.assertTrue(result["freshness_notice"])
        self.assertEqual(citation_scope(NAME, result, "ok", datetime.now(timezone.utc)), "document")
        private = self.knowledge.search({**query, "historical_only": True}, "查询私人手机号")
        self.assertFalse(private["hits"])
        self.assertEqual(private.get("retrieval_status"), "not_queried")

    def test_current_fact_still_performs_retrieval_and_keeps_historical_scope(self):
        question = "黄果树今天门票多少钱？以前出票和游览从哪里开始？"
        result = self.knowledge.search({"query": "黄果树今天门票多少钱，三个景区游览顺序与返程",
                                        "freshness_requirement": "historical"}, question)
        self.assertEqual(result["retrieval_mode"], "lexical_only")
        self.assertEqual(result.get("retrieval_status"), "hits_found")
        self.assertEqual(result.get("evidence_status"), "current_data_requires_verification")
        self.assertTrue(result["historical_only"])
        self.assertTrue(result["hits"])
        self.assertTrue(result["freshness_notice"])

    def test_implicit_current_price_and_availability_require_verification(self):
        for query in ("黄果树门票现价", "黄果树门票有没有票", "黄果树明日天气", "黄果树最新公告"):
            with self.subTest(query=query):
                result = self.knowledge.search({"query": query, "freshness_requirement": "historical"}, query)
                self.assertEqual(result.get("evidence_status"), "current_data_requires_verification")

    def test_comparison_keeps_the_place_in_an_explicitly_scoped_lookup(self):
        question = "一位游客的旧游记写了黄果树三个景区的游览顺序与返程，能把那次经历当作今天甲秀楼开放的证据吗？"
        fields = ({"freshness_requirement": "current"}, {"freshness_requirement": "historical"},
                  {"historical_only": True})
        for field in fields:
            with self.subTest(field=field):
                result = self.knowledge.search({"query": "甲秀楼步行入口今天开放", **field}, question)
                self.assertTrue(result["hits"])
                self.assertTrue(all("甲秀楼" in hit["title"] for hit in result["hits"]))
                self.assertEqual(result.get("evidence_status"), "current_data_requires_verification")

    def test_distinguishes_empty_scope_unmatched_candidates_and_current_evidence(self):
        for arguments, retrieval, evidence in (
            ({"query": "未知入口", "city": "离库测试城市"}, "queried_no_hits", "queried_no_hits"),
            ({"query": "䶺䶻䶼"}, "hits_insufficient", "hits_insufficient"),
            ({"query": "䶺䶻䶼", "freshness_requirement": "current"},
             "hits_insufficient", "current_data_requires_verification"),
        ):
            with self.subTest(arguments=arguments):
                result = self.knowledge.search(arguments, arguments["query"])
                self.assertEqual(result["retrieval_mode"], "lexical_only")
                self.assertEqual(result.get("retrieval_status"), retrieval)
                self.assertEqual(result.get("evidence_status"), evidence)
                self.assertFalse(result["hits"])
                self.assertTrue(result["reason"])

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
