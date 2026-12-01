"""Authenticated multi-form handoffs with a controlled, observable flight service."""
import asyncio
from datetime import timedelta
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

from backend.agent.dates import clock
import test_r13_structured_messages as structured


class FormHandoff(unittest.TestCase):
    def setUp(self):
        structured.StructuredMessages.setUp(self)
        self.chat = self.client.app.state.chat
        self.chat.limits["flights"] = asyncio.Semaphore(1)
        self.day = clock().date()
        self.calls = []
        self.arrivals = [(0, "20:00"), (0, "22:00"), (1, "00:15")]
        self.flight = {"task_type": "flight_search", "parameters": {
            "origin": "PVG", "destination": "KWE", "depart_date": self.day.isoformat(), "adults": 2,
            "cabin": "economy", "max_results": 3, "currency": "CNY", "nonstop": True}}
        self.hotel = {"task_type": "hotel_search", "parameters": {
            "place_id": "jiaxiulou", "check_in": self.day.isoformat(), "nights": 1, "adults": 2, "rooms": 1}}
        self.enterContext(patch.object(self.chat.registry, "discover", self.discover))
        self.enterContext(patch.object(self.chat.registry, "call", self.provider))

    async def discover(self, service):
        if service != "flights":
            return await self.fixtures.discover(service)
        return [dict(alias=n, original_name=n, service_id=service, input_schema={"type": "object"})
                for n in ("resolve_airports", "search_flights")]

    async def provider(self, name, args):
        self.calls.append(name)
        if name == "resolve_airports":
            return {"airports": [{"iata": args["query"], "country": "CN", "kind": "airport"}]}
        if name == "search_flights":
            options = [{"price": 490, "currency": "CNY", "legs": [{
                "origin": "PVG", "destination": "KWE", "flight_number": f"MU544{i}",
                "depart_local": f"{self.day}T18:00:00+08:00",
                "arrive_local": f"{self.day + timedelta(days=offset)}T{arrival}:00+08:00"}]}
                for i, (offset, arrival) in enumerate(self.arrivals)]
            return {"source": "variflight", "price_scope": "per_traveler_base_fare",
                    "requested_adults": args["adults"], "currency": "CNY", "origin": "PVG", "destination": "KWE",
                    "depart_date": self.day.isoformat(), "flights": options}
        return await self.fixtures.call(name, args)

    def state(self):
        return self.client.get(f"/api/v2/conversations/{self.cid}/state").json()

    def send(self, suggestion=None, request_id=None, **body):
        headers = {}
        if suggestion:
            headers = {"If-Match": f'"{self.state()["version"]}"', "X-Task-Suggestion": suggestion["suggestion_id"]}
        return self.client.post(self.messages, headers=headers, json={"client_request_id": request_id or uuid4().hex, **body})

    def turn(self, suggestion=None, **body):
        sent = self.send(suggestion, **body)
        self.assertEqual(sent.status_code, 202, sent.text)
        run = sent.json()["run_id"]
        self.client.get(f"/api/v2/runs/{run}/events")
        return self.client.get(f"/api/v2/runs/{run}").json()["result"]

    def pair(self, text):
        packet = self.turn(text=text)
        self.assertFalse(packet["trace"]["model"])
        flight = packet["result"]
        return flight, flight["task_suggestions"][0]

    def select(self, flight, index):
        return self.turn(text="选这班", result_action={"action": "select", "query_id": flight["query_id"],
                         "candidate_id": flight["cards"][index]["candidate_id"]})

    def dismiss(self, suggestion):
        return self.client.post(f"/api/v2/conversations/{self.cid}/suggestions/{suggestion['suggestion_id']}/cancel")

    def test_independent_failed_flight_leaves_hotel_confirmable_and_replay_is_idempotent(self):
        flight, hotel = self.pair("帮我查上海到贵阳的航班，同时查甲秀楼附近的酒店。")
        self.assertEqual([flight["availability"], hotel["availability"]], ["ready", "ready"])
        self.arrivals.clear()
        failed = self.turn(flight, task_request=self.flight)
        self.assertFalse(failed["evidence_ids"])
        self.assertEqual(failed["result"]["query_status"], "failed")
        self.assertEqual(self.state()["suggestion_states"][hotel["suggestion_id"]], "ready")
        request_id = uuid4().hex
        query = self.turn(hotel, task_request=self.hotel, request_id=request_id)
        self.assertTrue(query["evidence_ids"])
        calls = self.calls.copy()
        replay = self.send(hotel, task_request=self.hotel, request_id=request_id)
        self.assertEqual(replay.json()["run_id"], query["run_id"])
        self.assertEqual(self.calls, calls)

    def test_arrival_condition_requires_verified_selection_and_visitor_cutoff(self):
        flight, hotel = self.pair("先查上海到贵阳的航班，如果航班到达比较晚，就再查甲秀楼附近的酒店。")
        self.assertEqual(hotel["availability"], "waiting")
        self.assertEqual(self.send(hotel, task_request=self.hotel).status_code, 409)
        result = self.turn(flight, task_request=self.flight)["result"]
        self.assertEqual(self.send(hotel, task_request=self.hotel).status_code, 409)
        initial = self.select(result, 0)
        self.assertIn("晚于几点", initial["assistant_text"])
        answer = self.turn(text="晚上九点以后算晚。")
        self.assertIn("未超过", answer["assistant_text"])
        self.assertFalse(answer["trace"]["model"])
        self.assertEqual(self.send(hotel, task_request=self.hotel).status_code, 409)
        later = self.select(result, 1)["result"]["task_suggestion"]
        self.assertEqual(later["suggestion_id"], hotel["suggestion_id"])
        self.assertNotIn("check_in", later["prefill"])
        midnight = self.select(result, 2)
        self.assertIn("00:15", midnight["assistant_text"])
        self.assertEqual(self.state()["suggestion_states"][hotel["suggestion_id"]], "ready")
        self.assertNotIn("searchHotels", self.calls)
        for question in ("这班时间合适吗？", "如果带父母呢？"):
            discussion = self.turn(text=question)
            self.assertEqual(discussion["evidence_ids"], result["evidence_ids"])
            self.assertEqual(self.state()["suggestion_states"].get(hotel["suggestion_id"]), "ready")
        hotels = self.turn(later, task_request=self.hotel)
        self.assertTrue(hotels["evidence_ids"])
        self.select(result, 0)
        calls = self.calls.copy()
        retry = self.client.post(f"/api/v2/runs/{hotels['run_id']}/regenerate", json={"client_request_id": uuid4().hex})
        self.assertEqual(retry.status_code, 409)
        self.assertEqual(calls, self.calls)

    def test_cancelled_dependency_stays_closed_after_selection(self):
        flight, hotel = self.pair("先查上海到贵阳的航班，再根据到达时间查酒店入住条件。")
        self.assertEqual(hotel["availability"], "waiting")
        self.assertEqual(self.dismiss(hotel).status_code, 200)
        result = self.turn(flight, task_request=self.flight)["result"]
        selection = self.select(result, 1)
        self.assertNotIn("task_suggestion", selection["result"])
        self.assertEqual(self.send(hotel, task_request=self.hotel).status_code, 409)
        self.assertNotIn("searchHotels", self.calls)

    def test_stopping_inflight_query_keeps_independent_sibling(self):
        flight, hotel = self.pair("查上海到贵阳的航班，同时查甲秀楼附近的酒店。")
        started = Event()

        async def slow(name, args):
            if name == "search_flights":
                started.set()
                await asyncio.sleep(30)
            return await self.provider(name, args)

        with patch.object(self.chat.registry, "call", slow):
            sent = self.send(flight, task_request=self.flight)
            run = sent.json()["run_id"]
            self.assertTrue(started.wait(5))
            stop = self.client.post(f"/api/v2/runs/{run}/cancel")
            self.assertEqual(stop.status_code, 200, stop.text)
        stopped = self.client.get(f"/api/v2/runs/{run}").json()
        self.assertEqual((stopped["state"], stopped["suggestion_id"]), ("cancelled", flight["suggestion_id"]))
        history = self.client.get(f"/api/v2/conversations/{self.cid}/runs").json()["items"]
        self.assertEqual(next(r for r in history if r["run_id"] == run)["suggestion_id"], flight["suggestion_id"])
        self.assertEqual(self.state()["suggestion_states"][flight["suggestion_id"]], "cancelled")
        self.assertTrue(self.turn(hotel, task_request=self.hotel)["evidence_ids"])
