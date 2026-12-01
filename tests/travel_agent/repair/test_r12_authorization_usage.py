"""R12 usage is cumulative for an authorization even when it is retried."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from scripts.travel_agent.repair_batch_plan import PlanError


class AuthorizationUsage(unittest.TestCase):
    limits = {"max_model_requests": 7, "max_external_requests": 6,
              "max_output_token_allowance": 4000, "max_seconds": 40}

    def record(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "authorized.json"
        path.write_text(json.dumps({"limits": self.limits}), encoding="utf8")
        return root, path

    def test_receipts_deduct_dispatch_tokens_and_time_before_retry(self):
        from scripts.travel_agent.repair_authorization_usage import reserve_authorized_run

        root, path = self.record()
        with reserve_authorized_run(path, self.limits, root / "first") as receipt:
            receipt.finish({"model_http_requests": 2, "observable_external_requests": 3, "elapsed_ms": 1201,
                            "usage": {"reserved_output_tokens": 1000}})
        with self.assertRaisesRegex(PlanError, "authorization_budget_spent"):
            with reserve_authorized_run(path, self.limits, root / "second"):
                self.fail("full authorization was reusable")
        remaining = {"max_model_requests": 5, "max_external_requests": 3,
                     "max_output_token_allowance": 3000, "max_seconds": 38}
        with reserve_authorized_run(path, remaining, root / "third") as receipt:
            receipt.finish({"model_http_requests": 0, "external_business_requests": 0, "elapsed_ms": 12})

    def test_active_or_interrupted_execution_does_not_make_budget_reusable(self):
        from scripts.travel_agent.repair_authorization_usage import reserve_authorized_run

        root, path = self.record()
        with self.assertRaisesRegex(RuntimeError, "simulated crash"):
            with reserve_authorized_run(path, self.limits, root / "first"):
                with self.assertRaisesRegex(PlanError, "authorization_in_use"):
                    with reserve_authorized_run(path, self.limits, root / "overlap"):
                        self.fail("second process reserved the active authorization")
                raise RuntimeError("simulated crash")
        with self.assertRaisesRegex(PlanError, "authorization_budget_spent"):
            with reserve_authorized_run(path, self.limits, root / "after-crash"):
                self.fail("unreconciled reservation released")
