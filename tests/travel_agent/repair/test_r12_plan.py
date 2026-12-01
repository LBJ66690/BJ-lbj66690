"""Offline contract checks for R12's frozen plan and live preflight."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.travel_agent.repair_batch_plan import build_batch_plan, load_live_limits, PlanError, FIXTURE


ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 12, 6, 17, 15, tzinfo=timezone.utc)
SMOKE = ["A04", "A06", "A10", "A12", "A23"]
REPEATED = [*SMOKE, "A28"]
LIMITS = {
    "max_model_requests": 80, "max_external_requests": 60,
    "max_output_token_allowance": 400_000, "max_seconds": 900,
}


class BatchPlan(unittest.TestCase):
    def plan(self, *, case_set="all", mode="business_live", ui_mode="fixture"):
        return build_batch_plan(ROOT, mode=mode, case_set=case_set, now=NOW, ui_mode=ui_mode)

    def test_business_plan_has_30_first_runs_then_12_repeats(self):
        plan = self.plan()
        scenarios = plan["scenarios"]
        first, repeat = scenarios[:30], scenarios[30:]
        self.assertEqual(plan["planned"], 42)
        self.assertEqual(len({row["scenario_id"] for row in scenarios}), 42)
        self.assertEqual([row["id"] for row in first[:5]], SMOKE)
        self.assertEqual({row["id"] for row in first}, {f"A{i:02d}" for i in range(1, 31)})
        self.assertTrue(all(row["trial"] == 1 for row in first))
        self.assertEqual([(row["id"], row["trial"]) for row in repeat],
                         [(key, trial) for key in REPEATED for trial in (2, 3)])
        self.assertEqual(plan["expected_goal_count"], sum(len(row["expected_goals"]) for row in scenarios))
        self.assertTrue(all(row["required_outcomes"] and row["assertions"] and row["forbidden_actions"] for row in scenarios))
        self.assertEqual(self.plan(case_set="development")["planned"], 28)
        self.assertEqual(self.plan(case_set="holdout")["planned"], 14)

    def test_smoke_is_only_the_five_first_approved_candidates(self):
        plan = self.plan(case_set="smoke")
        self.assertEqual([s["scenario_id"] for s in plan["scenarios"]], [f"{key}-1" for key in SMOKE])
        self.assertTrue(all(s["stage"] == "smoke" for s in plan["scenarios"]))
        by_key = {s["id"]: s for s in plan["scenarios"]}
        self.assertEqual(by_key["A12"]["preconditions"]["route_origin"]["entity_id"], "shanghai")
        self.assertEqual(by_key["A12"]["preconditions"]["route_origin"]["travel_mode"], "car")
        self.assertEqual(by_key["A12"]["preconditions"]["route_origin"]["coordinates"]["system"], "WGS84")
        self.assertEqual([step["branch"] for step in by_key["A23"]["steps"]],
                         ["transient_timeout", "persistent_timeout"])

    def test_modes_and_dates_are_frozen_in_beijing(self):
        live = self.plan()
        self.assertEqual(live["reference_time"], "2026-12-07T01:15:00+08:00")
        self.assertEqual(live["dates"], {"D1": "2026-12-08", "D2": "2026-12-09", "D3": "2026-12-10",
                                        "D30": "2027-01-06", "NEXT_MONDAY": "2026-12-14"})
        cases = {row["id"]: row for row in live["scenarios"][:30]}
        self.assertEqual({row["id"] for row in cases.values() if row["tool_mode"] == "none"}, {"A01", "A02", "A20"})
        self.assertEqual({row["id"] for row in cases.values() if row["tool_mode"] == "fault_injected"},
                         {"A19", *(f"A{i}" for i in range(21, 29))})
        self.assertEqual({row["model_mode"] for row in cases.values()}, {"live"})
        self.assertEqual(cases["A11"]["steps"][-1]["rule"], "first_valid")
        self.assertEqual(cases["A17"]["preconditions"]["weather_dates"],
                         {"贵阳": "2026-12-08", "青岩": "2026-12-14"})
        self.assertEqual(cases["A21"]["steps"][0]["branch"], "tool_structured_error")
        self.assertEqual(cases["A18"]["steps"][-1]["candidate_ids"], ["fuyu-north-foot", "jiaxiu-entry"])
        self.assertIn("2026-12-09 18:30", cases["A30"]["steps"][0]["text"])
        self.assertIn("已订，请锁定", cases["A30"]["steps"][0]["text"])
        offline = self.plan(mode="offline")
        self.assertEqual(offline["reference_time"], "2026-12-04T10:00:00+08:00")
        self.assertEqual(offline["dates"]["D1"], "2026-12-05")
        self.assertNotIn("live", {row["tool_mode"] for row in offline["scenarios"]})
        offline_cases = {row["id"]: row for row in offline["scenarios"][:30]}
        self.assertEqual(offline_cases["A11"]["steps"][-1]["rule"], "second")
        self.assertEqual(offline_cases["A21"]["steps"][0]["branch"], "malformed_arguments")

    def test_ui_smoke_is_eight_separate_interactions(self):
        for ui_mode in ("live", "fixture"):
            with self.subTest(ui_mode=ui_mode):
                plan = self.plan(case_set="ui-smoke", mode="ui", ui_mode=ui_mode)
                self.assertEqual(plan["planned"], 8)
                self.assertEqual(plan["expected_goal_count"], 8)
                self.assertEqual([row["id"] for row in plan["scenarios"]], [f"UI{i:02d}" for i in range(1, 9)])
                self.assertEqual({row["tool_mode"] for row in plan["scenarios"]}, {ui_mode})
        with self.assertRaisesRegex(PlanError, "^invalid_ui_scope$"):
            self.plan(mode="ui")

    def test_fixture_content_changes_are_rejected(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / FIXTURE
            target.parent.mkdir(parents=True)
            fixture = json.loads((ROOT / FIXTURE).read_bytes())
            fixture["cases"][0]["assertions"].pop()
            target.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
            with self.assertRaisesRegex(PlanError, "^frozen_fixture_mismatch$"):
                build_batch_plan(root, mode="offline", now=NOW)


class ScopedAuthorization(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.budget_file = directory / "budget.json"
        self.authorization_file = directory / "authorization.json"
        self.plan = build_batch_plan(ROOT, mode="business_live", now=NOW, case_set="smoke")
        self.authorization = {
            "gate": "R12", "mode": "business_live", "case_set": "smoke",
            "source": "synthetic unit test fixture",
            "expires_at": (NOW + timedelta(hours=1)).isoformat(), "limits": LIMITS.copy(),
        }
        self.budget = LIMITS.copy()

    def preflight(self, *, plan=None):
        self.authorization_file.write_text(json.dumps(self.authorization), encoding="utf-8")
        self.budget_file.write_text(json.dumps(self.budget), encoding="utf-8")
        return load_live_limits(self.budget_file, self.authorization_file, plan=plan or self.plan, now=NOW)

    def test_absent_or_wrong_batch_authorization_is_blocked(self):
        with self.assertRaisesRegex(PlanError, "^live_authorization_required$"):
            load_live_limits(None, self.authorization_file, plan=self.plan, now=NOW)
        self.assertEqual(self.preflight(), LIMITS)
        self.authorization["gate"] = "R02"
        with self.assertRaisesRegex(PlanError, "^authorization_scope_mismatch$"):
            self.preflight()
        self.authorization["gate"] = "R12"
        all_plan = build_batch_plan(ROOT, mode="business_live", now=NOW)
        with self.assertRaisesRegex(PlanError, "^authorization_scope_mismatch$"):
            self.preflight(plan=all_plan)

    def test_live_browser_scope_needs_its_own_authorization(self):
        live_ui = build_batch_plan(ROOT, mode="ui", now=NOW, case_set="ui-smoke", ui_mode="live")
        with self.assertRaisesRegex(PlanError, "^authorization_scope_mismatch$"):
            self.preflight(plan=live_ui)
        self.authorization.update(mode="ui", case_set="ui-smoke", ui_mode="live")
        self.assertEqual(self.preflight(plan=live_ui), LIMITS)
        fixture_ui = build_batch_plan(ROOT, mode="ui", now=NOW, case_set="ui-smoke", ui_mode="fixture")
        with self.assertRaisesRegex(PlanError, "^live_budget_invalid_for_fixture$"):
            self.preflight(plan=fixture_ui)

    def test_budget_is_numeric_bounded_and_zero_is_a_hard_external_cap(self):
        self.budget["max_external_requests"] = 0
        self.assertEqual(self.preflight()["max_external_requests"], 0)
        self.budget["max_model_requests"] = 0
        with self.assertRaisesRegex(PlanError, "^invalid_budget_limit$"):
            self.preflight()
        self.budget["max_model_requests"] = True
        with self.assertRaisesRegex(PlanError, "^invalid_budget_limit$"):
            self.preflight()
        self.budget["max_model_requests"] = LIMITS["max_model_requests"] + 1
        with self.assertRaisesRegex(PlanError, "^budget_exceeds_authorization$"):
            self.preflight()

    def test_expired_or_insufficient_authorization_window_is_blocked(self):
        self.authorization["expires_at"] = NOW.isoformat()
        with self.assertRaisesRegex(PlanError, "^authorization_expired$"):
            self.preflight()
        self.authorization["expires_at"] = (NOW + timedelta(seconds=LIMITS["max_seconds"] - 1)).isoformat()
        with self.assertRaisesRegex(PlanError, "^budget_exceeds_authorization_window$"):
            self.preflight()

    def test_cost_cap_without_reliable_pricing_is_blocked(self):
        self.budget["max_cost"] = 1
        with self.assertRaisesRegex(PlanError, "^reliable_cost_estimate_unavailable$"):
            self.preflight()
        self.budget["max_cost"] = None
        self.assertEqual(self.preflight(), LIMITS)


    def test_duplicate_limit_keys_do_not_silently_override_a_cap(self):
        self.preflight()
        payload = json.dumps(LIMITS)
        self.budget_file.write_text(payload.replace("{", '{"max_external_requests": 0,', 1),
                                    encoding="utf-8")
        with self.assertRaisesRegex(PlanError, "^invalid_live_authorization_record$"):
            load_live_limits(self.budget_file, self.authorization_file, plan=self.plan, now=NOW)
