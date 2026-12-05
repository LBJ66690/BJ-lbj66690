"""Stage 02 selected-quote and second-pass reply delivery regressions."""
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock

from backend.agent.reply_composer import ReplyComposer
from backend.agent.taxi_delivery import taxi_text


QUOTE = {
    "kind": "taxi_quote", "from_label": "贵阳北站西广场", "to_label": "甲秀楼",
    "options": [{"vehicle_class": "经济", "min_fen": 5000, "max_fen": 8000}],
}
ESTIMATE = "从贵阳北站西广场到甲秀楼，经济型整车预估50到80元。"
ADVICE = "为了从容换乘，我建议留出20分钟缓冲。"


class FinalDelivery(IsolatedAsyncioTestCase):
    def test_quote_preserves_explicit_planning_buffer_alongside_estimate(self):
        self.assertEqual(taxi_text(ESTIMATE + ADVICE, QUOTE), ESTIMATE + ADVICE)
        self.assertEqual(taxi_text(ESTIMATE + "平台规定提前20分钟叫车。", QUOTE), ESTIMATE)
        self.assertEqual(taxi_text(ESTIMATE + "平台规定建议留出20分钟缓冲。", QUOTE), ESTIMATE)
        self.assertIsNone(taxi_text(ESTIMATE + "我已经替你叫到车了。", QUOTE))

    def test_fallback_stays_with_the_runtime_decision(self):
        composer = ReplyComposer("这次查到什么？", [], {})
        row = {"name": "hotel_search", "status": "PASS", "observation_evidence_id": "e1"}
        text = "入住总价仍待核实。"
        composer.offer({"text": "我倾向续住。\n" + text, "kind": "answer", "evidence_ids": ["e1"]})
        packet = {"assistant_text": text, "state": "partial", "evidence_ids": ["e1"],
                  "result": {"kind": "answer"}, "trace": {"tools": [row]}}
        self.assertEqual(composer.compose(packet, None)["assistant_text"], text)

    def test_knowledge_preserves_valid_composite_answer_and_reports_missing_goals(self):
        from types import SimpleNamespace

        from backend.agent.knowledge import NAME
        from backend.agent.protocol import reply

        model_text = "建议下午少走一级台阶较多的路，给同行老人留出体力。"
        composer = ReplyComposer("问游客经验和明天气温", [], {})
        row = {"name": NAME, "status": "PASS", "observation_evidence_id": "e1",
               "observed": {"hits": [{"title": "游记", "excerpt": "一段仅供参考的游客原话",
                                      "source_url": "https://example.org/note"}]}}
        trace = {"tools": [row], "answer_delivery": {"accepted_final_text": model_text}}
        packet = reply("run", "partial", model_text, "answer", trace, ["timeout"], ["e1"])
        packet["_composed_source"] = "agent"
        tasks = SimpleNamespace(composite=True, link_choice=lambda value: value, clarification=lambda: None,
                                goals={"weather": SimpleNamespace(status="failed", deliverable="明天气温",
                                                                  capability_ids=["weather.forecast"])})
        result = composer.query_delivery(packet, tasks, question="问游客经验和明天气温", query={},
                                         map_parameters=None, bound={}, quotes={}, provider_log=[], discoveries=[])
        self.assertIn(model_text, result["assistant_text"])
        self.assertIn("明天气温", result["assistant_text"])
        self.assertNotIn("一段仅供参考", result["assistant_text"])
        self.assertEqual(result["state"], "partial")

    def test_knowledge_links_do_not_attribute_an_answer_to_the_first_hit(self):
        from backend.agent.knowledge import NAME
        from backend.agent.runtime import partial_from_observations, with_knowledge_source

        hits = [{"title": "原帖甲", "source_url": "https://example.org/a", "excerpt": "需要综合的完整原话"},
                {"title": "原帖乙", "source_url": "https://example.org/b", "excerpt": "另一段完整原话"}]
        rows = [{"name": NAME, "status": "PASS", "observation_evidence_id": "e1", "observed": {"hits": hits}}]
        self.assertEqual(with_knowledge_source("建议早点出发。", rows, evidence_ids=[]), "建议早点出发。")
        linked = with_knowledge_source("建议早点出发。", rows, evidence_ids=["e1"])
        self.assertIn("检索到的参考资料", linked)
        self.assertTrue(all(hit["source_url"] in linked for hit in hits))
        cited = with_knowledge_source("经验来源 https://example.org/b", rows, evidence_ids=["e1"])
        self.assertNotIn("https://example.org/a", cited)
        fallback = partial_from_observations(rows)
        self.assertIn("未完成综合分析", fallback)
        self.assertIn("原帖甲", fallback)
        self.assertNotIn(hits[0]["excerpt"], fallback)

    def test_ordinary_website_read_preserves_the_verified_answer(self):
        from backend.agent.runtime import web_verification_reply

        row = {"name": "web_fetch", "status": "PASS", "observation_evidence_id": "e1",
               "observed": {"sources": [{"url": "https://example.org/page", "excerpts": ["网站里的完整段落"]}]}}
        trace = {"tools": [row]}
        self.assertIsNone(web_verification_reply("比较这两种安排", "run", "completed", trace, [],
                                                 accepted_final="周一先去资料馆。"))
        fallback = web_verification_reply("比较这两种安排", "run", "completed", trace, [])
        self.assertIn("https://example.org/page", fallback["assistant_text"])
        self.assertNotIn("网站里的完整段落", fallback["assistant_text"])

    def test_explicit_forecast_placeholder_delivers_the_verified_fact(self):
        composer = ReplyComposer("天气和安排怎么取舍？", [], {})
        advice = "户外行程可安排得灵活一些。"
        final = {"text": advice + "\n【资料1】", "kind": "answer", "evidence_ids": ["e1"]}
        row = {"name": "weather_forecast", "status": "PASS", "observation_evidence_id": "e1",
               "observed": {"location": "贵阳市区", "date": "2026-12-05",
                            "temperature_c": [8, 16], "rain_probability_pct": 73}}
        composer.expand_facts(final, [row])
        self.assertIn(advice, final["text"])
        self.assertIn("73%", final["text"])
        self.assertNotIn("【资料", final["text"])

    def test_explicit_hotel_price_binds_to_candidate_and_currency(self):
        from backend.agent.hotel_delivery import hotel_claim_conflicts

        first = {"label": "酒店甲", "currency": "CNY", "stay_total_fen": 60000,
                 "nightly_reference_fen": 30000}
        other = {"label": "酒店乙", "currency": "USD", "stay_total_fen": 70000,
                 "nightly_reference_fen": None}
        observed = {"candidates": [first]}
        row = {"name": "hotel_search", "status": "PASS", "observation_evidence_id": "e1", "observed": observed}
        self.assertEqual(hotel_claim_conflicts("这家酒店入住总价为700元。", [row]), [{
            "code": "claim_conflict", "field": "hotel.stay_total_fen", "expected": 60000,
            "actual": 70000, "evidence_id": "e1", "candidate": "酒店甲",
        }])
        self.assertFalse(hotel_claim_conflicts("入住总价为600元；每晚参考300元。优先考虑离次日景点近的一家。", [row]))
        self.assertFalse(hotel_claim_conflicts("如果入住总价为700元，可以再比较。", [row]))
        observed["candidates"].append(other)
        self.assertFalse(hotel_claim_conflicts("入住总价为700美元。", [row]))
        self.assertEqual(hotel_claim_conflicts("酒店乙入住总价为700元。", [row])[0]["field"], "hotel.currency")
        self.assertEqual(hotel_claim_conflicts("酒店乙每晚参考350美元。", [row])[0]["expected"], None)
        self.assertFalse(hotel_claim_conflicts("酒店乙入住总价为700美元。", [row]))
        self.assertFalse(hotel_claim_conflicts("酒店乙入住总价待核实。", [row]))

    async def test_selected_quote_repairs_once_or_preserves_receipt(self):
        import json

        wrong = ESTIMATE.replace("50到80", "60到90")
        for corrected in (True, False):
            with self.subTest(corrected=corrected):
                composer = ReplyComposer("报一下整车估价。", [], {})
                model = Mock()
                model.effective_max_tokens.side_effect = lambda tokens, **_: tokens
                replies = []
                for text in (wrong, ESTIMATE if corrected else wrong):
                    body = json.dumps({"kind": "answer", "text": text, "uncertainties": [], "evidence_ids": ["e1"]})
                    replies.append((200, {"choices": [{"finish_reason": "stop", "message": {"content": body}}]}))
                model.turn = AsyncMock(side_effect=replies)
                budget = Mock()
                budget.remaining.return_value = 30
                packet = {"assistant_text": "行前估价", "state": "completed", "evidence_ids": ["e1"],
                          "result": QUOTE.copy(), "trace": {"model": [], "tools": [
                              {"id": "t1", "name": "taxi_quote", "status": "PASS", "observation_evidence_id": "e1"}]}}
                await composer.quote_draft(model, packet, "none", budget, AsyncMock())
                packet = composer.compose(packet, None)
                self.assertEqual(model.turn.await_count, 2)
                self.assertTrue(all(not call.kwargs.get("tools") for call in model.turn.await_args_list))
                self.assertEqual(len(packet["trace"]["tools"]), 1)
                delivery = packet["trace"]["answer_delivery"]
                self.assertEqual(delivery["repair_count"], 1)
                self.assertEqual(delivery["conflicts"][0]["evidence_id"], "e1")
                self.assertEqual(delivery["conflicts"][0]["expected"], [5000, 8000])
                self.assertEqual(packet["assistant_text"], ESTIMATE if corrected else "行前估价")

    async def test_selected_quote_records_original_final_before_delivery(self):
        composer = ReplyComposer("报一下整车估价。", [], {})
        model = Mock()
        model.effective_max_tokens.side_effect = lambda tokens, **_: tokens
        model.turn = AsyncMock(return_value=(200, {
            "choices": [{"finish_reason": "stop", "message": {"content":
                        '{"kind":"answer","text":"' + ESTIMATE + '","uncertainties":[],"evidence_ids":["e1"]}'}}],
        }))
        budget = Mock()
        budget.remaining.return_value = 30
        packet = {"assistant_text": "行前估价", "state": "completed", "evidence_ids": ["e1"],
                  "result": QUOTE.copy(), "trace": {"model": [], "tools": [
                      {"id": "t1", "name": "taxi_quote", "status": "PASS", "observation_evidence_id": "e1"}]}}
        await composer.quote_draft(model, packet, "none", budget, AsyncMock())
        self.assertEqual(packet["trace"]["answer_delivery"]["model_final_text"], ESTIMATE)
        self.assertEqual(composer.compose(packet, None)["assistant_text"], ESTIMATE)
