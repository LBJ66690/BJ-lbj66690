"""Planning uses the accepted trip calendar and one Beijing time anchor."""
from datetime import datetime
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from backend.agent.planning import PlanInput, TripPlanner, plan_intent


FRIDAY = datetime.fromisoformat("2026-12-04T02:00:00+00:00")
BEIJING_SATURDAY = datetime.fromisoformat("2026-12-04T16:30:00+00:00")


class PreviewCaptured(Exception):
    """Stop after validating the exact inputs going to the real preview boundary."""


class PlanningDates(unittest.IsolatedAsyncioTestCase):
    def planner(self, time, plans):
        preview = Mock(side_effect=PreviewCaptured)
        planner = TripPlanner(None, SimpleNamespace(clock=lambda: time, preview_trip=preview))
        selection = {"destination": "贵阳", "start_date": None, "days": None,
                     "adults": 2, "children": 0, "plans": plans}
        planner.select = AsyncMock(return_value=(selection, planner.points))
        return planner, preview

    async def test_relative_date_uses_the_planning_clock_across_utc_date_boundary(self):
        planner, preview = self.planner(BEIJING_SATURDAY, [["jiaxiulou"]])
        with self.assertRaises(PreviewCaptured):
            await planner.draft(None, "fixture-owner", "明天起在贵阳玩1天", (), None, {"tools": []})
        self.assertEqual(preview.call_args.args[1]["start_date"], "2026-12-06")

    async def test_range_sets_inclusive_plan_length_without_model_invention(self):
        planner, preview = self.planner(FRIDAY, [["jiaxiulou"], ["qingyan"], ["qianling-park"]])
        question = "请安排12月5日至12月7日的贵阳行程。"
        self.assertTrue(plan_intent(question))
        with self.assertRaises(PreviewCaptured):
            await planner.draft(None, "fixture-owner", question, (), None, {"tools": []})
        self.assertEqual(preview.call_args.args[1]["start_date"], "2026-12-05")
        self.assertEqual(preview.call_args.args[1]["days"], 3)

    async def test_long_range_rejected_before_model_or_preview(self):
        planner, preview = self.planner(FRIDAY, [])
        with self.assertRaises(PlanInput) as raised:
            await planner.draft(None, "fixture-owner", "请安排12月5日至12月20日的贵阳行程。", (), None,
                                {"tools": []})
        self.assertEqual(raised.exception.field, "days")
        planner.select.assert_not_awaited()
        preview.assert_not_called()

    async def test_conflicting_range_and_duration_require_a_clarification(self):
        planner, preview = self.planner(FRIDAY, [])
        question = "请安排12月5日至12月7日的贵阳行程，只安排2天。"
        with self.assertRaises(PlanInput) as raised:
            await planner.draft(None, "fixture-owner", question, (), None, {"tools": []})
        self.assertEqual(raised.exception.field, "days")
        self.assertEqual(str(raised.exception).count("？"), 1)
        planner.select.assert_not_awaited()
        preview.assert_not_called()

    async def test_weekday_return_deadline_is_resolved_by_same_planning_clock(self):
        planner, _ = self.planner(FRIDAY, [])
        point, deadline, buffer = planner.written_deadline("下周一18:00前必须到贵阳北站。",
                                                           {"start_date": "2026-12-05", "days": 2})
        self.assertEqual((point.id, deadline, buffer), ("guiyang-north", "2026-12-07T18:00:00+08:00", 0))
