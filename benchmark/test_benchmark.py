import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmark.core import ROOT, load_matrix, assignments, new_run
from benchmark.materials import Materials, compose
from benchmark.results import grade, paired, distribution
from benchmark.product import group_boundary, chat_envelope, verify_turn


class BenchmarkTest(unittest.TestCase):
    def test_frozen_input_and_schedule(self):
        matrix = load_matrix()
        rows = assignments(matrix, 72)
        self.assertEqual(len(rows), 570)
        self.assertEqual(len({r["key"] for r in rows}), 570)
        self.assertEqual(len({(r["id"], r["group"]) for r in rows}), 462)
        self.assertNotEqual(rows, assignments(matrix, 73))

    def test_material_treatments_and_history(self):
        material = Materials(ROOT)
        question = "从贵阳去万峰林，适合怎样安排？"
        history = [{"role": "user", "content": "甲组历史"}, {"role": "assistant", "content": "原答"}]
        p = {group: compose(group, question, history if group == "B0" else [], material) for group in ("B0","B1","B2","B3")}
        self.assertEqual(p["B0"][1], {})
        self.assertNotIn("甲组历史", str(p["B3"]))
        self.assertEqual(p["B1"][1]["knowledge"], p["B3"][1]["knowledge"])
        self.assertEqual(p["B2"][1]["skills"], p["B3"][1]["skills"])
        for messages, packs in p.values():
            self.assertEqual(messages[-1], {"role": "user", "content": question})
            self.assertTrue(all(pack["bytes"] <= 1200 for pack in packs.values()))

    def test_product_boundaries(self):
        self.assertEqual(group_boundary("B4")["status"], "READY")
        self.assertEqual(group_boundary("B4")["writes"], [])
        self.assertEqual(group_boundary("B2")["tools"], [])
        self.assertEqual(set(chat_envelope("原话", "client1")), {"text", "entry_point", "reasoning_effort", "client_request_id"})
        self.assertFalse(verify_turn({"run_id": "x"}, "conversation", "client1", "原话", None, [], []))

    def test_scoring_and_hard_checks(self):
        ratings={"understanding": {"score": 4, "reason": "e", "turns": [1], "evidence": ["turn:1"]},
                 "completion": {"score": 5, "reason": "e", "turns": [1], "evidence": ["turn:1"]}}
        self.assertEqual(grade(["understanding","completion"], ratings, {"x": None}, 1)["status"], "BLOCKED")
        self.assertEqual(grade(["understanding","completion"], ratings, {"x": False}, 1)["status"], "FAIL")
        self.assertAlmostEqual(grade(["understanding","completion"], ratings, {"x": True}, 1)["score"], 91.43)

    def test_pairing_weight_and_interaction(self):
        cells = {"case-a": {"B0":[20,30,40], "B1":[40,50,60], "B2":[30,40,50], "B3":[70,80,90]},
                 "case-b": {"B0":[60], "B1":[70], "B2":[70], "B3":[80]},
                 "case-c": {"B0":[None], "B1":[50], "B2":[50], "B3":[70]}}
        result = paired(cells, {"B3":1,"B1":-1,"B2":-1,"B0":1}, iterations=100)
        self.assertEqual(result["n"], 2)
        self.assertEqual(result["mean"], 10)
        self.assertIn("case-c", result["excluded"])
        self.assertEqual(distribution([1,2,3,4]), {"n":4,"mean":2.5,"p50":2,"p95":4})

    def test_run_paths_never_reused(self):
        with TemporaryDirectory() as tmp:
            a, b = new_run(Path(tmp)), new_run(Path(tmp))
            self.assertNotEqual(a, b)
            (a / "kept").write_text("kept")
            self.assertTrue((a / "kept").is_file())
