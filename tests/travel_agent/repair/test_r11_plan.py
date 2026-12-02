"""R11 itinerary and saved-trip checks through the authenticated application API."""
import asyncio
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

    def ask(self, question, *, conversation=None, trip=None):
        body = {"text": question, "client_request_id": uuid4().hex}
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

    def test_t11_11_scoped_revision_keeps_other_day_cost_and_return_lock(self):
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

        with patch.object(DailyLogistics, "lodging", prior_lodging):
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
