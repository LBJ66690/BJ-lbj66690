"""Offline reproduction of date-scoped opening announcements discovered from official indexes."""
from datetime import datetime
import unittest
from unittest.mock import AsyncMock, patch

from backend.agent.dates import use_time
from backend.agent.notice_verification import NoticeVerifier
from travel_evidence import Material, ToolResult


INDEX = "https://www.hgscn.com/hgs/jqgg/"
SOURCE = "https://www.hgscn.com/hgs/jqgg/20261201/opening.html"
UNRELATED = "https://fgw.guizhou.gov.cn/archive/project-approval.html"
NOW = datetime.fromisoformat("2026-12-01T10:00:00+08:00")
ARGS = {"subject": "黄果树景区", "target_date": "2026-12-02", "claim_type": "opening"}
QUESTION = "查 2026-12-02 黄果树开放公告和贵阳天气。"
SEARCH_SPEC = {"original_name": "search_travel_sources", "alias": "search_travel_sources", "service_id": "travel-search"}
OPENING = "黄果树景区自2026年12月2日至2026年12月4日恢复开放。"


class DatedOfficialIndex(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.read = AsyncMock(side_effect=self.read_fixture)
        self.search = AsyncMock(return_value={
            "status": "candidates", "sources": [{"url": UNRELATED, "title": "项目工程批复", "provider": "exa"}],
            "attempts": [{"provider": "exa", "status": "matched"}],
        })
        self.enterContext(patch("backend.agent.notice_verification.PublicOriginalReader", return_value=self.read))
        self.enterContext(use_time(NOW))
        self.verifier = NoticeVerifier([SEARCH_SPEC], self.search)
        self.index_status = "success"
        self.original_text = OPENING

    def read_fixture(self, url):
        if url == INDEX:
            if self.index_status != "success":
                return ToolResult(self.index_status, provider="fixture")
            data = Material(url, "公告索引。目录文字本身不能证明开放。", NOW.isoformat(), "live",
                            page_links=((SOURCE, "黄果树景区2026年12月2日起恢复开放的公告"),
                                        (UNRELATED, "黄果树景区工程项目批复")))
            return ToolResult("success", data, provider="fixture")
        if url == SOURCE:
            return ToolResult("success", Material(url, self.original_text, NOW.isoformat(), "live"), provider="fixture")
        return ToolResult("empty", provider="fixture")

    async def test_uses_registered_index_and_reads_original_for_target_day(self):
        report = await self.verifier.verify(ARGS, QUESTION)
        self.assertEqual(report["claim"]["status"], "confirmed")
        self.assertEqual([call.args[0] for call in self.read.await_args_list], [INDEX, SOURCE])
        self.search.assert_not_awaited()
        self.assertTrue(any(row["provider"] == "authority_index" for row in report["stages"]))
        row, = [item for item in report["evidence"] if item["evidence_id"] in report["claim"]["evidence_ids"]]
        self.assertEqual((row["source_url"], row["effective_from"], row["effective_to"]),
                         (SOURCE, "2026-12-02", "2026-12-04"))

    async def test_does_not_promote_index_title_or_older_original_to_current(self):
        self.original_text = "黄果树景区2025年12月2日恢复开放。"
        report = await self.verifier.verify(ARGS, QUESTION)
        self.assertEqual(report["claim"]["status"], "unconfirmed")
        self.assertEqual(report["claim"]["evidence_ids"], [])
        self.assertTrue(any(row["source_url"] == SOURCE for row in report["evidence"]))
        self.assertFalse(any(row["source_url"] == INDEX for row in report["evidence"]))

    async def test_empty_index_falls_back_to_topic_search_on_the_registered_host(self):
        self.index_status = "empty"
        report = await self.verifier.verify(ARGS, QUESTION)
        self.assertEqual(report["claim"]["status"], "unconfirmed")
        self.assertEqual([call.args[0] for call in self.read.await_args_list], [INDEX, UNRELATED])
        self.search.assert_awaited_once()
        payload = self.search.await_args.args[1]
        self.assertIn("site:www.hgscn.com", payload["query"])
        self.assertIn("2026-12-02", payload["query"])
        self.assertIn("黄果树", payload["subject_aliases"])

    async def test_explicit_user_source_stays_the_entire_evidence_scope(self):
        report = await self.verifier.verify({**ARGS, "known_urls": [SOURCE]}, QUESTION + " " + SOURCE)
        self.assertEqual(report["claim"]["status"], "confirmed")
        self.read.assert_awaited_once_with(SOURCE)
        self.search.assert_not_awaited()
