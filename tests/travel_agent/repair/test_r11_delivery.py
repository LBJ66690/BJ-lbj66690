"""R11.2 fact-preserving replies through the authenticated chat message API."""
import json
import unittest

from backend.tools.registry import MCPRegistryError
import test_r04_conditions as cases


DAY = cases.DAY
WEATHER = ("weather_forecast", {"place": "贵阳", "date": DAY})
HOTEL = ("hotel_search", {"place_id": "guiyang", "check_in": DAY, "nights": 2, "adults": 2, "rooms": 1})
FLIGHT = ("search_flights", {"origin": "PVG", "destination": "KWE", "depart_date": DAY, "adults": 2})
HOTEL_REQUEST = "明天两位成人在贵阳市区住两晚一间房，查住宿"
FLIGHT_REQUEST = "查明天上海浦东机场到贵阳龙洞堡机场的航班，两位成人。"


class Delivery(unittest.TestCase):
    setUp = cases.fixture.setUp
    discover = cases.fixture.discover
    default_provider = cases.fixture.provider
    ask = cases.fixture.ask
    session_state = cases.fixture.session_state
    model_packet = staticmethod(cases.fixture.model_packet)

    def provider(self, name, args):
        if self._testMethodName == "test_t11_06_hotel_alternatives_do_not_add_up":
            if name == "searchHotels":
                return {"success": True, "hotelInformationList": [
                    {"hotelId": i, "name": label, "address": "贵阳市云岩区中华中路"}
                    for i, label in [(11, "钟楼酒店"), (12, "喷水池酒店")]]}
            if name == "getHotelDetail":
                price = {11: 520, 12: 700}[args["hotelId"]]
                return {"success": True, "hotelId": args["hotelId"], "roomRatePlans": [{
                    "roomName": "大床房", "averagePrice": price / 2, "totalPrice": price, "currency": "CNY"}]}
        return self.default_provider(name, args)

    def answer(self, messages, **kwargs):
        tool_rows = [row for row in messages if row["role"] == "tool"]
        names = {row["function"]["name"] for row in kwargs.get("tools") or []}
        if len(tool_rows) < len(self.calls) and kwargs.get("tool_choice") != "none":
            name, arguments = self.calls[len(tool_rows)]
            if name in names:
                return self.model_packet(tool_calls=[{
                    "id": f"r11-delivery-{len(tool_rows)}", "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
                }])
        references = [data["evidence_id"] for row in tool_rows
                      if (data := json.loads(row["content"])).get("evidence_id")]
        return self.model_packet(content=json.dumps({
            "kind": "answer", "text": self.final_text, "uncertainties": [], "evidence_ids": references,
        }, ensure_ascii=False))

    def turn(self, question, calls, text):
        self.calls, self.final_text = calls, text
        return self.ask(question)["result"]

    def test_t11_05_bad_hotel_total_keeps_weather_and_fact_gap(self):
        result = self.turn(HOTEL_REQUEST + "总价，再查明天贵阳天气。", [HOTEL, WEATHER], "住宿总价是 480 元。")
        self.assertEqual(result["state"], "partial")
        self.assertIn("喷水池酒店", result["assistant_text"])
        self.assertIn("8.1–16.3 ℃", result["assistant_text"])
        self.assertEqual(result["assistant_text"].count("入住总价待核实"), 1)
        self.assertNotIn("480", result["assistant_text"])
        self.assertEqual(set(result["evidence_ids"]),
                         {row["observation_evidence_id"] for row in result["trace"]["tools"] if row.get("name") in
                          {"hotel_search", "weather_forecast"} and row.get("status") == "PASS"})

    def test_t11_06_hotel_alternatives_do_not_add_up(self):
        self.turn(HOTEL_REQUEST + "，列两家备选。", [HOTEL], "查到了两家住宿。")
        result = self.turn("费用合计是多少？", [("cost_summary", {})], "两家住宿费用合计 1220 元。")
        row = next(row for row in result["trace"]["tools"] if row.get("name") == "cost_summary")
        self.assertEqual(row["status"], "PASS")
        data = row["observed"]
        self.assertEqual({item["amount_fen"] for item in data["items"]}, {52000, 70000})
        self.assertIsNone(data["total_fen"])
        self.assertEqual(data["known_lower_fen"], 0)
        self.assertIn("住宿候选待选", result["assistant_text"])
        self.assertNotIn("1220", result["assistant_text"])

        chosen = self.turn("就选喷水池酒店，费用合计是多少？", [("cost_summary", {})], "费用合计 1220 元。")
        amounts = next(row["observed"] for row in chosen["trace"]["tools"] if row.get("name") == "cost_summary")
        self.assertEqual(amounts["total_fen"], 70000)
        self.assertEqual([item["amount_fen"] for item in amounts["alternative_items"]], [52000])
        self.assertNotIn("1220", chosen["assistant_text"])

    def test_t11_06_missing_ticket_price_is_not_free(self):
        # The existing policy snapshot has a bounded validity period.
        fare = ("family_fare", {"park_id": "huangguoshu", "date": "2027-02-01", "adults": 1})
        result = self.turn("一位成人 2027-02-01 去黄果树，帮我查门票多少钱。", [fare], "黄果树门票免费。")
        self.assertNotIn("门票免费", result["assistant_text"])
        self.assertNotIn("成人门票 1 人 0 元", result["assistant_text"])
        self.assertIn("待核实", result["assistant_text"])

    def test_t11_06_free_child_does_not_make_family_tickets_free(self):
        fare = ("family_fare", {"park_id": "huangguoshu", "date": DAY, "adults": 2, "child_ages": [4]})
        result = self.turn("两位成人带一个四岁孩子，明天去黄果树，查门票和观光车多少钱。", [fare],
                           "黄果树门票全家免费。")
        self.assertNotIn("全家免费", result["assistant_text"])
        self.assertRegex(result["assistant_text"], r"成人门票 2 人 [1-9]\d* 元")
        self.assertIn("儿童门票 1 人 免费", result["assistant_text"])
        self.assertIn("观光车", result["assistant_text"])

    def test_t11_07_base_fare_does_not_confirm_included_tax(self):
        result = self.turn(FLIGHT_REQUEST, [FLIGHT], "CA1234 的含税总价为 840 元，每张机票都含税。")
        self.assertNotIn("840", result["assistant_text"])
        self.assertIn("单人裸票 420 元", result["assistant_text"])
        self.assertRegex(result["assistant_text"], r"税费(?:未知|待核实|未计)")
        self.assertIn("CA1234", result["assistant_text"])

    def test_t11_08_driving_estimate_never_becomes_bus_time(self):
        question = "从贵阳北站到甲秀楼怎么走？我想坐公交，车上要多久？"
        route = ("route", {"origin": "贵阳北站", "destination": "甲秀楼", "mode": "car"})
        result = self.turn(question, [route], "OpenStreetMap 显示公交耗时 10 分钟；其余接驳待核实。")
        rows = [row for row in result["trace"]["tools"] if row.get("name") == "route"]
        self.assertEqual([row["observed"]["mode"] for row in rows if row.get("status") == "PASS"], ["car"])
        self.assertNotIn("公交耗时 10 分钟", result["assistant_text"])
        self.assertIn("驾车估时约 10 分钟", result["assistant_text"])
        self.assertIn("待核实", result["assistant_text"])

    def test_t11_09_recovered_error_does_not_erase_flight(self):
        bad = (FLIGHT[0], {**FLIGHT[1], "depart_date": "明天"})
        result = self.turn(FLIGHT_REQUEST, [bad, FLIGHT], "本轮查询未完成。")
        self.assertEqual(result["state"], "completed")
        self.assertEqual([row["code"] for row in result["trace"]["error_history"]], ["unverified_target_date"])
        self.assertTrue(result["trace"]["error_history"][0]["recovered_by_tool_call_id"])
        self.assertEqual(result["trace"]["unresolved_errors"], [])
        self.assertIn("CA1234", result["assistant_text"])
        self.assertNotIn("本轮查询未完成", result["assistant_text"])


if __name__ == "__main__":
    unittest.main()
