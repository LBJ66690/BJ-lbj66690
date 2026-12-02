"""Multigoal chat regressions with an isolated DB and injected model and suppliers."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m20"))
from test_chat_p2 import DAY
from test_chat_tourist import TouristPhrasing as _Fixture

# Keep unittest discovery from including the imported fixture's own test cases.
fixture = _Fixture
del _Fixture


class GoalConditions(unittest.TestCase):
    setUp = fixture.setUp
    discover = fixture.discover
    provider = fixture.provider
    ask = fixture.ask
    session_state = fixture.session_state
    model_packet = staticmethod(fixture.model_packet)

    def answer(self, messages, **kwargs):
        evidence = [tool["evidence_id"] for message in messages if message["role"] == "tool"
                    if (tool := json.loads(message["content"])).get("evidence_id")]
        if evidence:
            return self.model_packet(content=json.dumps({
                "kind": "answer", "text": "查到了。", "uncertainties": [], "evidence_ids": evidence}))
        return fixture.answer(self, messages, **kwargs)

    def providers(self):
        return {row["provider"]: row["parameters"] for row in self.turn_calls if "provider" in row}

    def goals(self):
        with self.chat.repo.connection() as db:
            row = db.execute("SELECT state_json FROM conversation_state WHERE conversation_id=?",
                             (self.cid,)).fetchone()
        state = json.loads(row["state_json"])
        return {g["capability_ids"][0]: g for g in state.get("task_state", {}).get("goals", [])}

    def weather_and_hotel(self):
        return self.ask("查一下贵阳明天天气，两大一小在贵阳市区住一晚，找间酒店，一间房。",
                        call=("weather_forecast", {"place": "贵阳", "date": DAY}))

    def test_t04_01(self):
        run = self.weather_and_hotel()
        self.assertEqual(set(self.providers()), {"weather_forecast"}, self.turn_calls)
        self.assertEqual(self.providers()["weather_forecast"]["start_date"], DAY)
        outcome = run["result"]
        self.assertEqual(run["state"], "needs_input")
        self.assertEqual(outcome["result"]["field"], "child_ages")
        self.assertIn("℃", outcome["assistant_text"])
        self.assertEqual(outcome["assistant_text"].count("？"), 1)
        goals = self.goals()
        self.assertEqual(goals["weather.forecast"]["status"], "satisfied")
        self.assertTrue(goals["weather.forecast"]["evidence_ids"])
        self.assertEqual(goals["hotel.search"]["missing_slots"], ["child_ages"])
        print(json.dumps({"weather_parameters": self.providers()["weather_forecast"],
                          "hotel_calls": 0, "reply": outcome["assistant_text"]}, ensure_ascii=False))

    def test_t04_02(self):
        run = self.ask("甲秀楼明天天气如何？到甲秀楼步行怎么走？",
                       call=("weather_forecast", {"place": "甲秀楼", "date": DAY}))
        self.assertEqual(set(self.providers()), {"weather_forecast"}, self.turn_calls)
        self.assertEqual(run["result"]["result"]["field"], "route_origin")
        self.assertIn("℃", run["result"]["assistant_text"])
        self.assertEqual(self.goals()["map.route"]["missing_slots"], ["route_origin"])

    def test_t04_03(self):
        for question, field in [
            ("两大一小，明天在贵阳市区住一晚，一间房，查酒店。", "child_ages"),
            ("我们两个人，查明天上海虹桥站到贵阳北站的高铁二等座多少钱。", "adults"),
        ]:
            with self.subTest(field=field):
                self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
                run = self.ask(question)
                self.assertEqual(run["result"]["result"]["field"], field)
                self.assertEqual(self.providers(), {})

    def test_t04_04(self):
        self.weather_and_hotel()
        first = self.goals()
        result = self.ask("孩子8岁", call=("hotel_search", {"place_id": "guiyang",
                          "check_in": DAY, "nights": 1, "adults": 2, "children": 1,
                          "child_ages": [8], "rooms": 1}))
        params = self.providers()["getHotelDetail"]
        occupancy = params["occupancyParam"]
        self.assertEqual((params["dateParam"]["checkInDate"], occupancy["adultCount"],
                          occupancy["childCount"], occupancy["childAgeDetails"]), (DAY, 2, 1, [8]))
        self.assertNotIn("weather_forecast", self.providers())
        second = self.goals()
        self.assertEqual(second["hotel.search"]["goal_id"], first["hotel.search"]["goal_id"])
        self.assertEqual(second["weather.forecast"]["evidence_ids"], first["weather.forecast"]["evidence_ids"])
        self.assertIn(result["state"], {"completed", "partial"})
        print(json.dumps({"hotel_date": params["dateParam"], "hotel_occupancy": occupancy,
                          "retained_weather_evidence": first["weather.forecast"]["evidence_ids"]},
                         ensure_ascii=False))



class GoalSelection(unittest.TestCase):
    setUp = fixture.setUp
    discover = fixture.discover
    provider = fixture.provider
    ask = fixture.ask
    model_packet = staticmethod(fixture.model_packet)
    providers = GoalConditions.providers
    goals = GoalConditions.goals

    def answer(self, messages, **kwargs):
        tools = set(item["function"]["name"] for item in kwargs.get("tools") or [])
        used = {row["tool_call_id"].removeprefix("case-") for row in messages if row["role"] == "tool"}
        for name, params in self.calls:
            can_call = kwargs.get("tool_choice") != "none"
            if name not in used and can_call and (name in tools or getattr(self, "malicious", False)):
                return self.model_packet(tool_calls=[{"id": "case-" + name, "type": "function",
                                         "function": {"name": name, "arguments": json.dumps(params)}}])
        evidence = [obj["evidence_id"] for row in messages if row["role"] == "tool"
                    if (obj := json.loads(row["content"])).get("evidence_id")]
        return self.model_packet(content=json.dumps({
            "kind": "answer", "text": "查到了。", "uncertainties": [], "evidence_ids": evidence}))

    def weather(self, place="贵阳"):
        return "weather_forecast", {"place": place, "date": DAY}

    def hotel(self):
        return "hotel_search", {"place_id": "guiyang", "check_in": DAY, "nights": 1, "adults": 2, "rooms": 1}

    def test_t04_05(self):
        self.calls = [self.hotel(), self.weather()]
        result = self.ask("明天两位成人在贵阳市区住一晚，一间房，请找酒店并查贵阳天气。")["result"]
        self.assertIn("getHotelDetail", self.providers())
        self.assertIn("weather_forecast", self.providers())
        self.assertIn("℃", result["assistant_text"])
        self.assertIn("喷水池酒店", result["assistant_text"])
        self.assertEqual(len(result["evidence_ids"]), 2)

    def test_t04_06(self):
        from unittest.mock import patch
        from backend.agent.notice_verification import NoticeVerifier
        notice = ("verify_travel_notice", {"subject": "甲秀楼", "claim_type": "opening"})
        async def verify(*args):
            return {"claim": {"status": "confirmed", "evidence_ids": ["policy"], "uncertainties": []},
                    "evidence": [{"source_url": "https://example.org/notice", "excerpt": "开放公告"}]}
        for order in ([notice, self.weather("甲秀楼")], [self.weather("甲秀楼"), notice]):
            with self.subTest(first=order[0][0]), patch.object(NoticeVerifier, "verify", verify), \
                    patch("backend.agent.runtime.safe_reply", return_value="甲秀楼开放公告已找到。"):
                self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]
                self.calls = order
                result = self.ask("明天甲秀楼天气怎么样？也帮我查甲秀楼开放的官方公告。")["result"]
                observed = [row["name"] for row in result["trace"]["tools"] if row["status"] == "PASS"]
                self.assertEqual(observed, [name for name, _ in order])
                self.assertIn("开放公告", result["assistant_text"])
                self.assertIn("℃", result["assistant_text"])

    def test_t04_07(self):
        self.calls = [("get-tickets", {}), self.hotel()]
        self.ask("不用查高铁，只找酒店。明天两位成人在贵阳市区住一晚，一间房。")
        self.assertIn("getHotelDetail", self.providers())
        self.assertNotIn("get-tickets", self.providers())
        self.assertNotIn("get-station-code-by-names", self.providers())

    def test_t04_08(self):
        from backend.tools.registry import MCPRegistryError
        def discover(service):
            if service == "rollinggo":
                raise MCPRegistryError("timeout")
            return fixture.discover(self, service)
        self.chat.registry.discover.side_effect = discover
        self.calls = [self.hotel(), self.weather()]
        run = self.ask("查贵阳明天天气，再查两位成人明天在贵阳市区住一晚的酒店，一间房。")
        self.assertEqual(set(self.providers()), {"weather_forecast"})
        self.assertEqual(run["state"], "partial")
        self.assertIn("℃", run["result"]["assistant_text"])
        self.assertIn("酒店", run["result"]["assistant_text"])
        self.assertEqual(self.goals()["hotel.search"]["status"], "unavailable")

    def test_t04_09(self):
        from backend.tools.capabilities import CapabilityDirectory
        wrong = {"alias": "resolve_evil", "original_name": "arbitrary", "service_id": "osm",
                 "input_schema": {"type": "object"}}
        broken = {"alias": "route", "original_name": "route", "service_id": "osm",
                  "input_schema": {"type": "mystery"}}
        self.assertEqual(CapabilityDirectory([wrong, broken]).entries, {})
        approved = {**broken, "alias": "native_route_v2", "input_schema": {"type": "object"}}
        self.assertEqual(CapabilityDirectory([wrong, approved]).discover(["map.route"]),
                         {"map.route": "native_route_v2"})
        self.calls = [("discover_capabilities", {"capability_ids": ["remote.write"]}),
                      ("register_goals", {"goals": [
                         {"capability_id": "hotel.search", "depends_on": ["weather.forecast"]},
                         {"capability_id": "weather.forecast", "depends_on": ["hotel.search"]}]}),
                      ("resolve_evil", {})]

        rejected = [*self.calls]
        self.calls = [self.weather()]
        def batch(messages, **kwargs):
            if not any(row["role"] == "tool" for row in messages):
                return self.model_packet(tool_calls=[
                    {"id": "case-" + name, "type": "function",
                     "function": {"name": name, "arguments": json.dumps(params)}}
                    for name, params in rejected])
            return GoalSelection.answer(self, messages, **kwargs)
        self.chat.model.turn.side_effect = batch
        result = self.ask("查贵阳明天天气和两位成人在贵阳市区住一晚的酒店，一间房。")["result"]
        attempts = result["trace"]["tools"]
        self.assertEqual({row.get("error") for row in attempts}, {"invalid_call_alias", "capability_not_allowed",
                                                                 "invalid_goal_dependencies", None})
        self.assertEqual(set(self.providers()), {"weather_forecast"})


    def taxi(self):
        return "taxi_points", {"origin": "贵阳北站", "destination": "青岩古镇北门"}

    def taxi_weather(self):
        self.calls = [self.taxi(), self.weather()]
        return self.ask("我从贵阳北站打车去青岩古镇北门，先让我选上下车点，也查一下贵阳明天天气。")

    def new_chat(self):
        self.cid = self.client.post("/api/v2/conversations", json={}).json()["id"]

    def test_t04_10(self):
        run = self.taxi_weather()
        result = run["result"]
        self.assertEqual(run["state"], "needs_input")
        self.assertIn("℃", result["assistant_text"])
        self.assertIn("贵阳市区", result["assistant_text"])
        self.assertIn("甲秀楼附近参考点", result["assistant_text"])
        self.assertEqual(result["result"]["kind"], "candidate_choices")
        self.assertEqual(result["assistant_text"].count("？"), 1)
        self.assertEqual(set(self.providers()), {"get_taxi_service", "weather_forecast"})
        self.assertFalse(self.providers()["get_taxi_service"].get("businessData"))
        expected_id = result["result"]["options"][1]["id"]
        before = self.goals()
        self.assertEqual(before["taxi.quote"]["status"], "needs_input")
        self.assertEqual(before["weather.forecast"]["status"], "satisfied")
        history = self.client.get(f"/api/v2/conversations/{self.cid}/runs").json()
        self.assertEqual(history["items"][0]["result"]["result"]["options"][1]["id"], expected_id)
        selection = self.ask("2")["result"]
        self.assertEqual(selection["result"]["selected_id"], expected_id)
        self.assertEqual(selection["trace"]["tools"][0]["parameters"]["choice_id"], expected_id)
        self.assertNotIn("weather_forecast", self.providers())
        self.assertEqual(self.providers()["get_taxi_service"]["origin"], "贵阳北站西广场")
        self.assertEqual(self.providers()["get_taxi_service"]["destination"], "青岩古镇北门停车场")
        after = self.goals()
        self.assertEqual(after["taxi.quote"]["status"], "satisfied")
        self.assertEqual(after["weather.forecast"], before["weather.forecast"])
        print(json.dumps({"choice_id": expected_id, "origin": self.providers()["get_taxi_service"]["origin"],
                          "destination": self.providers()["get_taxi_service"]["destination"],
                          "first_evidence_ids": result["evidence_ids"], "first_reply": result["assistant_text"],
                          "quote_reply": selection["assistant_text"]}, ensure_ascii=False))

    def test_t04_11(self):
        from datetime import datetime, timedelta, timezone
        original = self.cid
        self.taxi_weather()
        self.new_chat()
        outside = self.ask("第二个")
        self.assertIn("没有等待", outside["result"]["assistant_text"])
        self.assertEqual(self.providers(), {})
        self.cid = original
        bad = self.ask("第3个")
        self.assertIn("共有 2 项", bad["result"]["assistant_text"])
        self.assertEqual(self.providers(), {})
        with self.chat.repo.transaction() as db:
            saved = db.execute("SELECT state_json FROM conversation_state WHERE conversation_id=?",
                               (self.cid,)).fetchone()[0]
            state = json.loads(saved)
            state["waiting_choice"]["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
            db.execute("UPDATE conversation_state SET state_json=? WHERE conversation_id=?",
                       (json.dumps(state), self.cid))
        expired = self.ask("选第二个")
        self.assertIn("已过期", expired["result"]["assistant_text"])
        self.assertEqual(self.providers(), {})

    def test_t04_12(self):
        from unittest.mock import patch
        from backend.agent.notice_verification import NoticeVerifier
        async def verify(*args):
            return {"claim": {"status": "confirmed", "evidence_ids": ["policy"], "uncertainties": []},
                    "evidence": [{"source_url": "https://example.org/notice", "excerpt": "开放公告"}]}

        groups = [
            (["明天两位成人在贵阳市区住一晚，一间房，查酒店和天气。",
              "贵阳明天气温多少？顺便给两位成人在贵阳市区找一间房，住一晚。",
              "给两位成人看看贵阳市区明晚一间房的住宿，也看看贵阳明天会不会下雨。"],
             [self.hotel(), self.weather()], {"hotel.search", "weather.forecast"}, {"℃", "喷水池酒店"}),
            (["甲秀楼明天天气怎样？到甲秀楼步行怎么走？",
              "明天甲秀楼会下雨吗？再帮我看看去甲秀楼的步行路线。",
              "去甲秀楼的步行路线怎么走？也看看明天甲秀楼的预报。"],
             [self.weather("甲秀楼")], {"map.route", "weather.forecast"}, {"℃", "起点"}),
            (["明天甲秀楼天气怎样？也查一下甲秀楼开放的官方公告。",
              "帮我核对甲秀楼开放公告，顺便查甲秀楼明天会不会下雨。",
              "找甲秀楼开门时间的官网通知，再给我看看甲秀楼明天的预报。"],
             [("verify_travel_notice", {"subject": "甲秀楼", "claim_type": "opening"}), self.weather("甲秀楼")],
             {"notice.verify", "weather.forecast"}, {"℃", "开放公告"}),
            (["从贵阳北站打车去青岩古镇北门，让我选上下车点，也查贵阳明天天气。",
              "我想从贵阳北站坐网约车到青岩古镇北门，给我上车点选项，顺便看看贵阳明天气温。",
              "贵阳明天会下雨吗？我从贵阳北站坐出租车到青岩古镇北门，先挑上下车点。"],
             [self.taxi(), self.weather()], {"taxi.quote", "weather.forecast"}, {"℃", "候选点"}),
        ]
        with patch.object(NoticeVerifier, "verify", verify), \
                patch("backend.agent.runtime.safe_reply", return_value="甲秀楼开放公告已找到。"):
            for questions, calls, goals, phrases in groups:
                for question in questions:
                    with self.subTest(question=question):
                        self.new_chat()
                        self.calls = calls
                        text = self.ask(question)["result"]["assistant_text"]
                        self.assertEqual(set(self.goals()), goals)
                        for phrase in phrases:
                            self.assertIn(phrase, text)
