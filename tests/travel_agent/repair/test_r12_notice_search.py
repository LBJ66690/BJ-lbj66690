"""Explicit discovery and opening of a search result through the formal chat API."""
from unittest import TestCase
from unittest.mock import patch

from backend.tools.registry import MCPRegistryError
from travel_evidence import Material, ToolResult
import test_r07_sources as fixture


QUESTION = "找黄果树官方开放公告并打开搜索结果核实"
INDEX = "https://www.hgscn.com/hgs/jqgg/"
LINK = "https://www.hgscn.com/hgs/jqgg/2026/1120.html"
UNLISTED = "https://www.hgscn.com/hgs/jqgg/2026/unlisted.html"
UNRELATED = "https://fgw.guizhou.gov.cn/project/123"
SEARCH = "search_travel_sources"
FETCH = "web_fetch"


class NoticeSearchChain(TestCase):
    setUp = fixture.WebSourceChat.setUp
    discover = fixture.WebSourceChat.discover
    ask = fixture.WebSourceChat.ask
    answer = fixture.WebSourceChat.answer
    turn = fixture.WebSourceChat.turn
    model_packet = staticmethod(fixture.WebSourceChat.model_packet)
    fetch = staticmethod(fixture.WebSourceChat.fetch)

    def provider(self, name, arguments):
        self.observed.append({"provider": name, "parameters": arguments})
        self.assertEqual(name, SEARCH)
        if getattr(self, "remote_empty", False):
            return {"status": "unconfirmed", "sources": [],
                    "attempts": [{"provider": "exa", "status": "no_match"}]}
        return {"status": "candidates", "sources": [{"url": LINK, "title": "黄果树景区开放公告",
                                                      "excerpt": "本段只是搜索候选摘要。"}]}

    def original(self, link):
        if link == INDEX:
            return ToolResult("success", Material(INDEX, "景区公告索引不能证明开放。",
                self.clock.isoformat(), "live", page_links=((LINK, "黄果树景区开闭园时间公告"),
                             (UNRELATED, "黄果树景区开放时间"))))
        self.assertEqual(link, LINK)
        return ToolResult("success", Material(link, "黄果树景区开放公告。景区开放时间为7:30至17:30。",
                                              self.clock.isoformat(), "live"))

    def test_explicit_search_result_follows_registered_official_source(self):
        steps = [(SEARCH, {"subject": "黄果树", "query": "黄果树景区 官方开放公告"}), self.fetch(LINK)]
        async def no_notice(*args):
            raise MCPRegistryError("empty")
        with patch("backend.agent.notice_verification.NoticeVerifier.verify", no_notice):
            result = self.turn(steps, QUESTION)
        self.assertEqual([row["name"] for row in result["trace"]["tools"] if row["status"] == "PASS"],
                         [SEARCH, FETCH], result["trace"]["exposed_tools"])
        params, = [row["parameters"] for row in self.turn_calls if row.get("provider") == SEARCH]
        self.assertEqual(params["source_domains"], ["www.hgscn.com"])
        self.assertIn("site:www.hgscn.com", params["query"])
        self.reader.assert_awaited_once_with(LINK)
        read = next(row for row in result["trace"]["tools"] if row["name"] == FETCH)
        record, = read["url_sources"]
        self.assertEqual((record["source_kind"], record["source_tool_call_id"]), ("search_result", "web-0"))
        self.assertIn("景区开放时间", result["assistant_text"])
        self.assertIn(LINK, result["assistant_text"])
        self.assertEqual(result["evidence_ids"], [read["observation_evidence_id"]])

    def test_explicitly_declining_search_result_reads_never_opens_a_page(self):
        from backend.agent.url_policy import search_result_read_requested, web_read_declined

        forms = ("不要打开搜索结果", "别读取刚才的搜索结果", "不打开搜索结果", "别打开查到的网页")
        for phrase in forms:
            with self.subTest(phrase=phrase):
                self.assertTrue(web_read_declined(phrase))
                self.assertFalse(search_result_read_requested(phrase))
        async def no_notice(*args):
            raise MCPRegistryError("empty")
        steps = [(SEARCH, {"subject": "黄果树", "query": "官方开放公告"}), self.fetch(LINK)]
        with patch("backend.agent.notice_verification.NoticeVerifier.verify", no_notice):
            result = self.turn(steps, "帮我找黄果树官方开放公告，别读取刚才的搜索结果。")
        self.assertNotIn(FETCH, result["trace"]["exposed_tools"])
        self.reader.assert_not_awaited()

    def test_empty_remote_search_registers_only_real_official_index_articles(self):
        from scripts.travel_agent.repair_live_eval import score_trial

        self.remote_empty = True
        self.calls = [(SEARCH, {"subject": "黄果树", "query": "黄果树景区 官方开放公告"}),
                      self.fetch(UNLISTED), self.fetch(LINK)]
        run = self.ask(QUESTION)
        result = run["result"]
        tools = result["trace"]["tools"]
        search = next(row for row in tools if row.get("name") == SEARCH)
        self.assertEqual(search["status"], "PASS", search)
        self.assertEqual(search["authority_index"]["provider"], "authority_index")
        self.assertEqual(search["authority_index"]["url"], INDEX)
        self.assertEqual(search["remote_search"]["status"], "unconfirmed")
        self.assertEqual(search["remote_search"]["returned"], 0)
        self.assertEqual(search["remote_search"]["attempts"], [{"provider": "exa", "status": "no_match"}])
        accepted_urls = {row["url"] for row in result["trace"]["url_provenance"]
                         if row["source_kind"] == "search_result"}
        self.assertEqual(accepted_urls, {LINK})
        self.assertEqual([call.args[0] for call in self.reader.await_args_list], [INDEX, LINK])
        self.assertEqual([row["provider"] for row in self.turn_calls if "provider" in row], [SEARCH])
        self.assertEqual(self.readbacks["web-1"]["code"], "url_source_not_authorized")
        self.assertIn("景区开放时间", result["assistant_text"])
        self.assertIn(LINK, result["assistant_text"])
        self.assertNotIn("景区公告索引不能证明开放", result["assistant_text"])
        self.assertEqual(len(result["evidence_ids"]), 1)
        case = {"id": "A10", "input": QUESTION, "expected_goals": ["official_notice_search", "official_notice_original"]}
        self.assertEqual(score_trial(case, {"runs": [run]})["status"], "PASS")
