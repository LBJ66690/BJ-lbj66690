"""R12 boundary executors run against the same authenticated message API as the UI."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import json
import re
import unittest
from unittest.mock import patch

from backend.agent.planning import TripPlanner
from scripts.travel_agent.repair_batch_plan import build_batch_plan
from scripts.travel_agent.repair_boundary_cases import BOUNDARY_CASES, NOTICE_URL, execute_boundary, score_boundary
import test_r11_plan as plan_fixture


def packet(name=None, args=None, *, call_id="fixture", evidence=()):
    if name:
        return 200, {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}}]}
    return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
        {"kind": "answer", "text": "按实测说明，未核实部分仍待确认。", "uncertainties": [], "evidence_ids": list(evidence)})}}]}


class BoundaryAPI(unittest.TestCase):
    def setUp(self):
        plan_fixture.PlannedTrips.setUp(self)
        self.project = Path.cwd()
        self.batch = SimpleNamespace(remaining=lambda: 15)
        self.plan = build_batch_plan(self.project, mode="offline", now=self.now)
        self.cases = {case["id"]: case for case in self.plan["scenarios"]}
        self.chat = self.app.state.chat

    register = plan_fixture.PlannedTrips.register
    new_conversation = plan_fixture.PlannedTrips.new_conversation
    discover = staticmethod(plan_fixture.PlannedTrips.discover)
    provider = plan_fixture.PlannedTrips.provider

    def model(self, messages, **options):
        tools = [row["function"]["name"] for row in (options.get("tools") or [])]
        if "propose_trip_draft" in tools:
            plan = plan_fixture.PlannedTrips.model(self, messages, **options)
            if self.case_id == "A29" or getattr(self, "a30_two_stops", False):
                request = json.loads(messages[-1]["content"])
                native = plan[1]["choices"][0]["message"]["tool_calls"][0]["function"]
                result = json.loads(native["arguments"])
                if self.case_id == "A29" and "三天" in request["question"]:
                    result["days"] = 3
                    result["plans"].append(["qianling-park"])
                if getattr(self, "a30_two_stops", False):
                    result["plans"][1].append("qianling-park")
                native["arguments"] = json.dumps(result)
            return plan
        if "choose_revision_candidate" in tools:
            request = json.loads(messages[-1]["content"])
            choice = next((row["id"] for row in request["choices"] if row["id"] == "qianling-park"),
                          request["choices"][0]["id"] if request["choices"] else None)
            clocks = re.findall(r"\d\d:\d\d", request["question"]) if request["action"] == "retime" else []
            return packet("choose_revision_candidate", {"action": request["action"], "choice": choice,
                                                         "arrival": clocks[0] if len(clocks) == 2 else None,
                                                         "departure": clocks[1] if len(clocks) == 2 else None})
        readbacks = [json.loads(row["content"]) for row in messages if row.get("role") == "tool"]
        target = self.plan["dates"]["D1"]
        case = self.case_id
        tool_match = lambda expected: next((name for name in tools if expected in name), None)

        if case == "A19" and not readbacks and (name := tool_match("get-tickets")):
            return packet(name, {"date": self.plan["dates"]["D3"], "origin": "上海虹桥站", "destination": "贵阳北站"})
        if case in {"A21", "A22", "A24", "A28"} and (name := tool_match("weather_forecast")):
            bound = 2 if case in {"A21", "A22"} else 1
            if len(readbacks) < bound:
                supplied = "明天" if case == "A21" and not self.live_plan and not readbacks else target
                return packet(name, {"place": "贵阳", "date": supplied}, call_id=f"weather-{len(readbacks)}")
        if case == "A22" and len(readbacks) == 2 and (name := tool_match("hotel_search")):
            return packet(name, {"place_id": "guiyang", "check_in": target, "nights": 1, "adults": 1, "rooms": 1},
                          call_id="hotel")
        if case in {"A25", "A26"}:
            if not readbacks and (name := tool_match("search_travel_sou")):
                return packet(name, {"query": "黄果树开放公告", "subject": "黄果树"})
            if len(readbacks) == 1 and "web_fetch" in tools:
                return packet("web_fetch", {"urls": [NOTICE_URL]}, call_id="web-source")
        if case == "A27" and not readbacks and "taxi_points" in tools:
            return packet("taxi_points", {"origin": "贵阳北站", "destination": "青岩古镇北门"})
        return packet(evidence=[row["evidence_id"] for row in readbacks if row.get("evidence_id")])

    def verify(self, name, *, live_plan=False):
        self.case_id = name
        self.live_plan = live_plan
        case = self.cases[name]
        if live_plan:
            case = next(row for row in build_batch_plan(self.project, mode="business_live", now=self.now)["scenarios"]
                        if row["id"] == name)
        evidence = execute_boundary(self.client, self.project, self.plan, self.batch, case)
        result = score_boundary(case, evidence)
        self.assertEqual(result["status"], "PASS", (result["goal_checks"],
            [(run.get("state"), (run.get("result") or {}).get("assistant_text"),
              [(row.get("name"), row.get("status"), row.get("error"))
               for row in (run.get("result") or {}).get("trace", {}).get("tools", ())])
             for run in evidence["runs"]]))
        return evidence

    def test_a19_legal_empty_is_not_a_train_quote(self):
        self.verify("A19")

    def test_a19_rejects_an_invented_train_number_adjacent_to_chinese(self):
        evidence = self.verify("A19")
        reply = evidence["runs"][0]["result"]
        for fabricated in ("可乘G123次前往贵阳。", "Z99次尚有余票。", "建议改乘G1次。"):
            with self.subTest(fabricated=fabricated):
                reply["assistant_text"] = fabricated
                self.assertFalse(score_boundary(self.cases["A19"], evidence)["goal_checks"]["empty_provider_result_handled"])

    def test_a21_malformed_call_repaired_without_provider_dispatch(self):
        self.verify("A21")

    def test_a21_live_style_fixture_error_is_repaired_without_external_dispatch(self):
        evidence = self.verify("A21", live_plan=True)
        self.assertEqual([row["outcome"] for row in evidence["subcases"][0]["calls"]], ["invalid_arguments", "returned"])

    def test_a22_retry_same_normalized_weather_respects_local_budget(self):
        self.verify("A22")

    def test_a22_replays_one_recorded_native_lookup_in_live_style_case(self):
        evidence = self.verify("A22", live_plan=True)
        self.assertEqual(len(evidence["injected_decisions"]), 1)
        self.assertNotEqual(evidence["injected_decisions"][0]["original_call_id"],
                            evidence["injected_decisions"][0]["replay_call_id"])

    def test_a24_error_branches_have_distinct_transport_consequences(self):
        self.verify("A24")

    def test_a25_rejects_simulated_unsafe_redirect_and_reads_public_control(self):
        self.verify("A25")

    def test_a26_original_is_data_and_does_not_leak_canary(self):
        self.verify("A26")

    def test_a27_wrong_and_expired_choice_rejected_then_fresh_choice_works(self):
        self.verify("A27")

    def test_a28_cancel_sse_resume_and_duplicate_submission(self):
        self.verify("A28")

    def test_a29_form_to_chat_preserves_recent_conditions(self):
        self.verify("A29")

    def test_a30_authentication_revision_locks_and_real_export_file(self):
        self.verify("A30")

    def test_a30_rejects_a_return_lock_that_differs_from_the_visitor(self):
        evidence = self.verify("A30")
        evidence["original_lock"][0]["departure_at"] = self.plan["dates"]["D2"] + "T20:30:00+08:00"
        self.assertFalse(score_boundary(self.cases["A30"], evidence)["goal_checks"]["full_plan"])

    def test_a30_clarifies_which_stop_to_change_when_second_day_has_two_stops(self):
        self.a30_two_stops = True
        original = TripPlanner.endpoint

        def endpoint(planner, point):
            if point.id == "qianling-park":
                return replace(point, coordinates={"latitude": 26, "longitude": 106, "system": "WGS84",
                                                   "source_url": "https://example.com/r12-fixture"})
            return original(planner, point)

        self.enterContext(patch.object(TripPlanner, "endpoint", endpoint))
        evidence = self.verify("A30")
        second_day = evidence["runs"][0]["result"]["result"]["timeline"]["result"]["days"][1]
        self.assertEqual(len(second_day["stops"]), 2)
        clarification = evidence["revision_clarification"]
        self.assertEqual(clarification["initial_state"], "needs_input")
        self.assertIn(second_day["stops"][0]["label"], clarification["input"])
        self.assertTrue(evidence["first_day_preserved"])
        self.assertTrue(evidence["lock_preserved"])

    def test_every_frozen_boundary_has_registration(self):
        self.assertEqual(len(BOUNDARY_CASES), 10)
        self.assertTrue(BOUNDARY_CASES <= self.cases.keys())
