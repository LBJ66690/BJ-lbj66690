"""Auth errors are terminal in the planner and revision model consumers."""
from datetime import datetime, timezone
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from backend.agent.planning import PlanInput, TripPlanner
from backend.agent.revisions import model_choice


class AuthReview(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.turn = AsyncMock()
        self.chat = SimpleNamespace(model=SimpleNamespace(turn=self.turn))
        self.application = SimpleNamespace(clock=lambda: datetime(2026, 12, 4, tzinfo=timezone.utc))
        self.trace = {"model": []}

    async def select(self):
        return await TripPlanner(self.chat, self.application).select("贵阳两天", (), {}, self.trace, None)

    async def revise(self):
        return await model_choice(self.chat, self.trace, None, "第1天换个景点",
                                  "attraction", [{"id": "test-spot"}])

    def prepare(self, *packets):
        self.turn.reset_mock()
        self.turn.side_effect = packets
        self.trace = {"model": []}

    async def test_plan_auth_failure_is_not_resent(self):
        for status, code in ((401, "auth_failed"), (403, "forbidden")):
            with self.subTest(status=status):
                denied = (status, {"error": {"code": code, "message": "private-test-detail"}})
                self.prepare(denied, denied)
                with self.assertRaises(PlanInput):
                    await self.select()
                self.assertEqual(self.turn.await_count, 1)
                self.assertEqual(self.trace["model"][0]["error"], code)
                self.assertNotIn("private-test-detail", repr(self.trace))

    async def test_revision_auth_failure_is_not_resent(self):
        for status, code in ((401, "auth_failed"), (403, "forbidden")):
            with self.subTest(status=status):
                denied = (status, {"error": {"code": code, "message": "private-test-detail"}})
                self.prepare(denied, denied)
                self.assertIsNone(await self.revise())
                self.assertEqual(self.turn.await_count, 1)
                self.assertEqual(self.trace["model"][0]["error"], code)
                self.assertNotIn("private-test-detail", repr(self.trace))

    async def test_final_provider_error_is_not_treated_as_a_format_error(self):
        for status, code in ((429, "rate_limited"), (503, "service_unavailable"), (400, "bad_request")):
            for invoke in (self.select, self.revise):
                with self.subTest(status=status, consumer=invoke.__name__):
                    failure = (status, {"error": {"code": code, "retry_after": 30}})
                    self.prepare(failure, failure)
                    if invoke == self.select:
                        with self.assertRaises(PlanInput):
                            await invoke()
                    else:
                        self.assertIsNone(await invoke())
                    self.assertEqual(self.turn.await_count, 1)
                    self.assertEqual(self.trace["model"][0]["error"], code)

    async def test_auth_status_survives_a_malformed_error_envelope(self):
        for invoke in (self.select, self.revise):
            with self.subTest(consumer=invoke.__name__):
                failure = (401, ["private-test-detail"])
                self.prepare(failure, failure)
                if invoke == self.select:
                    with self.assertRaises(PlanInput):
                        await invoke()
                else:
                    self.assertIsNone(await invoke())
                self.assertEqual(self.turn.await_count, 1)
                self.assertEqual(self.trace["model"][0]["error"], "auth_failed")
                self.assertNotIn("private-test-detail", repr(self.trace))

    async def test_final_transport_exception_does_not_restart_model_requests(self):
        for error in (TimeoutError(), RuntimeError("private-test-detail")):
            for invoke in (self.select, self.revise):
                with self.subTest(error=type(error).__name__, consumer=invoke.__name__):
                    self.prepare(error, error)
                    if invoke == self.select:
                        with self.assertRaises(PlanInput):
                            await invoke()
                    else:
                        self.assertIsNone(await invoke())
                    self.assertEqual(self.turn.await_count, 1)
                    self.assertNotIn("private-test-detail", repr(self.trace))

    async def test_format_rejection_still_allows_one_reformulation(self):
        incompatible = (400, {"error": {"code": "unsupported_response_format"}})
        selection = {"plans": [["jiaxiulou"]]}
        decision = {"action": "attraction", "choice": "test-spot", "arrival": None, "departure": None}

        def completed(value):
            return (200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}]})

        for first_reply in (incompatible, (200, {"choices": []})):
            for invoke, expected in ((self.select, selection), (self.revise, decision)):
                with self.subTest(consumer=invoke.__name__):
                    self.prepare(first_reply, completed(expected))
                    result = await invoke()
                    self.assertEqual(result[0] if invoke == self.select else result, expected)
                    self.assertEqual(self.turn.await_count, 2)
                    first, second = self.turn.await_args_list
                    self.assertIn("tools", first.kwargs)
                    self.assertEqual(second.kwargs["response_format"], {"type": "json_object"})
