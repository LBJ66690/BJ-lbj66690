"""Test model-authored plans through the authenticated chat API."""
from datetime import timedelta
import json
import unittest
from unittest.mock import patch

from benchmark.test_product import case_fixture
from tests.travel_agent.repair import test_r11_plan as fixtures


DISCOVER_DRAFT = ("discover_capabilities", {"capability_ids": ["trip.draft"]})


class PlanningChat(unittest.TestCase):
    setUp = fixtures.PlannedTrips.setUp
    register = fixtures.PlannedTrips.register
    new_conversation = fixtures.PlannedTrips.new_conversation
    ask = fixtures.PlannedTrips.ask
    discover = staticmethod(fixtures.PlannedTrips.discover)
    provider = fixtures.PlannedTrips.provider
    form_draft = fixtures.PlannedTrips.form_draft
    confirm_draft = fixtures.PlannedTrips.confirm_draft

    def model(self, messages, **options):
        self.models.append((messages, options))
        action = next(self.script)
        offered = {row["function"]["name"] for row in options.get("tools") or ()}
        if action == DISCOVER_DRAFT:
            self.assertIn("discover_capabilities", offered)
            self.assertNotIn("propose_trip_draft", offered)
        if callable(action):
            action = action(messages)
        if isinstance(action, str):
            message = {"content": json.dumps(
                {"kind": "answer", "text": action, "evidence_ids": [], "uncertainties": []}, ensure_ascii=False)}
            return 200, {"choices": [{"finish_reason": "stop", "message": message}]}
        if isinstance(action, dict):
            return 200, {"choices": [{"finish_reason": "stop", "message": {
                "content": json.dumps(action, ensure_ascii=False)}}]}
        calls = action if isinstance(action, list) else [action]
        message = {"tool_calls": [
            {"id": f"planning-{len(self.models)}-{index}", "type": "function",
             "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}
            for index, (name, args) in enumerate(calls)]}
        return 200, {"choices": [{"finish_reason": "tool_calls", "message": message}]}

    def final_answer(self, answer):
        def deliver(messages):
            self.assertFalse(self.models[-1][1].get("tools"))
            return answer(messages) if callable(answer) else answer

        return answer, deliver

    def draft_counts(self):
        with self.app.state.chat.repo.connection() as db:
            return tuple(db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("planning_drafts", "trips"))

    def test_invalid_cross_city_day_gets_one_correction_and_preserves_new_order(self):
        proposal = {"destination": "贵阳和安顺", "start_date": fixtures.START, "days": 1,
                    "adults": 2, "children": 0}
        tool = "propose_trip_draft"
        self.script = iter([
            DISCOVER_DRAFT,
            self.memory_patch([("start_date", fixtures.START, "12月5日", "explicit_statement")],
                              then=(tool, {**proposal, "plans": [["qingyan", "huangguoshu"]]})),
            (tool, {**proposal, "plans": [["qingyan", "jiaxiulou"]]}),
            *self.final_answer("先游青岩古镇，再去甲秀楼。开放时间和总费用待核实。"),
        ])
        reply = self.ask("12月5日两位成人，帮我排贵阳和安顺的一日行程卡，青岩或黄果树都可以。")
        card = reply["result"]
        self.assertEqual(card["kind"], "itinerary", reply["assistant_text"])
        stops = card["timeline"]["result"]["days"][0]["stops"]
        self.assertEqual([stop["poi_id"] for stop in stops], ["qingyan", "jiaxiulou"])
        self.assertEqual(self.draft_counts(), (1, 0))
        with self.app.state.chat.repo.connection() as db:
            stored = json.loads(db.execute("SELECT payload_json FROM planning_drafts").fetchone()[0])
        self.assertEqual(stored["provenance"]["start_date"]["source"], "current_message")
        self.assertEqual(stored["provenance"]["destination"]["confirmation"], "suggested")
        self.assertEqual(len(self.models), 5)
        feedback = json.loads(self.models[2][0][-1]["content"])
        self.assertEqual(feedback["planning_feedback"]["code"], "unsupported_day_area")
        self.assertIn("黄果树", feedback["summary"])
        self.assertFalse(feedback["saved"])
        self.assertFalse(self.models[-1][1].get("tools"))

    def test_failed_correction_preserves_specific_conflict_without_another_draft_attempt(self):
        proposal = {"destination": "贵阳和安顺", "start_date": fixtures.START, "days": 1,
                    "adults": 2, "plans": [["qingyan", "huangguoshu"]]}
        self.script = iter([
            DISCOVER_DRAFT,
            self.memory_patch([("start_date", fixtures.START, "12月5日", "explicit_statement")],
                              then=("propose_trip_draft", proposal)),
            ("propose_trip_draft", {**proposal, "plans": [["jiaxiulou", "huangguoshu"]]}),
            ("propose_trip_draft", {**proposal, "plans": [["jiaxiulou", "qingyan"]]}),
            "甲秀楼和黄果树不宜安排在同一天。",
        ])
        reply = self.ask("12月5日两名成人，想同一天去贵阳和安顺，请生成行程卡。")
        calls = [row for row in reply["trace"]["tools"] if row.get("name") == "propose_trip_draft"]
        self.assertEqual(len([row for row in calls if row["status"] == "needs_input"]), 2)
        self.assertIn("跨旅行区域", reply["assistant_text"])
        self.assertIn("甲秀楼", reply["assistant_text"])
        self.assertEqual(self.draft_counts(), (0, 0))

    def test_unknown_calendar_date_can_fall_back_to_relative_prose_without_a_draft(self):
        relative = "第1天抵达贵阳后入住并在附近吃饭，第2天去黄果树，午饭后留90分钟休息。"
        for question, skill in (
            ("周一到周二想带孩子去贵阳和安顺，日期还没定，先按天给个草案，两位成人和一个孩子。", None),
            ("12月5日是酒店取消截止，不是出发日。出发还没定，先给两名成年人排两天草案。", None),
            ("出发还没定，先给两名成年人排两天草案。", "itinerary"),
        ):
            with self.subTest(question=question, skill=skill):
                self.models.clear()
                self.script = iter([
                    *((DISCOVER_DRAFT,) if skill is None else ()),
                    ("propose_trip_draft", {"destination": "贵阳和安顺", "start_date": fixtures.START, "days": 2,
                                           "adults": 2, "plans": [["jiaxiulou"], ["huangguoshu"]]}),
                    relative,
                ])
                reply = self.ask(question, conversation=self.new_conversation(), skill=skill)
                self.assertEqual(reply["result"]["kind"], "answer", reply["assistant_text"])
                self.assertEqual(reply["assistant_text"], relative)
                self.assertEqual(self.draft_counts(), (0, 0))
                self.assertFalse(self.provider_calls)
                feedback = json.loads(self.models[2 if skill is None else 1][0][-1]["content"])
                self.assertEqual(feedback["field"], "start_date")
                self.assertFalse(feedback["saved"])

    @staticmethod
    def memory_patch(fields, *, then=None):
        def apply(messages):
            scope, _ = json.JSONDecoder().raw_decode(messages[0]["content"].split("下列范围由服务端绑定：", 1)[1])
            patch = "apply_memory_patch", {"base_version": scope["base_version"], "operations": [
                {"op": "set", "field": field, "value": value, "quote": quote, "semantic_status": status,
                 "source_message_id": scope["source_message_id"]} for field, value, quote, status in fields]}
            return [patch, then] if then else patch
        return apply

    def test_changed_budget_requires_current_quote_before_card_creation(self):
        self.script = iter([self.memory_patch([("budget_yuan", 6000, "总预算6000元", "explicit_statement")]), "按预算6000元讨论。"])
        self.assertEqual(self.ask("总预算6000元。")["state"], "completed")
        proposal = {"destination": "贵阳", "start_date": fixtures.START, "days": 1,
                    "travelers_total": 2, "budget_fen": 400000, "budget_scope": "group", "plans": [["jiaxiulou"]]}
        self.models.clear()
        self.script = iter([
            DISCOVER_DRAFT,
            ("propose_trip_draft", proposal),
            self.memory_patch([("budget_yuan", 4000, "改成4000元", "explicit_correction"),
                               ("start_date", fixtures.START, "12月5日", "explicit_statement")]),
            ("propose_trip_draft", proposal),
            *self.final_answer("按全团4000元草拟，费用待核实。"),
        ])
        result = self.ask("全团预算改成4000元。两个人12月5日在贵阳，帮我生成一日行程卡。")
        self.assertEqual(result["result"]["kind"], "itinerary", result["assistant_text"])
        self.assertEqual(result["result"]["timeline"]["result"]["budget"]["cap_fen"], 400000)
        self.assertEqual(self.draft_counts(), (1, 0))
        feedback = json.loads(self.models[2][0][-1]["content"])["planning_feedback"]
        self.assertEqual(feedback["code"], "stored_plan_condition_conflict")
        self.assertTrue(feedback["can_correct"])

    def test_frozen_family_relative_plan_uses_all_original_turns_without_booking(self):
        case = case_fixture("GZ-COMPLEX-SCENARIOS-001")
        final = ("第1天抵达后入住、在附近吃饭。第2天上午安排黄果树，午饭后留90分钟午睡，"
                 "舍掉走不完的路段。第3天轻松逛，和第2晚住同一家酒店。"
                 "第4天留在贵阳一带。第5天午饭后休息，下午从贵阳出发。"
                 "两位成人带五岁孩子，日期、接驳和营业时间待核实。")
        self.script = iter([
            "先按从贵阳进出和五天来讨论。", "每天午饭后给五岁的孩子留出90分钟。",
            "首日下午只排入住和附近吃饭。", "第二天保留黄果树，走不完就删掉长线，午饭后休息。",
            "第二、第三晚安排同一家酒店。", final,
        ])
        questions = [row["content"] for row in case["conversation"]]
        for question in questions:
            reply = self.ask(question)
            self.assertEqual(reply["state"], "completed", reply["assistant_text"])
        self.assertEqual(reply["assistant_text"], final)
        self.assertEqual([row["content"] for row in self.models[-1][0] if row["role"] == "user"], questions)
        self.assertFalse(self.provider_calls)
        self.assertEqual(self.draft_counts(), (0, 0))

    def test_only_user_confirmed_required_stop_is_required(self):
        proposal = {"destination": "贵阳", "start_date": fixtures.START, "days": 1, "adults": 2,
                    "plans": [["qingyan"]]}
        self.script = iter([
            DISCOVER_DRAFT,
            self.memory_patch([("start_date", fixtures.START, "12月5日", "explicit_statement"),
                               ("must_visit", "青岩古镇", "青岩古镇必去", "explicit_statement")],
                              then=("propose_trip_draft", proposal)),
            *self.final_answer("行程卡保留青岩古镇，黄果树作为另选。"),
        ])
        reply = self.ask("12月5日两名成人。帮我排一天行程卡。青岩古镇必去，黄果树是可选项。")
        self.assertEqual(reply["result"]["kind"], "itinerary", reply["assistant_text"])
        stops = reply["result"]["timeline"]["result"]["days"][0]["stops"]
        self.assertEqual([stop["poi_id"] for stop in stops], ["qingyan"])
        self.assertEqual(self.draft_counts(), (1, 0))

    def test_late_budget_correction_withdraws_card_created_using_old_budget(self):
        self.script = iter([
            self.memory_patch([("budget_yuan", 6000, "总预算6000元", "explicit_statement")]),
            "按预算6000元讨论。",
        ])
        self.ask("总预算6000元。")
        proposal = {"destination": "贵阳", "start_date": fixtures.START, "days": 1, "adults": 2,
                    "budget_fen": 600000, "budget_scope": "group", "plans": [["jiaxiulou"]]}
        update = self.memory_patch([("budget_yuan", 4000, "改成4000元", "explicit_correction")])

        def late_patch(messages):
            return {"kind": "answer", "text": "已经按全团4000元调整卡片。", "evidence_ids": [],
                    "uncertainties": [], "memory_patch": update(messages)[1]}

        self.script = iter([
            DISCOVER_DRAFT,
            self.memory_patch([("start_date", fixtures.START, "12月5日", "explicit_statement")],
                              then=("propose_trip_draft", proposal)),
            *self.final_answer(late_patch),
            "总预算改成4000元，旧卡片已经撤回。可以先保留甲秀楼的文字安排。",
        ])
        reply = self.ask("全团预算改成4000元。两个人12月5日逛贵阳，帮我生成一日行程卡。")
        self.assertEqual(reply["state"], "partial", reply["assistant_text"])
        self.assertEqual(reply["result"]["kind"], "answer")
        self.assertNotIn("itinerary_draft", reply["result"])
        self.assertIn("4000", reply["assistant_text"])
        self.assertEqual(self.draft_counts(), (0, 0))
        state = self.client.get(f"/api/v2/conversations/{self.conversation}/state").json()
        self.assertEqual(state["slots"]["budget_yuan"]["value"], 4000)

    def test_lifting_exclusion_in_the_same_turn_reopens_catalog_point(self):
        self.script = iter([
            self.memory_patch([("excluded_places", "黄果树", "先不去黄果树", "explicit_statement")]),
            "这趟先不去黄果树。",
        ])
        self.assertEqual(self.ask("这趟先不去黄果树。")["state"], "completed")

        def remove_exclusion(messages):
            patch = self.memory_patch([("start_date", fixtures.START, "12月5日", "explicit_statement")])(messages)
            patch[1]["operations"].append({
                "op": "retract", "field": "excluded_places", "quote": "可以去黄果树",
                "semantic_status": "explicit_retraction",
                "source_message_id": patch[1]["operations"][0]["source_message_id"],
            })
            return patch

        self.script = iter([
            DISCOVER_DRAFT,
            remove_exclusion,
            ("propose_trip_draft", {"destination": "安顺", "start_date": fixtures.START, "days": 1,
                                    "adults": 2, "plans": [["huangguoshu"]]}),
            *self.final_answer("这次可把黄果树纳入行程，实际开放和费用仍待核实。"),
        ])
        reply = self.ask("改一下，可以去黄果树。两位成人12月5日出发，请做当天的行程卡。")
        self.assertEqual(reply["result"]["kind"], "itinerary", reply["assistant_text"])
        stops = reply["result"]["timeline"]["result"]["days"][0]["stops"]
        self.assertEqual([stop["poi_id"] for stop in stops], ["huangguoshu"])
        self.assertEqual(self.draft_counts(), (1, 0))

    def test_explicit_form_retains_existing_preview_and_read_contract(self):
        self.script = iter([("propose_trip_draft", {"plans": [["qingyan", "jiaxiulou"], ["qianling-park"]]})])
        draft = self.form_draft()
        response = self.client.get(f"/api/v2/drafts/{draft['draft_id']}")
        self.assertEqual(response.status_code, 200, response.text)
        days = draft["timeline"]["result"]["days"]
        self.assertEqual([[stop["poi_id"] for stop in day["stops"]] for day in days],
                         [["qingyan", "jiaxiulou"], ["qianling-park"]])
        self.assertEqual(response.json()["timeline"], draft["timeline"])
        self.assertEqual(self.draft_counts(), (1, 0))

    def test_manual_itinerary_cannot_detach_a_confirmed_return(self):
        proposal = {"destination": "贵阳", "start_date": fixtures.START, "days": 2,
                    "adults": 2, "plans": [["jiaxiulou"], ["qingyan"]]}
        self.script = iter([
            DISCOVER_DRAFT,
            self.memory_patch([("start_date", fixtures.START, "12月5日出发", "explicit_statement")],
                              then=("propose_trip_draft", proposal)),
            *self.final_answer("这份是未保存的两日草案，按已订的返程安排行程。"),
        ])
        original = self.ask("12月5日出发，两位成人贵阳玩两天，请做行程卡。"
                            "12月6日23:00从贵阳北站返程的高铁已订，请锁定。")
        self.assertEqual(original["result"]["kind"], "itinerary", original["assistant_text"])
        draft = self.client.get(f"/api/v2/drafts/{original['result']['draft_id']}").json()
        lock = draft["timeline"]["result"]["locked_items"][0]
        self.assertEqual(lock["departure_at"], "2026-12-06T23:00:00+08:00")
        saved = self.confirm_draft(draft)
        self.assertEqual(saved.status_code, 200, saved.text)
        initial = self.draft_counts()
        self.models.clear()
        self.script = iter([
            ("propose_trip_draft", proposal),
            {"kind": "clarification", "text": "这趟已锁定返程，要继续在原行程上修改吗？",
             "evidence_ids": [], "uncertainties": []},
        ])
        result = self.ask("重新安排这趟旅行，请做行程卡。", conversation=self.new_conversation(),
                          skill="itinerary", trip=saved.json())
        self.assertEqual(result["state"], "needs_input", result["assistant_text"])
        feedback = json.loads(self.models[-1][0][-1]["content"])["planning_feedback"]
        self.assertEqual(feedback["code"], "locked_trip_requires_edit")
        self.assertEqual(self.draft_counts(), initial)

    def test_corrected_return_supersedes_old_booked_train_in_chat_history(self):
        old = "12月6日23:00从贵阳北站返程的高铁已订"
        corrected = "12月6日18:00前必须到贵阳北站"
        self.script = iter([
            self.memory_patch([("return_constraint", old, old, "explicit_statement")]),
            "我按你说的返程先讨论。",
            self.memory_patch([("return_constraint", corrected, corrected, "explicit_correction")]),
            "这次先按新的到站时间。",
        ])
        self.ask(old + "。")
        self.ask("原票已经改签，先按新的要求，" + corrected + "。")
        proposal = {"destination": "贵阳", "start_date": fixtures.START, "days": 2, "adults": 2,
                    "plans": [["jiaxiulou"], ["qingyan"]]}
        self.script = iter([
            DISCOVER_DRAFT,
            self.memory_patch([("start_date", fixtures.START, "12月5日出发", "explicit_statement")],
                              then=("propose_trip_draft", proposal)),
            *self.final_answer("这份草案保留新的到站要求。"),
        ])
        result = self.ask("12月5日出发，两人在贵阳玩两天，请给我一张行程卡。")
        self.assertEqual(result["result"]["kind"], "itinerary", result["assistant_text"])
        card = result["result"]
        self.assertEqual(card["timeline"]["result"]["locked_items"], [])
        self.assertEqual(card["return_deadline"], "2026-12-06T18:00:00+08:00")

    def test_retracted_return_is_not_restored_from_prior_booked_train(self):
        old = "12月6日23:00从贵阳北站返程的高铁已订"
        cancel = "原来的返程安排取消"
        self.script = iter([
            self.memory_patch([("return_constraint", old, old, "explicit_statement")]),
            "先保留你提到的返程要求。",
        ])
        self.ask(old + "。")

        def retract(messages):
            scope, _ = json.JSONDecoder().raw_decode(messages[0]["content"].split("下列范围由服务端绑定：", 1)[1])
            return ("apply_memory_patch", {"base_version": scope["base_version"], "operations": [{
                "op": "retract", "field": "return_constraint", "source_message_id": scope["source_message_id"],
                "quote": cancel, "semantic_status": "explicit_retraction"}]})

        self.script = iter([retract, "原来的返程安排已经取消。"])
        self.ask(cancel + "，先不考虑返程时间。")
        proposal = {"destination": "贵阳", "start_date": fixtures.START, "days": 2, "adults": 2,
                    "plans": [["jiaxiulou"], ["qingyan"]]}
        self.script = iter([
            DISCOVER_DRAFT,
            self.memory_patch([("start_date", fixtures.START, "12月5日出发", "explicit_statement")],
                              then=("propose_trip_draft", proposal)),
            *self.final_answer("这份两日草案只排游览。"),
        ])
        result = self.ask("12月5日出发，两人在贵阳玩两天，请给我一张行程卡。")
        self.assertEqual(result["result"]["kind"], "itinerary", result["assistant_text"])
        card = result["result"]
        self.assertEqual(card["timeline"]["result"]["locked_items"], [])
        self.assertNotIn("return_deadline", card)

    def test_same_turn_origin_correction_does_not_route_from_old_station(self):
        self.script = iter([
            self.memory_patch([("origin", "贵阳北站", "贵阳北站出发", "explicit_statement")]),
            "先记下贵阳北站。",
        ])
        self.ask("从贵阳北站出发。")
        proposal = {"destination": "贵阳", "start_date": fixtures.START, "days": 1, "adults": 2,
                    "origin": "贵阳东站", "origin_id": "guiyang-north", "plans": [["jiaxiulou"]]}
        self.script = iter([
            DISCOVER_DRAFT,
            self.memory_patch([("start_date", fixtures.START, "12月5日出发", "explicit_statement"),
                               ("origin", "贵阳东站", "从贵阳东站出发", "explicit_correction")],
                              then=("propose_trip_draft", proposal)),
            *self.final_answer("按贵阳东站为出发地安排一日游。"),
        ])
        result = self.ask("把贵阳北站取消，改从贵阳东站出发。两人12月5日出发，给一张行程卡。")
        self.assertEqual(result["result"]["kind"], "itinerary", result["assistant_text"])
        leg = result["result"]["timeline"]["result"]["days"][0]["stops"][0]["incoming_leg"]
        self.assertNotEqual(leg["from_id"], "guiyang-north")
        with self.app.state.chat.repo.connection() as db:
            saved = json.loads(db.execute("SELECT payload_json FROM planning_drafts").fetchone()[0])
        self.assertEqual(saved["fields"]["origin"], "贵阳东站")

    def test_active_booked_return_keeps_relative_date_from_its_source_turn(self):
        booked = "后天23:00从贵阳北站返程的高铁已订"
        self.script = iter([
            self.memory_patch([("return_constraint", booked, booked, "explicit_statement")]),
            "先保留你已订的返程。",
        ])
        source_time = self.now - timedelta(days=1)
        with patch("backend.agent_storage.travel_clock", return_value=source_time):
            self.ask(booked + "。")
        proposal = {"destination": "贵阳", "start_date": fixtures.START, "days": 1,
                    "adults": 2, "plans": [["jiaxiulou"]]}
        self.script = iter([
            DISCOVER_DRAFT,
            self.memory_patch([("start_date", fixtures.START, "12月5日出发", "explicit_statement")],
                              then=("propose_trip_draft", proposal)),
            *self.final_answer("返程保持23:00从贵阳北站出发。"),
        ])
        result = self.ask("12月5日出发，两人在贵阳玩一天，请给我一张行程卡。")
        self.assertEqual(result["result"]["kind"], "itinerary", result["assistant_text"])
        timeline = result["result"]["timeline"]["result"]
        self.assertEqual(timeline["locked_items"][0]["departure_at"], "2026-12-05T23:00:00+08:00")
        self.assertEqual(timeline["return_leg"]["to_id"], "guiyang-north")
