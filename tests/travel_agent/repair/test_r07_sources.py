"""Source authorization via the authenticated travel message endpoint."""
import asyncio
import json
import re
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from backend.agent.knowledge import NAME as KB_NAME
from backend.tools.registry import MCPRegistryError
from travel_evidence import Material, ToolResult
import test_r04_conditions as cases

LINK = "https://www.guiyang.gov.cn/reports/overview"
CHILD = "https://www.guiyang.gov.cn/reports/details"
UNKNOWN = "https://www.guiyang.gov.cn/reports/unlisted"
SEARCH = "web_search"
FETCH = "web_fetch"


def explicit_web(messages, quote):
    source = re.search(r"本轮可引用的用户消息 ID=([^\s]+)", messages[0]["content"])
    return {"mode": "explicit_web", "source_message_id": source.group(1), "user_quote": quote}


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
                if name in {SEARCH, "search_travel_sources"} and "leg" not in arguments:
                    arguments = {**arguments, "leg": explicit_web(messages, self.web_request)}
                return self.model_packet(tool_calls=[{"id": ident, "type": "function", "function": {
                    "name": name, "arguments": json.dumps(arguments)}}])
        evidence = [data["evidence_id"] for data in self.readbacks.values() if data.get("evidence_id")]
        return self.model_packet(content=json.dumps({"kind": "answer", "text": "已处理。",
                                                    "uncertainties": [], "evidence_ids": evidence}))

    def turn(self, calls, text="请网页搜索贵阳的位置资料"):
        self.calls = calls
        self.web_request = text
        return self.ask(text)["result"]

    @staticmethod
    def search():
        return SEARCH, {"objective": "贵阳地理位置", "search_queries": ["贵阳 地理概况"]}

    @staticmethod
    def fetch(url):
        return FETCH, {"urls": [url], "objective": "核对地理位置"}

    def new_conversation(self):
        self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]


class LegChat(WebSourceChat):
    QUESTION = "梵净山西门步行距离，本地攻略有没有说？"

    def setUp(self):
        super().setUp()
        self.first_batch = (KB_NAME,)
        self.attempt = "local"
        self.knowledge_payload = {"hits": [], "reason": "no_match"}

    def run_fixture(self, text=None):
        self.chat.model.turn.side_effect = self.respond
        return self.ask(text or self.QUESTION)["result"]

    def respond(self, messages, **kwargs):
        self.readbacks = {m["tool_call_id"]: json.loads(m["content"]) for m in messages if m["role"] == "tool"}
        available = {spec["function"]["name"] for spec in kwargs.get("tools") or []}
        if not self.readbacks and available and self.first_batch:
            batch = self.first_batch
        elif self.attempt == "local" and "leg-search" not in self.readbacks and SEARCH in available:
            batch = (SEARCH,)
        else:
            return self.model_packet(content=json.dumps({
                "kind": "answer", "text": "这段步行距离还待核实。", "uncertainties": [], "evidence_ids": []}))
        calls = []
        for name in batch:
            if name == KB_NAME:
                ident, params = "leg-local", {"query": "梵净山 西门 步行距离"}
            else:
                ident = "leg-search"
                if self.attempt == "explicit":
                    leg = explicit_web(messages, "请联网查西门距离")
                else:
                    local = self.readbacks.get("leg-local", {})
                    ref = local.get("observation_id", getattr(self, "same_batch_id", "fabricated-run-o1"))
                    leg = {"mode": "insufficient", "local_observation_ids": [ref], "missing": "步行距离"}
                params = {"search_queries": ["梵净山 西门 步行距离"], "leg": leg}
            calls.append({"id": ident, "type": "function", "function": {"name": name, "arguments": json.dumps(params)}})
        return self.model_packet(tool_calls=calls)

    def test_real_empty_receipt_and_stripped_supplier_contract(self):
        from unittest.mock import Mock
        self.chat.knowledge = Mock()
        self.chat.knowledge.search.return_value = self.knowledge_payload
        result = self.run_fixture()
        local = self.readbacks["leg-local"]
        self.assertEqual(local["status"], "no_evidence")
        self.assertIsNone(local.get("evidence_id"))
        row = next(row for row in result["trace"]["tools"] if row.get("name") == SEARCH)
        self.assertEqual(row["leg"]["decision"], "allowed")
        self.assertEqual(row["leg"]["readback_ids"], ["leg-local"])
        self.assertEqual(row["leg"]["local_observation_ids"], [local["observation_id"]])
        self.assertEqual(row["leg"]["missing"], "步行距离")
        actual, = [r["parameters"] for r in self.turn_calls if r.get("provider") == SEARCH]
        self.assertEqual(actual, {"search_queries": ["梵净山 西门 步行距离"]})

    def test_same_batch_cannot_convert_local_attempt_to_an_already_read_receipt(self):
        self.first_batch = (KB_NAME, SEARCH)
        original_run = self.chat._run

        async def capture_run(owner, run_id, *args, **kwargs):
            self.same_batch_id = f"{run_id}-o1"
            return await original_run(owner, run_id, *args, **kwargs)

        with patch.object(self.chat, "_run", capture_run):
            result = self.run_fixture()
        self.assertEqual(self.readbacks["leg-local"]["status"], "unavailable")
        self.assertEqual(self.readbacks["leg-local"]["observation_id"], self.same_batch_id)
        self.assertEqual(self.readbacks["leg-search"]["code"], "leg_kb_readback_required")
        self.assertFalse(any(row.get("provider") == SEARCH for row in self.turn_calls))
        row = next(row for row in result["trace"]["tools"] if row.get("name") == SEARCH)
        self.assertEqual(row["leg"]["readback_ids"], [])
        self.assertEqual(row["leg"]["external_requests"], 0)

    def test_actual_local_failure_is_readable_but_grants_no_evidence(self):
        from unittest.mock import Mock
        self.chat.knowledge = Mock()
        self.chat.knowledge.search.side_effect = MCPRegistryError("invalid_response")
        result = self.run_fixture()
        local = self.readbacks["leg-local"]
        self.assertEqual(local["status"], "failed")
        self.assertIsNone(local.get("evidence_id"))
        self.assertEqual(local["data"]["reason"], "invalid_response")
        self.assertEqual(local["data"]["query"], "梵净山 西门 步行距离")
        self.assertIn(SEARCH, [row.get("provider") for row in self.turn_calls])
        self.assertNotIn(local["observation_id"], result["evidence_ids"])

    def test_invalid_local_date_is_not_a_retrieval_attempt(self):
        from unittest.mock import Mock
        self.chat.knowledge = Mock()
        self.chat.knowledge.search.side_effect = MCPRegistryError("invalid_dates")
        result = self.run_fixture()
        self.assertEqual(self.readbacks["leg-local"]["status"], "error")
        self.assertNotIn("observation_id", self.readbacks["leg-local"])
        search, = [row for row in result["trace"]["tools"] if row.get("name") == SEARCH]
        self.assertEqual(search["leg"]["error"], "leg_unknown_receipt")
        self.assertFalse(any(row.get("provider") == SEARCH for row in self.turn_calls))

    def test_user_web_decline_keeps_only_local_lookup(self):
        from unittest.mock import Mock
        self.chat.knowledge = Mock()
        self.chat.knowledge.search.return_value = self.knowledge_payload
        self.run_fixture("不用联网，只查团队资料里的梵净山西门步行距离。")
        self.assertEqual(self.readbacks["leg-local"]["status"], "no_evidence")
        self.assertNotIn("leg-search", self.readbacks)
        self.assertFalse(any(row.get("provider") == SEARCH for row in self.turn_calls))


class LegContinuationChat(WebSourceChat):
    REQUEST = "请联网查梵净山西门步行距离。"

    def setUp(self):
        super().setUp()
        self.phase = "start"
        self.resume_goal = {"capability_id": "knowledge.search", "depends_on": [],
                            "deliverable": "梵净山西门步行距离"}
        self.chat.model.turn.side_effect = self.respond

    def respond(self, messages, **kwargs):
        readbacks = {m["tool_call_id"]: json.loads(m["content"]) for m in messages if m["role"] == "tool"}
        specs = {item["function"]["name"] for item in kwargs.get("tools") or []}
        register = "register_goals"
        if self.phase == "start" and register in specs and "goal-register" not in readbacks:
            self.leg = explicit_web(messages, self.REQUEST)
            name, ident = register, "goal-register"
            params = {"goals": [{**self.resume_goal, "missing_input": "具体日期"}]}
        elif self.phase == "resume" and register in specs and "goal-resume" not in readbacks:
            name, ident = register, "goal-resume"
            params = {"goals": [self.resume_goal], "resume_previous": True}
        elif self.phase != "start" and SEARCH in specs and "goal-search" not in readbacks:
            name, ident = SEARCH, "goal-search"
            params = {"search_queries": ["梵净山 西门 步行距离"], "leg": self.leg}
        else:
            return self.model_packet(content=json.dumps({
                "kind": "answer", "text": "目前距离待核实。", "uncertainties": [], "evidence_ids": []}))
        return self.model_packet(tool_calls=[{"type": "function", "id": ident, "function": {
            "name": name, "arguments": json.dumps(params, ensure_ascii=False)}}])

    def test_earlier_user_quote_requires_a_live_resumed_goal(self):
        for phase, expected in (("unbound", "rejected"), ("resume", "allowed")):
            with self.subTest(phase=phase):
                self.new_conversation()
                self.phase = "start"
                first = self.ask(self.REQUEST)["result"]
                self.assertTrue(any(row.get("name") == "register_goals" and row["status"] == "PASS"
                                    for row in first["trace"]["tools"]))
                self.phase = phase
                second = self.ask("就是周五。")["result"]
                row, = [row for row in second["trace"]["tools"] if row.get("name") == SEARCH]
                self.assertEqual(row["leg"]["decision"], expected, second["trace"]["tools"])
                if phase == "unbound":
                    self.assertEqual(row["leg"]["error"], "leg_user_source_invalid")
                self.assertEqual(any(row.get("provider") == SEARCH for row in self.turn_calls), phase == "resume")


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
