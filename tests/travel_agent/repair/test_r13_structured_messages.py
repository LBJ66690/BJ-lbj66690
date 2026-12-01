"""Validate structured requests at the authenticated chat boundary with local fixtures."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from starlette.testclient import TestClient
from backend.agent_service import ChatService
from backend.app import create_service
from scripts.travel_agent.run_repair_ui_fixture import Fixtures


class StructuredMessages(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.fixtures = Fixtures()
        self.enterContext(patch.object(ChatService, "__aenter__", lambda chat: self.fixtures.startup(chat)))
        origin = "http://127.0.0.1:8769"
        self.client = self.enterContext(TestClient(create_service(directory, 8769), base_url=origin,
                                                   headers={"Origin": origin}))
        account = self.client.post("/api/v2/auth/register", json={"username": "tasktester", "password": uuid4().hex})
        self.client.headers["X-CSRF-Token"] = account.json()["csrf_token"]
        self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
        self.messages = f"/api/v2/conversations/{self.cid}/messages"

    def test_unsupported_task_fields_are_rejected_without_creating_history(self):
        rail = dict(origin_city="上海", origin="shanghai-hongqiao", destination_city="贵阳",
                    destination="guiyang-north", date="2026-12-04", adults=2, children=0)
        flight = dict(origin="上海", destination="贵阳", depart_date="2026-12-04", adults=2,
                      cabin="economy", max_results=3, currency="CNY", nonstop=True)
        hotel = dict(place_id="guiyang", check_in="2026-12-04", nights=2, adults=2, rooms=1,
                     children=1, child_ages=[7])
        cases = [
            ("unknown", {}),
            ("rail_search", {**rail, "origin_city": "贵阳"}),
            ("rail_search", {**rail, "destination": "not-a-station"}),
            ("map_route", {"origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "bus"}),
            ("map_route", {"origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "car", "service_id": "osm"}),
            ("map_route", {"origin": "unspecified-place", "destination": "jiaxiu-entry", "mode": "walk"}),
            ("map_route", {"origin": "guiyang-north", "destination": "jiaxiulou", "mode": "walk"}),
            ("flight_search", {**flight, "airline": "指定公司"}),
            ("flight_search", {**flight, "nonstop": False}),
            ("flight_search", {**flight, "cabin": "任意"}),
            ("hotel_search", {**hotel, "place_id": "unspecified-place"}),
            ("hotel_search", {**hotel, "child_ages": []}),
            ("hotel_search", {**hotel, "child_ages": [18]}),
            ("hotel_search", {**hotel, "nights": 15}),
            ("hotel_search", {**hotel, "recommendation_preferences": ["安静"]}),
        ]
        for kind, parameters in cases:
            with self.subTest(kind=kind, parameters=parameters):
                reply = self.client.post(self.messages, json={"client_request_id": uuid4().hex,
                    "task_request": {"task_type": kind, "parameters": parameters}})
                self.assertIn(reply.status_code, {400, 422})
        self.assertEqual(self.client.get(self.messages).json()["items"], [])
        self.assertFalse(self.fixtures.business)

    def test_map_uses_the_message_run_once_and_keeps_chat_history(self):
        options = self.client.get("/api/v2/chat/task-options").json()
        places = {item["id"]: item for item in options["places"]}
        self.assertIn("jiaxiu-entry", places)
        self.assertIn("guiyang-north", places)
        request = {"client_request_id": uuid4().hex, "task_request": {"task_type": "map_route",
            "parameters": {"origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "car"}}}
        response = self.client.post(self.messages, json=request)
        self.assertEqual(response.status_code, 202)
        run_id = response.json()["run_id"]
        events = self.client.get(f"/api/v2/runs/{run_id}/events")
        self.assertIn("text/event-stream", events.headers["content-type"])
        self.assertIn("run.completed", events.text)
        replay = self.client.post(self.messages, json=request)
        self.assertEqual(replay.json()["run_id"], run_id)
        changed = {"task_type": "map_route", "parameters": {**request["task_request"]["parameters"], "mode": "walk"}}
        conflict = self.client.post(self.messages, json={**request, "task_request": changed})
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual([row["tool"] for row in self.fixtures.business], ["route"])
        result = self.client.get(f"/api/v2/runs/{run_id}").json()["result"]
        self.assertTrue(result["evidence_ids"])
        history = self.client.get(self.messages).json()["items"]
        self.assertEqual([row["role"] for row in history], ["user", "assistant"])
        self.assertIn("浮玉桥南端步行口", result["assistant_text"])

    def test_regenerate_reuses_parameters_and_selected_card_supplies_context(self):
        task = {"task_type": "map_route", "parameters": {"origin": "guiyang-north",
                "destination": "jiaxiu-entry", "mode": "car"}}
        sent = self.client.post(self.messages, json={"client_request_id": uuid4().hex, "task_request": task})
        original_id = sent.json()["run_id"]
        original = self.finish(original_id)
        regen = self.client.post(f"/api/v2/runs/{original_id}/regenerate", json={"client_request_id": uuid4().hex})
        self.assertEqual(regen.status_code, 202)
        second_id = regen.json()["run_id"]
        self.assertNotEqual(second_id, original_id)
        regenerated = self.finish(second_id)
        self.assertEqual(regenerated["trace"]["tools"][0]["parameters"], original["trace"]["tools"][0]["parameters"])
        selected = regenerated["result"]["cards"][0]
        self.assertEqual([row["tool"] for row in self.fixtures.business], ["route", "route"])
        chat = self.client.app.state.chat
        prompts = []
        turn = chat.model.turn

        async def observe(messages, **options):
            prompts.append(json.dumps(messages, ensure_ascii=False))
            return await turn(messages, **options)

        with patch.object(chat.model, "turn", observe):
            question = "关于刚才查询的" + selected["reference"] + "，这段路需要多久？"
            submitted = self.client.post(self.messages, json={"client_request_id": uuid4().hex, "text": question})
            self.finish(submitted.json()["run_id"])
        self.assertEqual([row["tool"] for row in self.fixtures.business], ["route", "route"])
        self.assertTrue(any("15 分钟" in prompt and "浮玉桥" in prompt for prompt in prompts))

    def test_rail_followup_uses_selected_arrival_without_a_second_search(self):
        import asyncio
        from backend.agent.dates import clock
        chat = self.client.app.state.chat
        chat.limits["12306"] = asyncio.Semaphore(1)
        calls, prompts = [], []
        day = clock().date().isoformat()

        async def discover(service):
            self.assertEqual(service, "12306")
            return [{"alias": name, "original_name": name, "service_id": service,
                     "input_schema": {"type": "object"}} for name in ("get-station-code-by-names", "get-tickets")]

        async def call(tool, args):
            calls.append(tool)
            if tool == "get-station-code-by-names":
                return {"result": {"贵阳北": {"station_code": "AAA"}, "荔波": {"station_code": "BBB"}}}
            return {"result": [{"start_train_code": code, "start_date": day, "arrive_date": day,
                                "from_station": "贵阳北", "to_station": "荔波",
                                "start_time": "13:00", "arrive_time": time}
                               for code, time in (("G111", "15:29"), ("G222", "16:29"))]}

        turn = chat.model.turn

        async def observe(messages, **kwargs):
            prompts.append(json.dumps(messages, ensure_ascii=False))
            return await turn(messages, **kwargs)

        def submit(body):
            sent = self.client.post(self.messages, json={"client_request_id": uuid4().hex, **body})
            self.assertEqual(sent.status_code, 202, sent.text)
            run_id = sent.json()["run_id"]
            self.client.get(f"/api/v2/runs/{run_id}/events")
            return self.client.get(f"/api/v2/runs/{run_id}").json()["result"]

        stations = {row["id"]: row["city"] for row in self.client.get("/api/v2/chat/task-options").json()["stations"]}
        with patch.object(chat.registry, "discover", discover), patch.object(chat.registry, "call", call), patch.object(chat.model, "turn", observe):
            task = submit({"task_request": {"task_type": "rail_search", "parameters": {
                "origin": "guiyang-north", "origin_city": stations["guiyang-north"], "destination": "libo-station",
                "destination_city": stations["libo-station"], "date": day, "adults": 1, "children": 0}}})
            self.assertEqual(task["state"], "completed", task)
            cards = task["result"]["cards"]
            question = "这班到达后还能赶上酒店入住吗？"
            unclear = submit({"text": question})
            self.assertEqual(unclear["state"], "needs_input")
            self.assertIn("G111、G222", unclear["assistant_text"])
            self.assertFalse(prompts)
            submit({"text": "关于刚才查询的" + cards[1]["reference"] + "，" + question})
            prompts.clear()
            resolved = submit({"text": question})
            self.assertEqual(resolved["trace"]["selected_query_ref"], cards[1]["reference"])
            self.assertTrue(any("selected_query_result" in prompt and "16:29" in prompt and "接驳时间" in prompt
                                for prompt in prompts))
            self.assertEqual(calls, ["get-station-code-by-names", "get-tickets"])

    def test_tripmatch_secondary_stations_query_the_city_and_filter_the_station(self):
        import asyncio
        from datetime import datetime
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from backend.agent.transport import TransportCalls
        from backend.agent.dates import clock
        now = clock()
        day = now.date().isoformat()
        depart = datetime.fromisoformat(f"{day}T12:00:00+08:00")
        row = dict(trainNumber="G123", fromStation="贵阳东", toStation="铜仁南", fromTime="12:00", toTime="14:00",
                   fromTimeStamp=depart.timestamp(), toTimeStamp=depart.timestamp() + 7200,
                   fromTccode="AAA", toTccode="BBB", seatLists=[])
        call = AsyncMock(return_value={"result": {"trains": [dict(row, trainNumber="G124", fromStation="贵阳北"), row]}})
        route = {"origin": {"ids": ["guiyang-east"]}, "destination": {"ids": ["tongren-south"]}}
        transport = TransportCalls(SimpleNamespace(call=call), [""], route=route, dates={day}, party={"adults": 1})
        result = asyncio.run(transport.rail({"alias": "rail_1", "provider_tool": "searchTrainTickets"},
                                            {"origin": "贵阳东站", "destination": "铜仁南站", "date": day}))
        call.assert_awaited_once_with("rail_1", {"from_city": "贵阳", "to_city": "铜仁", "date": day})
        self.assertEqual([train["number"] for train in result["trains"]], ["G123"])

    def finish(self, run_id):
        stream = self.client.get(f"/api/v2/runs/{run_id}/events")
        self.assertIn("run.completed", stream.text)
        return self.client.get(f"/api/v2/runs/{run_id}").json()["result"]
