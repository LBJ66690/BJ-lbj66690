"""Notice source selection, using real startup and isolated source adapters."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from backend.agent.notice_verification import NoticeVerifier
from backend.agent_service import ChatService
from backend.config import RuntimeSettings
from travel_evidence import Material, ToolResult, digest

URL = "https://www.guiyang.gov.cn/test-notice"
TEXT = "甲秀楼2026年12月2日正常开放。"


class Sources(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", {}, clear=True))
        self.enterContext(patch("backend.agent_service.agent_storage.interrupt_running"))
        self.call = AsyncMock(side_effect=AssertionError("unexpected provider call"))

    async def start(self, **settings):
        (self.root / ".env").write_text("".join(f"{k}={v}\n" for k, v in settings.items()), encoding="utf-8")
        chat = ChatService(None, self.root)
        return await self.enterAsyncContext(chat)

    async def verify(self, chat):
        discovered = [{"service_id": service, "original_name": name, "alias": name}
                      for service, name in (("travel-search", "search_travel_sources"),
                                            ("parallel-search", "web_fetch"), ("parallel-search", "web_search"))]
        verifier = NoticeVerifier(discovered, self.call, official=chat.official_corpus,
                                  evidence_mode=chat.settings.evidence_mode, corpus_status=chat.corpus_status)
        return await verifier.verify({"subject": "甲秀楼", "target_date": "2026-12-02", "known_urls": [URL]},
                                     "甲秀楼2026年12月2日开放吗？查官方公告 " + URL)

    def online_reader(self):
        material = Material(URL, TEXT, "2026-12-01T12:00:00+08:00", "live",
                            blocks=({"block": 1, "kind": "paragraph", "text": TEXT},))
        return AsyncMock(return_value=ToolResult("success", material, provider="fixture"))

    async def test_t06_01(self):
        chat = await self.start()
        self.assertIsNone(chat.official_corpus)
        self.assertEqual(chat.settings.evidence_mode, "live")
        reader = self.online_reader()
        with patch("backend.agent.notice_verification.PublicOriginalReader", return_value=reader):
            await self.verify(chat)
        reader.assert_awaited_once_with(URL)
        off = await self.start(TRAVEL_OFFICIAL_CORPUS="off")
        self.assertEqual((off.settings.evidence_mode, off.corpus_status), ("live", "disabled"))

    async def test_t06_02(self):
        p = self.root / "snap.json"
        wrong = "其他场馆开放政策"
        row = {"url": "https://example.org/elsewhere", "text": wrong, "blocks": [],
               "read_at": "2026-12-01T12:00:00+08:00", "hash": digest(wrong)}
        inputs = [(None, "missing_file"), ("", "empty_file"), ("{}", "invalid_file"),
                  ("[]", "empty_array"),
                  (json.dumps([{**row, "blocks": [{"text": "invalid"}]}]), "invalid_file"),
                  (json.dumps([row]), "ready")]
        for mode in ("live", "cache_first"):
            for data, expected in inputs:
                with self.subTest(mode=mode, expected=expected):
                    if data is None:
                        p.unlink(missing_ok=True)
                    else:
                        p.write_text(data, encoding="utf-8")
                    chat = await self.start(TRAVEL_OFFICIAL_CORPUS=str(p), TRAVEL_EVIDENCE_MODE=mode)
                    self.assertEqual(chat.corpus_status, expected)
                    self.assertEqual(chat.settings.evidence_mode, mode)
                    reader = self.online_reader()
                    with patch("backend.agent.notice_verification.PublicOriginalReader", return_value=reader):
                        report = await self.verify(chat)
                    reader.assert_awaited_once_with(URL)
                    if expected == "ready":
                        self.assertEqual(report["corpus_status"], "no_match")

    async def test_t06_03(self):
        chat = await self.start(TRAVEL_EVIDENCE_MODE="offline", TRAVEL_OFFICIAL_CORPUS="off")
        reader = self.online_reader()
        with patch("backend.agent.notice_verification.PublicOriginalReader", return_value=reader):
            result = await self.verify(chat)
        reader.assert_not_awaited()
        self.call.assert_not_awaited()
        self.assertEqual(result["claim"]["status"], "unconfirmed")
        with self.assertRaises(ValueError):
            RuntimeSettings.load(self.root, environ={"TRAVEL_EVIDENCE_MODE": "typo"})
