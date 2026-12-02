import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from tests.travel_agent.form_client import FormTestClient
from backend.app import create_service
from backend.agent_service import ChatService
from backend.agent.planning import visitor_text
from backend.agent.notice_verification import question_dates


class TouristChat(unittest.TestCase):
    def setUp(self):
        origin = "http://127.0.0.1:8760"
        app = create_service(Path(self.enterContext(tempfile.TemporaryDirectory())), 8760, execute_structured_fixtures=True)
        async def startup(chat):
            chat.limits = {key: asyncio.Semaphore(1) for key in ("12306", "flights", "rollinggo")}
            chat.registry = SimpleNamespace(discover=AsyncMock(side_effect=self.discover), call=AsyncMock())
            chat.model = SimpleNamespace(turn=AsyncMock(side_effect=self.answer))
            return chat
        self.enterContext(patch.object(ChatService, "__aenter__", startup))
        self.client = self.enterContext(FormTestClient(app, base_url=origin, headers={"Origin": origin}))
        self.chat = app.state.chat
        account = self.client.post("/api/v2/auth/register", json={"username":"reviewer", "password":"Tourist12345"}).json()
        self.client.headers["X-CSRF-Token"] = account["csrf_token"]
        self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]

    def discover(self, service):
        names = {"12306":["get-tickets","get-station-code-by-names"],"flights":["search_flights"],
                 "rollinggo":["searchHotels","getHotelDetail"]}[service]
        return [dict(alias=n, original_name=n, service_id=service, description=n,
                     input_schema={"type":"object","properties":{}}) for n in names]

    def answer(self, messages, **kwargs):
        names = [x["function"]["name"] for x in kwargs.get("tools") or []]
        self.names = names
        if "get-tickets" in names and not any(m["role"]=="tool" for m in messages):
            args = {"origin":"上海","destination":"贵阳","date":next(iter(question_dates("明天")))}
            message = {"tool_calls":[{"id":"call1","type":"function","function":{"name":"get-tickets","arguments":json.dumps(args)}}]}
            reason = "tool_calls"
        else:
            data = dict(kind="answer", text="贵阳明天25℃。", uncertainties=[], evidence_ids=[])
            message,reason = {"content":json.dumps(data)}, "stop"
        return 200, {"choices":[{"message":message,"finish_reason":reason}]}

    def ask(self, question):
        res = self.client.post(f"/api/v2/conversations/{self.cid}/messages",
                               json={"text":question,"client_request_id":uuid4().hex})
        self.assertEqual(res.status_code,202,res.text)
        for _ in range(200):
            run = self.client.get("/api/v2/runs/"+res.json()["run_id"]).json()
            if run["state"] != "running":
                return run
            time.sleep(.01)
        self.fail("run did not terminate")

    def test_weather(self):
        run = self.ask("贵阳明天气温多少？")
        self.assertEqual(run["state"],"partial")
        self.assertNotIn("25℃",run["result"]["assistant_text"])

    def test_bundle(self):
        run = self.ask("查明天上海到贵阳的机票和酒店")
        self.assertEqual(run["state"], "partial")
        self.assertTrue({"hotel_search","search_flights"} <= set(self.names),self.names)

    def test_rail(self):
        self.chat.registry.call.return_value = {"上海虹桥":{"station_code":"AOH"},"贵阳北":{"station_code":"KQW"}}
        run = self.ask("明天从上海到贵阳的高铁票价")
        calls = self.chat.registry.call.await_args_list
        self.assertTrue(calls,run)
        self.assertEqual(calls[0].args,("get-station-code-by-names",{"stationNames":"上海虹桥|贵阳北"}))
        args = calls[1].args[1]
        self.assertEqual((args["fromStation"],args["toStation"],args["date"]),("AOH","KQW",next(iter(question_dates("明天")))))
        self.assertNotEqual(run["state"],"completed")

    def test_resume(self):
        # Supply only the model extraction. The real planner validates the missing fields.
        def extract(messages, **kwargs):
            fields = {"destination": "贵阳", "days": 2, "plans": []}
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(fields)}}]}
        self.chat.model.turn.side_effect = extract
        first = self.ask("帮我规划贵阳两天的行程")
        self.assertEqual(first["result"]["result"]["field"], "start_date")
        second = self.ask("2027-01-10")
        self.assertEqual(second["result"]["result"].get("field"), "adults")

    def test_party(self):
        day = dict(date="2027-01-10",stops=[],park_guidance=dict(suggested_slot=None,ticket_channel="预约",service_phone="热线"))
        plan = dict(days=[day],party={"adults":4,"children":0},feasibility="needs_verification",
                    budget={"cap_fen":None,"known_lower_fen":0},pending=[])
        self.assertIn("4位成人", visitor_text({"result":plan}))
