"""Tourist phrasing regressions through the authenticated chat entrypoint."""
import asyncio
import json
import unittest

import test_chat_p2 as fixture


class TouristPhrasing(unittest.TestCase):
    ask = fixture.SecondBatch.ask
    session_state = fixture.SecondBatch.session_state
    model_packet = staticmethod(fixture.SecondBatch.model_packet)

    def setUp(self):
        fixture.SecondBatch.setUp(self)
        self.chat.limits["open-meteo"] = asyncio.Semaphore(1)

    def discover(self, service):
        if service == "open-meteo":
            return [dict(alias="weather_forecast", original_name="weather_forecast", service_id=service,
                         description="weather", input_schema={"type": "object"})]
        return fixture.SecondBatch.discover(self, service)

    def provider(self, name, args):
        if name == "weather_forecast":
            self.observed.append({"provider": name, "parameters": args})
            data = json.loads((fixture.FIXTURES / "fixtures/m07/transport.json").read_text(encoding="utf-8"))["weather"]
            data["daily"]["time"] = [fixture.DAY]
            return data
        if name == "searchHotels":
            self.observed.append({"provider": name, "parameters": args})
            return {"success": True, "hotelInformationList": [
                {"hotelId": 14, "name": "清镇职教城店", "address": "清镇市云岭中路"},
                {"hotelId": 12, "name": "喷水池酒店", "address": "贵阳市云岩区中华中路"},
            ]}
        return fixture.SecondBatch.provider(self, name, args)

    def answer(self, messages, **kwargs):
        self.prompt = messages[0]["content"]
        if "挑选候选景点" in self.prompt:
            return self.model_packet(content=json.dumps({"plans": [["jiaxiulou"], ["qingyan"]]}))
        if self._testMethodName == "test_flight" and any(m["role"] == "tool" for m in messages):
            return self.model_packet(content=json.dumps(dict(kind="answer", text="单人420元，两位成人合计840元。",
                                                            uncertainties=[], evidence_ids=[])))
        return fixture.SecondBatch.answer(self, messages, **kwargs)

    def test_walk(self):
        fixture.SecondBatch.walk(self, "我刚到贵阳北站，走到甲秀楼大概要多久？", "guiyang-north", "jiaxiu-entry")

    def test_flight(self):
        run = self.ask("明天上海浦东飞贵阳，两位成人，直飞经济舱多少钱？", call=("search_flights", {
            "origin": "上海浦东", "destination": "KWE", "depart_date": fixture.DAY, "adults": 2}))
        self.assertEqual([row["parameters"]["origin"] for row in self.turn_calls if row.get("provider") == "search_flights"], ["PVG"])
        self.assertNotIn("840", run["result"]["assistant_text"])
        self.assertIn("单人裸票", run["result"]["assistant_text"])

    def test_hotel(self):
        run = self.ask("明天在贵阳市区住一晚，两位成人一间房，有哪些酒店，多少钱？", call=("hotel_search", {
            "place_id": "guiyang", "check_in": fixture.DAY, "nights": 1, "adults": 2, "rooms": 1}))
        self.assertEqual([row["parameters"]["hotelId"] for row in self.turn_calls if row.get("provider") == "getHotelDetail"], [12])
        self.assertIn("喷水池", run["result"]["assistant_text"])

    def test_weather(self):
        run = self.ask("明天贵阳会下雨吗？去甲秀楼要带伞吗？",
                 call=("weather_forecast", {"place": "贵阳甲秀楼", "date": fixture.DAY}))
        calls = [row["parameters"] for row in self.turn_calls if row.get("provider") == "weather_forecast"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["start_date"], fixture.DAY)
        self.assertEqual(run["result"]["trace"]["tools"][0]["status"], "PASS")
        trace = run["result"]["trace"]
        self.assertEqual(trace["skill_reads"], [])
        self.assertEqual(trace["skill_ids"], [])
        self.assertIn(trace["tools"][0]["id"], trace["model"][-1]["readback_ids"])
        self.assertIn("8.1–16.3 ℃", run["result"]["assistant_text"])
        self.assertIn("70%", run["result"]["assistant_text"])
        self.assertIn(trace["tools"][0]["observation_evidence_id"], run["result"]["evidence_ids"])

    def test_plan(self):
        run = self.ask(f"{fixture.DAY}开始，在贵阳玩两天，我们两个人，必去甲秀楼，全团预算1500元，安排一下行程。")
        self.assertEqual(run["result"]["result"]["kind"], "itinerary")
        self.assertNotIn("请补充出发日期与时间", str(run["result"]))
        self.assertIn("人数构成", run["result"]["assistant_text"])

