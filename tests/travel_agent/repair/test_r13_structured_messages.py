"""Validate structured requests at the authenticated chat boundary with local fixtures."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from tests.travel_agent.form_client import FormTestClient
from backend.agent_service import ChatService
from backend.app import create_service
from scripts.travel_agent.run_repair_ui_fixture import Fixtures


class StructuredMessages(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.fixtures = Fixtures()
        self.enterContext(patch.object(ChatService, "__aenter__", lambda chat: self.fixtures.startup(chat)))
        origin = "http://127.0.0.1:8769"
        self.client = self.enterContext(FormTestClient(create_service(directory, 8769, execute_structured_fixtures=True), base_url=origin,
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

    def test_failed_route_has_no_map_or_candidate_to_replay(self):
        from backend.tools.registry import MCPRegistryError

        async def failed_route(*_args):
            raise MCPRegistryError("invalid_response")

        task = {"task_type": "map_route", "parameters": {
            "origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "car"}}
        with patch.object(self.client.app.state.chat.registry, "call", failed_route):
            sent = self.client.post(self.messages, json={"client_request_id": uuid4().hex, "task_request": task})
            self.assertEqual(sent.status_code, 202)
            run = sent.json()["run_id"]
            events = self.client.get(f"/api/v2/runs/{run}/events")
            self.assertIn("run.partial", events.text)
        response = self.client.get(f"/api/v2/runs/{run}").json()["result"]
        self.assertNotIn("cards", response["result"])
        self.assertNotIn("map_route", response["result"])
        self.assertFalse(response.get("evidence_ids"))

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

    def test_form_suggestion_and_its_regeneration_work_without_a_model(self):
        with patch.object(self.client.app.state.chat, "model", None):
            sent = self.client.post(self.messages, json={
                "text": "帮我查上海到贵阳的航班。", "client_request_id": uuid4().hex})
            self.assertEqual(sent.status_code, 202)
            run_id = sent.json()["run_id"]
            result = self.finish(run_id)
            self.assertEqual(result["result"]["task_type"], "flight_search")
            replay = self.client.post(f"/api/v2/runs/{run_id}/regenerate", json={"client_request_id": uuid4().hex})
            self.assertEqual(replay.status_code, 202)
            newer = self.finish(replay.json()["run_id"])
            self.assertEqual(newer["result"]["kind"], "task_suggestion")
            self.assertFalse(self.fixtures.business)

    def test_guided_form_version_is_checked_before_writing_or_dispatching(self):
        def version():
            return self.client.get(f"/api/v2/conversations/{self.cid}/state").json()["version"]

        task = {"task_type": "map_route", "parameters": {
            "origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "car"}}
        req = {"client_request_id": uuid4().hex, "task_request": task}
        headers = {"If-Match": f'"{version()}"'}
        sent = self.client.post(self.messages, headers=headers, json=req)
        self.assertEqual(sent.status_code, 202, sent.text)
        self.finish(sent.json()["run_id"])
        replay = self.client.post(self.messages, headers=headers, json=req)
        self.assertEqual(replay.json()["run_id"], sent.json()["run_id"])
        before = version()
        stale = self.client.post(self.messages, headers=headers, json={**req, "client_request_id": uuid4().hex})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(version(), before)
        self.assertEqual(len(self.client.get(self.messages).json()["items"]), 2)
        self.assertEqual(len(self.fixtures.business), 1)

    def test_identical_form_reuses_selected_result_until_parameters_change_or_expire(self):
        from datetime import datetime, timedelta
        params = {"origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "walk"}

        def submit(**body):
            sent = self.client.post(self.messages, json={"client_request_id": uuid4().hex, **body})
            self.assertEqual(sent.status_code, 202, sent.text)
            return self.finish(sent.json()["run_id"])

        task = {"task_type": "map_route", "parameters": params}
        original = submit(task_request=task)["result"]
        action = {"action": "select", "query_id": original["query_id"],
                  "candidate_id": original["cards"][0]["candidate_id"]}
        submit(text="选择这条路线", result_action=action)
        repeated = submit(task_request=task)
        for key in ("query_id", "cards", "created_at", "expires_at", "evidence_ids"):
            self.assertEqual(repeated["result"][key], original[key], key)
        self.assertEqual(repeated["result"]["selected_candidate_id"], action["candidate_id"])
        self.assertEqual(repeated["trace"]["tools"], [])
        self.assertEqual(repeated["trace"]["discovery"], [])
        self.assertEqual(len(self.fixtures.business), 1)
        changed = submit(task_request={**task, "parameters": {**params, "mode": "car"}})["result"]
        self.assertNotEqual(changed["query_id"], original["query_id"])
        after = datetime.fromisoformat(original["expires_at"]) + timedelta(seconds=1)
        with patch("backend.agent_storage.travel_clock", return_value=after):
            fresh = submit(task_request=task)["result"]
        self.assertNotEqual(fresh["query_id"], original["query_id"])
        self.assertEqual(len(self.fixtures.business), 3)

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
        question = "关于刚才查询的" + selected["reference"] + "，这段路需要多久？"
        text = "上次查询到浮玉桥的驾车估时约 15 分钟。"

        async def turn(messages, **options):
            prompts.append(messages[0]["content"])
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"kind": "answer", "text": text, "uncertainties": [],
                 "evidence_ids": regenerated["evidence_ids"]}, ensure_ascii=False)}}]}

        with patch.object(chat.model, "turn", turn):
            submitted = self.client.post(self.messages, json={"client_request_id": uuid4().hex, "text": question})
            self.assertEqual(submitted.status_code, 202, submitted.text)
            followup = self.finish(submitted.json()["run_id"])
        self.assertEqual(followup["state"], "completed", followup)
        self.assertEqual(followup["assistant_text"], text)
        self.assertEqual(followup["evidence_ids"], regenerated["evidence_ids"])
        self.assertEqual(followup["trace"]["reply_composer"]["source"], "agent")
        self.assertEqual(followup["trace"]["tools"], [])
        self.assertEqual(len(prompts), 1)
        self.assertIn(second_id, prompts[0])
        self.assertIn(selected["candidate_id"], prompts[0])
        self.assertIn("15 分钟", prompts[0])
        self.assertIn("浮玉桥", prompts[0])
        self.assertIn(regenerated["evidence_ids"][0], prompts[0])
        self.assertNotIn(original["evidence_ids"][0], prompts[0])
        self.assertEqual([row["tool"] for row in self.fixtures.business], ["route", "route"])

    def test_selected_route_supports_new_read_and_historical_explanation_in_main_agent(self):
        from backend.agent.dates import clock

        def submit(**body):
            sent = self.client.post(self.messages, json={"client_request_id": uuid4().hex, **body})
            self.assertEqual(sent.status_code, 202, sent.text)
            run = sent.json()["run_id"]
            self.assertEqual(self.client.get(f"/api/v2/runs/{run}/events").status_code, 200)
            return self.client.get(f"/api/v2/runs/{run}").json()["result"]

        result = submit(task_request={"task_type": "map_route", "parameters": {
            "origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "walk"}})["result"]
        card = result["cards"][0]
        key = {"query_id": result["query_id"], "candidate_id": card["candidate_id"]}
        submit(text="选这条", result_action={"action": "select", **key})
        day = clock().date().isoformat()
        cross = "沿用刚才选的路线，另外查一下甲秀楼今天的天气。"
        explain = "从这里过去要多久？"
        replay = "刚才那条步行路线的耗时是多少？"
        wrong = "解释一下刚才步行路线的用时。"
        readbacks = []

        async def turn(messages, **options):
            prompt = messages[0]["content"]
            self.assertIn(card["candidate_id"], prompt)
            self.assertIn(result["evidence_ids"][0], prompt)
            names = {spec["function"]["name"] for spec in options.get("tools", ())}
            self.assertIn("weather_forecast", names)
            self.assertTrue({"search_flights", "hotel_search", "taxi_quote"}.isdisjoint(names))
            history = [row for row in messages if row["role"] == "tool"]
            latest = [row["content"] for row in messages if row["role"] == "user"][-1]
            if latest == cross and not history:
                return self.fixtures.tool("weather_forecast", {"place": "甲秀楼", "date": day})
            if latest == replay and not history:
                return self.fixtures.tool("route", {
                    "origin": "贵阳北站", "destination": "浮玉桥南端步行口", "mode": "walk"})
            evidence = list(result["evidence_ids"])
            text = f"上次路线估计步行约 {99 if latest == wrong else 15} 分钟。"
            if latest == replay:
                row = json.loads(history[-1]["content"])
                self.assertEqual(row["evidence_id"], result["evidence_ids"][0])
                self.assertEqual(row["data_mode"], "snapshot")
            if latest == cross:
                readbacks.extend(row["tool_call_id"] for row in history)
                evidence.append(json.loads(history[-1]["content"])["evidence_id"])
                text += "我也核对了甲秀楼今天的天气，出门前可以留意降雨。"
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"kind": "answer", "text": text, "uncertainties": [], "evidence_ids": evidence},
                ensure_ascii=False)}}]}

        chat = self.client.app.state.chat
        with patch.object(chat.model, "turn", turn):
            combined = submit(text=cross)
            self.assertEqual(combined["state"], "completed", combined)
            self.assertEqual(readbacks, ["ui-fixture-weather_forecast"])
            self.assertTrue(set(result["evidence_ids"]) < set(combined["evidence_ids"]))
            self.assertEqual(combined["trace"]["routing"]["route_type"], "agent")
            for action in ({}, {"result_action": {"action": "ask", **key}}):
                old = submit(text=explain, **action)
                self.assertEqual(old["state"], "completed", old)
                self.assertEqual(old["evidence_ids"], result["evidence_ids"])
                self.assertIn("步行约 15 分钟", old["assistant_text"])
                self.assertEqual(old["trace"]["reply_composer"]["source"], "agent")
                self.assertEqual(old["trace"]["tools"], [])
            reused = submit(text=replay)
            self.assertEqual(reused["state"], "completed", reused)
            self.assertEqual(reused["trace"]["tools"][0]["status"], "reused")
            self.assertEqual(reused["evidence_ids"], result["evidence_ids"])
            corrected = submit(text=wrong)
            self.assertEqual(corrected["state"], "partial")
            self.assertNotIn("99 分钟", corrected["assistant_text"])
            self.assertIn("15 分钟", corrected["assistant_text"])
            self.assertEqual(corrected["evidence_ids"], result["evidence_ids"])
        self.assertEqual([row["tool"] for row in self.fixtures.business], ["route", "weather_forecast"])

    def test_rail_followup_uses_selected_arrival_without_a_second_search(self):
        import asyncio
        from backend.agent.dates import clock
        chat = self.client.app.state.chat
        chat.limits["12306"] = asyncio.Semaphore(1)
        calls, prompts = [], []
        day = clock().date().isoformat()
        question = "这班到达后还能赶上酒店入住吗？"
        clarification = "你指的是 G111 还是 G222？"
        explanation = "G222 计划 16:29 到荔波站，能否赶上入住还要核对接驳时间和酒店最晚入住时间。"

        async def discover(service):
            if service != "12306":
                return await self.fixtures.discover(service)
            return [{"alias": name, "original_name": name, "service_id": service,
                     "input_schema": {"type": "object"}} for name in ("get-station-code-by-names", "get-tickets")]

        async def call(tool, args):
            calls.append(tool)
            if tool == "get-station-code-by-names":
                return {"result": {"贵阳北": {"station_code": "AAA"}, "荔波": {"station_code": "BBB"}}}
            self.assertEqual(tool, "get-tickets")
            return {"result": [{"start_train_code": code, "start_date": day, "arrive_date": day,
                                "from_station": "贵阳北", "to_station": "荔波",
                                "start_time": "13:00", "arrive_time": time}
                               for code, time in (("G111", "15:29"), ("G222", "16:29"))]}

        async def turn(messages, **options):
            prompt = messages[0]["content"]
            prompts.append(prompt)
            ambiguous = '"selected_query_result":' not in prompt
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"kind": "clarification" if ambiguous else "answer",
                 "text": clarification if ambiguous else explanation, "uncertainties": [],
                 "evidence_ids": [] if ambiguous else task["evidence_ids"]}, ensure_ascii=False)}}]}

        def submit(body):
            sent = self.client.post(self.messages, json={"client_request_id": uuid4().hex, **body})
            self.assertEqual(sent.status_code, 202, sent.text)
            run_id = sent.json()["run_id"]
            self.client.get(f"/api/v2/runs/{run_id}/events")
            return self.client.get(f"/api/v2/runs/{run_id}").json()["result"]

        stations = {row["id"]: row["city"] for row in self.client.get("/api/v2/chat/task-options").json()["stations"]}
        with (patch.object(chat.registry, "discover", discover), patch.object(chat.registry, "call", call),
              patch.object(chat.model, "turn", turn)):
            task = submit({"task_request": {"task_type": "rail_search", "parameters": {
                "origin": "guiyang-north", "origin_city": stations["guiyang-north"], "destination": "libo-station",
                "destination_city": stations["libo-station"], "date": day, "adults": 1, "children": 0}}})
            self.assertEqual(task["state"], "completed", task)
            cards = task["result"]["cards"]
            provider_calls = ["get-station-code-by-names", "get-tickets"]
            self.assertEqual(calls, provider_calls)
            unclear = submit({"text": question})
            self.assertEqual(unclear["state"], "needs_input", unclear)
            self.assertEqual(unclear["assistant_text"], clarification)
            self.assertEqual(unclear["trace"]["reply_composer"]["source"], "agent")
            self.assertEqual(unclear["evidence_ids"], [])
            self.assertEqual(unclear["trace"]["tools"], [])
            self.assertEqual(len(prompts), 1)
            self.assertIn("manual_query_groups", prompts[0])
            self.assertIn("G111", prompts[0])
            self.assertIn("G222", prompts[0])
            self.assertNotIn("selected_query_result", prompts[0])
            self.assertIn(task["evidence_ids"][0], prompts[0])
            self.assertEqual(calls, provider_calls)

            key = {"query_id": task["result"]["query_id"], "candidate_id": cards[1]["candidate_id"]}
            selected = submit({"text": "选 G222", "result_action": {"action": "select", **key}})
            self.assertEqual(selected["result"]["kind"], "query_selection")
            self.assertEqual(selected["result"]["candidate_id"], key["candidate_id"])
            self.assertEqual(len(prompts), 1)
            resolved = submit({"text": question})
            self.assertEqual(resolved["state"], "completed", resolved)
            self.assertEqual(resolved["assistant_text"], explanation)
            self.assertEqual(resolved["trace"]["reply_composer"]["source"], "agent")
            self.assertEqual(resolved["trace"]["tools"], [])
            self.assertEqual(resolved["evidence_ids"], task["evidence_ids"])
            state = self.client.get(f"/api/v2/conversations/{self.cid}/state").json()
            self.assertEqual(state["selected_query_candidate"], key)
            self.assertEqual(len(prompts), 2)
            for value in ("selected_query_result", key["candidate_id"], "16:29", "接驳时间", task["evidence_ids"][0]):
                self.assertIn(value, prompts[1])
            self.assertEqual(calls, provider_calls)

    def test_selected_flight_guides_followups_and_survives_an_independent_hotel_query(self):
        import asyncio
        from datetime import datetime, timedelta
        from backend.agent.dates import clock

        chat = self.client.app.state.chat
        chat.limits["flights"] = asyncio.Semaphore(1)
        chat.limits["12306"] = asyncio.Semaphore(1)
        day = clock().date().isoformat()
        calls = []
        landing_weather = "用这班航班的落地地点查天气。"

        async def model_turn(messages, **options):
            question = [row["content"] for row in messages if row["role"] == "user"][-1]
            prompt = messages[0]["content"]
            tools = [row for row in messages if row["role"] == "tool"]
            if '"selected_query_result":' not in prompt:
                context_line = next(line for line in prompt.splitlines() if line.startswith('{"conversation":'))
                groups = json.loads(context_line)["conversation"].get("manual_query_groups", ())
                if any(group["query_id"] == flight["query_id"] for group in groups):
                    text = "你想比较 MU5401、MU5445 还是 MU5477？"
                else:
                    text = "原航班候选当前不可用，你想先重新查询吗？"
                return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                    {"kind": "clarification", "text": text, "uncertainties": [], "evidence_ids": []},
                    ensure_ascii=False)}}]}
            self.assertIn(chosen["candidate_id"], prompt)
            refs = list(flight["evidence_ids"])
            text = "上次查询的 MU5445 计划 18:05 到达贵阳龙洞堡机场。"
            if question == landing_weather:
                self.assertIn('"arrival_city": "贵阳"', prompt)
                if not tools:
                    return self.fixtures.tool("weather_forecast", {"place": "贵阳", "date": day})
                refs.append(json.loads(tools[-1]["content"])["evidence_id"])
                text += "这次核对了贵阳市区天气。"
            elif question == "到上海后怎么去酒店？":
                text += "请确认你想查上海当地的接驳，还是这班航班在贵阳落地后的路线。"
            elif question == "这班和高铁相比呢？" and "G1373" in prompt:
                text += "上次查到 G1373 在 18:45 到站，航班计划落地早 40 分钟。"
                refs.extend(rail["evidence_ids"])
            elif question == "那帮我查一下酒店。":
                if not tools:
                    return self.fixtures.tool("offer_travel_form", {"task_type": "hotel_search", "clause": question})
                text = "酒店表单已准备好，请确认入住条件再提交查询。"
                refs = []
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"kind": "answer", "text": text, "uncertainties": [], "evidence_ids": refs},
                ensure_ascii=False)}}]}

        async def discover(service):
            if service == "12306":
                return [dict(alias=n, original_name=n, service_id=service, input_schema={"type": "object"})
                        for n in ("get-station-code-by-names", "get-tickets")]
            if service != "flights":
                return await self.fixtures.discover(service)
            return [dict(alias=n, original_name=n, service_id=service, input_schema={"type": "object"})
                    for n in ("resolve_airports", "search_flights")]

        async def provider(name, args):
            calls.append(name)
            if name == "get-station-code-by-names":
                return {"result": {"上海虹桥": {"station_code": "AAA"}, "贵阳北": {"station_code": "BBB"}}}
            if name == "get-tickets":
                return {"result": [{"start_train_code": "G1373", "start_date": day, "arrive_date": day,
                                    "from_station": "上海虹桥", "to_station": "贵阳北", "start_time": "09:30",
                                    "arrive_time": "18:45"}]}
            if name == "resolve_airports":
                return {"airports": [{"iata": args["query"], "country": "CN", "kind": "airport"}]}
            if name == "search_flights":
                options = [{"price": 490, "currency": "CNY", "legs": [{
                    "origin": "PVG", "destination": "KWE", "flight_number": code,
                    "depart_local": day + "T15:00:00+08:00", "arrive_local": day + "T18:05:00+08:00"}]}
                    for code in ("MU5401", "MU5445", "MU5477")]
                return {"source": "variflight", "price_scope": "per_traveler_base_fare",
                        "requested_adults": 2, "currency": "CNY", "origin": "PVG", "destination": "KWE",
                        "depart_date": day, "flights": options}
            return await self.fixtures.call(name, args)

        def ask(**body):
            res = self.client.post(self.messages, json={"client_request_id": uuid4().hex, **body})
            self.assertEqual(res.status_code, 202, res.text)
            run = res.json()["run_id"]
            self.client.get(f"/api/v2/runs/{run}/events")
            return self.client.get(f"/api/v2/runs/{run}").json()["result"]

        with (patch.object(chat.registry, "discover", discover), patch.object(chat.registry, "call", provider),
              patch.object(chat.model, "turn", model_turn)):
            flight = ask(task_request={"task_type": "flight_search", "parameters": {
                "origin": "PVG", "destination": "KWE", "depart_date": day, "adults": 2, "cabin": "economy",
                "max_results": 3, "currency": "CNY", "nonstop": True}})["result"]
            uncertain = ask(text="这班时间合适吗？")
            self.assertEqual(uncertain["state"], "needs_input")
            chosen = next(c for c in flight["cards"] if c["title"] == "MU5445")
            key = dict(query_id=flight["query_id"], candidate_id=chosen["candidate_id"])
            ask(text="选择这班", result_action=dict(action="select", **key))
            for text in ("这班时间合适吗？", "到贵阳后怎么去酒店？", "这班和高铁相比呢？", "如果带父母呢？"):
                answer = ask(text=text)
                self.assertIn("MU5445", answer["assistant_text"], text)
                self.assertEqual(answer["evidence_ids"], flight["evidence_ids"], text)
                state = self.client.get(f"/api/v2/conversations/{self.cid}/state").json()
                self.assertEqual(state["selected_query_candidate"], key)
                self.assertEqual(answer["trace"]["reply_composer"]["source"], "agent")
            different_city = ask(text="到上海后怎么去酒店？")
            self.assertIn("贵阳龙洞堡机场", different_city["assistant_text"])
            self.assertIn("上海", different_city["assistant_text"])
            self.assertEqual(different_city["evidence_ids"], flight["evidence_ids"])
            self.assertEqual(calls.count("search_flights"), 1)
            self.assertEqual(len(calls), 3)
            forecast = ask(text=landing_weather)
            self.assertEqual(forecast["state"], "completed", forecast)
            self.assertTrue(set(flight["evidence_ids"]) < set(forecast["evidence_ids"]))
            self.assertEqual(calls.count("weather_forecast"), 1)
            rail = ask(task_request={"task_type": "rail_search", "parameters": {
                "origin": "shanghai-hongqiao", "origin_city": "上海", "destination": "guiyang-north",
                "destination_city": "贵阳", "date": day, "adults": 2, "children": 0}})
            self.assertTrue(rail["evidence_ids"], rail["assistant_text"])
            compared = ask(text="这班和高铁相比呢？")
            for item in ("MU5445", "G1373", "18:05", "18:45", "早 40 分钟"):
                self.assertIn(item, compared["assistant_text"])
            self.assertEqual(compared["evidence_ids"], flight["evidence_ids"] + rail["evidence_ids"])
            self.assertEqual(calls.count("get-tickets"), 1)
            hotel = ask(text="那帮我查一下酒店。")["result"]
            self.assertEqual(hotel["task_type"], "hotel_search")
            self.assertNotIn("check_in", hotel["prefill"])
            hotels = ask(task_request={"task_type": "hotel_search", "parameters": {
                "place_id": "guiyang", "check_in": day, "adults": 2, "rooms": 1, "nights": 1}})["result"]
            self.assertEqual(hotels["kind"], "structured_task")
            self.assertTrue(hotels["cards"])
            # The provider observation survives an unavailable conversational model.
            with patch.object(chat, "model", None):
                answer = ask(text="刚才选的航班几点到？")
                family = ask(text="如果带父母呢？")
                self.assertEqual(family["evidence_ids"], flight["evidence_ids"])
                regen = self.client.post(f"/api/v2/runs/{family['run_id']}/regenerate",
                                         json={"client_request_id": uuid4().hex})
                self.assertEqual(regen.status_code, 202, regen.text)
                self.assertEqual(self.finish(regen.json()["run_id"])["evidence_ids"], flight["evidence_ids"])
                unavailable = self.client.post(self.messages, json={"client_request_id": uuid4().hex,
                                                                     "text": "荔波值得去吗？"})
                self.assertEqual(unavailable.status_code, 503)
            self.assertIn("18:05", answer["assistant_text"])
            self.assertIn("MU5445", answer["assistant_text"])
            self.assertEqual(answer["evidence_ids"], flight["evidence_ids"])
            self.assertEqual(answer["trace"]["selected_query_candidate"], key)
            expired = datetime.fromisoformat(flight["expires_at"]) + timedelta(seconds=1)
            with patch("backend.agent_storage.travel_clock", return_value=expired):
                outdated = ask(text="这班和高铁相比呢？")
            self.assertEqual(outdated["state"], "needs_input")
            self.assertNotIn("MU5445", outdated["assistant_text"])
            self.assertFalse(outdated["evidence_ids"])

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

    def test_explicit_card_selection_requery_and_context_boundaries(self):
        task = {"task_type": "map_route", "parameters": {
            "origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "walk"}}

        def post(body, path=None):
            return self.client.post(path or self.messages, json={"client_request_id": uuid4().hex, **body})

        first = self.finish(post({"task_request": task}).json()["run_id"])["result"]
        card = first["cards"][0]
        action = {"action": "select", "query_id": first["query_id"], "candidate_id": card["candidate_id"]}
        self.assertEqual(first["conversation_id"], self.cid)
        self.assertEqual(first["parameters"], task["parameters"])
        self.assertEqual(card["map_route"]["mode"], "walk")
        self.assertEqual(card["map_route"]["origin"]["id"], "guiyang-north")
        self.assertNotIn("geometry", card["map_route"])
        selected = self.finish(post({"text": "选择路线", "result_action": action}).json()["run_id"])
        self.assertEqual(selected["result"]["candidate_id"], card["candidate_id"])
        state = self.client.get(f"/api/v2/conversations/{self.cid}/state").json()
        self.assertEqual(state["selected_query_candidate"]["candidate_id"], card["candidate_id"])
        async def explain(messages, **options):
            self.assertIn(card["candidate_id"], messages[0]["content"])
            return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
                {"kind": "answer", "text": "上次查询的步行估时约 15 分钟。", "uncertainties": [],
                 "evidence_ids": first["evidence_ids"]}, ensure_ascii=False)}}]}

        with patch.object(self.client.app.state.chat.model, "turn", explain):
            for question in ("从这里过去要多久？", "如果打车呢？"):
                answer = self.finish(post({"text": question}).json()["run_id"])
                self.assertIn("步行", answer["assistant_text"])
        self.assertEqual(len(self.fixtures.business), 1)
        other = self.client.post("/api/v2/conversations", json={}).json()["id"]
        self.assertEqual(post({"text": "选择", "result_action": action},
                              f"/api/v2/conversations/{other}/messages").status_code, 422)
        with patch.object(self.client.app.state.chat.model, "turn", explain):
            self.finish(post({"text": "重新查"}).json()["run_id"])
        self.assertEqual(len(self.fixtures.business), 1)
        newer = self.finish(post({"text": "重新查", "result_action": {**action, "action": "requery"}})
                            .json()["run_id"])["result"]
        self.assertNotEqual(newer["query_id"], action["query_id"])
        self.assertEqual(post({"text": "选择", "result_action": action}).status_code, 422)
        latest_action = {**action, "query_id": newer["query_id"], "candidate_id": newer["cards"][0]["candidate_id"]}
        from datetime import datetime, timedelta
        after = datetime.fromisoformat(newer["expires_at"]) + timedelta(seconds=1)
        with patch("backend.agent_storage.travel_clock", return_value=after):
            self.assertEqual(post({"text": "选择", "result_action": latest_action}).status_code, 422)
        self.assertEqual(len(self.fixtures.business), 2)
        with patch("backend.agent_storage.travel_clock", return_value=after):
            fresh = self.finish(post({"text": "再查一次", "result_action": {**latest_action, "action": "requery"}})
                                .json()["run_id"])
        self.assertNotEqual(fresh["result"]["query_id"], newer["query_id"])
        self.assertEqual(len(self.fixtures.business), 3)
        from backend.agent.form_queries import selected_result
        state = {"structured_results": {"q": dict(newer, trip_context_id=1)}}
        self.assertEqual(selected_result(state, "上海虹桥到浦东打车多少钱？", newer["created_at"]), (None, None))
        self.assertEqual(selected_result({**state, "trip_context_id": 2}, "如果打车呢？", newer["created_at"]),
                         (None, None))

    def test_same_named_rooms_and_different_dates_require_exact_query_and_candidate(self):
        from backend.agent.form_queries import resolve_action, selected_result
        stamp = "2026-12-01T10:00:00+08:00"
        state = {"structured_results": {}, "trip_context_id": 2}
        for day in ("03", "04"):
            qid = "query-" + day
            cards = [{"candidate_id": day + room, "title": "同名酒店", "reference": "同名酒店 · " + room}
                     for room in ("双床房", "大床房")]
            state["structured_results"][qid] = {"task_type": "hotel_search", "query_id": qid,
                "parameters": {"check_in": "2026-12-" + day}, "cards": cards, "trip_context_id": 2,
                "conversation_id": self.cid, "expires_at": "2026-12-01T10:10:00+08:00"}
        self.assertIsNotNone(selected_result(state, "这家酒店几点入住", stamp)[1])
        state["selected_query_candidate"] = {"query_id": "query-03", "candidate_id": "03大床房"}
        self.assertEqual(selected_result(state, "这家酒店几点入住", stamp)[0]["candidate_id"], "03大床房")
        wrong = {"query_id": "query-04", "candidate_id": "03大床房", "action": "select"}
        self.assertEqual(resolve_action(state, wrong, self.cid, stamp), (None, None))

    def test_new_trip_conditions_survive_inapplicable_hotel_reference(self):
        self.check_trip_conditions_after_hotel_quote(cite_old_quote=True)

    def test_new_trip_conditions_get_one_tool_free_final_after_hotel_quote(self):
        self.check_trip_conditions_after_hotel_quote(cite_old_quote=False)

    def check_trip_conditions_after_hotel_quote(self, *, cite_old_quote):
        from datetime import datetime
        import re

        clock = datetime.fromisoformat("2026-12-06T11:39:00+08:00")
        state_path = f"/api/v2/conversations/{self.cid}/state"
        chat = self.client.app.state.chat
        clock = chat.application.clock()
        question = "我们一家三口第一次来贵州，周一到周五共五天，从贵阳进出。"
        response = "明白，你们一家三口在贵州玩五天，从贵阳进出。住宿按三人的需求再看。"
        requests, generated = [], []

        def submit(**body):
            sent = self.client.post(self.messages, json={"client_request_id": uuid4().hex, **body})
            self.assertEqual(sent.status_code, 202, sent.text)
            return sent.json()

        def saved_groups():
            with chat.repo.connection() as db:
                record = db.execute("SELECT state_json FROM conversation_state WHERE conversation_id=?",
                                    (self.cid,)).fetchone()
            return json.loads(record[0])["structured_results"]

        async def turn(messages, **options):
            names = [spec["function"]["name"] for spec in options.get("tools") or ()]
            requests.append(names)
            if "finish_answer" in names:
                return self.fixtures.tool("finish_answer", {})
            generated.append(names)
            scope = re.search(r'"base_version":(\d+),"source_message_id":"([^"]+)"', messages[0]["content"])
            self.assertIsNotNone(scope)
            body = {
                "kind": "answer", "text": response, "evidence_ids": [], "uncertainties": [],
                "memory_patch": {"base_version": int(scope[1]), "operations": [
                    {"op": "set", "field": field, "value": value, "quote": quote,
                     "source_message_id": scope[2], "semantic_status": "explicit_statement"}
                    for field, value, quote in (
                        ("travelers_total", 3, "一家三口"), ("days", 5, "周一到周五共五天"),
                        ("origin", "贵阳", "从贵阳进出"), ("destination", "贵阳", "从贵阳进出"))
                ]},
            }
            if cite_old_quote:
                body["text"] += "你们三个人可以用上次每晚 240 元的酒店报价。"
                body["evidence_ids"] = hotel["evidence_ids"]
            return 200, {"choices": [{"finish_reason": "stop", "message": {
                "content": json.dumps(body, ensure_ascii=False)}}]}

        with (patch("backend.agent_storage.travel_clock", return_value=clock),
              patch("backend.agent_service.travel_clock", return_value=clock),
              patch.object(chat.application, "clock", return_value=clock)):
            submitted = submit(task_request={"task_type": "hotel_search", "parameters": {
                "place_id": "jiaxiulou", "check_in": "2026-12-07", "nights": 1, "adults": 2,
                "children": 0, "child_ages": [], "rooms": 1}})
            hotel = self.finish(submitted["run_id"])
            self.assertTrue(hotel["evidence_ids"])
            hotel_id = hotel["result"]["query_id"]
            self.assertIn(hotel_id, saved_groups())
            with patch.object(chat.model, "turn", turn):
                sent = submit(text=question)
                run_id = sent["run_id"]
                self.client.get(f"/api/v2/runs/{run_id}/events")
                result = self.client.get(f"/api/v2/runs/{run_id}").json()["result"]
            state = self.client.get(state_path).json()
        self.assertEqual(result["trace"].get("memory_commit", {}).get("status"), "committed",
                         (result["assistant_text"], result["trace"].get("memory_patch"),
                          result["trace"].get("answer_guard")))
        for field, expected in {"travelers_total": 3, "days": 5, "origin": "贵阳", "destination": "贵阳"}.items():
            self.assertEqual(state["slots"][field]["value"], expected)
            self.assertEqual(state["slots"][field]["message_id"], sent["message_id"])
        self.assertNotIn(hotel_id, saved_groups())
        self.assertEqual(generated, [[]])
        self.assertEqual(len(requests), 2)
        self.assertEqual(result["trace"]["model"][-1]["context_window"]["context_limit"], 1_048_576)
        self.assertEqual(result["trace"].get("answer_delivery", {}).get("repair_count", 0), 0)
        self.assertTrue(set(hotel["evidence_ids"]).isdisjoint(result["evidence_ids"]))
        self.assertEqual([row["tool"] for row in self.fixtures.business], ["searchHotels", "getHotelDetail"])
        if cite_old_quote:
            self.assertEqual(result["trace"]["answer_guard"], "memory_evidence_conflict")
            self.assertNotIn("240 元", result["assistant_text"])
            self.assertNotIn("没有更新", result["assistant_text"])
        else:
            self.assertEqual(result["assistant_text"], response)


    def finish(self, run_id):
        stream = self.client.get(f"/api/v2/runs/{run_id}/events")
        self.assertIn("run.completed", stream.text)
        return self.client.get(f"/api/v2/runs/{run_id}").json()["result"]
