import json
import unittest

from backend.agent.knowledge import NAME as KB_NAME
from backend.agent.observations import ObservationStore
from backend.tools.model_probe import ProbeError


def knowledge_hit(index=1):
    excerpt = f"游览记录{index}。" + "曾从东侧入口步行。" * 70
    return {"doc_id": f"doc-{index}", "chunk_id": f"chunk-{index}", "title": f"游客记录{index}",
            "excerpt": excerpt, "source_url": f"https://example.org/kb/{index}", "source_type": "travel_note",
            "valid_from": "2025-01-01", "valid_to": "2025-12-31",
            "applicable_dates": ["2025-01-01", "2025-12-31"],
            "material": {"text": f"原文标记{index}。" + "行前先核对开放时间。" * 250,
                         "sha256": "demo-sha", "api_key": "fixture-private-value"},
            "unprojected": "fixture-private-field"}


def accept_knowledge(store, hits, *, call_id="kb", reuse=None):
    result = {"hits": hits, "retrieval_status": "hits_found" if hits else "queried_no_hits",
              "evidence_status": "historical_only" if hits else "queried_no_hits", "historical_only": True}
    return store.accept(KB_NAME, call_id, result, {}, {}, "ok" if hits else "no_evidence", reuse=reuse)


class KnowledgeObservationPages(unittest.TestCase):
    def setUp(self):
        self.trace = {}
        self.store = ObservationStore("fixture", self.trace)

    def test_compact_first_packet_and_bounded_original_even_for_one_hit(self):
        first = accept_knowledge(self.store, [knowledge_hit()])
        self.assertEqual(first.get("page_kind"), "summary")
        self.assertEqual(first["citation_scope"], "document")
        self.assertEqual(first["data"]["evidence_status"], "historical_only")
        self.assertTrue(first["truncated"])
        hit, = first["data"]["hits"]
        self.assertEqual(hit["applicable_dates"], ["2025-01-01", "2025-12-31"])
        self.assertEqual(first["source_refs"][0]["source_url"], hit["source_url"])
        self.assertLessEqual(len(hit["excerpt"]), 240)
        self.assertNotIn("text", hit.get("material", {}))
        self.assertNotIn("原文标记", json.dumps(first, ensure_ascii=False))
        self.assertTrue(first["next_cursor"])

        detail = self.store.read(first["observation_id"], first["next_cursor"])
        self.assertEqual((detail["page_kind"], detail["page_offset"]), ("detail", 0))
        self.assertEqual(detail["evidence_id"], first["evidence_id"])
        self.assertEqual(detail["source_refs"], first["source_refs"])
        original = detail["data"]["hits"][0]["material"]["text"]
        self.assertTrue(original.startswith("原文标记1"))
        self.assertLessEqual(len(original), 1800)
        self.assertNotIn("fixture-private", json.dumps([first, detail], ensure_ascii=False))
        self.assertNotIn("fixture-private-value", json.dumps(self.trace, ensure_ascii=False))
        self.assertIsNone(detail["next_cursor"])
        self.assertFalse(self.store.has_unread_pages())

    def test_page_chain_has_only_its_own_sources_and_stable_cursor(self):
        first = accept_knowledge(self.store, [knowledge_hit(index) for index in range(1, 5)])
        self.assertEqual([row["chunk_id"] for row in first["data"]["hits"]], ["chunk-1", "chunk-2"])
        self.assertEqual([row["source_url"] for row in first["source_refs"]],
                         ["https://example.org/kb/1", "https://example.org/kb/2"])
        cursor = first["next_cursor"]
        for offset in (0, 2):
            detail = self.store.read(first["observation_id"], cursor)
            self.assertEqual(detail, self.store.read(first["observation_id"], cursor))
            self.assertEqual(detail["page_offset"], offset)
            self.assertEqual([row["chunk_id"] for row in detail["data"]["hits"]],
                             [f"chunk-{index}" for index in (offset + 1, offset + 2)])
            self.assertEqual([row["source_url"] for row in detail["source_refs"]],
                             [f"https://example.org/kb/{index}" for index in (offset + 1, offset + 2)])
            cursor = detail["next_cursor"]
        self.assertIsNone(cursor)
        self.assertFalse(self.store.has_unread_pages())

    def test_revocation_and_isolation_of_even_previously_read_cursors(self):
        first = accept_knowledge(self.store, [knowledge_hit()], call_id="first")
        second = accept_knowledge(self.store, [knowledge_hit(2)], call_id="second")
        with self.assertRaisesRegex(ProbeError, "invalid_observation_cursor"):
            self.store.read(second["observation_id"], first["next_cursor"])
        other_run = ObservationStore("other", {})
        with self.assertRaisesRegex(ProbeError, "unknown_observation"):
            other_run.read(first["observation_id"], first["next_cursor"])
        self.store.read(first["observation_id"], first["next_cursor"])
        before = json.dumps(self.trace, sort_keys=True)
        self.store.invalidate({first["evidence_id"]})
        with self.assertRaisesRegex(ProbeError, "unknown_observation"):
            self.store.read(first["observation_id"], first["next_cursor"])
        self.assertTrue(self.store.has_unread_pages())
        self.store.invalidate_all()
        self.assertFalse(self.store.has_unread_pages())
        with self.assertRaisesRegex(ProbeError, "unknown_observation"):
            self.store.read(second["observation_id"], second["next_cursor"])
        self.assertEqual(json.dumps(self.trace, sort_keys=True), before)

    def test_batch_reuse_provides_one_cursor_without_a_duplicate_preview(self):
        first = accept_knowledge(self.store, [knowledge_hit()], call_id="first")
        self.store.read(first["observation_id"], first["next_cursor"])
        duplicate = accept_knowledge(self.store, [knowledge_hit()], call_id="duplicate",
                                     reuse={"cache_layer": "batch", "source_tool_call_id": "first"})
        self.assertFalse(duplicate["data"].get("hits"))
        self.assertTrue(duplicate["next_cursor"])
        detail = self.store.read(duplicate["observation_id"], duplicate["next_cursor"])
        self.assertEqual(detail["data"]["hits"][0]["chunk_id"], "chunk-1")
        self.assertFalse(self.store.has_unread_pages())

    def test_only_excerpt_also_pages_when_preview_omits_text(self):
        hit = knowledge_hit()
        del hit["material"]
        summary = accept_knowledge(self.store, [hit])
        self.assertIn("excerpt", summary["omitted_fields"])
        detail = self.store.read(summary["observation_id"], summary["next_cursor"])
        self.assertEqual(detail["data"]["hits"][0]["excerpt"], hit["excerpt"])
        short = accept_knowledge(self.store, [{**hit, "excerpt": "完整短摘录。"}], call_id="short")
        self.assertIsNone(short["next_cursor"])

    def test_empty_local_and_verified_web_original_keep_their_receipt_contracts(self):
        empty = accept_knowledge(self.store, [])
        self.assertEqual(empty["data"]["retrieval_status"], "queried_no_hits")
        self.assertEqual(empty["citation_scope"], "none")
        self.assertNotIn("evidence_id", empty)
        self.assertIsNone(empty["next_cursor"])
        original = {"url": "https://example.org/source", "source_kind": "web_original", "excerpts": ["资料原文。"]}
        verified = self.store.accept("web_fetch", "original", {"results": [original]}, {}, {}, "ok")
        self.assertEqual(verified["data"]["results"], [original])
        self.assertEqual(verified["citation_scope"], "document")
        self.assertTrue(verified["evidence_id"])

    def test_non_knowledge_candidate_paging_keeps_original_offset(self):
        flights = [{"flight_number": f"TEST-{index}"} for index in range(6)]
        first = self.store.accept("search_flights", "flights", {"flights": flights, "currency": "CNY"}, {}, {}, "ok")
        self.assertEqual(first["data"]["flights"], flights[:5])
        self.assertEqual(first["data"]["tax_status"], "unknown")
        detail = self.store.read(first["observation_id"], first["next_cursor"])
        self.assertEqual(detail["data"]["flights"], flights[5:])
        self.assertEqual(detail["data"]["currency"], "CNY")
        self.assertIsNone(detail["next_cursor"])
