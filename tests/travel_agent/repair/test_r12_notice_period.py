"""Dated opening hours from the official notice's div/br body projection."""
from datetime import datetime
import unittest
from unittest.mock import AsyncMock, patch

from backend.agent.dates import use_time
from backend.agent.notice_verification import NoticeVerifier, safe_reply

from travel_catalog import public_catalog
from travel_evidence import Material, ToolResult
from travel_evidence_structure import notice_period, scoped_facts


URL = "https://www.hgscn.com/hgs/jqgg/202610/20261029_35162467.shtml"
TITLE = "关于调整黄果树景区开闭园时间的公告"
INTRO = ("您好！结合当下景区游客量、节气更替与景区安全管理工作实际需要，"
         "2026年11月1日起至2027年2月28日止，黄果树景区将调整开闭园时间，具体如下：")
OPEN = "（一）景区开园时间： 大瀑布、天星桥、陡坡塘统一为早上07:30；"
CLOSE = "（二）景区闭园时间： 天星桥上半程17:30、下半程17:00；大瀑布和陡坡塘18:00。"


def body(*parts):
    return Material(URL, "\n".join((TITLE, "发布日期：2026-10-29", *parts)),
                    "2026-12-01T10:00:00+08:00", "live",
                    blocks=({"block": 1, "kind": "title", "text": TITLE},
                            {"block": 2, "kind": "paragraph", "text": "资讯频道"}))


def opening(material, target):
    return scoped_facts(material, public_catalog().get("huangguoshu"), "opening", None, target)


class ScopedOpeningClock(unittest.TestCase):
    def test_cross_year_range_with_qizhi_has_both_endpoints(self):
        self.assertEqual(notice_period(INTRO), ("2026-11-01", "2027-02-28"))
        self.assertIsNone(notice_period("2026年11月1日起至12月缺失，黄果树景区暂停开放。"))

    def test_missing_structured_body_keeps_exact_three_site_opening_scope(self):
        facts = opening(body(INTRO, OPEN, CLOSE), "2026-12-02")
        supported = [row for row in facts if row["applicable"]]
        self.assertEqual(len(supported), 1, facts)
        fact, = supported
        self.assertEqual((fact["effective_from"], fact["effective_to"]), ("2026-11-01", "2027-02-28"))
        self.assertIn("07:30", fact["value"])
        self.assertIn("大瀑布、天星桥、陡坡塘", fact["value"])
        self.assertNotIn("18:00", fact["value"])
        self.assertIn("开园时间", fact["excerpt"])
        self.assertEqual([row["text"] for row in fact["support"]], [INTRO, OPEN])

    def test_expired_schedule_and_closing_clocks_do_not_confirm(self):
        self.assertFalse(any(row["applicable"] for row in opening(body(INTRO, OPEN, CLOSE), "2027-03-01")))
        self.assertFalse(any(row["applicable"] for row in opening(body(INTRO, CLOSE), "2026-12-02")))

    def test_scope_cannot_be_borrowed_from_an_unrelated_or_separate_notice(self):
        other = INTRO.replace("黄果树景区", "龙宫景区")
        for parts in ((other, OPEN), (INTRO, "下一篇：关于独立景区的公告", OPEN)):
            with self.subTest(parts=parts):
                self.assertFalse(any(row["applicable"] for row in opening(body(*parts), "2026-12-02")))

    def test_an_explicit_full_park_closure_still_has_its_dated_verdict(self):
        line = "黄果树景区2026年12月2日因防汛暂停开放。"
        material = Material(URL, line, "2026-12-01T10:00:00+08:00", "live")
        supported = [row for row in opening(material, "2026-12-02") if row["applicable"]]
        self.assertEqual([row["value"] for row in supported], ["closed"])



class OfficialOpeningReply(unittest.IsolatedAsyncioTestCase):
    async def test_reply_delivers_opening_scope_and_period_from_original(self):
        source = body(INTRO, OPEN, CLOSE)
        reader = AsyncMock(return_value=ToolResult("success", source, provider="fixture"))
        with use_time(datetime.fromisoformat(source.retrieved_at)), patch(
            "backend.agent.notice_verification.PublicOriginalReader", return_value=reader,
        ):
            verifier = NoticeVerifier([], AsyncMock())
            result = await verifier.verify(
                {"subject": "黄果树", "claim_type": "opening", "target_date": "2026-12-02", "known_urls": [URL]},
                "查 2026-12-02 黄果树开放公告 " + URL,
            )
        reader.assert_awaited_once_with(URL)
        self.assertEqual(result["claim"]["status"], "confirmed")
        self.assertTrue(result["claim"]["evidence_ids"])
        reply = safe_reply(result, public_catalog())
        for token in ("大瀑布、天星桥、陡坡塘", "07:30", "2026-11-01", "2027-02-28", URL):
            self.assertIn(token, reply)
        self.assertNotIn("暂停开放", reply)
        self.assertNotIn("18:00", reply)
