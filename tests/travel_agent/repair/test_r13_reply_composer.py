"""Offline checks of final delivery through the authenticated chat API."""
import json
import unittest

import test_r04_conditions as cases
from backend.tools.registry import MCPRegistryError


class ComposerAPI(unittest.TestCase):
    setUp = cases.fixture.setUp
    discover = cases.fixture.discover
    ask = cases.fixture.ask
    session_state = cases.fixture.session_state
    model_packet = staticmethod(cases.fixture.model_packet)
    weather = cases.GoalSelection.weather
    hotel = cases.GoalSelection.hotel

    def provider(self, name, arguments):
        if getattr(self, "hotel_offline", False) and name == "searchHotels":
            raise MCPRegistryError("timeout")
        data = cases.fixture.provider(self, name, arguments)
        if name == "searchHotels":
            # The composer success fixture has one matching offer with a verified detail.
            data["hotelInformationList"] = [row for row in data["hotelInformationList"] if row["hotelId"] == 12]
        return data

    def answer(self, messages, **kwargs):
        if "用户已确认点位" in messages[0]["content"]:
            self.assertFalse(kwargs.get("tools"))
            info = json.loads(messages[-1]["content"])
            quote = info["data"]
            self.quote_turns += 1
            if getattr(self, "quote_model_unavailable", False):
                raise RuntimeError("model unavailable")
            body = f"你选的{quote['from_label']}到{quote['to_label']}，经济型整车预估50到80元。"
            return self.model_packet(content=json.dumps({"kind": "answer", "text": body,
                                     "uncertainties": [], "evidence_ids": [info["evidence_id"]]}))
        packet = cases.GoalSelection.answer(self, messages, **kwargs)
        message = packet[1]["choices"][0]["message"]
        if "content" in message:
            obj = json.loads(message["content"])
            feedback = messages[-1]["content"]
            repair = "终稿事实校验反馈" in feedback
            if repair:
                self.assertFalse(kwargs.get("tools"))
                self.fact_feedback = feedback
            obj["text"] = (getattr(self, "repair_prose", None) if repair else None) or self.prose
            message["content"] = json.dumps(obj, ensure_ascii=False)
        return packet

    def check(self, question, prose, strategy, *, calls=(), source=None):
        self.prose, self.calls = prose, calls
        result = self.ask(question)["result"]
        meta = result["trace"]["reply_composer"]
        self.assertEqual(meta["strategy"], strategy, result["assistant_text"])
        if source:
            self.assertEqual(meta["source"], source, result["assistant_text"])
        self.assertEqual(result["schema_version"], "2.0")
        self.assertNotIn("【资料", result["assistant_text"])
        return result

    def test_chat_and_definition(self):
        for question, text, strategy in [
            ("你好呀！", "你好！今天想聊聊贵州的什么？", "chat"),
            ("门到门时间是什么意思？", "从你离开出发地到抵达目的地的全部用时。", "simple"),
        ]:
            with self.subTest(question=question):
                self.chat.registry.discover.reset_mock()
                result = self.check(question, text, strategy, source="agent")
                self.assertEqual(result["assistant_text"], text)
                self.chat.registry.discover.assert_not_awaited()
                self.assertEqual(len(result["trace"]["model"]), 1)

    def test_qualitative_preference_does_not_set_a_departure_hour(self):
        self.prose, self.calls = "行程会按不早起来安排，第一站尽量安排在 9 点以后。", ()
        packet = self.ask("我们这趟旅行不想早起。")["result"]
        self.assertNotIn("9 点", packet["assistant_text"])
        self.assertIn("不想早起", packet["assistant_text"])
        self.assertFalse(packet["trace"]["tools"])

    def test_weather_keeps_advice_with_bound_observation(self):
        result = self.check("查贵阳明天的天气预报。", "把户外活动安排得灵活一些。\n【资料1】",
                            "query", calls=[self.weather()], source="agent")
        self.assertTrue(result["assistant_text"].startswith("把户外活动安排得灵活一些。"))
        self.assertEqual(result["assistant_text"].count("70%"), 1)
        self.assertEqual(len(result["evidence_ids"]), 1)

    def replay_weather_and_form(self, prose, *, omit_refs=False):
        """Replay observations from an authorized hotel form and a natural weather lookup."""
        from backend.agent.protocol import reply
        from backend.agent.reply_composer import ReplyComposer
        from backend.agent.runtime import partial_from_observations, quote_answer_guard
        from backend.agent.task_state import TaskState

        self.prose, self.calls = "已查询天气。", [self.weather()]
        weather = self.ask("查贵阳明天的天气预报。")["result"]["trace"]["tools"][0]
        _, parameters = self.hotel()
        query = self.ask("提交酒店查询。", task_request={"task_type": "hotel_search", "parameters": parameters})
        hotel = query["result"]["trace"]["tools"][0]
        self.assertEqual((weather["name"], hotel["name"]), ("weather_forecast", "hotel_search"))
        rows = [weather, hotel] if hotel["status"] == "FAIL" else [hotel, weather]
        refs = [row["observation_evidence_id"] for row in rows if row["status"] == "PASS"]
        task = TaskState(self.cid, "replay", 1, [("hotel.search", {}, None), ("weather.forecast", {}, None)])
        for row in rows:
            if row["status"] == "PASS":
                task.observe(row["name"], {"status": "ok", "evidence_id": row["observation_evidence_id"],
                                          "data": row["observed"]})
            else:
                task.record_failure(row["name"], row["error"])
        state = "completed" if len(refs) == len(rows) else "partial"
        question = "根据已经查询的资料说明酒店和天气。"
        trace = {"tools": rows}
        composer = ReplyComposer(question, [], {})
        final = {"text": prose, "kind": "answer", "evidence_ids": [] if omit_refs else refs}
        composer.expand_facts(final, rows, composite=True)
        trace["answer_guard"] = quote_answer_guard(final["text"], rows, question)
        composer.offer(final)
        fallback = partial_from_observations(rows, ending="").strip()
        packet = reply("replay", state, fallback, "answer", trace, evidence_ids=refs)
        packet = composer.query_delivery(packet, task, question=question, query={}, map_parameters={},
                                         bound={}, quotes=None, provider_log=[], discoveries=[])
        return composer.compose(packet, task)

    def test_two_tools_keep_model_order(self):
        result = self.replay_weather_and_form("先看天气，再决定住哪里。\n【资料2】\n【资料1】")
        self.assertLess(result["assistant_text"].index("70%"), result["assistant_text"].index("喷水池"))
        self.assertEqual(len(result["evidence_ids"]), 2)
        self.assertEqual(result["trace"]["reply_composer"], {"source": "agent", "strategy": "query"})

    def test_partial_failure_keeps_weather(self):
        self.hotel_offline = True
        result = self.replay_weather_and_form("查到了。")
        self.assertIn("70%", result["assistant_text"])
        self.assertIn("酒店", result["assistant_text"])
        self.assertNotIn("timeout", result["assistant_text"])
        self.assertNotIn("喷水池酒店", result["assistant_text"])

    def test_partial_failure_preserves_explanation_and_next_step(self):
        self.hotel_offline = True
        prose = "户外行程先按这份预报准备。\n【资料1】\n酒店这次查询超时，可以稍后再查房型。"
        result = self.replay_weather_and_form(prose)
        self.assertEqual(result["trace"]["reply_composer"], {"strategy": "partial", "source": "agent"})
        self.assertIn("可以稍后再查房型", result["assistant_text"])
        self.assertEqual(result["assistant_text"].count("超时"), 1)

    def test_plain_forecast_and_mismatched_forecast(self):
        prose = (f"出门带把伞。{cases.DAY} 贵阳市区预计8.1到16.3度，下雨概率为70%。"
                 "Open-Meteo 的预报覆盖甲秀楼附近参考点的预报网格。")
        samples = [
            (prose, None, "query", "agent", 0),
            (prose.replace("70%", "17%"), prose, "query", "agent_repaired", 1),
            (prose + "肯定不会下雨。", None, "partial", "verified_fallback", 1),
        ]
        for body, correction, strategy, source, attempts in samples:
            with self.subTest(source=source):
                self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
                self.repair_prose = correction
                self.fact_feedback = ""
                result = self.check("查贵阳明天的天气预报。", body, strategy,
                                    calls=[self.weather()], source=source)
                self.assertIn("70%", result["assistant_text"])
                self.assertNotIn("17%", result["assistant_text"])
                self.assertNotIn("肯定不会", result["assistant_text"])
                trace = result["trace"]
                self.assertEqual(trace["answer_delivery"]["repair_count"], attempts)
                self.assertEqual([row["name"] for row in trace["tools"]], ["weather_forecast"])
                if correction:
                    self.assertIn("rain_probability_pct", self.fact_feedback)
                    self.assertEqual(result["assistant_text"], prose)

    def test_weather_does_not_repeat_an_inline_evidence_block(self):
        body = (f"{cases.DAY}贵阳市区气温约8.1～16.3℃，降雨概率70%，出门带把伞。"
                "预报覆盖范围为整个贵州省。【资料1】")
        self.repair_prose = (f"{cases.DAY}贵阳市区气温约8.1～16.3℃，降雨概率70%，出门带把伞。"
                             "覆盖甲秀楼附近参考点的预报网格。来源 Open-Meteo。")
        packet = self.check("贵阳明天多少度，出门要带伞吗？", body, "query", calls=[self.weather()],
                            source="agent_repaired")
        text = packet["assistant_text"]
        self.assertIn("出门带把伞", text)
        self.assertEqual(text.count("70%"), 1)
        self.assertNotIn("整个贵州省", text)
        self.assertIn("Open-Meteo", text)
        self.assertIn("甲秀楼附近参考点的预报网格", text)
        self.assertEqual(packet["trace"]["answer_delivery"]["repair_count"], 1)
        self.assertEqual([row["name"] for row in packet["trace"]["tools"]], ["weather_forecast"])

    def test_missing_child_age_is_requested_in_the_hotel_form(self):
        result = self.ask("两大一小，明天在贵阳市区住一晚，一间房，查酒店。")["result"]
        self.assertEqual(result["result"]["kind"], "task_suggestion")
        self.assertEqual(result["result"]["task_type"], "hotel_search")
        self.assertEqual(result["result"]["missing_inputs"].count("child_ages"), 1)
        self.assertNotIn("child_ages", result["result"]["prefill"])
        self.assertFalse(result["trace"]["tools"])

    def test_plan_uses_composer_and_keeps_itinerary(self):
        from unittest.mock import patch
        planner_reply = self.model_packet(content=json.dumps({"plans": [["jiaxiulou"], ["qingyan"]]}))
        with patch.object(self.chat.model, "turn", return_value=planner_reply):
            run = self.ask(f"{cases.DAY}开始，在贵阳玩两天，我们两个人，必去甲秀楼，全团预算1500元，安排一下行程。")
        result = run["result"]
        self.assertEqual(result["trace"]["reply_composer"]["strategy"], "planning")
        self.assertEqual(result["result"]["kind"], "itinerary")
        self.assertIn("timeline", result["result"])

    def test_comparison_keeps_conditional_advice(self):
        result = self.check("步行和打车哪个好？简单比较舒适程度。", "行李多时我倾向打车；想沿路逛逛，可以步行。",
                            "comparison", source="agent")
        self.assertIn("行李多", result["assistant_text"])

    def test_candidate_then_scoped_quote(self):
        self.quote_turns = 0
        self.calls = [("taxi_points", {"origin": "贵阳北站", "destination": "青岩古镇北门"})]
        self.prose = "你想在哪边上车？"
        first = self.ask("我从贵阳北站打车去青岩古镇北门，先让我选上下车点。")["result"]
        self.assertEqual(first["trace"]["reply_composer"]["strategy"], "clarification")
        self.assertEqual(first["result"]["kind"], "candidate_choices")
        quote = self.ask("2")["result"]
        self.assertEqual(quote["trace"]["reply_composer"]["strategy"], "query")
        self.assertEqual(quote["result"]["kind"], "taxi_quote")
        self.assertIn("西广场", quote["assistant_text"])
        self.assertIn("经济型整车预估50到80元", quote["assistant_text"])
        self.assertEqual(self.quote_turns, 1)
        self.assertEqual(quote["trace"]["reply_composer"]["source"], "agent")
        self.assertEqual([row["name"] for row in quote["trace"]["tools"]], ["taxi_quote"])
        self.assertEqual(sum(row.get("provider") == "get_taxi_service" for row in self.turn_calls), 1)

    def test_selected_quote_survives_model_failure(self):
        self.quote_turns = 0
        self.quote_model_unavailable = True
        self.calls = [("taxi_points", {"origin": "贵阳北站", "destination": "青岩古镇北门"})]
        self.prose = "你想在哪边上车？"
        self.ask("我从贵阳北站打车去青岩古镇北门，先让我选上下车点。")
        packet = self.ask("2")["result"]
        self.assertEqual(packet["result"]["kind"], "taxi_quote")
        self.assertIn("西广场", packet["assistant_text"])
        self.assertIn("整车预估 50–80 元", packet["assistant_text"])
        self.assertEqual(packet["trace"]["reply_composer"]["source"], "verified_fallback")
        self.assertEqual(self.quote_turns, 1)
        self.assertEqual(sum(row.get("provider") == "get_taxi_service" for row in self.turn_calls), 1)

    def test_each_taxi_range_belongs_to_one_vehicle(self):
        from backend.agent.taxi_delivery import taxi_text
        data = {"from_label": "贵阳北站西广场", "to_label": "甲秀楼",
                "options": [{"vehicle_class": "经济", "min_fen": 5000, "max_fen": 8000},
                            {"vehicle_class": "商务", "min_fen": 8200, "max_fen": 9800}]}
        prose = "贵阳北站西广场到甲秀楼，经济型整车预估50到80元；商务型约82到98元。"
        self.assertEqual(taxi_text(prose, data), prose)
        comma_list = prose.replace("；", "，而")
        self.assertEqual(taxi_text(comma_list, data), comma_list)
        repaired = taxi_text(prose.replace("82到98", "50到80"), data)
        self.assertIn("商务型约82–98 元", repaired)
        self.assertIsNone(taxi_text(prose.replace("整车", "每人"), data))
        self.assertIsNone(taxi_text(prose + "已为你叫车。", data))
        self.assertIsNone(taxi_text(prose + "甲秀楼到贵阳北站西广场。", data))
        self.assertIsNone(taxi_text(prose.replace("约82", "最终价格为82"), data))

    def test_unknown_slot_or_internal_code_never_shown(self):
        for attempt in ("【资料2】", "内部状态为 unverified_stay_total。", "工具状态为 FAIL。"):
            with self.subTest(attempt=attempt):
                self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
                result = self.check("查贵阳明天的天气预报。", attempt, "partial", calls=[self.weather()])
                self.assertNotIn(attempt, result["assistant_text"])
                self.assertIn("70%", result["assistant_text"])
