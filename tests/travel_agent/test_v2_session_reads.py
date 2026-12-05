"""V2-07B bounded reuse and current-run reply evidence."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest.mock import patch

from backend.agent.knowledge import KnowledgeBase, NAME as KB_NAME
from backend.agent.query_cache import SessionReadCache, session_fingerprint
from tests.travel_agent import test_v2_memory_chat as chat_fixture


class SessionReads(unittest.TestCase):
    def test_lru_expiry_and_source_timestamps(self):
        stamp = datetime(2026, 12, 4, 8, tzinfo=timezone.utc)
        cache = SessionReadCache(max_entries=2)
        weather = {"location": "甲秀楼", "date": "2026-12-04", "temperature_c": [8, 16],
                   "rain_probability_pct": 73, "provider_calls": [{"private": "irrelevant"}]}
        with patch("backend.agent.query_cache.clock", return_value=stamp), patch(
            "backend.agent.query_cache.monotonic", return_value=100
        ):
            self.assertIsNone(cache.store("invalid", "weather_forecast", {**weather, "expires_at": "未知"}))
            row = cache.store("first", "weather_forecast", weather)
            cache.store("second", "weather_forecast", weather)
            self.assertIs(cache.get("first"), row)
            cache.store("third", "weather_forecast", weather)
            self.assertIsNone(cache.get("second"))
            self.assertNotIn("provider_calls", row.data())
            self.assertEqual(row.trace(hit=True)["received_at"], stamp.isoformat())
            self.assertEqual(row.cache_valid_until, stamp + timedelta(seconds=90))
        with patch("backend.agent.query_cache.clock", return_value=stamp + timedelta(seconds=91)), patch(
            "backend.agent.query_cache.monotonic", return_value=191
        ):
            self.assertIsNone(cache.get("first"))
            self.assertEqual(cache.total_bytes, 0)

    def test_fingerprint_isolates_owner_conversation_trip_and_corpus(self):
        tool = {"service_id": "guizhou-knowledge", "original_name": KB_NAME, "input_schema": {}}
        scope = {"owner": "alice", "conversation": "one", "trip_context": 1, "data_version": ("v1", "i1")}
        base = session_fingerprint(KB_NAME, tool, {"query": "黄果树经验"}, {}, **scope)
        for changed in ({"owner": "bob"}, {"conversation": "two"}, {"trip_context": 2}, {"data_version": ("v1", "i2")}):
            with self.subTest(changed=changed):
                self.assertNotEqual(base, session_fingerprint(KB_NAME, tool, {"query": "黄果树经验"}, {},
                                                              **{**scope, **changed}))

    def test_same_batch_same_key_returns_separate_observations_after_one_read(self):
        case = deepcopy(chat_fixture.case_fixture("GZ-MULTI-TURN-008"))
        case["conversation"] = [{"role": "user", "content": "请先查黄果树游客经验，再建议怎么安排。" }]
        read = KnowledgeBase.search
        calls = []

        def search(instance, *args):
            calls.append(args)
            return read(instance, *args)

        def script(body, snapshot, sent):
            if len(sent) == 1:
                arguments = json.dumps({"query": "黄果树三个景区的游览顺序与返程"}, ensure_ascii=False)
                return {"tool_calls": [{"id": call, "type": "function", "function": {
                    "name": KB_NAME, "arguments": arguments}} for call in ("kb-first", "kb-second")]}, "tool_calls"
            receipts = [json.loads(row["content"]) for row in body["messages"] if row["role"] == "tool"]
            first, second = receipts
            self.assertNotEqual(first["observation_id"], second["observation_id"])
            self.assertNotEqual(first["evidence_id"], second["evidence_id"])
            self.assertEqual(second["cache_reuse"]["source_tool_call_id"], "kb-first")
            return {"content": json.dumps({"kind": "answer", "text": "建议先走最想看的景段，留出返程时间。",
                                           "uncertainties": [], "evidence_ids": [first["evidence_id"]]},
                                          ensure_ascii=False)}, "stop"

        with patch.object(KnowledgeBase, "search", search):
            _, results, sent, _ = chat_fixture.MemoryThroughChat().run_case(case, script)
        self.assertEqual(len(sent), 2, results[0]["trace"].get("stop_reason"))
        self.assertEqual(len(calls), 1)
        self.assertEqual(results[0]["trace"]["dispatch_budget"]["logical_tool_calls"], 2)
        self.assertEqual([row["id"] for row in results[0]["trace"]["tools"]], ["kb-first", "kb-second"])

    def test_chat_reuses_local_data_with_new_evidence_and_respects_refresh(self):
        case = deepcopy(chat_fixture.case_fixture("GZ-MULTI-TURN-008"))
        question = "请根据本地游客经验建议黄果树三个景区的游览顺序。"
        case["conversation"] = [{"role": "user", "content": question} for _ in range(3)]
        search = KnowledgeBase.search
        reads = []

        def count_search(instance, arguments, original_question):
            reads.append(dict(arguments))
            return search(instance, arguments, original_question)

        def script(body, snapshot, sent):
            packets = [json.loads(row["content"]) for row in body["messages"] if row["role"] == "tool"]
            if not packets:
                freshness = (True,) if len(sent) < 5 else (True, False)
                return {"tool_calls": [{"id": f"kb-{len(sent)}-{enabled}", "type": "function", "function": {
                    "name": KB_NAME, "arguments": json.dumps({
                        "query": "黄果树三个景区的游览顺序与返程", "reuse_recent": enabled,
                    }, ensure_ascii=False)}} for enabled in freshness]}, "tool_calls"
            observation = packets[-1]
            self.assertTrue(observation["data"]["hits"])
            return {"content": json.dumps({"kind": "answer",
                                           "text": "按同行者体力调整后半程，尽量留足返程时间。",
                                           "uncertainties": [], "evidence_ids": [observation["evidence_id"]]},
                                          ensure_ascii=False)}, "stop"

        with patch.object(KnowledgeBase, "search", count_search):
            _, results, sent, _ = chat_fixture.MemoryThroughChat().run_case(case, script)
        self.assertEqual(len(sent), 6, [r["trace"].get("stop_reason") for r in results])
        self.assertEqual(len(reads), 2)
        self.assertNotIn("reuse_recent", reads[0])
        rows = [result["trace"]["tools"][0] for result in results]
        self.assertNotIn("cache_reuse", rows[0])
        self.assertTrue(rows[1]["cache_reuse"]["cache_hit"])
        self.assertEqual(rows[2]["cache_reuse"]["cache_layer"], "session")
        refreshed = results[2]["trace"]["tools"][1]
        self.assertNotIn("cache_reuse", refreshed)
        self.assertEqual(len({row["observation_evidence_id"] for row in (*rows, refreshed)}), 4)
        self.assertEqual({result["trace"]["dispatch_budget"]["external_requests"] for result in results}, {0})
