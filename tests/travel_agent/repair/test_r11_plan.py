"""R11 itinerary and saved-trip checks through the authenticated application API."""
import asyncio
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from tests.travel_agent.form_client import FormTestClient

from backend.agent_service import ChatService
from backend.agent.quotes import QuoteCalls
from backend.app import create_service
from travel_contract import validate_reply

ORIGIN = "http://127.0.0.1:8760"
START = "2026-12-05"
END = "2026-12-06"
PASSWORD = "Test-Password123"


class PlannedTrips(unittest.TestCase):
    def setUp(self):
        self.now = datetime.fromisoformat("2026-12-04T10:00:00+08:00")
        self.work = Path(self.enterContext(TemporaryDirectory()))
        self.models = []
        self.provider_calls = []
        self.app = create_service(self.work, 8760, execute_structured_fixtures=True)

        async def startup(chat):
            chat.limits = {"osm": asyncio.Semaphore(1)}
            chat.model = SimpleNamespace(turn=AsyncMock(side_effect=self.model))
            chat.registry = SimpleNamespace(discover=AsyncMock(side_effect=self.discover),
                                            call=AsyncMock(side_effect=self.provider))
            return chat

        self.enterContext(patch.object(ChatService, "__aenter__", startup))
        self.enterContext(patch("backend.agent.dates._system_now", side_effect=lambda: self.now))
        self.enterContext(patch.object(QuoteCalls, "_amap_places", new=AsyncMock(return_value=([], (0, 0)))))
        self.client = self.enterContext(FormTestClient(self.app, base_url=ORIGIN, headers={"Origin": ORIGIN}))
        self.app.state.application.clock = lambda: self.now
        self.register("planner")
        self.conversation = self.new_conversation()

    def register(self, name):
        response = self.client.post("/api/v2/auth/register", json={"username": name, "password": PASSWORD})
        self.assertEqual(response.status_code, 200, response.text)
        self.client.headers["X-CSRF-Token"] = response.json()["csrf_token"]

    @staticmethod
    def discover(service):
        if service == "rollinggo":
            return [{"alias": name, "original_name": name, "service_id": service, "description": name,
                     "input_schema": {"type": "object"}}
                    for name in ("searchHotels", "getHotelDetail")]
        if service != "osm":
            raise AssertionError(f"unexpected service {service}")
        return [{"alias": "route", "original_name": "route", "service_id": "osm", "description": "route",
                 "input_schema": {"type": "object"}}]

    def provider(self, name, parameters):
        self.provider_calls.append((name, parameters))
        if name == "searchHotels":
            return {"success": True, "hotelInformationList": [{"hotelId": 12, "name": "测试酒店",
                    "price": {"hasPrice": True, "lowestPrice": 240, "currency": "CNY"}}]}
        if name == "getHotelDetail":
            return {"success": True, "hotelId": 12, "roomRatePlans": [{"roomName": "大床房",
                    "averagePrice": 240, "totalPrice": 240, "currency": "CNY", "cancelPolicy": "免费取消"}]}
        self.assertEqual(name, "route")
        self.assertEqual(len(parameters["waypoints"]), 2)
        return {"profile": parameters["profile"], "distance_m": 1400, "duration_s": 900}

    def model(self, messages, **options):
        schema, = options["tools"]
        name = schema["function"]["name"]
        request = json.loads(messages[-1]["content"])
        self.models.append((name, request))
        question = request["question"]
        if name == "propose_trip_draft":
            result = {"destination": "贵阳", "start_date": START, "days": 2, "adults": 2, "children": 0,
                      "plans": [["jiaxiulou"], ["qingyan"]]}
            if "贵阳北站出发" in question:
                result["origin_id"] = "guiyang-north"
            if "已订" in question:
                result.update(return_id="guiyang-north", return_at=END + "T18:30:00+08:00")
            result.update(getattr(self, "model_return", {}))
        elif name == "choose_revision_candidate":
            clocks = re.findall(r"\d\d:\d\d", question)
            result = {"action": "retime", "choice": None, "arrival": clocks[0], "departure": clocks[1]}
        else:
            raise AssertionError(f"unexpected model action {name}")
        return 200, {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
            {"id": "fixture-decision", "type": "function",
             "function": {"name": name, "arguments": json.dumps(result)}}]}}]}

    def new_conversation(self):
        response = self.client.post("/api/v2/conversations", json={})
        self.assertLess(response.status_code, 300, response.text)
        return response.json()["id"]

    def ask(self, question, *, conversation=None, trip=None, skill=None):
        body = {"text": question, "client_request_id": uuid4().hex}
        if skill:
            body["skill"] = skill
        if trip:
            body["trip_ref"] = {"trip_id": trip["trip_id"], "revision": trip["revision"]}
        response = self.client.post(f"/api/v2/conversations/{conversation or self.conversation}/messages", json=body)
        self.assertEqual(response.status_code, 202, response.text)
        run_id = response.json()["run_id"]
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            response = self.client.get(f"/api/v2/runs/{run_id}")
            self.assertEqual(response.status_code, 200, response.text)
            run = response.json()
            if run["state"] != "running":
                return run["result"]
            time.sleep(0.02)
        self.fail(f"run {run_id} did not terminate")

    def form_draft(self, **changes):
        fields = {"destination": "贵阳", "start_date": START, "days": 2, "adults": 2, **changes}
        response = self.client.post("/api/v2/drafts", json={"intent": "itinerary", "current": fields})
        self.assertEqual(response.status_code, 200, response.text)
        draft = response.json()
        self.assertIn("timeline", draft, draft)
        return draft

    def chat_draft(self, *, locked=False):
        question = ("12月5日开始在贵阳玩两天，两位成人，必去甲秀楼。"
                    "每天都从贵阳北站出发，帮我规划两天行程。")
        if locked:
            question += "12月6日18:30从贵阳北站返程的高铁已订，请锁定。"
        reply = self.ask(question)
        self.assertEqual(reply["result"]["kind"], "itinerary", reply["assistant_text"])
        draft_id = reply["result"]["draft_id"]
        response = self.client.get(f"/api/v2/drafts/{draft_id}")
        self.assertEqual(response.status_code, 200, response.text)
        draft = response.json()
        self.assertEqual(draft["timeline"], reply["result"]["timeline"])
        return draft

    def confirm_draft(self, draft, **changes):
        body = {key: draft[key] for key in ("draft_id", "draft_version", "confirmation_token")}
        body.update(idempotency_key=uuid4().hex, accepted_unknowns=draft["unknowns"], confirmed=True)
        body.update(changes)
        return self.client.post("/api/v2/trips", json=body)

    def saved_trip(self, *, locked=False):
        response = self.confirm_draft(self.chat_draft(locked=locked))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def trip(self, trip_id):
        response = self.client.get(f"/api/v2/trips/{trip_id}")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def preview(self, trip, arrival="11:00", departure="12:30"):
        result = self.ask(f"只把第二天青岩古镇的时间调整到{arrival}到、{departure}离开，其他保持原样。",
                          trip=trip)
        card = result["result"]
        self.assertEqual(card["kind"], "patch_preview", result["assistant_text"])
        self.assertEqual(card["save_status"], "awaiting_confirmation")
        return card

    def commit(self, trip, card, **fields):
        body = {"proposal_id": card["proposal_id"], "base_revision": card["base_revision"],
                "confirmed": True, "idempotency_key": uuid4().hex, **fields}
        return self.client.post(f"/api/v2/trips/{trip['trip_id']}/patch/commit", json=body)

    def test_saved_trip_preview_returns_to_model_before_explicit_commit(self):
        from backend.agent.revision_tool import NAME

        saved = self.confirm_draft(self.form_draft())
        self.assertEqual(saved.status_code, 200, saved.text)
        original = self.trip(saved.json()["trip_id"])
        trip_id = original["trip_id"]
        day = original["timeline"]["result"]["days"][1]
        stop = day["stops"][0]
        decision = {"action": "retime", "date": day["date"], "stop_id": stop["stop_id"], "period": "day",
                    "choice": None, "arrival": "11:00", "departure": "12:30", "protected": ["hotel"],
                    "keep_ids": [], "exact_times": [], "explanation": "给第二天多留一点空闲时间"}
        turns = []
        final_text = "第二天的游览时间已有调整预览。地图查询还需确认地点条件，行程也待你确认保存。"

        def call(identifier, name, args):
            return {"id": identifier, "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}

        async def decide(messages, **options):
            turns.append((deepcopy(messages), options["tool_choice"]))
            if len(turns) == 1:
                return 200, {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
                    call("preview-1", NAME, decision),
                    call("form-1", "offer_travel_form", {"task_type": "map_route", "clause": "想看看地图路线"}),
                ]}}]}
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"kind": "answer", "text": final_text, "uncertainties": [], "evidence_ids": []},
                ensure_ascii=False)}}]}

        model = self.app.state.chat.model.turn
        model.side_effect = decide
        preview = self.ask("酒店别动，把第二天青岩古镇的游览时间调晚一点，另外想看看地图路线。", trip=original)
        self.assertEqual(len(turns), 2, preview)
        self.assertEqual([choice for _, choice in turns], ["auto", "auto"])
        reply_tools = [(m["tool_call_id"], json.loads(m["content"])) for m in turns[1][0] if m["role"] == "tool"]
        self.assertEqual([identifier for identifier, _ in reply_tools], ["preview-1", "form-1"])
        observed = reply_tools[0][1]
        card = preview["result"]
        self.assertEqual((observed["kind"], observed["saved"], observed["requires_confirmation"]),
                         ("patch_preview", False, True))
        self.assertEqual(observed["changes"][0]["after"], card["changes"][0]["after"])
        self.assertEqual(preview["assistant_text"], final_text)
        self.assertEqual(preview["trace"]["reply_composer"]["source"], "agent")
        self.assertEqual(preview["trace"]["model"][-1]["readback_ids"], ["preview-1", "form-1"])
        self.assertEqual(card["task_suggestion"]["task_type"], "map_route")
        self.assertEqual(self.trip(trip_id), original)

        def revisions():
            with self.app.state.application.repository.connection() as db:
                return [row["revision"] for row in db.execute(
                    "SELECT revision FROM trip_versions WHERE trip_id=? ORDER BY revision", (trip_id,))]

        base = original["revision"]
        self.assertEqual(revisions(), [base])
        response = self.commit(original, card, conversation_id=self.conversation, idempotency_key="scoped-confirm-once")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["revision"], base + 1)
        replay = self.commit(original, card, conversation_id=self.conversation, idempotency_key="scoped-confirm-once")
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.json()["revision"], base + 1)
        self.assertEqual(revisions(), [base, base + 1])
        later = self.trip(trip_id)["timeline"]["result"]["days"]
        self.assertEqual(later[0], original["timeline"]["result"]["days"][0])
        self.assertEqual(later[1].get("lodging"), day.get("lodging"))

    def cross_noon_preview(self, trip, question, arrival_quote, departure_quote, **changes):
        from backend.agent.revision_tool import NAME
        from scripts.travel_agent.run_repair_ui_fixture import Fixtures

        day = trip["timeline"]["result"]["days"][1]
        decision = dict(action="retime", date=day["date"], stop_id=day["stops"][0]["stop_id"],
                        period="morning", choice=None, arrival="11:00", departure="12:30", protected=["hotel"],
                        keep_ids=[], explanation="仅调整第二天第一站的游览时间，酒店及其他安排保持不变。",
                        exact_times=[{"field": field, "time": clock, "quote": quote} for field, clock, quote in
                                     (("arrival", "11:00", arrival_quote), ("departure", "12:30", departure_quote))
                                     if quote])
        decision.update(changes)
        observations = []

        async def decide(messages, **options):
            if messages[-1]["role"] != "tool":
                return Fixtures.tool(NAME, decision)
            receipt = json.loads(messages[-1]["content"])
            observations.append(receipt)
            text = json.dumps({"kind": "answer", "text": receipt["summary"], "uncertainties": [], "evidence_ids": []})
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": text}}]}

        self.app.state.chat.model.turn.side_effect = decide
        reply = self.ask(question, trip=trip)
        self.assertEqual(len(observations), 1, reply["assistant_text"])
        self.assertEqual(reply["trace"]["model"][-1]["readback_ids"], ["ui-fixture-" + NAME])
        return reply["result"], observations[0]

    def saved_three_day_trip(self):
        self.model_return = {"days": 3, "plans": [["qingyan"], ["qianling-park", "jiaxiulou"], ["guiyang-wenchang"]]}
        with self.priced_lodging():
            saved = self.confirm_draft(self.form_draft(days=3))
        self.assertEqual(saved.status_code, 200, saved.text)
        return self.trip(saved.json()["trip_id"])

    def test_exact_visit_across_noon_previews_then_commits_once(self):
        original = self.saved_three_day_trip()
        days = original["timeline"]["result"]["days"]
        self.assertEqual(days[1]["stops"][0]["label"], "黔灵山公园")
        self.assertTrue(days[1]["lodging"] and days[1]["stops"][1:])
        question = "酒店别动，只把第二天第一站的游览时间调整到11:00到、12:30离开。先给我看预览。"
        card, observed = self.cross_noon_preview(original, question, "第二天第一站的游览时间调整到11:00到", "12:30离开")
        self.assertEqual(observed["kind"], "patch_preview", observed["summary"])
        self.assertTrue(observed["requires_confirmation"])
        self.assertFalse(observed["saved"])
        self.assertEqual(card["save_status"], "awaiting_confirmation")
        self.assertEqual(len(card["changes"]), 1)
        self.assertEqual(self.trip(original["trip_id"]), original)

        for _ in range(2):
            response = self.commit(original, card, conversation_id=self.conversation, idempotency_key="cross-noon-once")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["revision"], 2)
        with self.app.state.application.repository.connection() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT revision FROM trip_versions WHERE trip_id=? ORDER BY revision",
                                                        (original["trip_id"],))], [1, 2])
        after = self.trip(original["trip_id"])["timeline"]["result"]["days"]
        self.assertEqual((after[0], after[2:]), (days[0], days[2:]))
        self.assertEqual(after[1]["lodging"], days[1]["lodging"])
        self.assertEqual(after[1]["stops"][1:], days[1]["stops"][1:])
        stop = after[1]["stops"][0]
        self.assertEqual(stop["stop_id"], days[1]["stops"][0]["stop_id"])
        self.assertEqual(((stop["arrival_local"] or stop["suggested_start_local"])[11:16],
                          (stop["departure_local"] or stop["suggested_end_local"])[11:16]), ("11:00", "12:30"))

    def test_cross_noon_requires_grounded_endpoints_and_respects_visit_scope(self):
        original = self.saved_three_day_trip()
        cases = [
            ("酒店别动，只把第二天第一站的游览时间调整到11:00到、12:30离开。先给我看预览。",
             "11:00到", "12:30离开",
             {"period": "day", "period_quote": "只把第二天第一站的游览时间调整到11:00到、12:30离开"}, True),
            ("第二天第一站改成上午十一点到、中午十二点半离开。", "上午十一点到", "中午十二点半离开", {}, True),
            ("第二天第一站改成早上十一点到、中午十二点半离开。", "早上十一点到", "中午十二点半离开", {}, True),
            ("下午第二站照旧，只把第二天第一站改成11:00到、12:30离开。", "11:00到", "12:30离开", {}, True),
            ("第二天第一站改成11:00到、12:30离开。第三天只允许在上午游览，保持照旧。", "11:00到", "12:30离开", {"period": "day"}, True),
            ("当前站必须在中午前结束。第二天第一站改成11:00到、12:30离开。", "11:00到", "12:30离开", {"period": "day"}, False),
            ("第二天第一站只改游览时间，请给建议。第二站11:00到、12:30离开，照旧别动。", "11:00到", "12:30离开", {}, False),
            ("第二天第一站请帮我推荐时间。甲秀楼11:00到、12:30离开，照旧别动。", "11:00到", "12:30离开", {}, False),
            ("第二天第一站请帮我推荐时间。另外第二站，11:00到、12:30离开，照旧别动。", "11:00到", "12:30离开", {}, False),
            ("第二天第一站只允许在上午游览。改成11:00到、12:30离开。", "11:00到", "12:30离开",
             {"period_quote": "只允许在上午游览"}, False),
            ("第二天第一站改成11:00到、12:30离开。", "11:00到", "12:30离开", {"period_quote": "限上午"}, False),
            ("第二天第一站改成11:00到、12:30离开。", "11:00到", "12:30离开", {"period_quote": None}, True),
            ("第二天第一站改游览时间，但不要让这站11:00到、12:30离开。", "11:00到", "12:30离开", {}, False),
            ("第二天第一站改成11:00到、12:30离开。", "11:00", "12:30", {}, False),
            ("只改第二天第一站，十一点到，离开时间你推荐。", "十一点到", None, {}, False),
            ("第二天第一站的时间调晚一点。", None, None, {}, False),
            ("第二天第一站改成11:00到、12:30离开。", "11:00到", "12:35离开", {}, False),
            ("第二天第一站只允许在上午游览。改成11:00到、12:30离开。", "11:00到", "12:30离开", {}, False),
            ("第二天第一站只允许在上午游览。改成11:00到、12:30离开。", "11:00到", "12:30离开", {"period": "day"}, False),
            ("第二天第一站的时间调晚一点，列车11:00、12:30。", "11:00", "12:30", {}, False),
            ("预览第二天第一站11:00到、12:30离开，也请保留原站。", "11:00到", "12:30离开",
             {"keep_ids": [original["timeline"]["result"]["days"][1]["stops"][0]["stop_id"]]}, False),
        ]
        for question, arrive, leave, changes, permitted in cases:
            with self.subTest(question=question, changes=changes):
                self.conversation = self.new_conversation()
                card, observed = self.cross_noon_preview(original, question, arrive, leave, **changes)
                self.assertEqual(observed["kind"] == "patch_preview", permitted, observed["summary"])
                self.assertEqual("proposal_id" in card, permitted)
                self.assertEqual(self.trip(original["trip_id"]), original)

    def test_selected_route_from_one_saved_trip_cannot_attach_to_another(self):
        first, second = [self.confirm_draft(self.form_draft()).json() for _ in range(2)]
        self.assertNotEqual(first["trip_id"], second["trip_id"])
        messages = f"/api/v2/conversations/{self.conversation}/messages"
        def send(trip, **body):
            scope = {"trip_id": trip["trip_id"], "revision": trip["revision"]}
            return self.client.post(messages, json={"client_request_id": uuid4().hex, "trip_ref": scope, **body})

        task = {"task_type": "map_route", "parameters": {
            "origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "car"}}
        original = send(first, task_request=task)
        self.assertEqual(original.status_code, 202, original.text)
        run = original.json()["run_id"]
        self.client.get(f"/api/v2/runs/{run}/events")
        typed = self.client.get(f"/api/v2/runs/{run}").json()["result"]["result"]
        self.assertEqual(typed["trip_ref"]["trip_id"], first["trip_id"])
        action = {"action": "select", "query_id": run, "candidate_id": typed["cards"][0]["candidate_id"]}
        self.assertEqual(send(second, text="选择这项", result_action=action).status_code, 422)
        self.assertEqual(send(first, text="选择这项", result_action=action).status_code, 202)

    def test_map_place_creates_add_preview_without_writing_trip(self):
        self.model_return = {"plans": [["qingyan"]], "days": 1, "origin_id": "guiyang-north"}
        saved = self.confirm_draft(self.form_draft(days=1))
        self.assertEqual(saved.status_code, 200, saved.text)
        trip = saved.json()
        before = self.trip(trip["trip_id"])
        result = self.ask("把甲秀楼加进这次旅行。", trip=trip)
        self.assertEqual(result["result"]["kind"], "patch_preview", result["assistant_text"])
        self.assertEqual(result["result"]["save_status"], "awaiting_confirmation")
        self.assertEqual(result["result"]["changes"][0]["action"], "add")
        self.assertIn("时段待查", result["result"]["changes"][0]["after"])
        self.assertNotRegex(result["result"]["changes"][0]["after"], r"12:00|13:00")
        self.assertEqual(self.trip(trip["trip_id"]), before)

    def test_county_add_requires_a_specific_place_then_confirmation(self):
        trip = self.confirm_draft(self.form_draft()).json()
        before = self.trip(trip["trip_id"])
        draft = self.ask("把荔波加入行程。", trip=trip)
        self.assertEqual(draft["result"]["field"], "area_add_place", draft)
        self.assertNotIn("proposal_id", draft["result"])
        self.assertIn("小七孔景区", draft["assistant_text"])
        preview = self.ask("选小七孔，第二天。")
        self.assertEqual(preview["result"]["kind"], "patch_preview", preview["assistant_text"])
        self.assertEqual(preview["result"]["scope"]["dates"], [END])
        self.assertEqual(self.trip(trip["trip_id"]), before)
        receipt = self.ask("确认保存")
        self.assertEqual(receipt["result"]["save_status"], "saved", receipt)
        after = self.trip(trip["trip_id"])["timeline"]["result"]
        stop = after["days"][-1]["stops"][-1]
        self.assertEqual(stop["poi_id"], "xiaoqikong")
        self.assertIsNone(stop["arrival_local"])
        self.assertIsNone(stop["incoming_leg"]["travel_min"])
        self.assertFalse(any(p["id"] == stop["entrance_id"] for p in after["map_points"]))

    def test_county_draft_cannot_resume_after_switching_tasks(self):
        trip = self.confirm_draft(self.form_draft()).json()
        before = self.trip(trip["trip_id"])
        self.ask("把荔波加入行程。", trip=trip)
        self.ask("帮我查上海到贵阳的航班。")
        self.assertNotEqual(self.ask("选小七孔。")["result"]["kind"], "patch_preview")
        self.assertNotIn("proposal_id", self.ask("确认保存")["result"])
        self.assertEqual(self.trip(trip["trip_id"]), before)

    def test_county_draft_alone_cannot_be_saved_or_transferred(self):
        first, second = [self.confirm_draft(self.form_draft()).json() for _ in range(2)]
        before = [self.trip(t["trip_id"]) for t in (first, second)]
        self.ask("把荔波加入行程。", trip=first)
        self.assertNotIn("proposal_id", self.ask("确认保存")["result"])
        self.ask("把荔波加入行程。", trip=first)
        self.assertNotEqual(self.ask("选瑶山古寨。", trip=second)["result"]["kind"], "patch_preview")
        self.assertEqual([self.trip(t["trip_id"]) for t in (first, second)], before)

    def test_t11_10_form_and_chat_produce_real_itineraries(self):
        draft = self.form_draft()
        chat_draft = self.chat_draft()
        for plan in (draft, chat_draft):
            with self.subTest(draft=plan["draft_id"]):
                packet = validate_reply(plan["timeline"], fixture_mode=False)
                timeline = packet["result"]
                self.assertEqual([day["date"] for day in timeline["days"]], [START, END])
                self.assertEqual((timeline["party"]["adults"], timeline["party"]["children"]), (2, 0))
                self.assertEqual([day["stops"][0]["poi_id"] for day in timeline["days"]], ["jiaxiulou", "qingyan"])
                self.assertTrue(all(stop["incoming_leg"]["to_id"]
                                    for day in timeline["days"] for stop in day["stops"]))
                self.assertTrue(timeline["pending"])
                self.assertIsNone(timeline["budget"]["total_fen"])
        self.assertEqual([name for name, _ in self.models], ["propose_trip_draft", "propose_trip_draft"])
        self.assertTrue(self.provider_calls)
        self.assertEqual(self.client.get("/api/v2/trips").json()["items"], [])

    def test_t11_10_form_rejects_out_of_range_days_and_party(self):
        for form, field in (({"days": 8}, "days"), ({"adults": 7}, "adults")):
            with self.subTest(form=form):
                response = self.client.post("/api/v2/drafts", json={"intent": "itinerary", "current": {
                    "destination": "贵阳", "start_date": START, "days": 2, "adults": 2, **form}})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json().get("field"), field, response.text)
                self.assertNotIn("draft_id", response.json())

    def test_explicit_booked_return_overrides_wrong_or_missing_model_fields(self):
        question = (
            "12月5日开始在贵阳玩两天，两位成人，每天从贵阳北站出发。"
            "12月6日18:30从贵阳北站返程的高铁已订，请锁定。帮我规划行程。"
        )
        for arguments in ({"return_id": "guiyang-north", "return_at": END + "T20:30:00+08:00"},
                          {"return_id": None, "return_at": None}):
            with self.subTest(arguments=arguments):
                self.model_return = arguments
                timeline = self.ask(question, conversation=self.new_conversation())["result"]["timeline"]["result"]
                self.assertEqual(timeline["locked_items"][0]["departure_at"], END + "T18:30:00+08:00")
                self.assertEqual(timeline["return_leg"]["to_id"], "guiyang-north")

    def test_unrelated_revision_keeps_booked_return_from_prior_user_turn(self):
        self.chat_draft(locked=True)
        self.model_return = {"return_id": "guiyang-north", "return_at": END + "T20:30:00+08:00"}
        result = self.ask("把行程安排得轻松一点，仍然玩两天。不要改返程。")["result"]["timeline"]["result"]
        self.assertEqual(result["locked_items"][0]["departure_at"], END + "T18:30:00+08:00")
        self.assertEqual(result["return_leg"]["to_id"], "guiyang-north")

    def test_incomplete_or_conflicting_booked_returns_require_clarification(self):
        start = "12月5日开始在贵阳玩两天，两位成人，请帮我规划行程。"
        first = "12月6日18:30从贵阳北站返程的高铁已订。"
        for details in ("18:30从贵阳北站返程的高铁已订。", first + "12月6日20:30从贵阳北站返程的高铁也已订。"):
            with self.subTest(details=details):
                result = self.ask(start + details, conversation=self.new_conversation())
                self.assertEqual(result["result"]["kind"], "clarification", result["assistant_text"])
                self.assertEqual(result["result"]["field"], "return_at")

    def priced_lodging(self):
        from backend.agent.planning_logistics import DailyLogistics

        # Seed the same priced lodging an already saved pre-R13-11 trip can contain.
        async def prior_lodging(logistics, area, day, nights, next_stop):
            ref = "prior-hotel-quote"
            logistics.evidence[ref] = dict(evidence_id=ref, publisher="历史测试房价",
                source_url="https://example.org/hotel", source_group_id="rollinggo",
                collected_at=self.now.isoformat(), applies_to=[day], source_kind="provider",
                data_mode="snapshot", excerpt="原行程保存的整段参考价 240 元")
            return dict(id="prior-hotel", label="测试酒店", currency="CNY", area=area,
                        check_in=day, nights=nights, nightly_reference_fen=24000, stay_total_fen=24000,
                        next_stop_leg=None, evidence_ids=[ref])

        return patch.object(DailyLogistics, "lodging", prior_lodging)

    def test_t11_11_scoped_revision_keeps_other_day_cost_and_return_lock(self):
        with self.priced_lodging():
            original = self.saved_trip(locked=True)
        trip_id = original["trip_id"]
        before = original["timeline"]["result"]
        self.assertEqual(len(before["locked_items"]), 1, before["locked_items"])
        hotel = next(row for row in before["budget"]["items"] if row["item_id"] == "day-1-hotel")
        self.assertEqual(hotel["subtotal_fen"], 24000)
        conflict = self.preview(original, arrival="17:30", departure="18:10")
        self.assertEqual(conflict["rule_status"], "conflict")
        self.assertIn("LOCKED_RETURN_TIME_CONFLICT", conflict["rule_codes"])
        denied = self.commit(original, conflict, conversation_id=self.conversation)
        self.assertEqual(denied.status_code, 410, denied.text)
        card = self.preview(original)
        self.assertEqual(card["scope"]["dates"], [END])
        self.assertIn(before["days"][0]["day_id"], card["unchanged"])
        self.assertEqual(self.trip(trip_id), original)
        result = self.ask("确认保存这次修改。")
        self.assertEqual(result["result"].get("save_status"), "saved", result["assistant_text"])
        updated = self.trip(trip_id)
        after = updated["timeline"]["result"]
        self.assertEqual(updated["revision"], original["revision"] + 1)
        self.assertEqual(after["days"][0], before["days"][0])
        self.assertEqual(after["locked_items"], before["locked_items"])
        self.assertEqual(updated["locked_items"], original["locked_items"])
        self.assertIn(hotel, after["budget"]["items"])
        self.assertFalse(any(name in {"searchHotels", "getHotelDetail"} for name, _ in self.provider_calls))
        self.assertEqual(after["days"][1]["stops"][0]["stop_id"], before["days"][1]["stops"][0]["stop_id"])
        self.assertEqual(after["days"][1]["stops"][0]["arrival_local"][11:16], "11:00")

    def test_t11_12_expired_or_foreign_chat_cannot_confirm_a_preview(self):
        trip = self.saved_trip()
        trip_id = trip["trip_id"]
        original_ref = self.conversation
        other = self.new_conversation()
        old = self.preview(trip)
        self.now += timedelta(minutes=11)
        stale = self.ask("确认保存这次修改。")
        self.assertNotEqual(stale["result"].get("save_status"), "saved")
        self.assertEqual(self.trip(trip_id), trip)
        superseded = self.preview(trip, arrival="11:15", departure="12:45")
        preview = self.preview(trip, arrival="11:30", departure="13:00")
        wrong_chat = self.ask("确认保存这次修改。", conversation=other, trip=trip)
        self.assertNotEqual(wrong_chat["result"].get("save_status"), "saved")
        self.assertEqual(self.trip(trip_id), trip)
        missing_scope = self.commit(trip, preview)
        self.assertEqual(missing_scope.status_code, 404, missing_scope.text)
        wrong_scope = self.commit(trip, preview, conversation_id=other)
        self.assertEqual(wrong_scope.status_code, 404, wrong_scope.text)
        expired = self.commit(trip, old, conversation_id=original_ref)
        self.assertEqual(expired.status_code, 410, expired.text)
        old_card = self.commit(trip, superseded, conversation_id=original_ref)
        self.assertEqual(old_card.status_code, 410, old_card.text)
        unconfirmed = self.commit(trip, preview, conversation_id=original_ref, confirmed=False)
        self.assertEqual(unconfirmed.status_code, 422, unconfirmed.text)
        self.assertEqual(self.trip(trip_id), trip)
        saved = self.commit(trip, preview, conversation_id=original_ref)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["proposal_id"], preview["proposal_id"])
        self.assertEqual(self.trip(trip_id)["revision"], trip["revision"] + 1)

    def test_t11_13_export_carries_file_and_is_owner_only(self):
        draft = self.form_draft()
        self.assertEqual(self.confirm_draft(draft, confirmed=False).status_code, 400)
        self.assertEqual(self.client.get("/api/v2/trips").json()["items"], [])
        response = self.confirm_draft(draft)
        self.assertEqual(response.status_code, 200, response.text)
        trip = response.json()
        export_url = f"/api/v2/trips/{trip['trip_id']}/exports"
        export_request = {"revision": trip["revision"], "format": "html"}
        response = self.client.post(export_url, json=export_request)
        self.assertEqual(response.status_code, 200, response.text)
        receipt = response.json()
        ref = receipt["result"]["artifact_id"]
        file_path = self.work / "exports" / f"{ref}.bin"
        self.assertTrue(file_path.is_file())
        download = self.client.get(receipt["download_url"] + "?download=1")
        self.assertEqual(download.status_code, 200, download.text)
        self.assertEqual(download.content, file_path.read_bytes())
        self.assertIn("text/html", download.headers["Content-Type"])
        self.assertIn("attachment", download.headers["Content-Disposition"])
        self.assertIn("甲秀楼".encode(), download.content)
        self.assertIn("青岩古镇".encode(), download.content)
        self.client.cookies.clear()
        self.assertEqual(self.client.get(receipt["download_url"]).status_code, 401)
        self.register("other-visitor")
        self.assertEqual(self.client.get(receipt["download_url"]).status_code, 404)
        self.assertEqual(self.client.post(export_url, json=export_request).status_code, 404)
