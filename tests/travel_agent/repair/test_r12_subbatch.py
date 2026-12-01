"""R12 expansion selects only authorized trial IDs and stops inside the subbatch."""
import unittest
from scripts.travel_agent.repair_batch_plan import PlanError
from scripts.travel_agent.repair_batch_runner import select_trials
from scripts.travel_agent.repair_live_eval import expansion_service_scope, run_pilot


class ExpansionBatch(unittest.TestCase):
    def setUp(self):
        self.scenarios = [{"scenario_id": f"A{i:02}-1"} for i in range(1, 10)]
        self.plan = {"scenarios": self.scenarios, "planned": 9, "expected_goal_count": 9}
        self.prior = [{"scenario_id": "A01-1", "status": "PASS", "goals_satisfied": 1}]
        self.authorization = {"resume_from": "pilot", "requires_subbatch": True,
                              "remaining_trials": [r["scenario_id"] for r in self.scenarios[1:]]}

    def test_outside_authorization_or_larger_batch_is_rejected(self):
        for choice in (None, "A01-1", "A99-3", "A03-1,A02-1", "A02-1,A02-1",
                       ",".join(row["scenario_id"] for row in self.scenarios[1:])):
            with self.subTest(choice=choice), self.assertRaises(PlanError):
                select_trials(self.plan, self.prior, self.authorization, choice)

    def test_first_failure_stops_remaining_selected_trials_only(self):
        chosen = select_trials(self.plan, self.prior, self.authorization, "A03-1,A05-1,A07-1")
        called = []
        def execute(case):
            called.append(case["scenario_id"])
            return {}
        def score(case, _):
            return {"status":"FAIL" if case["scenario_id"]=="A05-1" else "PASS"}
        r = run_pilot(self.plan, execute, previous=self.prior, score=score, selected=chosen)
        self.assertEqual(called, ["A03-1","A05-1"])
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(r["subbatch_trials"], chosen)
        self.assertEqual([row["status"] for row in r["results"][:7]],
                         ["PASS","NOT_RUN","PASS","NOT_RUN","FAIL","NOT_RUN","SKIPPED"])

    def test_green_subbatch_keeps_full_campaign_denominator(self):
        r = run_pilot(self.plan, lambda _: {}, previous=self.prior,
                      score=lambda *_: {"status":"PASS","goals_satisfied":1}, selected=["A02-1"])
        self.assertEqual((r["status"],r["campaign_status"],r["planned"],r["executed"]), ("PASS","BLOCKED",9,1))

    def test_scope_includes_only_the_selected_business_dependencies(self):
        def case(key, mode="live"):
            return {"id":key, "tool_mode":mode}
        self.assertEqual(expansion_service_scope([case("A14")]), {"open-meteo", "osm"})
        self.assertEqual(expansion_service_scope([case("A04"), case("A06"), case("A10")]),
                         {"open-meteo", "rollinggo", "travel-search"})
        self.assertEqual(expansion_service_scope([case("A28", "fault_injected"), case("A20", "none")]), set())
        self.assertEqual(expansion_service_scope([case("A12")]),
                         {"open-meteo", "osm", "flights", "12306", "travel-search"})
