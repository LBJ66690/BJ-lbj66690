import unittest
from datetime import datetime

from backend.agent.planning import PlanInput, TripPlanner, plan_intent, requirements, visitor_text
from backend.agent.planning_logistics import DailyLogistics
from travel_state import BEIJING


class PlanningContracts(unittest.TestCase):
    def setUp(self):
        self.planner = TripPlanner(None, None)

    def test_routes_natural_planning_but_not_simple_weather(self):
        self.assertTrue(plan_intent("2026-12-04起七天，四个成人，贵阳和安顺选顺路的"))
        self.assertTrue(plan_intent("我想12天玩遍贵州，直接给行程"))
        self.assertFalse(plan_intent("明天贵阳天气怎么样"))

    def test_no_budget_is_allowed_for_preview_and_party_has_limit(self):
        now = datetime(2026, 11, 30, tzinfo=BEIJING)
        form = {"destination": "贵阳", "start_date": "2026-12-04", "days": 5, "adults": 2, "children": 1}
        self.assertEqual(requirements(form, now), form)
        with self.assertRaises(PlanInput):
            requirements({**form, "children": 5}, now)

    def test_normalizes_known_model_shapes_without_accepting_unknown_ids(self):
        values = {"days": 1}
        row = {"plans": [{"spot_id": "jiaxiulou"}, {"spot_id": "qingyan"}]}
        self.assertEqual(self.planner.validate_selection(row, self.planner.points, values, ""),
                         [["jiaxiulou", "qingyan"]])
        values = {"days": 3}
        row = {"plans": ["jiaxiulou", "huangguoshu", "qingyan"]}
        self.assertEqual(self.planner.validate_selection(row, self.planner.points, values, ""),
                         [["jiaxiulou"], ["huangguoshu"], ["qingyan"]])
        with self.assertRaises(PlanInput):
            self.planner.validate_selection({"plans": [["invented-entrance"]]}, self.planner.points,
                                            {"days": 1}, "")

    def test_plan_selection_keeps_order_and_reports_unsupported_stops(self):
        candidates = self.planner.points
        values = {"days": 1, "must_visit": "甲秀楼"}
        self.assertEqual(self.planner.validate_selection(
            {"plans": [["qingyan", "jiaxiulou"]]}, candidates, values, "甲秀楼必去"),
            [["qingyan", "jiaxiulou"]])
        for plans, days, label in (
            ([["qingyan", "jiaxiulou", "qianling-park"]], 1, "3"),
            ([["qingyan", "huangguoshu"]], 1, "黄果树"),
            ([["qingyan"], ["qingyan"]], 2, "青岩"),
            ([["qingyan"], []], 2, "第 2 天"),
            ([["qingyan"]], 1, "甲秀楼"),
        ):
            with self.subTest(plans=plans), self.assertRaisesRegex(PlanInput, label):
                self.planner.validate_selection({"plans": plans}, candidates, {**values, "days": days}, "")

    def test_pinned_arrival_deadline_uses_the_station_in_the_clause(self):
        point, deadline, buffer = self.planner.written_deadline(
            "白天逛青岩，晚上18:00前必须到贵阳北站。", {"start_date": "2026-12-04", "days": 1}
        )
        self.assertEqual((point.id, deadline, buffer), ("guiyang-north", "2026-12-04T18:00:00+08:00", 0))

    def test_long_fallback_keeps_a_requested_county_in_scope(self):
        result, _ = self.planner.directory_fallback(
            "2026-12-03起玩5天，2成人加1个7岁孩子，想去贵阳和荔波。", 5, {"2026-12-03"}
        )
        self.assertEqual((result["adults"], result["children"], len(result["plans"])), (2, 1, 5))
        self.assertIn(["xiaoqikong"], result["plans"])
        self.assertNotIn(["pingtang-fast"], result["plans"])

    def test_cross_city_missing_last_leg_keeps_arrival_unknown_in_answer(self):
        day = {"date":"2026-12-06",
               "stops":[{"label":"小七孔","arrival_local":None,"incoming_leg":{"mode":"car","travel_min":None}}],
               "travel_between_days":{"from_area":"贵阳","to_area":"荔波","segments":[
                   {"from_label":"贵阳北站","to_label":"荔波站",
                    "train":{"number":"D1733","depart_at":"2026-12-06T10:05","arrive_at":"2026-12-06T11:40"}},
                   {"from_label":"荔波站","to_label":"小七孔","minutes":None}]}}
        answer = visitor_text({"result":{"days":[day],"feasibility":"needs_verification",
                    "budget":{"cap_fen":None,"known_lower_fen":0},"pending":[]}})
        self.assertIn("D1733 10:05–11:40", answer)
        self.assertIn("小七孔（到达时间待核实）", answer)
        self.assertIn("荔波站 → 小七孔 待查", answer)
        self.assertIn("总花费待核实", answer)

    def test_price_unknown_has_reason_and_no_zero_substitution(self):
        row = self.planner.unknown_cost("trip-hotel", "hotel")
        self.assertIsNone(row["unit_fen"])
        self.assertIsNone(row["subtotal_fen"])
        self.assertTrue(row["missing_reason"])

    def test_taxi_eta_is_conditional_when_hotel_to_station_is_unknown(self):
        date = "2026-12-06"
        day = {"date": date,
               "stops": [{"label": "小七孔", "arrival_local": None,
                          "incoming_leg": {"mode": "car", "travel_min": None}}],
               "travel_between_days": {"from_area": "贵阳", "to_area": "荔波",
                   "earliest_arrival": None, "station_target_at": date+"T09:35:00+08:00",
                   "segments": [
                       {"from_label": "住宿点", "to_label": "贵阳北站", "minutes": None},
                       {"from_label": "贵阳北站", "to_label": "荔波站",
                        "train": {"number": "D1733", "depart_at": date+"T10:05:00+08:00",
                                  "arrive_at": date+"T11:40:00+08:00"}},
                       {"mode": "taxi", "from_label": "荔波站(出站口)", "to_label": "东大门停车场",
                        "minutes": 15, "price_fen": 2200, "buffer_min": 30,
                        "arrival_if_on_train": date+"T12:25:00+08:00"}]}}
        answer = visitor_text({"result": {"days": [day], "feasibility": "needs_verification",
                    "budget": {"cap_fen": None, "known_lower_fen": 0}, "pending": []}})
        self.assertIn("09:35 前到贵阳北站", answer)
        self.assertIn("如果坐上这趟车，预计 12:25 左右到小七孔东门", answer)
        self.assertIn("整车参考 22 元", answer)
        self.assertIn("东大门停车场", answer)

    def test_libo_bus_rejects_long_walk_and_outside_boarding_window(self):
        line = {"name": "荔波11路(集散中心--汽车站)",
                "departure_stop": {"name": "大小七孔旅游集散中心"},
                "arrival_stop": {"name": "人民广场"},
                "start_time": "0700", "end_time": "1900",
                "station_start_time": "0740", "station_end_time": "1800"}
        option = {"walking_distance": "688", "cost": {"duration": "3790", "transit_fee": "6.0"},
                  "segments": [{"bus": {"buslines": [line]}}]}
        departure = datetime(2026, 12, 6, 15, 25, tzinfo=BEIJING)
        route = {"transits": [option]}
        result = DailyLogistics.libo_bus(route, departure)
        self.assertEqual((result["board"],result["alight"],result["minutes"],result["fare_fen"]),
                         ("大小七孔旅游集散中心","人民广场",64,600))
        self.assertIsNone(DailyLogistics.libo_bus(route, departure.replace(hour=18)))
        option["walking_distance"] = "6837"
        self.assertIsNone(DailyLogistics.libo_bus(route, departure))

    def test_libo_stop_order_keeps_explicit_user_choice(self):
        route = [["qingyan"], ["yaoshan-village"], ["xiaoqikong"]]
        trace = {"tools": []}
        self.planner.order_libo_visits(route, "抵达当天去瑶山古寨", trace)
        self.assertEqual(route[1], ["yaoshan-village"])
        self.assertEqual(trace["tools"], [])
        self.planner.order_libo_visits(route, "想去贵阳和荔波", trace)
        self.assertEqual(route, [["qingyan"], ["xiaoqikong"], ["yaoshan-village"]])
        self.assertEqual(trace["tools"][0]["days"], [2, 3])


if __name__ == "__main__":
    unittest.main()

