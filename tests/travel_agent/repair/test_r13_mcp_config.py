"""R13-09 configuration boundaries, read-only routing and safe diagnostics."""
import json
from pathlib import Path
import sys
from datetime import datetime
from types import SimpleNamespace
import tempfile
import unittest
from uuid import uuid4

from backend.agent.quotes import build_quote_tools
from backend.agent.journey import parse_route
from backend.agent.transport import adapt_catalog, tripmatch_rail
from backend.tools.capabilities import CapabilityDirectory
from backend.agent_service import ChatService
from backend.config import RuntimeSettings


class MCPConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.chat = ChatService(None, self.root)
        self.flight = self.root / "backend/providers/variflight_mcp.py"
        self.flight.parent.mkdir(parents=True)
        self.flight.touch()
        (self.root / "travel_search_mcp.py").touch()
        self.flight_start = dict(command=sys.executable, args=["-u", "-m", "backend.providers.variflight_mcp", "--stdio"])

    def configure(self, values, services=None):
        self.chat.settings = RuntimeSettings.load(self.root, environ=values)
        return self.chat.configure_services(services or {})

    def test_rail_aliases_and_conflict_isolation(self):
        entry = self.root / "rail.js"
        entry.touch()
        a, b = RuntimeSettings.ENTRIES["12306"]
        for values in ({a: "rail.js"}, {b: str(entry)}, {a: "", b: "rail.js"}, {a: str(entry), b: "./rail.js"}):
            with self.subTest(names=list(values)):
                rail = self.configure(values)["12306"]
                self.assertEqual(rail["args"], [str(entry)])
                self.assertEqual(Path(rail["cwd"]), self.root)
        services = self.configure({a: "rail.js", b: "another.js"}, {"12306": {}, "osm": {"command": "node"}})
        self.assertEqual(set(services), {"osm"})
        self.assertEqual(self.chat.discovery_state("12306", {}), "configuration_conflict")
        self.assertTrue(all(r["conflict"] for r in self.chat.settings.diagnostics() if r["service"] == "12306"))
        self.configure({a: "missing.js"})
        self.assertEqual(self.chat.discovery_state("12306", {}), "entry_missing")

    def test_independent_opt_in_missing_credentials_and_explicit_off(self):
        values = {"AMAP_KEY": uuid4().hex, "ROLLINGGO_HOTEL_API_KEY": uuid4().hex}
        self.assertFalse(self.configure(values))
        self.assertEqual(set(self.configure({**values, "TRAVEL_M08_HOTEL": "1"})), {"rollinggo"})
        services = self.configure({**values, "TRAVEL_M19_QUOTES": "1", "TRAVEL_M08_HOTEL": "0"},
                                  {"rollinggo": {"url": "https://mcp.rollinggo.cn/mcp"}})
        self.assertEqual(set(services), {"amap-taxi"})
        self.assertEqual(self.chat.discovery_state("rollinggo", {}), "disabled")
        self.assertFalse(self.configure({"TRAVEL_M08_HOTEL": "1"}))
        self.assertEqual(self.chat.discovery_state("rollinggo", {}), "credential_missing")
        self.configure({"TRAVEL_M08_FOOD": "0", "TRAVEL_M19_FOOD": "1"})
        self.assertFalse(self.chat.settings.enabled("dining"))
        self.configure({"TRAVEL_M08_FOOD": "1", "TRAVEL_M08_AMAP": "0"})
        self.assertTrue(self.chat.settings.enabled("dining"))
        self.assertIn("dining_search", [item["original_name"] for item in build_quote_tools([], food=True)])

    def test_only_approved_python_target_receives_the_flight_credential(self):
        secure = self.root / ".phase2-local/variflight/api-key.txt"
        secure.parent.mkdir(parents=True)
        credential = uuid4().hex
        secure.write_text(credential, encoding="utf-8")
        services = self.configure({}, {"flights": self.flight_start, "other": self.flight_start})
        self.assertEqual(services["flights"]["env"]["VARIFLIGHT_API_KEY"], credential)
        self.assertNotIn("env", services["other"])
        self.assertEqual(self.chat.settings.sources["VARIFLIGHT_API_KEY"], ".phase2-local/variflight/api-key.txt")
        for wrong in (dict(command="node", args=self.flight_start["args"]),
                      dict(command=sys.executable, args=["-c", "pass", "-m", "backend.providers.variflight_mcp"]),
                      dict(self.flight_start, cwd=str(self.root.parent)),
                      dict(self.flight_start, env={"PYTHONPATH": "elsewhere"})):
            self.assertNotIn(credential, repr(self.configure({}, {"flights": wrong})))
        existing = uuid4().hex
        config = dict(self.flight_start, env={"VARIFLIGHT_API_KEY": existing, "LANG": "C"})
        child = self.configure({}, {"flights": config})["flights"]["env"]
        self.assertEqual((child["VARIFLIGHT_API_KEY"], child["LANG"]), (existing, "C"))
        self.assertFalse(self.configure({"TRAVEL_M07_FLIGHTS": "0"}, {"flights": config}))

    def test_anysearch_authenticated_anonymous_and_missing(self):
        key = uuid4().hex
        start = dict(command=sys.executable, args=["-B", "travel_search_mcp.py"])
        values = {"ANYSEARCH_API_KEY": key}
        config = self.configure(values, {"travel-search": start})["travel-search"]["env"]
        self.assertEqual((config["ANYSEARCH_AUTH_MODE"], config["ANYSEARCH_API_KEY"]), ("key", key))
        for mode in ({"ANYSEARCH_AUTH_MODE": "anonymous"}, {}):
            start["env"] = mode
            config = self.configure({**values, "ANYSEARCH_AUTH_MODE": "anonymous"}, {"travel-search": start})
            self.assertNotIn(key, repr(config))
        start["env"] = {"ANYSEARCH_AUTH_MODE": "key"}
        self.assertFalse(self.configure({}, {"travel-search": start}))
        self.assertEqual(self.chat.setup_errors["travel-search"], "credential_missing")
        foreign = dict(command=sys.executable, args=["unrelated.py"])
        self.assertNotIn(key, repr(self.configure(values, {"travel-search": foreign})))

    def test_safe_diagnostics_and_business_results(self):
        key = uuid4().hex
        self.configure({"TRAVEL_M08_HOTEL": "1", "ROLLINGGO_HOTEL_API_KEY": key})
        self.chat.limits["rollinggo"] = None
        status = self.chat.capability_diagnostics()
        hotel = next(row for row in status if row["service_id"] == "rollinggo")
        self.assertEqual(hotel["discovery_status"], "not_checked")
        self.assertEqual(set(hotel), {"service_id", "configured", "enabled", "credential_present", "discovery_status",
                                     "allowed_tool_count", "last_call_status", "failure_code", "action"})
        self.assertNotIn(key, json.dumps([status, self.chat.settings.diagnostics()]))
        attempt = dict(service="rollinggo", tool="getHotelDetail", dispatched=True)
        for code, outcome in (("timeout", "timeout"), ("forbidden", "provider_failed"), ("protocol", "protocol_failed"),
                              ("business", "business_failed"), ("empty_result", "empty_result")):
            self.chat.record_business_calls([{**attempt, "error": code}], [])
            self.assertEqual(self.chat.business_status["rollinggo"], outcome)
        self.chat.record_business_calls([attempt], [])
        self.assertEqual(self.chat.business_status["rollinggo"], "returned")
        self.chat.record_business_calls([attempt], [dict(name="hotel_search", status="PASS", observation_evidence_id="e1")])
        self.assertEqual(self.chat.business_status["rollinggo"], "available_with_data")
        self.assertIsNone(self.chat.business_errors["rollinggo"])


    def test_tripmatch_uses_one_rail_capability_and_preserves_the_source(self):
        msg = "12月4日，两位成人，请用飞常准 Tripmatch 查从上海到贵阳的高铁二等座。"
        endpoints = parse_route(msg)
        self.assertEqual((endpoints["origin"]["ids"], endpoints["destination"]["ids"]), (["shanghai"], ["guiyang"]))
        entry, = adapt_catalog([dict(service_id="flights", original_name="searchTrainTickets", alias="tripmatch_rail",
                                     input_schema={"type": "object"}, description="")])
        self.assertEqual(CapabilityDirectory([entry]).discover(), {"rail.tickets": "tripmatch_rail"})
        start = datetime.fromisoformat("2026-12-04T06:07:00+08:00")
        finish = start.replace(hour=15, minute=29)
        stations = [SimpleNamespace(label=name) for name in ("上海虹桥站", "贵阳北站")]
        row = dict(trainNumber="G1321", fromStation="上海虹桥", toStation="贵阳北", fromTime="06:07", toTime="15:29",
                   fromTimeStamp=start.timestamp(), toTimeStamp=finish.timestamp(), fromTccode="AOH", toTccode="KQW",
                   seatLists=[dict(seatName="二等座", seatPrice=100, ticketLeft=0)])
        def query(rows):
            return tripmatch_rail({"trains": rows}, stations, "2026-12-04", 2, 0, start)
        result = query([row])
        self.assertEqual(result.data["evidence"][0]["provider"], "tripmatch")
        seat = result.data["options"][0]["seats"][0]
        self.assertEqual((seat["price_fen"], seat["availability"]), (10000, "unavailable"))
        self.assertEqual(query([]).status, "empty")
        self.assertEqual(query([{}]).status, "invalid_response")
        self.assertEqual(query([dict(row, fromTime="09:00")]).status, "invalid_response")


    def test_configured_hotel_endpoint_auth_and_safe_client_logging(self):
        import logging
        from backend.tools.registry import _safe_http_log
        key = uuid4().hex
        endpoint = "https://mcp.rollinggo.cn/mcp"
        values = {"TRAVEL_M08_HOTEL": "1", "ROLLINGGO_HOTEL_API_KEY": key}
        hotel = self.configure(values, {"rollinggo": {"url": endpoint}})["rollinggo"]
        self.assertEqual(hotel["headers"]["Authorization"], "Bearer " + key)
        hotel = self.configure({"TRAVEL_M08_HOTEL": "1"}, {"rollinggo": hotel})["rollinggo"]
        self.assertEqual(hotel["headers"]["Authorization"], "Bearer " + key)
        self.assertNotIn(key, repr(self.chat.configuration_diagnostics()))
        self.assertFalse(self.configure(values, {"rollinggo": {"url": "https://example.org/mcp"}}))
        record = logging.makeLogRecord({"msg": "HTTP request %s", "args": ("https://example.org/?key=" + key,)})
        self.assertFalse(_safe_http_log(record))

    def test_hotel_requests_one_missing_input_and_resumes(self):
        from backend.agent.chat_conditions import goal_conditions, query_conditions
        from backend.agent.dates import clock
        state = {"slots": {"adults": {"value": 2}, "rooms": {"value": 1}}}
        q = "帮我在贵阳市区查酒店，一间房住两晚。"
        query, party, *_ = query_conditions(q, state, None, clock())
        first = list(goal_conditions(q, query, party))[0]
        self.assertEqual(first[2][0], "check_in")
        state["travel_query"] = query
        follow, party, effective, _ = query_conditions("明天", state, {"field": "check_in"}, clock())
        self.assertEqual((follow["hotel_fields"]["nights"], follow["hotel_fields"]["rooms"]), (2, 1))
        self.assertIsNone(list(goal_conditions(effective, follow, party))[0][2])
