"""Source authorization via the authenticated travel message endpoint."""
import asyncio
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from travel_evidence import Material, ToolResult
import test_r04_conditions as cases

LINK = "https://www.guiyang.gov.cn/reports/overview"
CHILD = "https://www.guiyang.gov.cn/reports/details"
UNKNOWN = "https://www.guiyang.gov.cn/reports/unlisted"
SEARCH = "web_search"
FETCH = "web_fetch"


class WebSourceChat(unittest.TestCase):
    ask = cases.fixture.ask
    model_packet = staticmethod(cases.fixture.model_packet)

    def setUp(self):
        cases.fixture.setUp(self)
        self.chat.limits["parallel-search"] = asyncio.Semaphore(1)
        self.chat.limits["travel-search"] = asyncio.Semaphore(1)
        self.clock = datetime.now(timezone.utc)
        self.reader = AsyncMock(side_effect=self.original)
        self.local_reader = self.enterContext(patch("travel_evidence_reader.PublicOriginalReader.__call__",
                                                   side_effect=self.reader))
        self.chat.registry.call.side_effect = self.provider

    def discover(self, service):
        if service in {"parallel-search", "travel-search"}:
            names = (SEARCH, FETCH) if service == "parallel-search" else ("search_travel_sources",)
            return [{"alias": name, "original_name": name, "service_id": service, "description": name,
                     "input_schema": {"type": "object"}} for name in names]
        return cases.fixture.discover(self, service)

    def provider(self, name, arguments):
        self.observed.append({"provider": name, "parameters": arguments})
        if name == SEARCH:
            rows = [{"url": LINK, "title": "城市概况", "excerpt": "搜索服务摘要。"}]
            rows += [{"url": LINK + f"/{i}", "title": "目录"} for i in range(6)]
            return {"results": rows}
        if name == "search_travel_sources":
            return {"status": "candidates", "sources": [{"url": LINK, "excerpt": "搜索服务摘要。"}]}
        raise AssertionError("unexpected supplier call")

    def original(self, link):
        return ToolResult("success", Material(link, "原文记载贵阳位于贵州中部。", self.clock.isoformat(), "live",
                                              page_links=((CHILD, "详细介绍"),) if link == LINK else ()))

    def answer(self, messages, **kwargs):
        self.readbacks = {m["tool_call_id"]: json.loads(m["content"]) for m in messages if m["role"] == "tool"}
        names = {spec["function"]["name"] for spec in kwargs.get("tools") or []}
        for i, (name, arguments) in enumerate(self.calls):
            ident = "web-" + str(i)
            if ident not in self.readbacks and name in names and kwargs.get("tool_choice") != "none":
                return self.model_packet(tool_calls=[{"id": ident, "type": "function", "function": {
                    "name": name, "arguments": json.dumps(arguments)}}])
        evidence = [data["evidence_id"] for data in self.readbacks.values() if data.get("evidence_id")]
        return self.model_packet(content=json.dumps({"kind": "answer", "text": "已处理。",
                                                    "uncertainties": [], "evidence_ids": evidence}))

    def turn(self, calls, text="请网页搜索贵阳的位置资料"):
        self.calls = calls
        return self.ask(text)["result"]

    @staticmethod
    def search():
        return SEARCH, {"objective": "贵阳地理位置", "search_queries": ["贵阳 地理概况"]}

    @staticmethod
    def fetch(url):
        return FETCH, {"urls": [url], "objective": "核对地理位置"}

    def new_conversation(self):
        self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]


class Provenance(WebSourceChat):
    def test_t07_01_search_then_original_and_child(self):
        result = self.turn([self.search(), self.fetch(LINK), self.fetch(CHILD)],
                           "请查网页了解贵阳的位置，并继续读取链接里的原文。")
        self.assertEqual([c.args[0] for c in self.reader.await_args_list], [LINK, CHILD])
        main, child = [row for row in result["trace"]["tools"] if row.get("name") == FETCH]
        self.assertEqual(main["url_sources"][0]["source_tool_call_id"], "web-0")
        self.assertEqual(child["url_sources"][0]["source_tool_call_id"], "web-1")
        self.assertEqual(child["url_sources"][0]["parent_url"], LINK)
        self.assertEqual([r["provider"] for r in self.turn_calls if "provider" in r], [SEARCH])
        self.assertIn(LINK + "/5", [row["url"] for row in result["trace"]["url_provenance"]])

    def test_t07_01_travel_search_without_parallel_fetch(self):
        self.chat.limits.pop("parallel-search")
        self.turn([("search_travel_sources", {"subject": "Guiyang", "query": "Guiyang geography"}),
                   self.fetch(LINK)], "请查贵阳的地理资料并读取搜索结果。")
        self.reader.assert_awaited_once_with(LINK)

    def test_t07_02_unregistered_url_never_dispatched(self):
        self.turn([self.search(), self.fetch(UNKNOWN)])
        self.reader.assert_not_awaited()
        self.assertEqual(self.readbacks["web-1"]["code"], "url_source_not_authorized")
        self.assertEqual([r["provider"] for r in self.turn_calls if "provider" in r], [SEARCH])

    def test_t07_03_scope_and_expiry(self):
        with patch("backend.agent.url_policy.clock", side_effect=lambda: self.clock):
            self.turn([self.search()])
            original = self.cid
            parallel = self.chat.limits.pop("parallel-search")
            travel = self.chat.limits.pop("travel-search")
            self.turn([self.fetch(LINK)], "读取刚才查到的网页。")
            self.chat.limits.update({"parallel-search": parallel, "travel-search": travel})
            self.reader.assert_awaited_once_with(LINK)
            self.new_conversation()
            self.turn([self.fetch(LINK)], "读取刚才查到的网页。")
            self.assertEqual(self.readbacks["web-0"]["code"], "url_source_not_authorized")
            self.cid = original
            self.clock += timedelta(hours=1)
            self.turn([self.fetch(LINK)], "读取刚才查到的网页。")
            self.assertEqual(self.readbacks["web-0"]["code"], "url_source_not_authorized")
            self.assertEqual(self.reader.await_count, 1)
            self.turn([self.search(), self.fetch(LINK)])
            self.assertEqual(self.reader.await_count, 2)

    def test_t07_02_user_can_decline_reading_a_known_link(self):
        self.turn([self.search()])
        self.turn([self.fetch(LINK)], "不要打开这个网址，只解释 HTML 是什么。" + LINK)
        self.reader.assert_not_awaited()
        self.assertFalse(self.readbacks)
