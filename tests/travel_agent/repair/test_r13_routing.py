"""Authenticated routing checks; an installed provider is observable even when the model misbehaves."""
import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from tests.travel_agent.form_client import FormTestClient
from backend.agent_service import ChatService
from backend.app import create_service
from scripts.travel_agent.run_repair_ui_fixture import Fixtures


class TaskRouting(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixtures()
        self.now = datetime(2026, 12, 2, 23, 45, tzinfo=ZoneInfo("Asia/Shanghai"))
        self.enterContext(patch("backend.agent.dates._system_now", side_effect=lambda: self.now))
        self.enterContext(patch("scripts.travel_agent.run_repair_ui_fixture.DATE", "2026-12-03"))
        self.discover = AsyncMock(side_effect=self.fixture.discover)
        self.call = AsyncMock(side_effect=self.fixture.call)
        self.model = AsyncMock(side_effect=self.fixture.turn)

        async def startup(chat):
            await self.fixture.startup(chat)
            chat.application.clock = chat.candidate_store.clock = lambda: self.now
            chat.limits.update({key: asyncio.Semaphore(1) for key in ("12306", "flights")})
            async def discover(service):
                extra = {"12306": ["get-tickets", "get-station-code-by-names"],
                         "flights": ["searchTrainTickets", "search_flights", "resolve_airports"]}
                if service in extra:
                    return [dict(service_id=service, original_name=n, alias=n, description=n,
                                 input_schema={"type":"object"}) for n in extra[service]]
                return await self.fixture.discover(service)
            self.discover.side_effect = discover
            chat.registry.discover, chat.registry.call, chat.model.turn = self.discover, self.call, self.model
            return chat

        self.enterContext(patch.object(ChatService, "__aenter__", startup))
        db = Path(self.enterContext(TemporaryDirectory()))
        origin = "http://127.0.0.1:8769"
        self.client = self.enterContext(FormTestClient(create_service(db, 8769, execute_structured_fixtures=True), base_url=origin, headers={"Origin":origin}))
        user = self.client.post("/api/v2/auth/register", json={"username":"visitor", "password":uuid4().hex})
        self.client.headers["X-CSRF-Token"] = user.json()["csrf_token"]
        self.new_chat()

    def new_chat(self):
        self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
        self.discover.reset_mock()
        self.call.reset_mock()
        self.model.reset_mock()

    def ask(self, **payload):
        sent = self.client.post(f"/api/v2/conversations/{self.cid}/messages",
                                json={"client_request_id":uuid4().hex, **payload})
        self.assertEqual(sent.status_code, 202, sent.text)
        run = sent.json()["run_id"]
        stream = self.client.get(f"/api/v2/runs/{run}/events")
        self.assertEqual(stream.status_code, 200)
        result = self.client.get(f"/api/v2/runs/{run}").json()["result"]
        return result

    def test_model_can_offer_forms_without_querying_booking_providers(self):
        cases = [
            ("明天上海到贵阳有哪些车？", "rail_search", {"origin_city":"上海","destination_city":"贵阳","date":"2026-12-03"}, {"origin","destination","adults"}),
            ("帮我查上海到贵阳的航班。", "flight_search", {"origin":"上海","destination":"贵阳"}, {"depart_date"}),
            ("帮我查贵阳甲秀楼附近的酒店。", "hotel_search", {"place_id":"jiaxiulou"}, {"check_in"}),
            ("帮我在地图上选一下酒店到景区的路线。", "map_route", {}, {"origin","destination"}),
        ]
        for text, task, fields, missing in cases:
            with self.subTest(text=text):
                self.new_chat()
                body = self.ask(text=text)["result"]
                self.assertEqual((body["kind"],body.get("task_type")), ("task_suggestion",task))
                for key, val in fields.items():
                    self.assertEqual(body["prefill"].get(key), val)
                self.assertTrue(missing.issubset(body["missing_inputs"]), body)
                self.assertTrue(missing.isdisjoint(body["prefill"]), body)
                self.call.assert_not_awaited()
                self.assertTrue({"rollinggo", "flights", "12306"}.isdisjoint(c.args[0] for c in self.discover.await_args_list))
                self.model.assert_awaited()

    def test_tentative_conditions_are_left_for_form_confirmation(self):
        result = self.ask(text="帮我查上海到贵阳的航班，日期可能是后天，还没定。")["result"]
        self.assertEqual(result["prefill"], {"origin": "上海", "destination": "贵阳"})
        self.assertIn("depart_date", result["missing_inputs"])
        self.new_chat()
        result = self.ask(text="帮我查酒店，可能住甲秀楼附近两晚，人数暂定两个成人。")["result"]
        self.assertTrue({"place_id", "nights", "adults"}.isdisjoint(result["prefill"]), result)
        following = self.ask(text="再帮我查一下上海到贵阳的航班。")["result"]
        self.assertNotIn("adults", following["prefill"])
        self.call.assert_not_awaited()

    def test_discussion_and_model_proposed_booking_tools_never_dispatch(self):
        blocked = {"searchHotels","getHotelDetail","hotel_search","search_flights","searchTrainTickets",
                   "get-tickets","get-station-code-by-names","resolve_airports"}
        for text, forced in [("住贵阳还是安顺更好？", "hotel_search"),
                             ("荔波值得去吗？", "search_flights"),
                             ("我们不想早起。", "get-tickets")]:
            with self.subTest(text=text):
                self.new_chat()
                offered = []
                async def propose(messages, **options):
                    offered.extend(t["function"]["name"] for t in options.get("tools") or [])
                    if self.model.await_count == 1:
                        return self.fixture.tool(forced, {})
                    return await self.fixture.turn(messages, **options)
                self.model.side_effect = propose
                result = self.ask(text=text)
                self.assertNotEqual(result["result"]["kind"], "task_suggestion")
                self.assertTrue(blocked.isdisjoint(offered), offered)
                self.assertTrue(blocked.isdisjoint(c.args[0] for c in self.call.await_args_list))
                self.assertTrue({"rollinggo","flights","12306"}.isdisjoint(c.args[0] for c in self.discover.await_args_list))
                self.assertNotIn(forced, result["assistant_text"])

    def test_unoffered_hotel_call_during_a_weather_lookup_cannot_reach_supplier(self):
        offered = []
        async def propose(messages, **options):
            offered.append([spec["function"]["name"] for spec in options.get("tools") or []])
            if len(offered) == 1:
                return self.fixture.tool("hotel_search", {
                    "place_id": "guiyang", "check_in": "2026-12-03", "nights": 1, "adults": 2, "rooms": 1})
            return await self.fixture.turn(messages, **options)

        self.model.side_effect = propose
        packet = self.ask(text="明天贵阳天气怎么样？")
        self.assertIn("weather_forecast", offered[0])
        self.assertNotIn("hotel_search", offered[0])
        self.assertNotIn("rollinggo", [c.args[0] for c in self.discover.await_args_list])
        self.assertTrue(all(c.args[0] == "weather_forecast" for c in self.call.await_args_list))
        self.assertNotIn("hotel_search", packet["assistant_text"])
        self.assertTrue(any(row.get("error") == "invalid_call_alias" for row in packet["trace"]["tools"]))

    def test_partial_knowledge_reply_delivers_the_attributed_excerpt(self):
        from backend.agent.runtime import partial_from_observations
        hit = {"title": "青岩游记", "excerpt": "当次从北门进古镇。", "source_url": "https://example.org/qingyan"}
        read = {"name": "search_guizhou_knowledge", "status": "PASS", "observed": {
            "hits": [hit], "freshness_notice": "旧游记只供参考。"}}
        text = partial_from_observations([read, read])
        self.assertEqual(text.count(hit["excerpt"]), 1)
        self.assertIn(hit["source_url"], text)
        self.assertIn(read["observed"]["freshness_notice"], text)

    def test_supported_weather_uses_only_weather_and_returns_evidence(self):
        packet = self.ask(text="明天贵阳天气怎么样？")
        self.assertEqual(packet["state"], "completed", packet["assistant_text"])
        self.assertTrue(packet["evidence_ids"])
        self.assertEqual([c.args[0] for c in self.call.await_args_list], ["weather_forecast"])
        self.assertIn("open-meteo", [c.args[0] for c in self.discover.await_args_list])

    def test_validated_form_reuses_only_unexpired_same_parameters(self):
        form = {"task_type": "map_route", "parameters": {
            "origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "car"}}
        original = self.ask(task_request=form)
        self.assertEqual(original["result"]["kind"], "structured_task")
        card = original["result"]["cards"][0]
        cached = self.ask(task_request=form)
        self.assertEqual(cached["result"]["query_id"], original["result"]["query_id"])
        self.assertEqual(cached["result"]["cards"][0]["candidate_id"], card["candidate_id"])
        self.assertEqual(self.call.await_count, 1)
        refreshed = self.ask(text="重新查询", result_action={"action":"requery",
            "query_id": original["result"]["query_id"], "candidate_id": card["candidate_id"]})
        self.assertNotEqual(refreshed["result"]["query_id"], original["result"]["query_id"])
        self.assertEqual(self.call.await_count, 2)
        form["parameters"]["mode"] = "walk"
        changed = self.ask(task_request=form)
        self.assertEqual(self.call.await_count, 3)
        self.now += timedelta(minutes=11)
        newer = self.ask(task_request=form)
        self.assertNotEqual(newer["result"]["query_id"], changed["result"]["query_id"])
        self.assertEqual([c.args[0] for c in self.call.await_args_list], ["route"] * 4)
        self.model.assert_not_awaited()

    def test_switch_task_replaces_the_previous_suggestion(self):
        hotel = self.ask(text="帮我查贵阳甲秀楼附近的酒店。")
        flight = self.ask(text="先不查酒店，改查上海到贵阳的航班。")
        self.assertEqual(hotel["result"]["task_type"], "hotel_search")
        self.assertEqual(flight["result"]["task_type"], "flight_search")
        self.assertNotIn("place_id", flight["result"]["prefill"])
        self.call.assert_not_awaited()
        self.assertTrue({"rollinggo", "flights", "12306"}.isdisjoint(c.args[0] for c in self.discover.await_args_list))

    def test_separate_booking_requests_keep_their_own_parameters_and_order(self):
        packet = self.ask(text="先查明天上海到贵阳的航班，2位成人，再查后天贵阳甲秀楼附近的酒店。")
        flight = packet["result"]
        hotel, = flight["task_suggestions"]
        self.assertEqual((flight["task_type"], hotel["task_type"]), ("flight_search", "hotel_search"))
        self.assertEqual(flight["prefill"], {"origin": "上海", "destination": "贵阳",
                                           "depart_date": "2026-12-03", "adults": 2})
        self.assertEqual(hotel["prefill"], {"place_id": "jiaxiulou", "check_in": "2026-12-04"})
        self.model.assert_awaited()
        self.assertTrue({"rollinggo", "flights", "12306"}.isdisjoint(c.args[0] for c in self.discover.await_args_list))
        self.call.assert_not_awaited()
        self.new_chat()
        result = self.ask(text="帮我查明天上海到贵阳的航班，同时查甲秀楼附近的酒店。")["result"]
        self.assertIn("check_in", result["task_suggestions"][0]["missing_inputs"])

    def test_weather_survives_negation_or_a_second_sentence_after_a_train_query(self):
        for phrase, task in [("帮我查明天贵阳天气，别查酒店。", None),
                             ("不要再查酒店，我想查明天贵阳天气。", None),
                             ("明天上海到贵阳有哪些车？我想查贵阳的天气。", "rail_search")]:
            with self.subTest(phrase=phrase):
                self.new_chat()
                result = self.ask(text=phrase)
                self.assertEqual(result["trace"]["routing"]["route_type"], "agent")
                self.assertEqual([c.args[0] for c in self.call.await_args_list], ["weather_forecast"])
                self.assertTrue(result["evidence_ids"])
                self.assertEqual(result["result"].get("task_suggestion", {}).get("task_type"), task)

    def test_map_alternatives_require_selection_and_retain_only_the_unambiguous_side(self):
        queries = [("从贵阳北站到甲秀楼或者青岩古镇怎么走？", {"origin": "guiyang-north"}, "destination"),
                   ("从贵阳北站或贵阳东站到甲秀楼怎么走？", {"destination": "jiaxiu-entry"}, "origin")]
        for question, confirmed, missing in queries:
            with self.subTest(question=question):
                self.new_chat()
                suggestion = self.ask(text=question)["result"]
                self.assertEqual(suggestion["task_type"], "map_route")
                self.assertEqual(suggestion["prefill"], confirmed)
                self.assertIn(missing, suggestion["missing_inputs"])
                self.model.assert_awaited()
                self.assertTrue({"rollinggo", "flights", "12306"}.isdisjoint(c.args[0] for c in self.discover.await_args_list))
                self.call.assert_not_awaited()
