"""Replay the four recorded supplier observations through the public reply composer."""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from backend.agent.reply_composer import ReplyComposer


class TransportDelivery(unittest.TestCase):
    def setUp(self):
        sample = json.loads(Path("docs/review/r12-logs/expansion/batch-06/A09-1.json").read_text(encoding="utf-8-sig"))
        self.rows = [dict(row, observation_evidence_id=row["evidence_ref"])
                     for row in sample["turns"][0]["trace"]["tools"] if row.get("evidence_ref")]

    def deliver(self, rows, draft, guard=None):
        composer = ReplyComposer("比较上海到贵阳高铁和飞机", [], {})
        ids = [row["observation_evidence_id"] for row in rows]
        composer.offer(dict(text=draft, kind="answer", evidence_ids=ids))
        trace = dict(tools=rows, answer_guard=guard)
        packet = dict(run_id="sample", state="partial", assistant_text="", result=dict(kind="answer"),
                      uncertainties=[], trace=trace, evidence_ids=ids)
        task = SimpleNamespace(link_choice=lambda p: p, goals={}, clarification=lambda: None, composite=len(rows)>1)
        packet = composer.query_delivery(packet, task, question=composer.question, query={"kind":"rail"},
                                         map_parameters={}, bound={}, quotes=None, provider_log=[], discoveries=[])
        delivered = composer.compose(packet, task)
        self.assertEqual(delivered["evidence_ids"], ids)
        return delivered["assistant_text"]

    def test_a09(self):
        lead = "如果更在意出行时间，可以优先考虑航班；如果不想处理机场流程，可以考虑高铁。"
        for guard, bad in [(None, ""), ("unverified_numeric_buffer", "请提前90分钟候机。"),
                           ("unverified_door_to_door_total", "门到门共5小时，全程总价999元。")]:
            text = self.deliver(self.rows, lead + bad, guard)
            self.assertTrue(text.startswith(lead))
            for value in ("G1321", "06:07", "15:29", "9C8885", "17:00", "20:00", "MU5445", "15:55",
                          "19:05", "驾车估时约 18 分钟", "驾车估时约 13 分钟", "城市参考点", "税费未知"):
                self.assertIn(value, text)
            self.assertNotIn("90分钟", text)
            self.assertNotIn("999", text)
            self.assertNotIn("5小时", text)

    def test_single_legs(self):
        rail = self.deliver(self.rows[:1], "可以坐G1321，06:00出发，15:29抵达。")
        self.assertIn("可以坐G1321，06:07出发，15:29抵达", rail)
        route = self.deliver(self.rows[2:3], "从上海人民广场（城市参考点）到上海虹桥站，驾车预计19分钟。")
        self.assertIn("驾车预计18分钟", route)
