"""Verify the model time axis through the existing authenticated chat and draft APIs."""
import json
import unittest

from tests.travel_agent import test_v2_planning_chat as fixtures


class TimedPlanning(unittest.TestCase):
    setUp = fixtures.PlanningChat.setUp
    register = fixtures.PlanningChat.register
    new_conversation = fixtures.PlanningChat.new_conversation
    ask = fixtures.PlanningChat.ask
    discover = staticmethod(fixtures.PlanningChat.discover)
    provider = fixtures.PlanningChat.provider
    model = fixtures.PlanningChat.model
    memory_patch = staticmethod(fixtures.PlanningChat.memory_patch)
    draft_counts = fixtures.PlanningChat.draft_counts

    def proposal(self):
        return {"destination": "贵阳", "start_date": "2026-12-05", "days": 2, "adults": 2,
                "day_plans": [
                    {"day": 1, "window": {"start": "12:00", "end": "20:00"}, "activities": [
                        {"type": "meal", "start": "12:00", "duration_min": 45},
                        {"type": "rest", "start": "12:45", "duration_min": 90},
                    ], "lodging": {"same_as_previous": False, "area_hint": "贵阳老城"}},
                    {"day": 2, "window": {"start": "10:30", "end": "19:00"}, "activities": [
                        {"type": "visit", "start": "11:10", "duration_min": 80,
                         "poi_id": "qingyan", "transport": "walk"},
                    ], "lodging": {"same_as_previous": True}},
                ]}

    def preview(self, proposal, next_action="按计划先给行程卡，住宿与交通详情待核实。"):
        self.script = iter([
            self.memory_patch([("start_date", "2026-12-05", "12月5日出发", "explicit_statement")],
                              then=("propose_trip_draft", proposal)),
            next_action,
        ])
        return self.ask("12月5日出发，两人，帮我做两天贵阳行程卡。")

    def test_zero_visit_day_and_model_times_lodging_survive_refresh(self):
        reply = self.preview(self.proposal())
        self.assertEqual(reply["result"]["kind"], "itinerary", reply["assistant_text"])
        timeline = reply["result"]["timeline"]
        first, second = timeline["result"]["days"]
        self.assertEqual(first["stops"], [])
        meal, rest = first["time_blocks"]
        self.assertEqual((meal["kind"], rest["kind"]), ("meal", "rest"))
        self.assertEqual(rest["starts_at"], "2026-12-05T12:45:00+08:00")
        self.assertEqual(rest["ends_at"], "2026-12-05T14:15:00+08:00")
        self.assertIsNone(rest["location_ref"])
        self.assertTrue(second["lodging_plan"]["same_as_previous"])
        self.assertEqual(second["lodging_plan"]["area_hint"], "贵阳老城")
        self.assertEqual(second["window"]["starts_at"], "2026-12-06T10:30:00+08:00")
        visit, = second["stops"]
        self.assertEqual(visit["suggested_start_local"], "2026-12-06T11:10:00+08:00")
        self.assertEqual(visit["suggested_end_local"], "2026-12-06T12:30:00+08:00")
        self.assertEqual(visit["incoming_leg"]["mode"], "walk")
        self.assertIsNone(visit["arrival_local"])
        self.assertEqual(timeline["result"]["feasibility"], "needs_verification")
        refreshed = self.client.get(f"/api/v2/drafts/{reply['result']['draft_id']}")
        self.assertEqual(refreshed.status_code, 200, refreshed.text)
        self.assertEqual(refreshed.json()["timeline"], timeline)
        self.assertEqual(self.draft_counts(), (1, 0))
        self.assertFalse(self.provider_calls)

    def test_overlap_is_reported_before_writing_draft(self):
        proposal = self.proposal()
        proposal["day_plans"][0]["activities"][1]["start"] = "12:30"
        reply = self.preview(proposal, "第1天用餐与午休有重叠，午休需要排在用餐以后。")
        self.assertEqual(reply["result"]["kind"], "answer", reply["assistant_text"])
        feedback = json.loads(self.models[-1][0][-1]["content"])["planning_feedback"]
        self.assertEqual(feedback["code"], "overlapping_activities")
        self.assertEqual(feedback["day"], 1)
        self.assertIn("activities", feedback["path"])
        self.assertEqual(self.draft_counts(), (0, 0))

    def test_confirmed_route_does_not_silently_delay_visit_after_nap(self):
        early = self.proposal()
        early["day_plans"][1]["activities"].insert(0, {
            "type": "rest", "start": "10:30", "duration_min": 30, "location_ref": "jiaxiu-entry"})
        corrected = self.proposal()
        corrected["day_plans"][1]["activities"] = [
            early["day_plans"][1]["activities"][0],
            {**early["day_plans"][1]["activities"][1], "start": "11:20"},
        ]
        self.script = iter([
            self.memory_patch([("start_date", "2026-12-05", "12月5日出发", "explicit_statement")],
                              then=("propose_trip_draft", early)),
            ("propose_trip_draft", corrected),
            "休息到11:00，11:20再游青岩古镇。",
        ])
        result = self.ask("12月5日出发，两人，帮我做两天贵阳行程卡。")
        self.assertEqual(result["result"]["kind"], "itinerary", result["assistant_text"])
        proposal_rejection = json.loads(self.models[1][0][-1]["content"])["planning_feedback"]
        self.assertEqual(proposal_rejection["code"], "plan_conflict")
        issue, = [row for row in proposal_rejection["issues"] if row["reason_code"] == "TIME_CONFLICT"]
        self.assertIn("11:15", issue["suggested_action"])
        self.assertTrue(issue["evidence_ids"])
        second = result["result"]["timeline"]["result"]["days"][1]
        self.assertEqual(second["stops"][0]["suggested_start_local"], "2026-12-06T11:20:00+08:00")
        self.assertEqual(second["time_blocks"][0]["ends_at"], "2026-12-06T11:00:00+08:00")
        self.assertEqual([(name, args["profile"]) for name,args in self.provider_calls], [("route", "foot")])
        self.assertEqual(self.draft_counts(), (1, 0))

    def test_return_from_final_nap_preserves_locked_departure_and_unknown_origin(self):
        proposal = self.proposal()
        proposal["day_plans"][1]["activities"] = [
            {"type": "rest", "start": "12:45", "duration_min": 90}]
        self.script = iter([
            self.memory_patch([("start_date", "2026-12-05", "12月5日出发", "explicit_statement")],
                              then=("propose_trip_draft", proposal)),
            "最后一天下午预留接驳空档，已经订的返程时间照旧。",
        ])
        result = self.ask("12月5日出发，两人做两天行程卡。12月6日16:00从贵阳北站返程的高铁已订，请锁定。")
        self.assertEqual(result["result"]["kind"], "itinerary", result["assistant_text"])
        timeline = result["result"]["timeline"]["result"]
        self.assertEqual(timeline["locked_items"][0]["departure_at"], "2026-12-06T16:00:00+08:00")
        self.assertEqual(timeline["days"][-1]["stops"], [])
        self.assertEqual(timeline["return_leg"]["from_id"], "start-unconfirmed")
        self.assertEqual(timeline["return_leg"]["leave_at"], "2026-12-06T14:15:00+08:00")
        self.assertEqual(timeline["return_leg"]["status"], "unknown")
        self.assertIsNone(timeline["return_leg"]["arrival_at"])
        self.assertEqual(timeline["feasibility"], "needs_verification")
