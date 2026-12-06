from copy import deepcopy
import json
import unittest

import test_v2_memory_chat as chat_fixture

from backend.agent.evidence_gate import SEARCH_TOOLS, authorize_web_supplement, search_schema
from backend.agent.knowledge import NAME as KB_NAME
from backend.agent.observations import visitor_sources
from backend.tools.model_probe import ProbeError


class EvidenceGateTests(unittest.TestCase):
    schema = {"type": "object", "properties": {"query": {"type": "string"}},
              "required": ["query"], "additionalProperties": False}
    partial = {"mode": "partial", "local_observation_ids": ["r-o1"], "missing": "西门步行距离"}
    explicit = {"mode": "explicit_web", "source_message_id": "m1", "user_quote": "请联网复查"}

    def test_visitor_sources_only_publish_attributed_records(self):
        first = "https://example.com/visited"
        second = "https://example.com/unattributed"
        archive = [
            {"evidence_id": "e1", "tool": KB_NAME, "data": {"historical_only": True, "hits": [
                {"title": "使用的游记", "source_url": first, "excerpt": "原文不属于来源摘要"},
                {"title": "遗漏的游记", "source_url": second},
            ]}},
            {"evidence_id": "e2", "tool": "weather_forecast", "data": {"provider": "未采用的天气"}},
        ]
        self.assertEqual(visitor_sources(archive, ["e1"], f"[游记]({first})"), [
            {"title": "使用的游记", "url": first, "scope": "history", "needs_verification": True},
        ])

    def authorize(self, leg, readback=("local",), status="ok", tool=KB_NAME, sources=None, allowed=True):
        records = {"r-o1": {"tool": tool, "tool_call_id": "local", "status": status}}
        return authorize_web_supplement(leg, records=records, readback_ids=readback,
                                        user_sources=sources or {}, web_allowed=allowed)

    def test_only_known_searches_receive_a_new_read_only_schema(self):
        self.assertEqual(SEARCH_TOOLS, {"search_travel_sources", "web_search"})
        result = search_schema(self.schema)
        self.assertIn("leg", result["required"])
        self.assertNotIn("leg", self.schema["properties"])
        self.assertTrue(result["additionalProperties"] is False)

    def test_local_evidence_must_have_reached_the_model(self):
        for status in ("ok", "no_evidence", "unavailable", "failed"):
            with self.subTest(status=status):
                self.authorize(self.partial, status=status)
        for kwargs in ({"readback": ()}, {"status": "cancelled"}, {"tool": "web_search"}):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ProbeError, "leg_kb_readback_required"):
                self.authorize(self.partial, **kwargs)
        with self.assertRaisesRegex(ProbeError, "leg_unknown_receipt"):
            self.authorize({**self.partial, "local_observation_ids": ["other-run-o1"]})

    def test_skipped_local_readback_cannot_authorize_search(self):
        for retrieval in ("not_queried", "provider_unavailable"):
            receipt = {"tool": KB_NAME, "tool_call_id": "local", "status": "no_evidence",
                       "data": {"retrieval_status": retrieval}}
            with self.subTest(retrieval=retrieval), self.assertRaisesRegex(ProbeError, "leg_kb_readback_required"):
                authorize_web_supplement(self.partial, records={"r-o1": receipt},
                                         readback_ids=("local",), user_sources={}, web_allowed=True)
        checked = {**receipt, "data": {"retrieval_status": "queried_no_hits"}}
        authorize_web_supplement(self.partial, records={"r-o1": checked},
                                 readback_ids=("local",), user_sources={}, web_allowed=True)

    def test_explicit_search_validates_exact_user_provenance_and_policy(self):
        self.authorize(self.explicit, sources={"m1": "请联网复查景区公告。"})
        with self.assertRaisesRegex(ProbeError, "leg_user_source_invalid"):
            self.authorize(self.explicit, sources={"m0": "请联网复查景区公告。"})
        with self.assertRaisesRegex(ProbeError, "leg_user_quote_invalid"):
            self.authorize(self.explicit, sources={"m1": "只看本地资料。"})
        with self.assertRaisesRegex(ProbeError, "leg_web_disallowed"):
            self.authorize(self.explicit, sources={"m1": "请联网复查景区公告。"}, allowed=False)

    def test_invalid_and_incompatible_modes_are_rejected(self):
        for leg in (None, {}, {"mode": "sufficient"}, {**self.explicit, "missing": "缺项"},
                    {**self.partial, "local_observation_ids": ["r-o1", "r-o1"]}):
            with self.subTest(leg=leg), self.assertRaisesRegex(ProbeError, "leg_invalid_shape"):
                self.authorize(leg)
        with self.assertRaisesRegex(ProbeError, "leg_missing_gap"):
            self.authorize({**self.partial, "missing": " "})


    def test_real_corpus_reaches_model_in_normal_chat_context(self):
        case = deepcopy(chat_fixture.case_fixture("GZ-MULTI-TURN-008"))
        case["conversation"] = [{
            "role": "user", "content": "先查本地知识库并根据游客经验建议老人安排黄果树三个景区的游览顺序。"}]
        answer = "参考游客的实际游览经历，建议让老人先走最想看的景段，再按体力决定是否把另外两处走完。"

        def script(body, snapshot, sent):
            if len(sent) == 1:
                return {"tool_calls": [{"id": "local", "type": "function", "function": {
                    "name": KB_NAME,
                    "arguments": json.dumps({"query": "黄果树三个景区的游览顺序与返程"}, ensure_ascii=False),
                }}]}, "tool_calls"
            local, = [json.loads(row["content"]) for row in body["messages"] if row["role"] == "tool"]
            self.assertEqual(local["status"], "ok")
            self.assertTrue(all(hit["source_url"] and hit["excerpt"] for hit in local["data"]["hits"]))
            return {"content": json.dumps({"kind": "answer", "text": answer, "uncertainties": [],
                                           "evidence_ids": [local["evidence_id"]]}, ensure_ascii=False)}, "stop"

        _, results, sent, _ = chat_fixture.MemoryThroughChat().run_case(case, script)
        result, = results
        self.assertEqual(len(sent), 3, result["trace"].get("stop_reason"))
        self.assertFalse(sent[-1].get("tools"))
        self.assertTrue(result["assistant_text"].startswith(answer))
        self.assertEqual([row.get("name") for row in result["trace"]["tools"]], [KB_NAME])
