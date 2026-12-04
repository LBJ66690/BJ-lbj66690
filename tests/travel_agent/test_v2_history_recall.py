"""Offline tests of the model's run-private history tool."""
import unittest

from backend.agent.history_recall import HistoryRecall


class Store:
    def __init__(self, texts):
        self.rows = [dict(id=f"m{i}", content=text, role=("user", "assistant")[i % 2],
                          created_at="2026-12-03") for i, text in enumerate(texts)]
        self.lookups = 0

    def page(self, cursor=None, limit=30):
        stop = len(self.rows) if cursor is None else int(cursor[1:])
        rows = self.rows[max(0, stop-limit):stop]
        return rows, rows[0]["id"] if stop > len(rows) else None

    def exact(self, ids):
        self.lookups += 1
        return [row for row in self.rows if row["id"] in ids]


class TestHistoryRecall(unittest.TestCase):
    def test_old_turn_beyond_page_and_source_order(self):
        store = Store(["早先讨论住宿选择", "青溪小院预算4000元，松径客栈5500元"] + ["整理行李"]*80)
        result = HistoryRecall(store).read({"query": "青溪小院 4000"})
        self.assertEqual(result["coverage"], "full")
        self.assertEqual(result["scanned_count"], 82)
        self.assertEqual([r["message_id"] for r in result["matches"]], ["m0", "m1"])

    def test_scope_and_query_bound_continuation(self):
        store = Store(["目标地点"] + ["一般对话"]*49)
        reader = HistoryRecall(store, max_messages=30)
        result = reader.read({"query":"目标地点"})
        self.assertEqual(result["coverage"],"partial")
        self.assertTrue(result["has_more"])
        cursor = result["next_cursor"]
        self.assertTrue(HistoryRecall(store).read({"query":"目标地点","cursor":cursor})["error"])
        self.assertTrue(HistoryRecall(store).read({"cursor":cursor, "query":"其他"})["error"])
        again = reader.read({"query":"目标地点","cursor":cursor})
        self.assertEqual(again["matches"][0]["message_id"],"m0")
        self.assertEqual(again["scanned_count"],20)
        self.assertTrue(reader.read({"query":"线路"})["error"])

    def test_exact_old_ids_and_continued_offsets(self):
        store=Store(["甲"*3000]+["其他"]*80)
        reader=HistoryRecall(store, max_messages=1)
        args={"message_ids":["m0","unavailable"]}
        first=reader.read(args)
        match=first["matches"][0]
        self.assertEqual(match["start"],0)
        self.assertTrue(match["truncated"])
        self.assertEqual(first["missing_ids"],["unavailable"])
        second=reader.read({**args,"cursor":first["next_cursor"]})
        self.assertEqual(second["matches"][0]["start"], match["end"])
        self.assertEqual(store.lookups,2)

    def test_cap_inside_message_continues_without_skipping(self):
        reader=HistoryRecall(Store(["甲"*30+"乙地"]), max_bytes=60)
        result=reader.read({"query":"乙地"})
        self.assertEqual(result["coverage"],"partial")
        again=reader.read({"query":"乙地","cursor":result["next_cursor"]})
        self.assertEqual(again["coverage"],"full")
        match,=again["matches"]
        self.assertIn("乙地",match["content"])
        self.assertEqual(match["start"],20)

    def test_window_dedup_cancel_duplicate_and_injection(self):
        store=Store(["旧话", "最近青岩"])
        reader=HistoryRecall(store)
        self.assertEqual(reader.read({"query":"青岩"}, recent_ids=["m1"])["matches"],[])
        self.assertTrue(reader.read({"query":"青岩"})["error"])
        self.assertTrue(HistoryRecall(store).read({"query":"旧话","owner_id":"someone"})["error"])
        self.assertTrue(HistoryRecall(store, cancelled=lambda:True).read({"message_ids":["m0"]})["error"])
        self.assertEqual(store.lookups,0)

    def test_removed_source_is_not_returned_after_ranking(self):
        store = Store(["酒店预算4000", "好的"])
        store.exact = lambda ids: []
        data = HistoryRecall(store).read({"query":"酒店预算"})
        self.assertEqual(data["matches"], [])

    def test_search_cursor_rejects_different_query_on_same_run(self):
        reader = HistoryRecall(Store(["旧事"]*40), max_messages=30)
        first = reader.read({"query":"旧事"})
        self.assertEqual(reader.read({"query":"新事", "cursor":first["next_cursor"]})["error"],
                         "invalid_history_cursor")

    def test_frozen_m01_originals_match_beyond_first_page(self):
        import json
        from pathlib import Path
        manifest = Path(__file__).resolve().parents[2]/"docs/v2/cases/manifest.json"
        slot = next(x for x in json.loads(manifest.read_text(encoding="utf-8-sig"))["slots"]
                    if x["case_id"] == "M01")
        case = slot["frozen_case"]
        fixture = case["fixtures"]
        texts = [m["content"] for m in fixture["initial_history"]]
        filler = fixture["filler_generation"]
        for i in range(filler["repeat_pairs"]):
            texts.extend(filler["literal_pairs"][i % len(filler["literal_pairs"])])
        texts.extend(m["content"] for m in fixture["final_history"])
        result = HistoryRecall(Store(texts)).read({"query":case["conversation"][0]["content"]},
                    recent_ids=[f"m{i}" for i in range(len(texts)-30, len(texts))])
        self.assertEqual(result["coverage"], "full")
        self.assertEqual(result["scanned_count"], 326)
        self.assertEqual([x["content"] for x in result["matches"]], texts[:4])
