"""V2-02 delivery through the authenticated product API, with one controlled forecast."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx2

from backend.agent.runtime import completion_claim, cost_issues, official_buffer_issue
from benchmark.evidence import Journal
from benchmark.product import exercise_product
from benchmark.test_product import case_fixture


class AnswerDelivery(unittest.TestCase):
    def exercise(self, initial, corrected=None):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"MAAS_API_KEY": "offline-test-credential"}):
            root = Path(folder)
            journal = Journal(root / "events.jsonl")
            bodies = []

            def send(request):
                body = json.loads(request.content)
                bodies.append(body)
                receipt = next((m for m in body["messages"] if m["role"] == "tool"), None)
                if receipt is None:
                    tool = next(s["function"]["name"] for s in body["tools"] if "weather_forecast" in s["function"]["name"])
                    message = {"tool_calls": [{"id": "weather-1", "type": "function", "function": {
                        "name": tool, "arguments": json.dumps({"place": "梵净山东门", "date": "2026-12-04"})}}]}
                    reason = "tool_calls"
                else:
                    ref = json.loads(receipt["content"])["evidence_id"]
                    text = corrected if len(bodies) > 2 and corrected else initial
                    message = {"content": json.dumps({"kind": "answer", "text": text,
                                                      "uncertainties": [], "evidence_ids": [ref]}, ensure_ascii=False)}
                    reason = "stop"
                return httpx2.Response(200, json={"choices": [{"finish_reason": reason, "message": message}]})

            exercise_product(case_fixture("GZ-TOOL-DECISION-008"), root / "instance", journal,
                             5, transport=httpx2.MockTransport(send))
            events = journal.rows()
            self.assertEqual(sum(e["kind"] == "supplier_result" for e in events), 1)
            final = next(e["record"]["result"] for e in events if e["kind"] == "turn_finished")
            return final, bodies

    def test_keeps_correct_threshold_decision_and_explanation(self):
        original = "明天梵净山东门的降水概率为73%，超过一半，因此只安排半天。余下时间留给室内活动。"
        final, bodies = self.exercise(original)
        self.assertTrue(final["assistant_text"].startswith(original), final["assistant_text"])
        self.assertEqual(len(bodies), 3)
        self.assertFalse(bodies[-1].get("tools"))
        self.assertEqual(final["trace"]["answer_delivery"]["model_final_text"], original)
        self.assertEqual(final["trace"]["answer_delivery"]["delivered_text"], final["assistant_text"])

    def test_conflicting_number_is_sent_back_once_with_bound_evidence(self):
        wrong = "梵净山东门的降水概率为30%，可以玩全天。"
        fixed = "梵净山东门的降水概率为73%，超过一半，因此只安排半天。"
        final, bodies = self.exercise(wrong, fixed)
        self.assertEqual(len(bodies), 3)
        self.assertFalse(bodies[-1].get("tools"))
        feedback = bodies[-1]["messages"][-1]["content"]
        self.assertIn("rain_probability_pct", feedback)
        self.assertIn("73", feedback)
        self.assertIn("30", feedback)
        self.assertIn(fixed, final["assistant_text"])
        self.assertEqual(final["trace"]["reply_composer"]["source"], "agent_repaired")

    def test_failed_repair_returns_verified_weather_only(self):
        final, bodies = self.exercise("梵净山东门的降水概率为30%，我已经帮你订好酒店。")
        self.assertEqual(len(bodies), 3)
        self.assertIn("73%", final["assistant_text"])
        self.assertNotIn("30%", final["assistant_text"])
        self.assertNotIn("订好酒店", final["assistant_text"])
        self.assertEqual(final["state"], "partial")
        self.assertEqual(final["trace"]["reply_composer"]["source"], "verified_fallback", final["trace"].get("answer_delivery"))

    def test_repeated_weather_conflict_does_not_retry_or_requery(self):
        answer = "梵净山东门的降水概率为30%，可以玩全天。"
        final, bodies = self.exercise(answer, answer)
        self.assertEqual(len(bodies), 3)
        self.assertEqual(final["trace"]["answer_delivery"]["repair_count"], 1)
        self.assertEqual(final["trace"]["answer_guard"], "claim_conflict")
        self.assertIn("73%", final["assistant_text"])
        self.assertNotIn("30%", final["assistant_text"])

    def test_completion_claims_require_receipt_but_conditionals_do_not(self):
        completed = ("我已经支付了全款。", "我已成功支付。", "酒店已经订妥。",
                     "正式行程已保存。", "两张景区门票已购。", "已经帮你叫到车。")
        conditional = ("如已付款，就查询订单。", "行程未保存。", "你提到酒店已订好。",
                       "生成的是行程草稿，不能视为已保存行程。")
        for text in completed:
            with self.subTest(text=text):
                self.assertIsNotNone(completion_claim(text))
        for text in conditional:
            with self.subTest(text=text):
                self.assertIsNone(completion_claim(text))

    def test_only_official_buffer_is_subject_to_official_receipt_check(self):
        self.assertIsNone(official_buffer_issue("建议预留30分钟换乘缓冲。", []))
        self.assertIsNotNone(official_buffer_issue("官方要求提前30分钟候机。", []))

    def test_group_total_is_checked_against_its_receipt(self):
        rows = [{"name": "cost_summary", "status": "PASS", "observation_evidence_id": "total-e1",
                 "observed": {"total_fen": 32000, "currency_totals": {"CNY": 32000}}}]
        self.assertEqual(cost_issues("全程总价为320元。按体力选这条路线。", rows), [])
        issue, = cost_issues("全程总价为520元。", rows)
        self.assertEqual((issue["expected"], issue["actual"], issue["evidence_id"]),
                         (32000, 52000, "total-e1"))
