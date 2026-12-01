"""Regression coverage for reusing completed goals across turns."""
import unittest

from backend.agent.task_state import TaskState


class PriorGoalDependencies(unittest.TestCase):
    def test_followup_omits_a_dependency_and_registers_independent_goals(self):
        hotel, route, weather, notice = "hotel.search", "map.route", "weather.forecast", "notice.verify"
        prior = TaskState("conversation", "first", 1, [(key, {}, None) for key in (hotel, route, weather, notice)])
        prior.register([{"capability_id": hotel, "depends_on": [route]}])
        prior.goals[route].status = "satisfied"
        prior.goals[hotel].status = "satisfied"
        prior.goals[hotel].evidence_ids = ["e-hotel-from-first-turn"]

        followup = TaskState("conversation", "second", 2, [(key, {}, None) for key in (hotel, weather, notice)],
                             prior.snapshot())
        followup.register([{"capability_id": weather, "depends_on": []},
                           {"capability_id": notice, "depends_on": []}])

        reused = followup.goals[hotel]
        self.assertEqual(reused.status, "satisfied")
        self.assertEqual(reused.evidence_ids, ["e-hotel-from-first-turn"])
        self.assertEqual(reused.depends_on, [])
        self.assertTrue(followup.ready(followup.goals[weather]))
        self.assertTrue(followup.ready(followup.goals[notice]))
        self.assertFalse(followup.permits("hotel_search"))

    def test_followup_keeps_the_dependency_among_retained_goals(self):
        hotel, route, weather = "hotel.search", "map.route", "weather.forecast"
        prior = TaskState("conversation", "first", 1, [(key, {}, None) for key in (hotel, route, weather)])
        prior.register([{"capability_id": hotel, "depends_on": [route]}])
        prior.goals[route].status = "satisfied"
        prior.goals[hotel].status = "satisfied"

        followup = TaskState("conversation", "second", 2, [(key, {}, None) for key in (hotel, route, weather)],
                             prior.snapshot())
        followup.register([{"capability_id": weather, "depends_on": []}])

        self.assertEqual(followup.goals[hotel].depends_on, [followup.goals[route].goal_id])
        self.assertTrue(followup.ready(followup.goals[weather]))
