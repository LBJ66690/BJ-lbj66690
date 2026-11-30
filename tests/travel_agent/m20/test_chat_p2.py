"""Second-batch regressions through the authenticated chat message endpoint."""
import copy
import json
import os
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import test_chat_p1
from backend.agent.knowledge import KnowledgeBase, PLACE_NAME
from travel_candidate_context import ToolContextStore
from backend.agent.planning import TripPlanner
from travel_catalog import public_catalog
from travel_transport_skills import route_waypoints

FIXTURES = Path(__file__).parents[1]
DAY = next(iter(test_chat_p1.question_dates("明天")))
FORM = {"destination": "贵阳", "start_date": DAY, "days": 2, "adults": 2,
        "children": 0, "budget_yuan": 2400, "budget_scope": "group",
        "must_visit": "甲秀楼", "pace": "慢节奏"}


class SecondBatch(unittest.TestCase):
    def setUp(self):
        test_chat_p1.TouristChat.setUp(self)
        self.chat.registry.call.side_effect = self.provider
        self.enterContext(patch("backend.agent.quotes.setting", return_value=None))
        self.enterContext(patch("backend.agent.planning_logistics.setting", return_value=None))
        self.observed = []
        original = TripPlanner.draft

        async def capture(planner, token, owner, text, prior, form, trace, effort):
            self.observed.append({"planner_form": copy.deepcopy(form)})
            return await original(planner, token, owner, text, prior, form, trace, effort)

        self.enterContext(patch.object(TripPlanner, "draft", capture))
        import asyncio
        self.chat.limits.update({name: asyncio.Semaphore(1) for name in ("osm", "amap-taxi")})

    def discover(self, service):
        names = {"osm": ["route"], "amap-taxi": ["get_taxi_service"]}
        if service not in names:
            return test_chat_p1.TouristChat.discover(self, service)
        return [dict(alias=n, original_name=n, service_id=service, description=n,
                     input_schema={"type": "object"}) for n in names[service]]

    def provider(self, name, args):
        self.observed.append({"provider": name, "parameters":copy.deepcopy(args)})
        if name == "search_flights":
            return {"source": "variflight", "depart_date": DAY, "price_scope": "per_traveler_base_fare",
                    "origin": args["origin"], "destination": args["destination"], "currency": "CNY",
                    "flights": [{"price": 420, "flight_numbers": ["CA1234"], "legs": [{
                        "flight_number": "CA1234", "origin": args["origin"], "destination": args["destination"],
                        "depart_local": DAY + "T09:00", "arrive_local": DAY + "T12:00"}]}]}
        if name == "route":
            return {"profile": args["profile"], "distance_m": 800, "duration_s": 600}
        if name == "get-station-code-by-names":
            return {"上海虹桥": {"station_code": "AOH"}, "贵阳北": {"station_code": "KQW"}}
        if name == "get-tickets":
            if self._testMethodName == "test_rail_empty":
                return {"result": []}
            train = json.loads((FIXTURES / "fixtures/m07/transport.json").read_text(encoding="utf-8"))["trains"][1]
            train.update(start_train_code="G1321", from_station="上海虹桥", to_station="贵阳北",
                         start_date=DAY, arrive_date=DAY, start_time="06:07", arrive_time="15:29",
                         from_station_telecode="AOH", to_station_telecode="KQW")
            return [train]
        if name == "searchHotels":
            return {"success": True, "hotelInformationList": [{"hotelId": 12, "name": "测试酒店",
                    "price": {"hasPrice": True, "lowestPrice": 240, "currency": "CNY"}}]}
        if name == "getHotelDetail":
            return {"success": True, "hotelId": 12, "roomRatePlans": [{"roomName": "大床房",
                    "averagePrice": 240, "totalPrice": None, "currency": "CNY", "cancelPolicy": "免费取消"}]}
        if name == "get_taxi_service":
            if args["businessData"]:
                return {"entities": [{"cardScene": "amap_car_plan", "modelInput": {
                    "transportTypeInfoList": [{"transportTypeName": "经济", "minPrice": "50", "maxPrice": "80"}]}}]}
            return {"entities": [{"cardScene": "amap_car_point", "cardSubScene": "start_point",
                    "businessData": "fixture-token", "modelInput": {"points": [
                        {"name": "贵阳北站东广场"}, {"name": "贵阳北站西广场"}]}}]}
        return {}

    def answer(self, messages, **kwargs):
        names = [item["function"]["name"] for item in kwargs.get("tools") or []]
        self.names = names
        self.observed.append({"model_tools": names, "tool_choice": kwargs.get("tool_choice")})
        if self._testMethodName.startswith("test_form"):
            form = next(row["planner_form"] for row in reversed(self.observed) if "planner_form" in row) or {}
            fields = {"plans": [["jiaxiulou"], ["qingyan"], ["qianling-park"]][:form.get("days", 2)]}
            return self.model_packet(content=json.dumps(fields))
        call = getattr(self, "next_call", None)
        if call and call[0] in names and not any(row["role"] == "tool" for row in messages):
            return self.model_packet(tool_calls=[{"id": "fixture", "type": "function",
                                     "function": {"name": call[0], "arguments": json.dumps(call[1])}}])
        if self._testMethodName == "test_place_choice" and any(row["role"] == "tool" for row in messages):
            return self.model_packet(content=json.dumps({"kind": "clarification", "text": "你要选哪一个？",
                                     "uncertainties": [], "evidence_ids": []}))
        return self.model_packet(content=json.dumps({"kind": "answer", "text": "已查看本次查询。",
                                 "uncertainties": [], "evidence_ids": []}))

    @staticmethod
    def model_packet(**message):
        return 200, {"choices": [{"message": message,
                                  "finish_reason": "tool_calls" if "tool_calls" in message else "stop"}]}

    def ask(self, question, *, call=None, request_id=None, **extra):
        self.next_call = call
        start = len(self.observed)
        response = self.client.post(f"/api/v2/conversations/{self.cid}/messages", json={
            "text": question, "client_request_id": request_id or uuid4().hex, **extra})
        self.assertEqual(response.status_code, 202, response.text)
        run_id = response.json()["run_id"]
        for _ in range(400):
            run = self.client.get("/api/v2/runs/" + run_id).json()
            if run["state"] != "running":
                break
            time.sleep(.01)
        else:
            self.fail("run did not terminate")
        self.turn_calls = self.observed[start:]
        if path := os.environ.get("TRAVEL_P2_EVIDENCE"):
            with open(path, "a", encoding="utf-8") as stream:
                print(json.dumps({"case": self._testMethodName, "question": question, "request": extra,
                                  "inputs": self.turn_calls, "state": self.session_state(),
                                  "run": run}, ensure_ascii=False), file=stream)
        return run

    def session_state(self):
        return self.client.get(f"/api/v2/conversations/{self.cid}/state").json()

    def new_conversation(self):
        self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]

    def walk(self, question, first, last):
        first_point, last_point = [public_catalog().get(key) for key in (first, last)]
        run = self.ask(question, call=("route", {"origin": first_point.label,
                       "destination": last_point.label, "mode": "walk"}))
        expected = {"profile": "foot", "waypoints": route_waypoints(first_point, last_point, "osm")}
        self.assertIn({"provider": "route", "parameters": expected}, self.turn_calls, run["result"])

    def test_route_forward(self):
        self.walk("贵阳北站到甲秀楼怎么走，步行要多久？", "guiyang-north", "jiaxiu-entry")

    def test_route_reordered(self):
        self.walk("去甲秀楼，从贵阳北站出发，步行要多久？", "guiyang-north", "jiaxiu-entry")

    def test_route_reverse(self):
        self.walk("甲秀楼到贵阳北站，步行要多久？", "jiaxiu-entry", "guiyang-north")

    def test_route_missing_then_change(self):
        first = self.ask("到甲秀楼步行怎么走？")
        second = self.ask("贵阳北站", call=("route", {"origin": "贵阳北站", "destination": "甲秀楼", "mode": "walk"}))
        north = list(self.turn_calls)
        third = self.ask("改从贵阳东站出发", call=("route", {"origin": "贵阳东站", "destination": "甲秀楼", "mode": "walk"}))
        self.assertEqual(first["state"], "needs_input", first)
        self.assertEqual(first["result"]["result"]["field"], "route_origin")
        for actual, key, run in ((north, "guiyang-north", second), (self.turn_calls, "guiyang-east", third)):
            catalog = public_catalog()
            args = {"profile": "foot", "waypoints": route_waypoints(catalog.get(key), catalog.get("jiaxiu-entry"), "osm")}
            self.assertIn({"provider": "route", "parameters": args}, actual, run)

    def test_route_exact_unmapped_entrance(self):
        run = self.ask("荔波站到小七孔东门步行怎么走？",
                       call=("route", {"origin": "荔波站", "destination": "小七孔", "mode": "walk"}))
        self.assertFalse(any("provider" in row for row in self.turn_calls))
        self.assertIn("东门", run["result"]["assistant_text"])

    def test_rail_party(self):
        args = {"origin": "上海虹桥站", "destination": "贵阳北站", "date": DAY}
        first = self.ask("我们两个人，查明天上海虹桥站到贵阳北站的高铁二等座多少钱。", call=("get-tickets", args))
        first_calls = list(self.turn_calls)
        second = self.ask("都是成人", call=("get-tickets", args))
        self.assertEqual(first["state"], "needs_input", first)
        self.assertFalse(first_calls)
        tickets = next(row["parameters"] for row in self.turn_calls if row.get("provider") == "get-tickets")
        self.assertEqual((tickets["fromStation"], tickets["toStation"], tickets["date"]), ("AOH", "KQW", DAY))
        self.assertEqual(second["result"]["trace"]["tools"][0]["observed"]["trains"][0]["reference_fen"], 9900)
        self.assertIn("99", second["result"]["assistant_text"])
        self.assertIn("49.5", second["result"]["assistant_text"])

    def test_flight_preserves_airports_and_party(self):
        run = self.ask("两位成人查明天上海浦东机场到贵阳龙洞堡机场的机票多少钱？", call=("search_flights", {
            "origin": "PVG", "destination": "KWE", "depart_date": DAY, "adults": 1}))
        args = next(row["parameters"] for row in self.turn_calls if row.get("provider") == "search_flights")
        self.assertEqual((args["origin"], args["destination"], args["depart_date"], args["adults"]),
                         ("PVG", "KWE", DAY, 2))
        tool = run["result"]["trace"]["tools"][0]
        self.assertEqual(tool["observed"]["price_scope"], "per_traveler_base_fare")

    def test_hotel_party(self):
        args = {"place_id": "guiyang", "check_in": DAY, "nights": 1, "adults": 2, "rooms": 1}
        first_run = self.ask("两大一小，孩子8岁，查明天贵阳市区住一晚的酒店，一间房。",
                             call=("hotel_search", args))
        first = [row["parameters"] for row in self.turn_calls if row.get("provider") == "getHotelDetail"]
        second_run = self.ask("改成三位成人，孩子不去了，其他不变。", call=("hotel_search", args))
        second = [row["parameters"] for row in self.turn_calls if row.get("provider") == "getHotelDetail"]
        def occupancy(row):
            party, date_params = row["occupancyParam"], row["dateParam"]
            return (party["adultCount"], party.get("childCount", 0), party.get("childAgeDetails", []),
                    party["roomCount"], date_params["checkInDate"], date_params["checkOutDate"])
        self.assertEqual([occupancy(row) for row in first + second],
                         [(2, 1, [8], 1, DAY, (date.fromisoformat(DAY)+timedelta(days=1)).isoformat()),
                          (3, 0, [], 1, DAY, (date.fromisoformat(DAY)+timedelta(days=1)).isoformat())])
        slots = self.session_state()["slots"]
        self.assertEqual([slots[field]["value"] for field in ("travelers_total", "adults", "children", "child_ages")],
                         [3, 3, 0, []])
        self.assertIn("8 岁", first_run["result"]["assistant_text"])
        self.assertIn("3 位成人", second_run["result"]["assistant_text"])

    def test_fare_inherits_family_party(self):
        hotel = {"place_id": "guiyang", "check_in": DAY, "nights": 1, "adults": 2, "rooms": 1}
        self.ask("两大一小，孩子8岁，查明天贵阳市区住一晚的酒店，一间房。", call=("hotel_search", hotel))
        run = self.ask("查明天黄果树门票和观光车多少钱？", call=("family_fare", {
            "park_id": "huangguoshu", "date": DAY, "adults": 1, "child_ages": []}))
        observed = run["result"]["trace"]["tools"][0]["observed"]
        lines = {item["item_id"]: item for item in observed["lines"]}
        self.assertEqual((lines["adults"]["quantity"], lines["child-1"]["quantity"],
                          lines["shuttle"]["quantity"]), (2, 1, 3))
        self.assertIn("8 岁", observed["conditions"][0])

    def test_form_unverified_arrival_and_fare_units(self):
        def select(messages, **kwargs):
            return self.model_packet(content=json.dumps({"plans": [["huangguoshu"], ["jiaxiulou"]]}))
        self.chat.model.turn.side_effect = select
        fields = {**FORM, "destination": "安顺、贵阳", "must_visit":"黄果树", "children":1, "child_ages":[4]}
        run = self.ask("按我刚填的条件安排行程。", form_patch={"form_version":0,"changes":fields})
        result = run["result"]["result"]["timeline"]["result"]
        first = result["days"][0]["stops"][0]
        self.assertIsNone(first["incoming_leg"]["travel_min"])
        with self.subTest("到达估时与建议分开"):
            self.assertIsNone(first["arrival_local"])
            self.assertEqual(first["suggested_start_local"][11:16], "10:00")
        with self.subTest("票价保留数量及免费依据"):
            items = {r["item_id"].split("stop-1-")[-1]:r for r in first["cost"]["items"]}
            self.assertEqual((items["adults"]["unit"], items["adults"]["quantity"]), ("person",2))
            self.assertEqual(items["child-1"]["subtotal_fen"],0)
            self.assertTrue(items["child-1"]["eligibility"]["policy_evidence_id"])
            self.assertIsNone(result["budget"]["total_fen"])

        draft_id = run["result"]["result"]["draft_id"]
        edited = self.client.post(f"/api/v2/drafts/{draft_id}/edit",
                                  json={"stop_id":first["stop_id"], "arrival":"11:00", "departure":"12:30"})
        self.assertEqual(edited.status_code, 200, edited.text)
        revised = edited.json()["timeline"]["result"]["days"][0]["stops"][0]
        self.assertIsNone(revised["arrival_local"])
        self.assertEqual(revised["suggested_start_local"][11:16], "11:00")

    def test_form_last_day_preserves_duration(self):
        run = self.ask(f"4位成人，{DAY}开始在贵阳玩三天两晚，必去甲秀楼，最后一天18:00前必须到贵阳北站，帮我规划行程。")
        result = run["result"]["result"]
        self.assertEqual(len(result["timeline"]["result"]["days"]), 3)
        last = (date.fromisoformat(DAY) + timedelta(days=2)).isoformat()
        self.assertEqual(result["return_deadline"], last + "T18:00:00+08:00")
        self.assertIn("无法确认能按时到站", run["result"]["assistant_text"])

    def test_form_and_override(self):
        run = self.ask("按我刚填的条件安排行程。", form_patch={"form_version": 0, "changes": FORM})
        first = list(self.turn_calls)
        second = self.ask("改成三天，预算和人数都不变。", form_patch={"form_version": 0, "changes": {"budget_yuan": 1}})
        self.assertEqual(self.session_state()["slots"]["budget_yuan"]["value"], 2400)
        for result, inputs, days in ((run, first, 2), (second, self.turn_calls, 3)):
            form = next(row["planner_form"] for row in inputs if "planner_form" in row)
            self.assertTrue(form)
            self.assertEqual({k: form[k] for k in ("destination", "start_date", "adults", "days", "budget_fen", "budget_scope",
                                                  "must_visit", "pace")},
                             {"destination": "贵阳", "start_date": DAY, "adults": 2, "days": days,
                              "budget_fen": 240000, "budget_scope": "group", "must_visit": "甲秀楼", "pace": "慢节奏"})
            result = result["result"]["result"]
            draft = self.client.get("/api/v2/drafts/" + result["draft_id"]).json()
            self.assertEqual(draft["fields"]["group_cap_fen"], 240000)
            self.assertEqual(len(result["timeline"]["result"]["days"]), days)
            self.assertIsNone(result["timeline"]["result"]["budget"]["total_fen"])

    def test_form_same_turn_and_total_only(self):
        changes = {key: value for key, value in FORM.items() if key not in {"adults", "children"}}
        changes.update(travelers_total=2, return_constraint="最后一天18:00前必须到贵阳北站")
        run = self.ask("按填好的条件安排行程，改成三天。", form_patch={"form_version": 0, "changes": changes})
        result = run["result"]["result"]
        draft = self.client.get("/api/v2/drafts/" + result["draft_id"]).json()
        self.assertEqual(result["timeline"]["result"]["party"], {"travelers_total": 2})
        self.assertEqual(draft["fields"]["group_cap_fen"], 240000)
        self.assertEqual(draft["fields"]["days"], 3)
        self.assertNotIn("adults", draft["fields"])
        self.assertEqual(draft["fields"]["return_constraint"], changes["return_constraint"])
        last_day = (date.fromisoformat(DAY) + timedelta(days=2)).isoformat()
        self.assertEqual(result["return_deadline"], last_day + "T18:00:00+08:00")
        self.assertIn("2位同行者", run["result"]["assistant_text"])
        self.assertFalse(any(row.get("provider") == "getHotelDetail" for row in self.turn_calls))

    def test_form_p1_four_adults(self):
        run = self.ask(f"目的地是贵阳，{DAY}开始，规划两天行程，四位成人。")
        self.assertIn("4位成人", run["result"]["assistant_text"])
        self.assertEqual(run["result"]["result"]["timeline"]["result"]["party"]["adults"], 4)

    def test_rail_empty(self):
        run = self.ask("两位成人查明天上海虹桥站到贵阳北站的高铁二等座票价。",
                       call=("get-tickets", {"origin": "上海虹桥站", "destination": "贵阳北站", "date": DAY}))
        self.assertEqual(run["state"], "partial", run)
        self.assertIn("未查到可用的车次或二等座报价", run["result"]["assistant_text"])
        self.assertTrue(any(row.get("provider") == "get-tickets" for row in self.turn_calls))

    def test_taxi_choice(self):
        for selection in ("2", "第2个", "第二个", "选第二个"):
            with self.subTest(selection=selection):
                self.new_conversation()
                initial = self.ask("我从贵阳北站打车去青岩古镇北门，先让我选上下车点。",
                                   call=("taxi_points", {"origin": "贵阳北站", "destination": "青岩古镇北门"}))
                history = self.client.get(f"/api/v2/conversations/{self.cid}/runs").json()
                request_id = uuid4().hex
                selected = self.ask(selection, request_id=request_id)
                calls = list(self.turn_calls)
                replay = self.ask(selection, request_id=request_id)
                self.assertEqual(replay["run_id"], selected["run_id"])
                duplicate = list(self.turn_calls)
                self.ask(selection)
                self.assertEqual(initial["state"], "needs_input", initial)
                options = history["items"][0]["result"]["result"]["options"]
                self.assertEqual(selected["result"]["trace"]["tools"][0]["parameters"]["choice_id"], options[1]["id"])
                actual = next(row["parameters"] for row in calls if row.get("provider") == "get_taxi_service")
                self.assertEqual((actual["origin"], actual["destination"]),
                                 ("贵阳北站西广场", "青岩古镇北门停车场"))
                self.assertIn("整车", selected["result"]["assistant_text"])
                self.assertFalse(duplicate or self.turn_calls)

    def test_choice_is_scoped_expiring_and_persistent(self):
        question = "我从贵阳北站打车去青岩古镇北门，先让我选上下车点。"
        tool = ("taxi_points", {"origin": "贵阳北站", "destination": "青岩古镇北门"})
        initial = self.ask(question, call=tool)
        original = self.cid
        self.new_conversation()
        self.assertEqual(self.ask("2")["state"], "needs_input")
        self.assertFalse(self.turn_calls)
        self.cid = original
        self.assertEqual(self.ask("第3个")["state"], "needs_input")
        self.assertFalse(self.turn_calls)
        self.chat.candidate_store = ToolContextStore(lambda: datetime.now(timezone.utc), self.chat.repo)
        result = self.ask("2")
        expected = initial["result"]["result"]["options"][1]["id"]
        self.assertEqual(result["result"]["result"]["selected_id"], expected)
        self.assertEqual(self.session_state()["waiting_choice"]["status"], "consumed")

        self.new_conversation()
        initial = self.ask(question, call=tool)
        snapshot = self.session_state()
        snapshot.pop("version")
        snapshot["waiting_choice"]["expires_at"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        with self.chat.repo.transaction() as db:
            db.execute("UPDATE conversation_state SET state_json=? WHERE conversation_id=?",
                       (json.dumps(snapshot), self.cid))
        result = self.ask("选第二个")
        self.assertIn("已过期", result["result"]["assistant_text"])
        self.assertFalse(self.turn_calls)
        self.assertEqual(self.session_state()["waiting_choice"]["status"], "expired")

    def test_bare_number_is_not_global(self):
        run = self.ask("2")
        self.assertEqual(run["state"], "needs_input", run)
        self.assertFalse(self.turn_calls)

    def test_adult_number(self):
        args = {"place_id": "guiyang", "check_in": DAY, "nights": 1, "adults": 1, "rooms": 1}
        first = self.ask("我们两个人，查明天贵阳市区一间酒店住一晚。", call=("hotel_search", args))
        run = self.ask("2", call=("hotel_search", args))
        self.assertEqual(first["state"], "needs_input", first)
        self.assertTrue(any(row.get("provider") == "getHotelDetail" and row["parameters"]["occupancyParam"]["adultCount"] == 2
                            for row in self.turn_calls), run)
        self.assertFalse(any(row.get("provider") == "get_taxi_service" for row in self.turn_calls))

    def test_place_choice(self):
        knowledge = KnowledgeBase.__new__(KnowledgeBase)
        from travel_catalog import Catalog
        knowledge.catalog = Catalog([
            {"id": "one", "kind": "poi", "label": "贵阳山门", "aliases": ["山门"]},
            {"id": "two", "kind": "poi", "label": "安顺山门", "aliases": ["山门"]},
        ])
        self.chat.knowledge = knowledge
        first = self.ask("帮我定位山门是哪个景点", call=(PLACE_NAME, {"query": "山门"}))
        run = self.ask("第二个")
        self.assertEqual(first["state"], "needs_input", first)
        self.assertEqual(run["result"]["result"]["place"]["id"], "two", run)
        self.assertFalse(self.turn_calls)
