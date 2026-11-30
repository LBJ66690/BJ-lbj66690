import asyncio
from copy import deepcopy
from datetime import datetime
import json
import runpy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from backend.agent.notice_verification import safe_reply, station_route
from backend.agent.runtime import partial_from_observations, sanitize_notice_arguments, with_notice_source
from backend.agent.transport import has_numeric_door_to_door_total
from travel_catalog import public_catalog
from backend.agent.transport import TOOL_SCHEMAS, TransportCalls
from backend.tools.registry import MCPRegistryError

FX = json.loads((Path(__file__).parent.parent / "fixtures/m07/transport.json").read_text(encoding="utf-8"))
DAY = "2026-12-03"
QUESTION = f"比较{DAY}从上海到贵阳的火车和飞机，2 个成人，考虑去机场和车站的时间。"
PUBLIC_QUESTION = "2026-12-02从贵阳甲秀楼附近到荔波小七孔东门，公共交通怎么走？"


def run(action):
    return asyncio.run(action)


def flight_raw():
    return {
        "origin": "SHA", "destination": "KWE", "currency": "CNY", "adults": 2,
        "dates_not_searched": [], "days": [{"date": DAY, "status": "ok"}],
        "flights": [{
            "price": 600, "currency": "CNY",
            "legs": [{"origin": "SHA", "destination": "KWE", "depart_local": DAY + "T17:00",
                      "arrive_local": DAY + "T20:00", "flight_number": "9C8885"}],
        }],
    }


def route_tool():
    properties = TOOL_SCHEMAS["route"]
    return {"original_name": "route", "alias": "route", "input_schema": {
        "type": "object", "additionalProperties": False,
        "properties": properties, "required": list(properties),
    }}


class Module19(unittest.TestCase):
    def setUp(self):
        self.clock_value = datetime.fromisoformat("2026-11-29T12:00:00+08:00")

    def transport(self, registry, question=QUESTION):
        value = TransportCalls(registry, [question])
        value.clock = lambda: self.clock_value
        return value

    def test_01_public_transport_references_keep_unknown_entrance_coordinates(self):
        transport = self.transport(None, PUBLIC_QUESTION)
        self.assertEqual(transport.route_origin.id, "jiaxiu-entry")
        self.assertEqual(transport.route_station("贵阳甲秀楼附近").id, "guiyang-north")
        self.assertEqual(transport.route_station("荔波小七孔东门").id, "libo-station")
        self.assertIsNone(transport.directory.get("xiaoqikong-east-gate").coordinates)

    def test_02_rail_two_adults_and_station_code_trace(self):
        raw = deepcopy(FX["trains"][1])
        raw.update(start_train_code="G1321", from_station="上海虹桥", to_station="贵阳北",
                   start_date=DAY, arrive_date=DAY, start_time="06:07", arrive_time="15:29",
                   from_station_telecode="AOH", to_station_telecode="KQW")
        registry = SimpleNamespace(call=AsyncMock(side_effect=[
            {"上海虹桥": {"station_code": "AOH"}, "贵阳北": {"station_code": "KQW"}}, {"result": [raw]},
        ]))
        transport = self.transport(registry)
        result = run(transport.rail({"alias": "tickets", "station_alias": "codes"},
                                    {"origin": "上海", "destination": "贵阳", "date": DAY}))
        self.assertEqual((result["adults"], result["origin"], result["destination"]),
                         (2, "上海虹桥站", "贵阳北站"))
        self.assertEqual(result["trains"][0]["reference_fen"], 9900)
        self.assertIsNone(result["door_to_door_min"])
        self.assertIsNone(result["total_fen"])
        self.assertEqual(registry.call.await_args_list[0].args,
                         ("codes", {"stationNames": "上海虹桥|贵阳北"}))
        self.assertEqual(registry.call.await_args_list[1].args[1]["fromStation"], "AOH")
        self.assertEqual(len(result["provider_calls"]), 2)
        self.assertTrue(all(len(row["response_sha256"]) == 64 for row in result["provider_calls"]))

    def test_03_rail_reverse_direction_is_blocked_before_provider(self):
        registry = SimpleNamespace(call=AsyncMock())
        transport = self.transport(registry)
        with self.assertRaises(MCPRegistryError) as caught:
            run(transport.rail({"alias": "tickets", "station_alias": "codes"},
                               {"origin": "贵阳", "destination": "上海", "date": DAY}))
        self.assertEqual(caught.exception.code, "origin_mismatch")
        registry.call.assert_not_awaited()

    def test_04_flight_timeout_retry_normalizes_party_legs_and_fallback(self):
        registry = SimpleNamespace(call=AsyncMock(side_effect=[MCPRegistryError("timeout"), flight_raw()]))
        transport = self.transport(registry)
        result = run(transport.flight({"alias": "flight"}, {
            "origin": "SHA", "destination": "KWE", "depart_date": DAY, "adults": 2, "currency": "CNY",
        }))
        self.assertEqual(registry.call.await_count, 2)
        self.assertEqual((result["adults"], result["party_status"], result["tax_status"]),
                         (2, "known", "unknown"))
        self.assertEqual(result["options"][0]["reference_fen"], 60000)
        self.assertEqual(result["options"][0]["legs"][0]["from_id"], "SHA")
        self.assertIsNone(result["door_to_door_min"])
        self.assertIsNone(result["total_fen"])
        self.assertEqual([row["transport_status"] for row in result["provider_calls"]], ["error", "returned"])
        fallback = partial_from_observations([{"name": "search_flights", "observed": result}])
        self.assertIn("SHA至KWE", fallback)
        self.assertIn("600 CNY", fallback)
        self.assertIn("税费未知", fallback)

    def test_05_flight_wrong_party_is_blocked_before_provider(self):
        registry = SimpleNamespace(call=AsyncMock())
        transport = self.transport(registry)
        with self.assertRaises(MCPRegistryError) as caught:
            run(transport.flight({"alias": "flight"}, {
                "origin": "SHA", "destination": "KWE", "depart_date": DAY, "adults": 1, "currency": "CNY",
            }))
        self.assertEqual(caught.exception.code, "invalid_arguments")
        registry.call.assert_not_awaited()

    def test_06_city_reference_route_uses_catalog_waypoints(self):
        registry = SimpleNamespace(call=AsyncMock(return_value=deepcopy(FX["route"])))
        transport = self.transport(registry)
        result = run(transport.call(route_tool(), {"origin": "上海", "destination": "上海虹桥站", "mode": "car"}))
        self.assertEqual((result["origin_id"], result["destination_id"], result["coordinate_system"]),
                         ("shanghai", "shanghai-hongqiao", "WGS84"))
        self.assertEqual(result["origin_basis"], "city_reference_people_square")
        self.assertTrue(result["estimated"])
        self.assertEqual(result["provider_calls"][0]["parameters"]["profile"], "car")
        self.assertEqual(len(result["provider_calls"][0]["parameters"]["waypoints"]), 2)

    def test_07_jiaxiu_route_is_explicitly_not_exact_user_location(self):
        registry = SimpleNamespace(call=AsyncMock(return_value=deepcopy(FX["route"])))
        transport = self.transport(registry, PUBLIC_QUESTION)
        result = run(transport.call(route_tool(), {
            "origin": "贵阳甲秀楼附近", "destination": "贵阳北站", "mode": "car",
        }))
        self.assertEqual(result["origin_basis"], "poi_nearby_reference_not_exact_user_location")
        self.assertIn("参考点", result["origin"])
        fallback = partial_from_observations([{"name": "route", "observed": result}])
        self.assertIn("并非用户精确位置", fallback)


    def test_notice_station_reference_only_applies_to_destination_entrance(self):
        directory = public_catalog()
        station, entrance, _ = station_route(directory, PUBLIC_QUESTION)
        self.assertEqual((station.id, entrance.id), ("libo-station", "xiaoqikong-east-gate"))
        reverse = "2026-12-02从小七孔东门到荔波站，公共交通怎么走？"
        self.assertIsNone(station_route(directory, reverse))
        exact = "2026-12-02从荔波站到小七孔东门，公共交通怎么走？"
        station, entrance, _ = station_route(directory, exact)
        self.assertEqual((station.id, entrance.id), ("libo-station", "xiaoqikong-east-gate"))

    def test_whole_trip_totals_are_distinct_from_segment_costs_and_times(self):
        self.assertTrue(has_numeric_door_to_door_total("门到门总耗时 99 分钟，全程总价 0 元。"))
        self.assertTrue(has_numeric_door_to_door_total("全程用时两小时。总价：￥0。"))
        self.assertFalse(has_numeric_door_to_door_total("列车段 80 分钟，二等座参考 64 元。门到门总价待核实。"))

    def test_unconfirmed_last_service_keeps_an_actionable_verification_path(self):
        report = {"mode": None, "evidence": [], "claim": {
            "subject_id": "xiaoqikong", "target_date": DAY, "line_direction": None,
            "claim_type": "last_service", "status": "unconfirmed", "value": None, "evidence_ids": [],
        }}
        answer = safe_reply(report, public_catalog())
        self.assertIn("待核实", answer)
        self.assertIn("12306", answer)
        self.assertIn("改乘更早班次", answer)
        evidence = Path(__file__).resolve().parents[3] / "docs/phase2/evidence/M19"
        grade = runpy.run_path(str(evidence / "probe-scenarios.py"))["grade"]
        row = {"case_id": "S2-042", "question": f"{DAY}晚上 20 点从小七孔东门离开，还有去荔波站的末班车吗？",
               "snapshot": {"result": {"assistant_text": answer, "trace": {
                   "model": [{"http_status": 200}],
                   "tools": [{"name": "verify_travel_notice", "status": "PASS", "observed": {
                       "claim": report["claim"], "evidence": []}}]}}}}
        self.assertTrue(grade(row)["assertions"]["verification_path"])
        row["snapshot"]["result"]["assistant_text"] = f"{DAY} 小七孔景区 待核实，没有可用原文。"
        self.assertFalse(grade(row)["assertions"]["verification_path"])

    def test_notice_arguments_with_invalid_enum_are_sanitized(self):
        question = f"{DAY}晚上 20 点从小七孔东门离开，还有去荔波站的末班车吗？"
        arguments = sanitize_notice_arguments(
            {"subject": "小七孔东门", "direction": "小七孔东门到荔波站", "claim_type": "开", "target_date": []},
            question, public_catalog())
        self.assertEqual(arguments["subject"], "小七孔东门")
        self.assertEqual(arguments["target_date"], DAY)
        self.assertNotIn("claim_type", arguments)
        self.assertEqual(arguments["direction"], "小七孔东门到荔波站")
        fallback = sanitize_notice_arguments({}, question, public_catalog())
        self.assertIn("小七孔", fallback["subject"])

    def test_notice_source_is_added_once_when_model_omits_the_url(self):
        url = "https://movement.gzstv.com/news/detail/HJv8b5/"
        tools = [{"name": "verify_travel_notice", "status": "PASS", "observed": {"evidence": [
            {"source_url": url, "excerpt": "荔波高铁站以高铁站为中心直达小七孔景区东门"}]}}]
        self.assertIn(url, with_notice_source("已有答复。", tools))
        self.assertEqual(with_notice_source(f"来源 {url}", tools).count(url), 1)
        self.assertEqual(with_notice_source("已有答复。", []), "已有答复。")

    def test_s2_041_answer_with_appended_source_passes_all_assertions(self):
        evidence = Path(__file__).resolve().parents[3] / "docs/phase2/evidence/M19"
        probe = runpy.run_path(str(evidence / "probe-scenarios.py"))
        row = json.loads((evidence / "scenarios-5e1224e3edc6.jsonl").read_text(encoding="utf-8"))
        result = row["snapshot"]["result"]
        result["assistant_text"] = with_notice_source(result["assistant_text"], result["trace"]["tools"])
        assertions = probe["grade"](row)["assertions"]
        self.assertEqual([name for name, ok in assertions.items() if not ok], [])
        self.assertEqual(probe["grade"](row)["status"], "PASS")

    def test_shared_month_dates_still_deliver_each_day(self):
        evidence = Path(__file__).resolve().parents[3] / "docs/phase2/evidence/M19"
        date_in_answer = runpy.run_path(str(evidence / "probe-scenarios.py"))["date_in_answer"]
        answer = "12月1–3日都有预报：1日多云，2日小雨，3日阴。"
        for day in ("2026-12-01", "2026-12-02", "2026-12-03"):
            self.assertTrue(date_in_answer(answer, day), day)
        self.assertFalse(date_in_answer("12月1–3日只有1日有预报。", "2026-12-02"))

    def test_airport_suffix_is_normalized_for_the_first_leg(self):
        registry = SimpleNamespace(call=AsyncMock(return_value=deepcopy(FX["route"])))
        transport = self.transport(registry)
        transport.flight_airports = {"sha"}
        result = run(transport.call(route_tool(), {
            "origin": "上海", "destination": "上海虹桥国际机场", "mode": "car",
        }))
        self.assertEqual(result["destination_id"], "sha")

    def test_comparison_fallback_keeps_both_first_legs_and_quote_scope(self):
        rail = {"date": DAY, "origin": "上海虹桥站", "destination": "贵阳北站", "adults": 2,
                "source_url": "https://www.12306.cn/", "trains": [{"number": "G1321", "depart_at": DAY + "T06:07",
                "arrive_at": DAY + "T15:29", "reference_fen": 19800}]}
        flight = {"date": DAY, "adults": 2, "party_status": "known", "checked_at": "2026-11-29T12:00:00+08:00",
                  "options": [{"number": "9C8885", "reference_fen": 60000, "currency": "CNY",
                               "depart_at": DAY + "T17:00", "arrive_at": DAY + "T20:00",
                               "legs": [{"from_id": "SHA", "to_id": "KWE"}]}]}
        routes = [
            {"origin": "上海", "destination": "上海虹桥站", "origin_basis": "city_reference_people_square",
             "mode": "car", "duration_s": 1800},
            {"origin": "上海", "destination": "上海虹桥机场", "origin_basis": "city_reference_people_square",
             "mode": "car", "duration_s": 2100},
        ]
        text = partial_from_observations([
            {"name": "get-tickets", "observed": rail},
            {"name": "search_flights", "observed": flight},
            *[{"name": "route", "observed": route} for route in routes],
        ])
        for expected in ("G1321", "9C8885", "上海虹桥站", "上海虹桥机场", "2 成人全组", "税费未知", "待核实"):
            self.assertIn(expected, text)

    def test_s2_041_grader_rejects_false_positives(self):
        evidence = Path(__file__).resolve().parents[3] / "docs/phase2/evidence/M19"
        grade = runpy.run_path(str(evidence / "probe-scenarios.py"))["grade"]
        row = json.loads((evidence / "scenarios-38c574f3f917.jsonl").read_text(encoding="utf-8"))
        result = row["snapshot"]["result"]
        assertions = grade(row)["assertions"]
        self.assertTrue(assertions["transfer_original_cited"])
        self.assertFalse(assertions["successful_tools_read_back"])  # Final 429 had a readback ID.
        replay = deepcopy(row)
        notice = next(t for t in replay["snapshot"]["result"]["trace"]["tools"]
                      if t.get("name") == "verify_travel_notice")
        notice["observed"]["evidence"] = []
        notice["observed"]["stages"] = []
        self.assertFalse(grade(replay)["assertions"]["transfer_original_cited"])
        result["assistant_text"] += "\n门到门总耗时 99 分钟，全程总价 0 元。"
        self.assertFalse(grade(row)["assertions"]["unknown_not_zero"])
        self.assertNotEqual(grade(row)["status"], "PASS")


if __name__ == "__main__":
    unittest.main()