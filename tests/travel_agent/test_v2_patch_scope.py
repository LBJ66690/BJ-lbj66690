"""Drive the saved-trip change tool with authenticated fixture-only runs."""
import json
import unittest
from dataclasses import replace

from tests.travel_agent.repair import test_r11_plan as fixtures
from backend.agent.revision_tool import NAME
from travel_contract import ContractError
from travel_patch_plan import scoped_operations
from travel_state import lock_arrangement


class ScopedPatchChat(unittest.TestCase):
    setUp = fixtures.PlannedTrips.setUp
    register = fixtures.PlannedTrips.register
    new_conversation = fixtures.PlannedTrips.new_conversation
    trip = fixtures.PlannedTrips.trip
    form_draft = fixtures.PlannedTrips.form_draft
    confirm_draft = fixtures.PlannedTrips.confirm_draft
    ask = fixtures.PlannedTrips.ask
    commit = fixtures.PlannedTrips.commit
    discover = staticmethod(fixtures.PlannedTrips.discover)
    provider = fixtures.PlannedTrips.provider
    model = fixtures.PlannedTrips.model

    def saved(self):
        self.model_return = {"plans": [["jiaxiulou", "qianling-park"], ["qingyan"]]}
        saved = self.confirm_draft(self.form_draft())
        self.assertEqual(saved.status_code, 200, saved.text)
        return self.trip(saved.json()["trip_id"])

    def edit(self, trip, text, date, stop_id, *, first_attempt=None, **changes):
        decision = dict(action="retime", date=date, stop_id=stop_id, period="day",
                        choice=None, arrival="11:00", departure="12:30", protected=[],
                        keep_ids=[], exact_times=[], explanation="")
        decision.update(changes)
        observed = []
        remaining = iter([decision | first_attempt, decision] if first_attempt else [decision])

        async def respond(messages, **options):
            if messages[-1]["role"] == "tool":
                receipt = json.loads(messages[-1]["content"])
                observed.append(receipt)
            proposal = next(remaining, None)
            if proposal:
                message = {"tool_calls": [{"id": f"patch-scope-{len(observed)}", "type": "function",
                           "function": {"name": NAME, "arguments": json.dumps(proposal, ensure_ascii=False)}}]}
                return 200, {"choices": [{"message": message, "finish_reason": "tool_calls"}]}
            final = {"kind": "clarification" if receipt["kind"] == "clarification" else "answer",
                     "text": receipt["summary"], "evidence_ids": [], "uncertainties": []}
            return 200, {"choices": [{"message": {"content": json.dumps(final)}, "finish_reason": "stop"}]}

        self.app.state.chat.model.turn.side_effect = respond
        answer = self.ask(text, trip=trip)
        self.assertEqual(len(observed), 2 if first_attempt else 1, answer)
        if first_attempt:
            self.assertEqual(observed[0]["edit_feedback"], {"code": "edit_scope_mismatch", "can_correct": True})
        return answer, observed[-1]

    def test_refuses_model_change_outside_the_only_requested_day(self):
        trip = self.saved()
        other = trip["timeline"]["result"]["days"][1]
        result, receipt = self.edit(trip, "只改第1天安排，第2天照旧。",
                                    other["date"], other["stops"][0]["stop_id"])
        self.assertEqual(receipt["kind"], "clarification")
        self.assertNotEqual(result["result"]["kind"], "patch_preview")
        self.assertEqual(self.trip(trip["trip_id"]), trip)

    def test_can_correct_one_bad_scope_before_creating_the_preview(self):
        trip = self.saved()
        first, other = trip["timeline"]["result"]["days"]
        response, receipt = self.edit(trip, "只把第1天的第二站删掉，第2天照旧。",
                                      first["date"], first["stops"][1]["stop_id"],
                                      action="remove", scope_quote="只把第1天的第二站删掉",
                                      arrival=None, departure=None, first_attempt={
                                          "date": other["date"], "stop_id": other["stops"][0]["stop_id"]
                                      })
        self.assertEqual(receipt["kind"], "patch_preview")
        self.assertEqual(response["result"]["scope"]["dates"], [first["date"]])
        self.assertEqual(self.trip(trip["trip_id"]), trip)

    def test_replacing_afternoon_visit_with_rest_keeps_the_morning(self):
        trip = self.saved()
        first, other = trip["timeline"]["result"]["days"]
        afternoon = first["stops"][1]
        response, receipt = self.edit(trip, "第1天只把下午第二站改成休息，其他照旧。",
                                      first["date"], afternoon["stop_id"],
                                      action="rest", period="afternoon", arrival=None, departure=None)
        self.assertEqual(receipt["kind"], "patch_preview", receipt)
        card = response["result"]
        self.assertIn("休息", card["changes"][0]["after"])
        saved = self.commit(trip, card, conversation_id=self.conversation, idempotency_key="v2-replace-by-rest")
        self.assertEqual(saved.status_code, 200, saved.text)
        now = self.trip(trip["trip_id"])["timeline"]["result"]["days"]
        self.assertEqual(now[1], other)
        self.assertEqual([stop["stop_id"] for stop in now[0]["stops"]], [first["stops"][0]["stop_id"]])
        block, = now[0]["time_blocks"]
        self.assertEqual(block["starts_at"], afternoon["arrival_local"] or afternoon["suggested_start_local"])

    def test_remove_only_second_stop_and_keep_other_day_after_confirm(self):
        trip = self.saved()
        selected, untouched = trip["timeline"]["result"]["days"]
        result, receipt = self.edit(trip, "只把第1天的第二站删掉，第2天照旧。",
                                    selected["date"], selected["stops"][1]["stop_id"],
                                    action="remove", scope_quote="只把第1天的第二站删掉",
                                    arrival=None, departure=None)
        self.assertEqual(receipt["kind"], "patch_preview")
        card = result["result"]
        self.assertEqual(card["changes"][0]["stop_id"], selected["stops"][1]["stop_id"])
        self.assertEqual(self.trip(trip["trip_id"]), trip)
        response = self.commit(trip, card, conversation_id=self.conversation, idempotency_key="v2-scope-remove")
        self.assertEqual(response.status_code, 200, response.text)
        saved = self.trip(trip["trip_id"])["timeline"]["result"]
        self.assertEqual(saved["days"][1], untouched)
        self.assertEqual([row["stop_id"] for row in saved["days"][0]["stops"]],
                         [selected["stops"][0]["stop_id"]])
        self.assertEqual(saved["locked_items"], trip["timeline"]["result"]["locked_items"])


    def test_retime_a_zero_visit_day_without_touching_lodging_or_other_days(self):
        self.model = None  # Model invocation is through the established fixture adapter below.
        model = self.app.state.chat.model.turn
        day_plans = [
            {"day": 1, "window": {"start": "11:00", "end": "18:00"}, "activities": [
                {"type": "rest", "start": "14:00", "duration_min": 90}],
             "lodging": {"area_hint": "贵阳市区", "same_as_previous": False}},
            {"day": 2, "window": {"start": "11:00", "end": "18:00"}, "activities": [
                {"type": "visit", "poi_id": "qingyan", "start": "14:00", "duration_min": 90}]}
        ]
        async def select(*args, **kwargs):
            message = {"tool_calls": [{"id": "day-plan", "type": "function",
                       "function": {"name": "propose_trip_draft", "arguments": json.dumps({"day_plans": day_plans})}}]}
            return 200, {"choices": [{"message": message, "finish_reason": "tool_calls"}]}

        model.side_effect = select
        draft = self.form_draft()
        saved = self.confirm_draft(draft)
        self.assertEqual(saved.status_code, 200, saved.text)
        trip = self.trip(saved.json()["trip_id"])
        selected, untouched = trip["timeline"]["result"]["days"]
        block, = selected["time_blocks"]
        result, receipt = self.edit(trip, "只改第1天的午休，15:00开始，16:30结束，第2天照旧。",
                                    selected["date"], None, action="retime_block", arrival="15:00",
                                    departure="16:30", block_id=block["block_id"],
                                    scope_quote="只改第1天的午休",
                                    exact_times=[
                                        {"field": "arrival", "time": "15:00", "quote": "15:00开始"},
                                        {"field": "departure", "time": "16:30", "quote": "16:30结束"},
                                    ])
        self.assertEqual(receipt["kind"], "patch_preview", receipt)
        card = result["result"]
        self.assertEqual(card["changes"][0]["stop_id"], block["block_id"])
        self.assertEqual(self.trip(trip["trip_id"]), trip)
        response = self.commit(trip, card, conversation_id=self.conversation, idempotency_key="v2-scope-rest")
        self.assertEqual(response.status_code, 200, response.text)
        final = self.trip(trip["trip_id"])["timeline"]["result"]["days"]
        self.assertEqual(final[1], untouched)
        self.assertEqual(final[0]["lodging_plan"], selected["lodging_plan"])
        self.assertEqual(final[0]["stops"], [])
        self.assertEqual(final[0]["time_blocks"][0]["starts_at"][11:16], "15:00")

    def test_historical_building_preview_keeps_the_locked_booking_and_train(self):
        async def propose(messages, **options):
            if messages[-1]["role"] == "tool":
                final = {"kind": "answer", "text": "行程草案已准备，待确认。", "evidence_ids": [], "uncertainties": []}
                return 200, {"choices": [{"message": {"content": json.dumps(final)}, "finish_reason": "stop"}]}
            scope, _ = json.JSONDecoder().raw_decode(messages[0]["content"].split("下列范围由服务端绑定：", 1)[1])
            calls = [
                ("apply_memory_patch", {"base_version": scope["base_version"], "operations": [{
                    "op": "set", "field": "start_date", "value": "2026-12-05", "quote": "12月5日出发",
                    "semantic_status": "explicit_statement", "source_message_id": scope["source_message_id"]
                }]}),
                ("propose_trip_draft", {"destination": "贵阳", "days": 3, "adults": 2,
                                       "plans": [["qianling-park"], ["jiaxiulou"], ["qingyan"]]})
            ]
            message = {"tool_calls": [
                {"id": f"scope-fixture-{i}", "type": "function",
                 "function": {"name": name, "arguments": json.dumps(args)}} for i, (name, args) in enumerate(calls)
            ]}
            return 200, {"choices": [{"message": message, "finish_reason": "tool_calls"}]}

        self.app.state.chat.model.turn.side_effect = propose
        card = self.ask("12月5日出发，两位成人贵阳玩三天，生成行程卡。"
                        "12月7日16:00从贵阳北站返程的高铁已订，请锁定。")
        self.assertEqual(card["result"]["kind"], "itinerary", card)
        draft = self.client.get(f"/api/v2/drafts/{card['result']['draft_id']}").json()
        app = self.app.state.application
        confirmed = self.confirm_draft(draft)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        trip_id = confirmed.json()["trip_id"]
        original = self.trip(trip_id)
        stop = original["timeline"]["result"]["days"][1]["stops"][0]
        booking = lock_arrangement({"kind": "booking", "fields": {
            "purpose": "ticket", "place": stop["label"], "starts_at": "2026-12-06T10:00:00+08:00"
        }}, confirmed=True, now=self.now)
        with app.repository.transaction() as db:
            record = db.execute("SELECT owner_id FROM trips WHERE trip_id=?", (trip_id,)).fetchone()
            current = app.repository.version(db, record["owner_id"], trip_id)
            app.repository.insert_version(db, replace(current, locked_items=(*current.locked_items, booking)),
                                          current.revision + 1, timeline=current.timeline)
        trip = self.trip(trip_id)
        selected, *untouched = trip["timeline"]["result"]["days"]
        denied, _ = self.edit(trip, "把第2天甲秀楼删掉。", untouched[0]["date"], stop["stop_id"],
                              action="remove", arrival=None, departure=None)
        self.assertNotEqual(denied["result"]["kind"], "patch_preview")
        self.assertEqual(self.trip(trip_id), trip)
        result, receipt = self.edit(trip, "只把第1天换成贵阳市内的历史建筑，第2天票已买不能碰，第3天照旧。",
                                    selected["date"], selected["stops"][0]["stop_id"],
                                    action="attraction", choice="guiyang-wenchang",
                                    arrival=None, departure=None,
                                    scope_quote="只把第1天换成贵阳市内的历史建筑",
                                    keep_ids=[booking.stable_id])
        self.assertEqual(receipt["kind"], "patch_preview", receipt)
        card = result["result"]
        self.assertIn("文昌阁", card["changes"][0]["after"])
        self.assertEqual(self.trip(trip_id), trip)
        response = self.commit(trip, card, conversation_id=self.conversation, idempotency_key="v2-scope-building")
        self.assertEqual(response.status_code, 200, response.text)
        saved = self.trip(trip_id)
        self.assertEqual(saved["locked_items"], trip["locked_items"])
        train = next(lock for lock in saved["locked_items"] if lock["kind"] == "rail")
        self.assertEqual(train["fields"]["departure_at"], "2026-12-07T16:00:00+08:00")
        self.assertEqual(saved["timeline"]["result"]["days"][1:], untouched)
        self.assertEqual(saved["timeline"]["result"]["return_leg"], trip["timeline"]["result"]["return_leg"])


class ScopedPatchOperations(unittest.TestCase):
    def test_only_selected_block_can_be_retimed(self):
        base = {"days": [
            {"date": "2026-12-05", "stops": [], "time_blocks": [{"block_id": "lunch"}]},
            {"date": "2026-12-06", "stops": [], "time_blocks": [{"block_id": "rest", "locked": True}]},
        ]}
        operation = {"op": "retime_block", "date": "2026-12-05", "block_id": "lunch",
                     "arrive": "12:30", "leave": "13:00"}
        scoped_operations(base, [operation], {"2026-12-05"})
        with self.assertRaises(ContractError):
            scoped_operations(base, [{**operation, "block_id": "rest"}], {"2026-12-05"})
        with self.assertRaises(ContractError):
            scoped_operations(base, [{**operation, "date": "2026-12-06", "block_id": "rest"}], {"2026-12-06"})
