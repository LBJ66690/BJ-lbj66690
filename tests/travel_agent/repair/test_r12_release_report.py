"""The R12 index counts frozen goals and keeps the online and injected layers distinct."""
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.travel_agent.repair_batch_plan import build_batch_plan
from scripts.travel_agent.repair_release_report import build_report


class ReleaseAcceptance(unittest.TestCase):
    def test_frozen_denominator_and_honest_goal_counts(self):
        tmp = Path(self.enterContext(TemporaryDirectory()))
        pilot = tmp / "pilot"
        attempt = pilot / "attempt-01" / "first"
        attempt.mkdir(parents=True)
        root = Path.cwd()
        plan = build_batch_plan(root, mode="business_live", case_set="smoke",
                                now=datetime(2026,12,1,12,tzinfo=timezone.utc))

        def save(path, packet):
            path.write_text(json.dumps(packet, ensure_ascii=False), encoding="utf8")
            return path

        save(attempt / "plan.json", plan)
        save(attempt / "summary.json", {
            "gate":"R12", "mode":"business_live", "run_id":"first", "model_http_requests":3,
            "observable_external_requests":4, "results":[
                {"scenario_id":"A04-1","executed":True,"status":"PASS",
                 "goal_checks":{"weather":True,"hotel":False,"invented":True}},
                {"scenario_id":"A06-1","executed":False,"status":"SKIPPED","reason":"pilot_stopped"}
            ]})
        offline = save(tmp / "offline.json", {"status":"PASS","tests_run":5})
        browser = save(tmp / "fixture.json", {"status":"PASS"})

        repeated = attempt.parent / '..' / attempt.parent.name / attempt.name / 'summary.json'
        packet = build_report(root, pilot, offline, browser, business_evidence=[repeated])
        self.assertEqual((packet["planned"], packet["expected_goal_count"]), (42,108))
        self.assertEqual((packet["executed"], packet["goals_satisfied"]), (1,1))
        self.assertEqual(packet["case_counts"], {"PASS":0,"FAIL":1,"BLOCKED":0,"SKIPPED":1,"NOT_RUN":40})
        self.assertEqual(packet["observable_external_requests"], 4)
        self.assertEqual(packet["ui_fixture"]["status"], "PASS")
        self.assertEqual(packet["ui_live"]["status"], "NOT_RUN")
        self.assertEqual(packet["status"], "BLOCKED")

    def test_every_preregistered_trial_maps_to_an_executor_and_scorer(self):
        from scripts.travel_agent.repair_live_eval import _case_handlers

        root = Path.cwd()
        plan = build_batch_plan(root, mode="business_live", now=datetime(2026,12,1,tzinfo=timezone.utc))
        for ident in {case["id"] for case in plan["scenarios"]}:
            with self.subTest(ident=ident):
                execute, score = _case_handlers(ident)
                self.assertTrue(callable(execute))
                self.assertTrue(callable(score))
