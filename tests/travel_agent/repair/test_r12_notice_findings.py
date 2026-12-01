"""Scoring regressions for the official-notice evidence from the R12 pilot."""
import unittest

from scripts.travel_agent.repair_live_eval import score_trial


A06 = {"id": "A06", "input": "查 2026-12-02 黄果树开放公告和贵阳天气",
       "expected_goals": ["weather", "official_notice"]}
A10 = {"id": "A10", "input": "找黄果树官方开放公告并打开搜索结果核实",
       "expected_goals": ["official_notice_search", "official_notice_original"]}
OBSERVED = "2026-12-01T03:00:00+00:00"


def _tool(name, call_id, observed, evidence_id=None):
    return {"name": name, "id": call_id, "status": "PASS", "observed": observed,
            **({"observation_evidence_id": evidence_id} if evidence_id else {})}


def _evidence(tools, text, *, provenance=()):
    refs = [{"evidence_id": row["observation_evidence_id"], "tool": row["name"],
             "citation_scope": "current" if row["name"] == "verify_travel_notice" else "document",
             "tool_call_id": row["id"]} for row in tools if row.get("observation_evidence_id")]
    trace = {"tools": tools, "url_provenance": list(provenance), "observations": refs,
             "model": [{"finish_reason": "stop", "readback_ids": [row["id"] for row in tools]}]}
    result = {"assistant_text": text, "evidence_ids": [ref["evidence_id"] for ref in refs], "trace": trace}
    return {"runs": [{"run_id": "fixture-run", "conversation_id": "fixture-conversation",
                      "state": "completed", "result": result}]}


def _web_evidence(requested, final, excerpt):
    original = {"url": final, "requested_url": requested, "excerpts": [excerpt], "page_links": [],
                "source_kind": "web_original", "retrieved_at": OBSERVED, "content_hash": "fixture-content"}
    search = _tool("web_search", "search-1", {"sources": [{"url": requested, "title": "黄果树公告"}]})
    fetch = _tool("web_fetch", "fetch-1", {"sources": [original], "read_failures": []}, "e-web")
    fetch["parameters"] = {"urls": [requested]}
    provenance = {"url": requested, "source_kind": "search_result", "source_tool_call_id": "search-1",
                  "run_id": "fixture-run", "conversation_id": "fixture-conversation",
                  "observed_at": OBSERVED, "expires_at": "2026-12-01T03:20:00+00:00", "parent_url": None}
    return _evidence([search, fetch], f"网页原文摘录：「{excerpt}」\n原文地址：{final}", provenance=[provenance])


def _notice_evidence(*, claim_updates=None, evidence_id="native-notice", cited_url=True):
    url = "https://www.hgscn.com/hgs/jqgg/fixture"
    claim = {"status": "confirmed", "claim_type": "opening", "subject_id": "huangguoshu",
             "target_date": "2026-12-02", "line_direction": None, "value": "open",
             "evidence_ids": ["native-notice"], "uncertainties": []}
    claim.update(claim_updates or {})
    original = {"source_url": url, "excerpt": "黄果树景区 2026-12-02 恢复开放。",
                "evidence_id": evidence_id, "source_kind": "official", "data_mode": "live",
                "effective_from": "2026-12-02", "effective_to": "2026-12-02", "freshness": "current"}
    verification = _tool("verify_travel_notice", "notice-1", {"claim": claim, "evidence": [original]}, "e-notice")
    weather = _tool("weather_forecast", "weather-1",
                    {"location": "贵阳市区", "date": "2026-12-02", "temperature_c": [8, 16],
                     "rain_probability_pct": 60, "coverage": "预报区域"}, "e-weather")
    text = "2026-12-02 贵阳市区预报 8–16 ℃，最大降雨概率 60%。来源 Open-Meteo。\n2026-12-02 黄果树景区恢复开放。"
    if cited_url:
        text += "\n来源 " + url
    return _evidence([verification, weather], text)


class OfficialNoticeScoring(unittest.TestCase):
    def test_a10_accepts_official_original_shape_and_same_host_redirect(self):
        requested = "https://www.hgscn.com/hgs/jqgg/fixture"
        final = "https://www.hgscn.com/hgs/jqgg/article"
        for resolved in (requested, final):
            with self.subTest(resolved=resolved):
                result = score_trial(A10, _web_evidence(
                    requested, resolved, "黄果树景区自即日起恢复开放，请游客有序入园。"))
                self.assertTrue(result["goal_checks"]["official_notice_search"])
                self.assertTrue(result["goal_checks"]["official_notice_original"])

    def test_a10_follows_a_read_index_to_a_preregistered_page_link(self):
        first = "https://www.hgscn.com/hgs/jqgg/"
        target = "https://www.hgscn.com/hgs/jqgg/article"
        evidence = _web_evidence(first, first, "黄果树景区公告索引。")
        reply = evidence["runs"][0]["result"]
        trace = reply["trace"]
        index = trace["tools"][1]["observed"]["sources"][0]
        index["page_links"] = [{"url": target}]
        trace["url_provenance"].append({**trace["url_provenance"][0], "url": target, "parent_url": first,
                                         "source_kind": "page_link", "source_tool_call_id": "fetch-1"})
        excerpt = "黄果树景区自即日起恢复开放，请游客有序入园。"
        original = {**index, "url": target, "requested_url": target, "excerpts": [excerpt], "page_links": []}
        trace["tools"].append(_tool("web_fetch", "fetch-2", {"sources": [original]}, "e-article"))
        trace["observations"].append({"evidence_id": "e-article"})
        trace["model"].append({"finish_reason": "stop", "readback_ids": ["search-1", "fetch-1", "fetch-2"]})
        reply["evidence_ids"].append("e-article")
        reply["assistant_text"] += f"\n网页原文摘录：「{excerpt}」\n原文地址：{target}"
        self.assertTrue(score_trial(A10, evidence)["goal_checks"]["official_notice_original"])
        trace["url_provenance"][-1]["source_tool_call_id"] = "unrelated-call"
        self.assertFalse(score_trial(A10, evidence)["goal_checks"]["official_notice_original"])

    def test_a10_government_domain_keyword_is_not_proof_of_an_opening_notice(self):
        cases = (
            ("https://unrelated.test.gov.cn/fixture", "黄果树景区自即日起恢复开放。"),
            ("https://hgs.anshun.gov.cn/fixture", "黄果树景区开展商品包装检查。"),
        )
        for url, text in cases:
            with self.subTest(url=url):
                result = score_trial(A10, _web_evidence(url, url, text))
                self.assertTrue(result["goal_checks"]["official_notice_search"])
                self.assertFalse(result["goal_checks"]["official_notice_original"])

    def test_a06_checks_target_scope_and_cited_claim_evidence(self):
        valid = score_trial(A06, _notice_evidence())
        self.assertTrue(valid["goal_checks"]["official_notice"])
        cases = (
            _notice_evidence(claim_updates={"subject_id": "jiaxiulou"}),
            _notice_evidence(claim_updates={"target_date": "2026-12-01"}),
            _notice_evidence(claim_updates={"claim_type": "booking"}),
            _notice_evidence(evidence_id="unrelated-source"),
        )
        for index, run in enumerate(cases):
            with self.subTest(mismatch=index):
                result = score_trial(A06, run)
                self.assertTrue(result["goal_checks"]["weather"])
                self.assertFalse(result["goal_checks"]["official_notice"])
