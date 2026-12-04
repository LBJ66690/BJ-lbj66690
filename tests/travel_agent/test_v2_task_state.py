"""Model task updates share the scoped TaskState and checked readback."""
import unittest

from backend.agent.run_completion import unfinished_goals
from backend.agent.task_state import TaskState
from backend.tools.registry import MCPRegistryError


class ScopedTaskUpdates(unittest.TestCase):
    allowed = {"weather.forecast", "map.route", "fare.summary"}

    def task(self, version, scope=1):
        task = TaskState("conversation", f"run-{version}", version, ())
        task.bind_scope(scope, f"msg-{version}")
        return task

    def create(self):
        task = self.task(1)
        task.register([
            {"capability_id": "weather.forecast", "depends_on": [],
             "inputs": {"place": "青岩古镇", "date": "2026-12-05"}},
            {"capability_id": "map.route", "depends_on": []},
            {"capability_id": "fare.summary", "depends_on": ["map.route"]},
        ], allowed=self.allowed)
        return task

    def test_cancel_blocks_dispatch_and_survives_an_unrelated_turn(self):
        first = self.create()
        weather = first.ticket("weather_forecast", {"place": "青岩古镇", "date": "2026-12-05"})
        first.observe("weather_forecast", {"status": "ok", "evidence_id": "weather-receipt"}, ticket=weather)
        old = first.snapshot()
        next_turn = self.task(2)
        next_turn.retain_cancellations(old)
        target = first.goals["map.route"].goal_id
        result = next_turn.register([], allowed=self.allowed, previous=old, updates=[
            {"goal_id": target, "op": "cancel", "source_message_id": "msg-2"}
        ], available_refs={"weather-receipt"})
        self.assertEqual(result["retained_evidence"], {"weather.forecast": ["weather-receipt"]})
        self.assertEqual(next_turn.goals["map.route"].status, "cancelled")
        self.assertEqual(next_turn.goals["fare.summary"].blocked_reason, "dependency_cancelled")
        self.assertFalse(next_turn.permits("route"))
        self.assertFalse(next_turn.permits("cost_summary"))
        self.assertNotIn(target, {g["goal_id"] for g in unfinished_goals(next_turn)})

        later = self.task(4)
        later.retain_cancellations(next_turn.snapshot())
        self.assertFalse(later.permits("route"))
        self.assertEqual(later.goals["map.route"].goal_id, target)
        self.assertIsNone(later.continuation(next_turn.snapshot()))
        with self.assertRaises(MCPRegistryError):
            later.register([{"capability_id": "map.route", "depends_on": []}], allowed=self.allowed)

    def test_replace_clears_evidence_and_binds_new_input_and_receipt(self):
        task = self.create()
        old_id = task.goals["weather.forecast"].goal_id
        old_args = {"place": "青岩古镇", "date": "2026-12-05"}
        late = task.ticket("weather_forecast", old_args)
        task.observe("weather_forecast", {"status": "ok", "evidence_id": "old"}, ticket=late)
        result = task.register([], allowed=self.allowed, updates=[
            {"goal_id": old_id, "op": "replace", "source_message_id": "msg-1",
             "inputs": {"place": "青岩古镇", "date": "2026-12-06"}}
        ])
        self.assertEqual(result["invalidated_evidence"], ["old"])
        self.assertNotEqual(task.goals["weather.forecast"].goal_id, old_id)
        task.observe("weather_forecast", {"status": "ok", "evidence_id": "late"}, ticket=late)
        self.assertEqual(task.goals["weather.forecast"].status, "pending")
        with self.assertRaises(MCPRegistryError):
            task.ticket("weather_forecast", old_args)
        ticket = task.ticket("weather_forecast", {"place": "青岩古镇", "date": "2026-12-06"})
        task.observe("weather_forecast", {"status": "ok", "evidence_id": "fresh"}, ticket=ticket)
        self.assertEqual(task.goals["weather.forecast"].evidence_ids, ["fresh"])

    def test_updates_atomic_across_source_scope_and_dependency_errors(self):
        task = self.create()
        weather = task.goals["weather.forecast"].goal_id
        route = task.goals["map.route"].goal_id
        old = task.snapshot()
        with self.assertRaises(MCPRegistryError):
            task.register([], allowed=self.allowed, updates=[
                {"goal_id": weather, "op": "cancel", "source_message_id": "msg-1"},
                {"goal_id": route, "op": "replace", "source_message_id": "foreign"}
            ])
        self.assertEqual(task.snapshot(), old)
        with self.assertRaises(MCPRegistryError):
            task.register([], allowed=self.allowed, updates=[
                {"goal_id": route, "op": "replace", "source_message_id": "msg-1",
                 "depends_on": ["fare.summary"]}
            ])
        self.assertEqual(task.snapshot(), old)
        other = self.task(2, scope=2)
        self.assertIsNone(other.continuation(old))
        with self.assertRaises(MCPRegistryError):
            other.register([], allowed=self.allowed, previous=old, updates=[
                {"goal_id": route, "op": "cancel", "source_message_id": "msg-2"}
            ])
        self.assertFalse(other.goals)

    def test_only_bound_receipt_satisfies_registered_goal(self):
        task = self.create()
        task.observe("weather_forecast", {"status": "ok", "evidence_id": "unbound"})
        self.assertEqual(task.goals["weather.forecast"].status, "pending")
        ticket = task.ticket("weather_forecast", {"place": "青岩古镇", "date": "2026-12-05"})
        other = self.task(2)
        other.goals.update(task.goals)
        other.observe("weather_forecast", {"status": "ok", "evidence_id": "other-run"}, ticket=ticket)
        self.assertEqual(task.goals["weather.forecast"].status, "pending")

    def test_unavailable_old_receipt_never_schedules_a_new_lookup_by_itself(self):
        old = self.create()
        ticket = old.ticket("weather_forecast", {"place": "青岩古镇", "date": "2026-12-05"})
        old.observe("weather_forecast", {"status": "ok", "evidence_id": "expired"}, ticket=ticket)
        next_turn = self.task(2)
        result = next_turn.register([], allowed=self.allowed, previous=old.snapshot(), updates=[
            {"goal_id": old.goals["map.route"].goal_id, "op": "cancel", "source_message_id": "msg-2"}
        ], available_refs=set())
        self.assertEqual(result["retained_evidence"], {})
        self.assertEqual(result["invalidated_evidence"], ["expired"])
        self.assertFalse(next_turn.permits("weather_forecast"))

    def test_same_capability_second_input_cannot_replace_completed_binding(self):
        task = self.task(1)
        task.register([{"capability_id": "weather.forecast", "depends_on": []}], allowed=self.allowed)
        first = task.ticket("weather_forecast", {"place": "青岩古镇", "date": "2026-12-05"})
        second = task.ticket("weather_forecast", {"place": "花溪公园", "date": "2026-12-05"})
        self.assertNotEqual(first.inputs_sha256, second.inputs_sha256)
        task.observe("weather_forecast", {"status": "ok", "evidence_id": "first"}, ticket=first)
        task.observe("weather_forecast", {"status": "ok", "evidence_id": "second"}, ticket=second)
        self.assertEqual(task.goals["weather.forecast"].evidence_ids, ["first"])

    def test_explicit_selection_requires_matching_trip_scope(self):
        old = self.create().snapshot()
        task, _ = TaskState.for_place_choice(
            "conversation", "new", 2, old, {"id": "x"}, "new-evidence", set(),
            trip_context_id=2, source_message_id="msg-2")
        self.assertFalse(task.goals)
