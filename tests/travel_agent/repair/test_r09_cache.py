"""R09 cache scope, notice queries, and recovery through the formal chat API."""
import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from backend.config import RuntimeSettings
from backend.tools.registry import MCPRegistryError
from travel_evidence import Material, ToolResult
import test_r04_conditions as fixtures

DAY = fixtures.DAY
NOTICE = "verify_travel_notice"
WEATHER = "weather_forecast"
RAIL = "get-tickets"
RAIL_REQUEST = "查明天从上海虹桥站到贵阳北站的高铁，2位成人，二等座多少钱？"
JIA = "https://www.guiyang.gov.cn/r09-jia"
MUSEUM = "https://www.gzmuseum.com/r09-museum"
FANJING = "https://fanjingshan.gz.cn/r09-open"
LAST_BUS = "https://fanjingshan.gz.cn/r09-shuttle"


class CacheChat(unittest.TestCase):
    setUp = fixtures.fixture.setUp
    discover = fixtures.fixture.discover
    provider = fixtures.fixture.provider
    ask = fixtures.fixture.ask
    session_state = fixtures.fixture.session_state
    model_packet = staticmethod(fixtures.fixture.model_packet)
    goals = fixtures.GoalConditions.goals
    weather = fixtures.GoalSelection.weather
    hotel = fixtures.GoalSelection.hotel

    def answer(self, messages, **kwargs):
        rows = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
        offered = {f["function"]["name"] for f in kwargs.get("tools") or []}
        step = len(rows)
        if step < len(self.calls) and kwargs.get("tool_choice") != "none":
            name, args = self.calls[step]
            if name in offered:
                return self.model_packet(tool_calls=[{
                    "id": f"r09-{step}", "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)}
                }])
        ids = list(dict.fromkeys(row["evidence_id"] for row in rows if row.get("evidence_id")))
        return self.model_packet(content=json.dumps({
            "kind": "answer", "text": "查询完毕。", "uncertainties": [], "evidence_ids": ids,
        }))

    def test_t09_09_successful_result_reused_with_time_bounds(self):
        self.calls = [self.weather(), self.weather()]
        run = self.ask("查贵阳明天的天气。")
        trace = run["result"]["trace"]
        weather = [row for row in trace["tools"] if row.get("name") == WEATHER]
        self.assertEqual(self.chat.registry.call.await_count, 1)
        self.assertEqual([row["status"] for row in weather], ["PASS", "reused"])
        value = weather[0]["cache"]
        self.assertLess(datetime.fromisoformat(value["observed_at"]), datetime.fromisoformat(value["expires_at"]))
        self.assertEqual(weather[1]["cache"]["source_tool_call_id"], weather[0]["id"])
        self.assertEqual(trace["query_cache_hits"], 1)

    def test_t09_10_changed_conditions_or_expiry_cannot_reuse(self):
        from backend.agent.query_cache import QueryCache, query_fingerprint

        tool = {"service_id": "hotel", "original_name": "hotel_search",
                "input_schema": {"type": "object", "properties": {"adults": {"type": "integer"}}}}
        args = {"adults": 2, "check_in": DAY, "rooms": 1, "currency": "CNY"}
        bound = {"party": {"children": 1, "child_ages": [6]}}
        scope = ("owner-1", "chat-1", "run-1")
        key = query_fingerprint("hotel.search", tool, args, bound, scope)
        reordered = dict(reversed(list(args.items())))
        self.assertEqual(key, query_fingerprint("hotel.search", tool, reordered, bound, scope))
        changes = [
            (tool, {**args, "check_in": "2026-12-31"}, bound, scope),
            (tool, {**args, "adults": 3}, bound, scope),
            (tool, {**args, "currency": "USD"}, bound, scope),
            (tool, {**args, "rooms": 2}, bound, scope),
            (tool, args, {"party": {"children": 1, "child_ages": [12]}}, scope),
            ({**tool, "input_schema": {"type": "object", "additionalProperties": False}}, args, bound, scope),
            (tool, args, bound, ("owner-2", "chat-1", "run-1")),
        ]
        t0 = datetime.now(ZoneInfo("Asia/Shanghai"))
        with patch("backend.agent.query_cache.clock", return_value=t0) as now:
            cache = QueryCache()
            row = cache.store(key, "hotel_search", "body", "call-1")
            self.assertIsNotNone(row)
            for schema, params, conditions, access in changes:
                self.assertIsNone(cache.get(query_fingerprint("hotel.search", schema, params, conditions, access)))
            self.assertEqual(cache.get(key).source_tool_call_id, "call-1")
            now.return_value = row.expires_at
            self.assertIsNone(cache.get(key))

    def _original_reader(self, captures):
        self.chat.settings = RuntimeSettings({"TRAVEL_EVIDENCE_MODE": "cache_first"}, {})
        timestamp = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat()

        async def original(url):
            return ToolResult("success", Material(url, captures[url], timestamp, "live"), provider="fixture")

        self.reader = AsyncMock(side_effect=original)
        return patch("backend.agent.notice_verification.PublicOriginalReader", return_value=self.reader)

    def test_t09_11_distinct_sights_both_verified(self):
        self.calls = [
            (NOTICE, {"subject": "甲秀楼", "claim_type": "opening", "target_date": DAY, "known_urls": [JIA]}),
            (NOTICE, {"subject": "贵州省博物馆", "claim_type": "opening", "target_date": DAY, "known_urls": [MUSEUM]}),
        ]
        question = f"核对{DAY}甲秀楼开放的官方公告 {JIA}；核对{DAY}贵州省博物馆开放的官方公告 {MUSEUM}"
        with self._original_reader({JIA: f"甲秀楼{DAY}正常开放。", MUSEUM: f"贵州省博物馆{DAY}暂停开放。"}):
            result = self.ask(question)["result"]
        self.assertEqual([call.args[0] for call in self.reader.await_args_list], [JIA, MUSEUM])
        rows = [row for row in result["trace"]["tools"] if row.get("name") == NOTICE and row["status"] == "PASS"]
        self.assertEqual([r["observed"]["claim"]["subject_id"] for r in rows], ["jiaxiulou", "guizhou-museum"])
        self.assertEqual([r["observed"]["claim"]["status"] for r in rows], ["confirmed", "contradicted"])
        self.assertEqual(set(result["evidence_ids"]), {r["observation_evidence_id"] for r in rows})
        self.assertIn("甲秀楼", result["assistant_text"])
        self.assertIn("贵州省博物馆", result["assistant_text"])

    def test_t09_11_same_sight_opening_and_last_bus_have_separate_claims(self):
        self.calls = [
            (NOTICE, {"subject": "梵净山", "claim_type": "opening", "target_date": DAY, "known_urls": [FANJING]}),
            (NOTICE, {"subject": "梵净山", "claim_type": "last_service", "target_date": DAY,
                      "direction": "东线", "known_urls": [LAST_BUS]}),
        ]
        question = f"{DAY}梵净山开放公告 {FANJING}；{DAY}梵净山东线末班车的官方公告 {LAST_BUS}"
        with self._original_reader({FANJING: f"梵净山{DAY}正常开放。",
                                    LAST_BUS: f"梵净山{DAY}东线末班车为18:00。"}):
            result = self.ask(question)["result"]
        self.assertEqual([call.args[0] for call in self.reader.await_args_list], [FANJING, LAST_BUS], result["trace"]["tools"])
        claims = [row["observed"]["claim"] for row in result["trace"]["tools"]
                  if row.get("name") == NOTICE and row["status"] == "PASS"]
        self.assertEqual([row["claim_type"] for row in claims], ["opening", "last_service"])

    def test_t09_12_supplier_recovers_without_unresolved_error(self):
        rail = (RAIL, {"origin": "上海虹桥站", "destination": "贵阳北站", "date": DAY})
        self.calls = [rail]
        tickets = []

        def supplier(name, args):
            if name == RAIL:
                tickets.append(args)
                if len(tickets) == 1:
                    raise MCPRegistryError("timeout")
            return self.provider(name, args)

        self.chat.registry.call.side_effect = supplier
        result = self.ask(RAIL_REQUEST)["result"]
        self.assertEqual(len(tickets), 2)
        self.assertEqual(result["state"], "completed")
        self.assertIn("G1321", result["assistant_text"])
        self.assertIn("timeout", {item["code"] for item in result["trace"]["error_history"]})
        self.assertEqual(result["trace"]["unresolved_errors"], [])

    def test_t09_12_parameter_repair_preserves_history_without_degrading_weather(self):
        good = self.weather()
        bad = (WEATHER, {**good[1], "date": "明天"})
        self.calls = [bad, good]
        result = self.ask("查贵阳明天的天气。")["result"]
        self.assertEqual(result["state"], "completed")
        self.assertEqual(self.chat.registry.call.await_count, 1)
        history = result["trace"]["error_history"]
        self.assertEqual(history[0]["code"], "invalid_arguments")
        self.assertEqual(history[0]["recovered_by_tool_call_id"], "r09-1")
        self.assertEqual(result["trace"]["unresolved_errors"], [])

    def test_t09_12_provider_history_preserves_attempt_order(self):
        from backend.agent.query_cache import ToolErrorHistory

        trace = {}
        history = ToolErrorHistory(trace)
        history.provider_attempts("test_compound_read", "call-1", [
            {"tool": "station_catalog", "status": "failed", "error": "timeout", "attempt": 1},
            {"tool": "station_catalog", "status": "returned", "attempt": 2},
            {"tool": "get-tickets", "status": "failed", "error": "rate_limited", "attempt": 1},
            {"tool": "get-tickets", "status": "returned", "attempt": 2},
        ])
        self.assertEqual([row["code"] for row in trace["error_history"]], ["timeout", "rate_limited"])
        self.assertEqual({row["recovered_by_tool_call_id"] for row in trace["error_history"]}, {"call-1"})
        self.assertEqual(trace["unresolved_errors"], [])

    def test_t09_12_failed_hotel_does_not_erase_recovered_rail(self):
        rail = (RAIL, {"origin": "上海虹桥站", "destination": "贵阳北站", "date": DAY})
        self.calls = [rail, self.hotel()]
        rail_calls = []

        def supplier(name, args):
            if name == RAIL:
                rail_calls.append(args)
                if len(rail_calls) == 1:
                    raise MCPRegistryError("timeout")
            if name == "searchHotels":
                raise MCPRegistryError("auth_failed")
            return self.provider(name, args)

        self.chat.registry.call.side_effect = supplier
        question = RAIL_REQUEST + "另外查贵阳市区同一天两位成人一间房住一晚的酒店。"
        result = self.ask(question)["result"]
        self.assertEqual(len(rail_calls), 2)
        self.assertEqual(result["state"], "partial")
        self.assertIn("G1321", result["assistant_text"])
        self.assertIn("酒店", result["assistant_text"])
        self.assertEqual({item["code"] for item in result["trace"]["unresolved_errors"]}, {"auth_failed"})
        self.assertIn("timeout", {item["code"] for item in result["trace"]["error_history"]})

    def test_t09_13_notice_captures_are_private_to_the_conversation(self):
        question = f"核对{DAY}甲秀楼开放的官方公告 {JIA}"
        self.calls = [(NOTICE, {"subject": "甲秀楼", "claim_type": "opening", "target_date": DAY, "known_urls": [JIA]})]
        with self._original_reader({JIA: f"甲秀楼{DAY}正常开放。"}):
            self.ask(question)
            self.ask(question)
            self.assertEqual(self.reader.await_count, 1)
            self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
            other = self.ask(question)["result"]
        self.assertEqual(self.reader.await_count, 2)
        self.assertIn("甲秀楼", other["assistant_text"])

    def test_t09_11_incomplete_notice_scope_stays_partial(self):
        self.calls = [
            (NOTICE, {"subject": "甲秀楼", "claim_type": "opening", "target_date": DAY, "known_urls": [JIA]}),
        ]
        question = f"核对{DAY}甲秀楼开放的官方公告 {JIA}；核对{DAY}贵州省博物馆开放的官方公告 {MUSEUM}"
        with self._original_reader({JIA: f"甲秀楼{DAY}正常开放。", MUSEUM: f"贵州省博物馆{DAY}暂停开放。"}):
            result = self.ask(question)["result"]
        self.assertEqual(result["state"], "partial")
        self.assertIn("贵州省博物馆", result["assistant_text"])
        notice = self.goals()["notice.verify"]
        self.assertNotEqual(notice["status"], "satisfied")
        self.assertEqual(len(result["evidence_ids"]), 1)

    def test_t09_11_subject_and_type_must_be_authorized_together(self):
        self.calls = [
            (NOTICE, {"subject": "甲秀楼", "claim_type": "last_service", "target_date": DAY}),
        ]
        question = f"{DAY}甲秀楼开放公告 {JIA}；{DAY}贵州省博物馆的末班车官方公告 {MUSEUM}"
        with self._original_reader({JIA: f"甲秀楼{DAY}正常开放。", MUSEUM: f"贵州省博物馆{DAY}末班18:00。"}):
            result = self.ask(question)["result"]
        self.reader.assert_not_awaited()
        self.assertEqual(result["trace"]["tools"][0]["error"], "unverified_notice_scope")
