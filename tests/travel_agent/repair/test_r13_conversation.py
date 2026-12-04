"""Conversation continuity through authenticated messages, plus timed offer resolution."""
from datetime import datetime, timedelta, timezone
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import test_r04_conditions as fixtures
from backend.agent.memory import candidate_opinion, displayed_offers


class Conversation(unittest.TestCase):
    setUp = fixtures.fixture.setUp
    ask = fixtures.fixture.ask
    discover = fixtures.fixture.discover
    provider = fixtures.fixture.provider
    session_state = fixtures.fixture.session_state
    model_packet = staticmethod(fixtures.fixture.model_packet)

    # Script the main model's interpretation of the original API test inputs.
    MEMORY_RESPONSES = {
        "我们两个人准备去贵州玩五天。": [
            ("travelers_total", 2, "两个人"), ("days", 5, "五天")],
        "2026-12-10出发，总预算六千。": [
            ("start_date", "2026-12-10", "2026-12-10出发"), ("budget_yuan", 6000, "总预算六千")],
        "改成2026-12-12出发，这次三个人。": [
            ("start_date", "2026-12-12", "改成2026-12-12出发"), ("travelers_total", 3, "这次三个人")],
        "我们两个人想去贵州五天。": [
            ("travelers_total", 2, "两个人"), ("days", 5, "五天")],
        "不想每天换酒店。": [("住宿变动", "不想每天换酒店", "不想每天换酒店")],
        "两位成人，总预算四千，不想太累，喜欢安静。": [
            ("adults", 2, "两位成人"), ("budget_yuan", 4000, "总预算四千"),
            ("pace", "慢节奏", "不想太累"), ("同行需求", "喜欢安静", "喜欢安静")],
        "2026-12-04入住，一间房。": [
            ("check_in", "2026-12-04", "2026-12-04入住"), ("rooms", 1, "一间房")],
        "预算只有四千。": [("budget_yuan", 4000, "预算只有四千")],
    }

    def answer(self, messages, **kwargs):
        self.messages = messages
        if self.next_call:
            return fixtures.fixture.answer(self, messages, **kwargs)
        packet = {"kind": "answer", "text": "可以按这趟的条件来选。", "evidence_ids": [], "uncertainties": []}
        question = next(row["content"] for row in reversed(messages) if row["role"] == "user")
        facts = self.MEMORY_RESPONSES.get(question)
        marker = "下列范围由服务端绑定："
        if facts and marker in messages[0]["content"]:
            scope, _ = json.JSONDecoder().raw_decode(messages[0]["content"].split(marker, 1)[1])
            status = "explicit_correction" if question.startswith("改成") else "explicit_statement"
            packet["memory_patch"] = {"base_version": scope["base_version"], "operations": [
                {"op": "set", "field": field, "value": value, "source_message_id": scope["source_message_id"],
                 "quote": quote, "semantic_status": status} for field, value, quote in facts
            ]}
        return self.model_packet(content=json.dumps(packet, ensure_ascii=False))

    def test_trip_scope(self):
        for question in ("我和女朋友两个人准备去贵州玩五天。", "预算大概六千，我们不想太累，我比较喜欢自然风景。",
                         "那荔波值得去吗？", "如果不去荔波呢？"):
            self.assertEqual(self.ask(question)["state"], "completed")
        self.chat.registry.discover.assert_not_awaited()
        slots = self.session_state()["slots"]
        self.assertEqual([slots[k]["value"] for k in ("travelers_total","days","budget_yuan","pace","旅行重点")],
                         [2,5,6000,"慢节奏","喜欢自然风景"])
        self.assertNotIn("excluded_places", slots)
        self.ask("预算改成四千。")
        self.ask("我更想轻松度假，不去荔波。")
        self.ask("你觉得我们应该住贵阳还是安顺？")
        slots = self.session_state()["slots"]
        self.assertEqual((slots["budget_yuan"]["value"], slots["旅行重点"]["value"], slots["excluded_places"]["value"]),
                         (4000,"更想轻松度假","荔波"))
        self.assertIn("更想轻松度假", self.messages[0]["content"])
        self.ask("另外，国庆想带爸妈再去一趟，不想早起。")
        self.ask("贵州是不是很好玩？")
        self.assertFalse({"budget_yuan","days","travelers_total","excluded_places"} & self.session_state()["slots"].keys())
        self.assertNotIn("女朋友", str(self.messages))

    def test_unclear_budget_waits_for_trip_reference(self):
        self.ask("两个人准备去贵州玩五天。")
        self.ask("总预算六千。")
        self.ask("另外想带爸妈再去一趟。")
        self.assertEqual(self.ask("那趟预算改成四千。")["result"]["result"]["field"], "trip_scope")
        self.assertNotIn("budget_yuan", self.session_state()["slots"])
        self.ask("我是说上一趟。")
        slots = self.session_state()["slots"]
        self.assertEqual([slots[k]["value"] for k in ("days", "budget_yuan")], [5, 4000])
        self.assertNotIn("爸妈", str(self.messages))

    def test_changed_dates_and_party(self):
        self.ask("我们两个人准备去贵州玩五天。")
        self.ask("2026-12-10出发，总预算六千。")
        self.ask("改成2026-12-12出发，这次三个人。")
        slots = self.session_state()["slots"]
        self.assertEqual([slots[k]["value"] for k in ("start_date","travelers_total","days","budget_yuan")],
                         ["2026-12-12",3,5,6000])

    def test_preferences_outlive_recent_turns(self):
        from backend.agent.memory import planner_form
        self.ask("我们两个人想去贵州五天。")
        self.assertFalse(self.session_state().get("pending_question"))
        self.ask("不想每天换酒店。")
        for _ in range(7):
            self.ask("你好！")
        # Force the old preference outside the token window regardless of message count.
        with patch.dict("os.environ", {"TRAVEL_HISTORY_TARGET_TOKENS": "64"}):
            self.ask("两位成人明天在贵阳住一晚，请查一间房的酒店。")
        self.assertIn("不想每天换酒店", self.messages[0]["content"])
        self.assertNotIn("不想每天换酒店", str(self.messages[1:]))
        self.assertEqual(planner_form(self.session_state())["trip_preferences"]["住宿变动"], "不想每天换酒店")

    def test_time_reference(self):
        stamp = datetime.now(timezone.utc)
        items = [{"number":n,"depart_at":"2026-12-04T"+h+":00+08:00"} for n,h in
                 (("9C8885","17:00"),("MU5445","15:55"),("HO1209","08:55"))]
        packet = {"run_id":"r", "assistant_text":"9C8885、MU5445、HO1209", "evidence_ids":["e"],
                  "trace":{"tools":[{"name":"search_flights","status":"PASS","observation_evidence_id":"e",
                                     "observed":{"options":items}}]}}
        state = {"candidate_context_refs":displayed_offers(packet, stamp.isoformat())}
        ask = lambda q: candidate_opinion(q, state, None, stamp.isoformat())
        self.assertIn("9C8885", ask("最晚那班怎么样？").text)
        from backend.agent.context import text_only_intent
        opinion = "如果坐飞机，这几班哪个比较适合我们？"
        self.assertEqual(text_only_intent(opinion), "advice")
        self.assertIsNone(ask(opinion))
        from backend.agent.reply_composer import ReplyComposer
        composer = ReplyComposer(opinion, [], {**state, "slots": {"早起": {"value": "不想早起"}}})
        repaired = composer.conversational_draft({"text": "不存在的班次MU0000最便宜。", "kind": "answer",
                                                  "evidence_ids": []}, "advice")
        composer.offer(repaired)
        self.assertIn("9C8885", repaired["text"])
        self.assertEqual(composer.draft_source, "verified_fallback")
        self.assertIn("重新查询", candidate_opinion(opinion, state, None, (stamp+timedelta(hours=1)).isoformat()).text)
        review = ask("晚一点那班怎么样？")
        question, ids = review.text, review.options
        self.assertNotIn("HO1209", ask("便宜一点那班怎么样？").text)
        self.assertEqual(len(ids),2)
        self.assertNotIn("HO1209",question)
        state["review_options"] = ids
        self.assertIn("MU5445",candidate_opinion("2",state,{"field":"review_candidate"},stamp.isoformat()).text)
        self.assertNotIn("9C8885",candidate_opinion("最晚那班怎么样？",state,None,(stamp+timedelta(hours=1)).isoformat()).text)

    def test_recorded_flights_through_followup_messages(self):
        from backend import agent_storage

        sample = Path("docs/review/r12-logs/expansion/batch-06/A09-1.json")
        rows = json.loads(sample.read_text(encoding="utf-8-sig"))["turns"][0]["trace"]["tools"]
        flight = next(row for row in rows if row["name"] == "search_flights")
        ref = flight["evidence_ref"]
        finish = agent_storage.finish

        def replay(repo, owner, run_id, status, packet):
            packet["trace"]["tools"] = [dict(flight, observation_evidence_id=ref)]
            packet["assistant_text"] = "、".join(option["number"] for option in flight["observed"]["options"])
            packet["evidence_ids"] = [ref]
            return finish(repo, owner, run_id, status, packet)

        with patch.object(agent_storage, "finish", replay):
            first = self.ask("你好！")
        turns = []

        async def interpret(messages, **kwargs):
            turns.append(messages)
            prompt = messages[0]["content"]
            self.assertIn(ref, prompt)
            self.assertIn("MU5445", prompt)
            question = [row["content"] for row in messages if row["role"] == "user"][-1]
            if question == "晚一点那班怎么样？":
                text = "1）9C8885，2）MU5445。你指的是哪班？"
                kind = "clarification"
            else:
                self.assertIn("2）MU5445", str(messages[:-1]))
                text = "你选的是上次查到的 MU5445。"
                kind = "answer"
            return self.model_packet(content=json.dumps(
                {"kind": kind, "text": text, "uncertainties": [], "evidence_ids": [ref]},
                ensure_ascii=False))

        with patch.object(self.chat.model, "turn", interpret):
            pick = self.ask("晚一点那班怎么样？")
            self.assertEqual(pick["state"], "needs_input")
            self.assertNotIn("HO1209", pick["result"]["assistant_text"])
            answer = self.ask("2")["result"]
        self.assertIn("MU5445", answer["assistant_text"])
        self.assertEqual(answer["evidence_ids"], [ref])
        self.assertIn(first["run_id"], turns[-1][0]["content"])
        self.assertFalse(answer["trace"]["tools"])
        self.assertEqual(len(turns), 2)

    def test_three_scopes_and_earlier_budget(self):
        self.ask("我和女朋友两个人准备去贵州玩五天。")
        self.ask("总预算六千。")
        self.ask("另外，国庆想带爸妈再去一趟。")
        self.ask("总预算八千。")
        self.ask("未来另一次贵州旅行，日期还没定。")
        self.assertEqual(self.session_state()["trip_context_id"], 3)
        self.assertEqual(self.ask("那趟预算改成四千。")["result"]["result"]["field"], "trip_scope")
        self.ask("情侣游那次。")
        self.assertEqual(self.session_state()["slots"]["budget_yuan"]["value"], 4000)
        self.ask("国庆那趟。")
        self.assertEqual(self.session_state()["slots"]["budget_yuan"]["value"], 8000)
        self.ask("下一趟。")
        self.assertEqual(self.session_state()["trip_context_id"], 3)
        self.assertNotIn("budget_yuan", self.session_state()["slots"])
        self.ask("春节那趟预算改成五千。")
        self.assertNotIn("budget_yuan", self.session_state()["slots"])

    def test_advisor_delivery_and_known_hotel_inputs(self):
        from backend.agent.reply_composer import ReplyComposer
        from backend.agent.chat_conditions import query_conditions
        self.ask("两位成人，总预算四千，不想太累，喜欢安静。")
        self.ask("2026-12-04入住，一间房。")
        state = self.session_state()
        query, party, *_ = query_conditions("查贵阳市区住一晚的酒店。", state, None, datetime.now(timezone.utc))
        self.assertEqual((party["adults"],query["hotel_fields"]["rooms"],query["hotel_fields"]["check_in"]), (2,1,"2026-12-04"))
        composer = ReplyComposer("高铁和飞机哪个好？", [], state)
        prompt = composer.messages(composer.question, {}, {})[0][0]["content"]
        for fact in ("慢节奏", "喜欢安静", "4000"):
            self.assertIn(fact, prompt)
        def delivered(text, intent):
            return composer.conversational_draft({"text":text}, intent)["text"]
        self.assertEqual(delivered("好的，记下了。可以减少换酒店。", "trip_statement"), "可以减少换酒店。")
        state["task_state"] = {"goals": [{"capability_ids": ["rail.tickets"], "status": "blocked"}]}
        self.assertEqual(delivered("先考虑少换乘的方案。高铁要大半天。", "advice"), "先考虑少换乘的方案。")
        self.assertNotIn("必去名单", delivered("取舍点在你的必去名单里黄果树占多大比重。", "advice"))
        self.assertEqual(delivered("黄果树是这趟行程的核心，住安顺方便。", "advice"), "如果你们把黄果树作为重点，住安顺方便。")

    def test_hotel_supplier_after_preferences(self):
        self.ask("两位成人，总预算四千，不想频繁换酒店，喜欢安静。")
        self.chat.registry.discover.assert_not_awaited()
        self.ask("2026-12-04入住，一间房。")
        suggested = self.ask("请在贵阳市区查住一晚的酒店。")["result"]["result"]
        self.assertEqual((suggested["kind"], suggested["task_type"]), ("task_suggestion", "hotel_search"))
        self.assertFalse(any("provider" in row for row in self.turn_calls))
        params = {"place_id": "guiyang", "check_in": "2026-12-04", "nights": 1, "rooms": 1, "adults": 2}
        self.assertEqual(suggested["prefill"], params)
        self.assertIn("children", suggested["missing_inputs"])
        run = self.ask("提交酒店条件。", task_request={"task_type": "hotel_search", "parameters": params})
        args = next(row["parameters"] for row in self.turn_calls if row.get("provider") == "getHotelDetail")
        occupancy = args["occupancyParam"]
        self.assertEqual((occupancy["adultCount"], occupancy["roomCount"], args["dateParam"]["checkInDate"]), (2, 1, "2026-12-04"))
        self.assertFalse(any("model_tools" in row for row in self.turn_calls))
        self.assertTrue(run["result"]["evidence_ids"])

        group = run["result"]["result"]
        rechecked = self.ask("重新查询这个报价。", result_action={
            "action":"requery", "query_id":group["query_id"], "candidate_id":group["cards"][0]["candidate_id"]})
        fresh = next(row["parameters"] for row in self.turn_calls if row.get("provider") == "getHotelDetail")
        self.assertEqual(fresh["dateParam"], args["dateParam"])
        self.assertTrue(rechecked["result"]["evidence_ids"])
        self.assertTrue(set(run["result"]["evidence_ids"]).isdisjoint(rechecked["result"]["evidence_ids"]))

    def test_advisor_turns_stay_out_of_planning_and_business_tools(self):
        for text in ("你好！", "我们不想早起。", "我不是说过不想早起吗？", "你这个安排不合理。",
                     "预算只有四千。", "四千块怎么安排比较合理？", "五天想去四个地方，会不会太赶？",
                     "黄果树和荔波只能选一个，你推荐哪个？", "高铁和飞机哪个更适合我们？",
                     "我觉得荔波不错。", "我不去荔波了，换个更轻松的建议。"):
            with self.subTest(text=text):
                result = self.ask(text)
                self.assertEqual(result["state"], "completed")
                self.assertEqual(result["result"]["trace"]["tools"], [])
        self.assertNotIn("must_visit", self.session_state()["slots"])
        self.assertEqual(self.session_state()["slots"]["budget_yuan"]["value"], 4000)
        self.assertEqual(self.ask("那就把荔波安排进去。")["state"], "needs_input")
        self.assertEqual(self.ask("这个价格是不是不对？")["result"]["result"]["field"], "quote_item")

    def test_advisor_qualitative_preference_is_not_a_clock_time(self):
        from backend.agent.reply_composer import ReplyComposer
        state = {"slots":{"早起":{"value":"不想早起"}}}
        final = {"text":"明白了。每天九点以后再出门，少换乘。"}
        subject = ReplyComposer("我不是说过不想早起吗？", [], state)
        self.assertEqual(subject.conversational_draft(final,"advice")["text"], "晚些出发，少换乘。")
        subject = ReplyComposer("每天九点以后出门。", [], state)
        self.assertIn("九点", subject.conversational_draft(final,"trip_statement")["text"])
        offered = {"kind":"clarification", "text":"少换酒店能省去搬行李。大概什么时候走？"}
        reply = subject.conversational_draft(offered, "trip_statement")
        self.assertEqual((reply["kind"], reply["text"]), ("answer", "少换酒店能省去搬行李。"))

    def test_price_challenge_reuses_original_query_date(self):
        from backend.agent.chat_conditions import query_conditions
        state = {"slots": {}, "travel_query":{"kind":"hotel","question":"明天查贵阳市区酒店",
                 "dates":["2026-12-04"],"hotel_fields":{"check_in":"2026-12-04","rooms":1,"nights":1}}}
        query, _, effective, _ = query_conditions("这个价格是不是不对？", state, None, datetime.now(timezone.utc))
        self.assertEqual(query["kind"], "hotel")
        self.assertIn("2026-12-04", effective)
        self.assertNotIn("明天", effective)

    def test_budget_advice_keeps_priorities_without_unsupported_prices(self):
        from backend.agent.reply_composer import ReplyComposer
        composer = ReplyComposer("四千块怎么安排比较合理？", [], {"slots":{"budget_yuan":{"value":4000}}})
        draft = {"text":"预算4000元，先保住宿和往返。酒店每晚600–800元。减少跨城就能少搬行李。"}
        self.assertEqual(composer.conversational_draft(draft,"advice")["text"],
                         "预算4000元，先保住宿和往返。减少跨城就能少搬行李。")

    def test_named_addition_only_resumes_a_scoped_replacement_preview(self):
        from backend.agent.revisions import replacement_question, revision_intent
        state = {"trip_ref":{"trip_id":"t","revision":2}, "revision_flow":{"replacement_request":{
            "place":"荔波", "trip_id":"t", "base_revision":2}}}
        pending = {"field":"replacement_target"}
        self.assertIsNone(revision_intent("我觉得荔波不错。", state["trip_ref"]))
        self.assertEqual(revision_intent("那就把荔波安排进去。", state["trip_ref"]), "add_request")
        self.assertEqual(replacement_question("第二天的青岩古镇",state,pending), "第二天的青岩古镇换成荔波")
        state["trip_ref"]["revision"] = 3
        self.assertEqual(replacement_question("第二天的青岩古镇",state,pending), "第二天的青岩古镇")
