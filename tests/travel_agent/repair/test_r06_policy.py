"""R06 dated originals, scope, conflicts and standing-policy transport."""
import unittest
from datetime import datetime
from unittest.mock import AsyncMock, patch

from backend.agent.notice_verification import NoticeVerifier
from backend.agent.official_corpus import OfficialCorpus
from travel_evidence import Material, ToolResult

NOW = datetime.fromisoformat("2026-12-01T10:00:00+08:00")
URL = "https://www.guiyang.gov.cn/notice"
DAY = "2026-12-02"
TOOL = {"original_name": "search_travel_sources", "service_id": "travel-search", "alias": "search"}


def original(text, url=URL, mode="snapshot", timestamp=None):
    return Material(url, text, timestamp or NOW.isoformat(), mode,
                    blocks=({"kind": "paragraph", "block": 1, "text": text},))


def corpus(*records):
    store = OfficialCorpus.__new__(OfficialCorpus)
    store.version = "fixture"
    store.originals = {row.url: row for row in records}
    return store


class Policy(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch("backend.agent.notice_verification.clock", return_value=NOW))
        self.call = AsyncMock(side_effect=AssertionError("unexpected MCP call"))

    async def dated(self, verifier, subject="甲秀楼", words="开放吗", urls=(URL,)):
        question = f"请查官方公告，{subject}{DAY}{words}？" + " ".join(urls)
        return await verifier.verify({"subject":subject,"target_date":DAY},question)

    async def test_default_chat_research_reads_applicable_local_official_material_before_network(self):
        url = "https://www.libo.gov.cn/notice"
        line = "荔波站始发至终点小七孔东门，末班车运营时间18:00。"
        doc = original("2026年12月1日至2026年12月31日执行：" + line, url)
        verifier = NoticeVerifier([], self.call, official=corpus(doc), prefer_official=True)
        reader = AsyncMock(return_value=ToolResult("empty"))
        with patch("backend.agent.policy_research.PublicOriginalReader", return_value=reader):
            question = f"荔波站到小七孔东门的公共交通接驳班次公告 {url}"
            report = await verifier.verify({"subject":"荔波站"}, question)
            reader.assert_not_awaited()
            self.assertEqual(report["claim"]["status"], "unconfirmed")
            self.assertIn(line, report["evidence"][0]["excerpt"])
            await verifier.verify({"subject":"荔波站"}, question + " 请联网刷新")
            reader.assert_awaited_once_with(url)
        self.call.assert_not_awaited()

    async def test_fresh_official_snapshot_remains_unconfirmed_for_dated_claim(self):
        doc = original("甲秀楼2026年12月1日至2026年12月31日正常开放。")
        reader = AsyncMock(return_value=ToolResult("empty"))
        with patch("backend.agent.notice_verification.PublicOriginalReader", return_value=reader):
            verifier = NoticeVerifier([], self.call, official=corpus(doc), evidence_mode="cache_first")
            report = await self.dated(verifier)
        reader.assert_awaited_once_with(URL)
        self.assertEqual(report["claim"]["status"], "unconfirmed")
        self.assertIsNone(report["claim"]["value"])
        self.assertTrue(report["evidence"])

    async def test_t06_04(self):
        old = original("甲秀楼2025年12月1日至2025年12月31日正常开放。")
        reader = AsyncMock(return_value=ToolResult("timeout"))
        with patch("backend.agent.notice_verification.PublicOriginalReader", return_value=reader):
            report = await self.dated(NoticeVerifier([], self.call, official=corpus(old), evidence_mode="cache_first"))
        reader.assert_awaited_once_with(URL)
        self.assertEqual(report["claim"]["status"], "unconfirmed")
        row, = report["evidence"]
        self.assertEqual((row["data_mode"],row["effective_to"],row["read_at"]),
                         ("snapshot","2025-12-31",old.retrieved_at))
        published = original("甲秀楼发布时间：2026年12月2日。景区正常开放。", mode="live")
        reader.return_value = ToolResult("success", published)
        with patch("backend.agent.notice_verification.PublicOriginalReader", return_value=reader):
            result = await self.dated(NoticeVerifier([],self.call))
        self.assertEqual(result["claim"]["status"],"unconfirmed")

    async def test_t06_05(self):
        cases = [
            ("梵净山", "东门末班车几点", "西门末班车 18:00", "https://fanjingshan.gz.cn/notice"),
            ("贵阳北站", "贵阳北站往延安西路末班车几点", "延安西路往贵阳北站末班车 18:00", URL)]
        for subject, wanted, seen, url in cases:
            with self.subTest(wanted=wanted):
                material = original(f"{subject}2026年12月1日起{seen}。",url,"live")
                reader = AsyncMock(return_value=ToolResult("success",material))
                with patch("backend.agent.notice_verification.PublicOriginalReader",return_value=reader):
                    report = await self.dated(NoticeVerifier([],self.call),subject,wanted,(url,))
                self.assertEqual(report["claim"]["status"],"unconfirmed")
                self.assertFalse(report["claim"]["evidence_ids"])

    async def test_t06_06(self):
        old = original("甲秀楼2026年12月1日至2026年12月31日暂停开放。",timestamp="2026-11-30T10:00:00+08:00")
        new = original("甲秀楼2026年12月1日至2026年12月31日正常开放。",mode="live")
        reader = AsyncMock(return_value=ToolResult("success",new))
        with patch("backend.agent.notice_verification.PublicOriginalReader",return_value=reader):
            report = await self.dated(NoticeVerifier([],self.call,official=corpus(old)))
        self.assertEqual(report["claim"]["status"],"conflicted")
        self.assertEqual(report["claim"]["target_date"], DAY)
        self.assertEqual({r["observed_value"] for r in report["evidence"]},{"closed","open"})
        self.assertEqual(len(set(report["claim"]["evidence_ids"])),2)
        self.assertIsNone(report["claim"]["value"])

    async def test_t06_07(self):
        self.call.side_effect = None
        self.call.return_value = {"sources":[{"url":URL,"excerpt":"甲秀楼2026年12月2日暂停开放。"}],
                                  "attempts":[{"provider":"fixture","status":"matched"}],"status":"matched"}
        reader = AsyncMock(return_value=ToolResult("empty"))
        with patch("backend.agent.notice_verification.PublicOriginalReader",return_value=reader):
            report = await self.dated(NoticeVerifier([TOOL],self.call),urls=())
        self.call.assert_awaited_once()
        reader.assert_awaited_once_with(URL)
        self.assertTrue(report["summary_candidates"])
        self.assertEqual(report["claim"]["status"],"unconfirmed")
        self.assertFalse(report["evidence"])

    async def test_t06_08(self):
        verifier = NoticeVerifier([TOOL],self.call,evidence_mode="offline",official=corpus())
        with patch("backend.agent.policy_research.PublicOriginalReader") as reader:
            report = await verifier.verify({"subject":"荔波站"}, "请核对从荔波站到小七孔东门的公共交通接驳班次公告。")
        reader.assert_not_called()
        self.call.assert_not_awaited()
        self.assertEqual(report["source_mode"],"offline")
        self.assertEqual(report["mode"],"research")
        self.assertEqual(report["claim"]["status"],"unconfirmed")

    async def test_t06_06_cache_refresh_retains_conflict(self):
        from travel_evidence import EvidenceCache
        old = original("甲秀楼2026年12月2日暂停开放。", mode="live")
        new = original("甲秀楼2026年12月2日正常开放。", mode="live")
        cache = EvidenceCache()
        cache.put(old, "2026-12-01T10:25:00+08:00")
        reader = AsyncMock(return_value=ToolResult("success",new))
        verifier = NoticeVerifier([], self.call, cache=cache, evidence_mode="cache_first")
        with patch("backend.agent.notice_verification.PublicOriginalReader",return_value=reader):
            first = await self.dated(verifier)
            reader.assert_not_awaited()
            second = await self.dated(verifier,words="开放吗，请重新查")
        self.assertEqual(first["claim"]["status"],"contradicted")
        self.assertEqual(second["claim"]["status"],"conflicted")
        self.assertEqual({row["observed_value"] for row in second["evidence"]},{"closed","open"})

    async def test_t06_04_publication_precedes_effective_date(self):
        reader = AsyncMock(return_value=ToolResult("success",original(
            "甲秀楼2026年12月2日发布公告，景区正常开放。",mode="live")))
        with patch("backend.agent.notice_verification.PublicOriginalReader",return_value=reader):
            report = await self.dated(NoticeVerifier([], self.call))
        self.assertEqual(report["claim"]["status"],"unconfirmed")


    async def test_t06_08_incomplete_explicit_scope(self):
        old = original("甲秀楼2026年12月2日正常开放。")
        verifier = NoticeVerifier([],self.call,evidence_mode="offline",official=corpus(old))
        report = await self.dated(verifier,urls=(URL, URL + "-missing"))
        self.assertEqual(report["claim"]["status"],"unconfirmed")
        self.assertIsNone(report["claim"]["simulation_status"])
        self.assertFalse(report["claim"]["evidence_ids"])
        self.assertTrue(report["evidence"])

    async def test_t06_04_cache_timestamp_and_target_day(self):
        from types import SimpleNamespace
        verifier = NoticeVerifier([], self.call, evidence_mode="cache_first")
        for stamp in ("2026-12-01T10:00:00", "invalid", None):
            with self.subTest(stamp=stamp):
                self.assertFalse(verifier.prefer_local("查公告",[SimpleNamespace(retrieved_at=stamp)],lambda _: True))
        url = "https://www.libo.gov.cn/notice"
        line = "荔波站始发至终点小七孔东门，末班车运营时间18:00。"
        old = original("2026年12月1日至2026年12月1日执行："+line,url)
        verifier.official = corpus(old)
        reader = AsyncMock(return_value=ToolResult("empty"))
        with patch("backend.agent.policy_research.PublicOriginalReader", return_value=reader):
            for day in (1,2):
                question = f"荔波站到小七孔东门2026年12月{day}日公共交通接驳班次公告 {url}"
                await verifier.verify({"subject":"荔波站"},question)
                self.assertEqual(reader.await_count,day-1)
