from copy import deepcopy
import unittest

from jsonschema import Draft202012Validator

from backend.agent import memory
from backend.agent.memory_patch import APPLY_MEMORY_PATCH_SPEC, MemoryPatch, MemoryPatchError


class MemoryPatchTests(unittest.TestCase):
    def setUp(self):
        self.initial = {"version": 7, **memory.empty_state()}
        self.text = "确认单写西门。全团预算5000元。如果能到7000元再讨论。"
        self.session = MemoryPatch(self.initial, source_message_id="m_current",
                                   source_text=self.text, created_at="2026-12-04T19:00:00+08:00")

    def operation(self, field="destination", value="西门", quote="确认单写西门", **extra):
        return {"op": "set", "field": field, "value": value, "quote": quote,
                "source_message_id": "m_current", "semantic_status": "explicit_correction", **extra}

    def apply(self, *operations):
        return self.session.apply({"base_version": 7, "operations": list(operations)})

    def test_exact_source_persists_without_form_authorization(self):
        view = self.session.state
        receipt = self.apply(self.operation())
        self.assertEqual(receipt["applied_fields"], ["destination"])
        self.assertIs(self.session.state, view)
        self.assertEqual(view["slots"]["destination"], {"value": "西门", "source": "message",
            "message_id": "m_current", "quote": "确认单写西门", "state_version": 7,
            "semantic_status": "explicit_correction", "recorded_at": "2026-12-04T19:00:00+08:00"})
        self.assertEqual(self.initial["slots"], {})
        self.assertTrue(self.apply(self.operation())["duplicate"])
        self.assertEqual(len(self.session.payloads), 1)

    def test_repeating_legacy_start_date_can_supply_the_missing_source(self):
        initial = deepcopy(self.initial)
        initial["slots"]["start_date"] = {"value": "2026-12-05", "source": "message", "message_id": "m_legacy",
                                         "recorded_at": "2026-12-04T12:00:00+08:00"}
        self.session = MemoryPatch(initial, source_message_id="m_current", source_text="确认12月5日出发。",
                                   created_at="2026-12-04T19:00:00+08:00")
        receipt = self.apply(self.operation("start_date", "2026-12-05", "12月5日出发"))
        self.assertEqual(receipt["applied_fields"], ["start_date"])
        self.assertEqual(self.session.state["slots"]["start_date"]["quote"], "12月5日出发")
        self.assertEqual(self.session.changed_fields, set())

    def test_bad_second_operation_rolls_back_batch(self):
        before = deepcopy(self.session.state)
        with self.assertRaises(MemoryPatchError) as result:
            self.apply(self.operation(), self.operation("budget_yuan", 5000, "不存在"))
        self.assertEqual(result.exception.detail["code"], "invalid_memory_source")
        self.assertEqual(self.session.state, before)
        self.assertEqual(self.session.payloads, ())

    def test_model_schema_enforces_field_values_and_retraction(self):
        validator = Draft202012Validator(APPLY_MEMORY_PATCH_SPEC["input_schema"])
        for field, valid_value, invalid_value in (
            ("must_visit", "西门、北门", ["西门", "北门"]),
            ("excluded_places", "东门", ["东门"]),
            ("days", 5, "5"),
            ("child_ages", [0, 17], [18]),
            ("budget_scope", "group", "全团"),
            ("start_date", "2026-12-07", "12月7日"),
        ):
            with self.subTest(field=field):
                item = self.operation(field, valid_value)
                self.assertTrue(validator.is_valid({"base_version": 7, "operations": [item]}))
                item["value"] = invalid_value
                self.assertFalse(validator.is_valid({"base_version": 7, "operations": [item]}))
        item.update(op="retract", semantic_status="explicit_retraction")
        self.assertFalse(validator.is_valid({"base_version": 7, "operations": [item]}))
        del item["value"]
        self.assertTrue(validator.is_valid({"base_version": 7, "operations": [item]}))

    def test_bad_place_value_returns_schema_without_partial_write(self):
        for field in ("must_visit", "excluded_places"):
            with self.subTest(field=field), self.assertRaises(MemoryPatchError) as result:
                self.apply(self.operation(), self.operation(field, ["西门"]))
            detail = result.exception.detail
            self.assertEqual(detail["code"], "invalid_memory_value")
            self.assertEqual(detail["field"], field)
            self.assertEqual(detail.get("expected", {}).get("type"), "string")
            self.assertEqual(self.session.state["slots"], {})
            self.assertEqual(self.session.payloads, ())
        self.apply(self.operation("must_visit", "西门、东门"))
        self.assertEqual(self.session.state["slots"]["must_visit"]["value"], "西门、东门")

    def test_hypothesis_and_suggestion_do_not_replace_facts(self):
        self.apply(self.operation("budget_yuan", 5000, "全团预算5000元"))
        receipt = self.apply(self.operation("budget_yuan", 7000, "如果能到7000元再讨论",
                                           semantic_status="hypothesis"))
        self.assertEqual(receipt["skipped_fields"], ["budget_yuan"])
        self.assertEqual(self.session.state["slots"]["budget_yuan"]["value"], 5000)

    def test_rejects_stale_version_untrusted_message_unknown_field_and_bad_types(self):
        for patch in [
            {"base_version": 6, "operations": [self.operation()]},
            {"base_version": 7, "operations": [self.operation(source_message_id="old")]},
            {"base_version": 7, "operations": [self.operation("confirmed_input", True)]},
            {"base_version": 7, "operations": [self.operation("children", True)]},
        ]:
            with self.subTest(patch=patch), self.assertRaises(MemoryPatchError):
                self.session.apply(patch)

    def test_derived_date_retract_and_versioned_candidate_invalidation(self):
        self.apply(self.operation("start_date", "2026-12-07"), self.operation("days", 3))
        self.assertEqual(self.session.state["slots"]["end_date"]["value"], "2026-12-09")
        self.assertEqual(self.session.state["quote_context_versions"]["taxi"], 7)
        self.assertEqual(self.session.state["slots"]["end_date"]["source"], "derived")

    def test_locks_and_confirmed_form_values_cannot_be_overwritten(self):
        self.session.state["trip_ref"] = {"locked_items": ["booking"]}
        with self.assertRaises(MemoryPatchError) as error:
            self.apply(self.operation())
        self.assertEqual(error.exception.detail["code"], "locked_trip_condition")
        self.session.state["slots"]["budget_yuan"] = {
            "value": 2000, "source": "form_patch", "confirmed_input": True}
        with self.assertRaises(MemoryPatchError) as error:
            self.apply(self.operation("budget_yuan", 5000, "全团预算5000元"))
        self.assertEqual(error.exception.detail["code"], "confirmed_form_conflict")

    def test_explicit_form_path_ignores_natural_language(self):
        memory.update_structured(self.initial, 7, message_id="m_current",
                                 stamp="2026-12-04T19:00:00+08:00",
                                 patch={"form_version": 7, "changes": {"budget_yuan": 4000}})
        self.assertEqual(self.initial["slots"]["budget_yuan"]["value"], 4000)
        self.assertTrue(self.initial["slots"]["budget_yuan"]["confirmed_input"])

    def test_only_affected_candidate_results_are_invalidated(self):
        state = self.session.state
        state["structured_results"] = {
            "wrong": {"task_type": "map_route", "parameters": {"destination": "东门"}},
            "same": {"task_type": "map_route", "parameters": {"destination": "西门"}},
            "local": {"task_type": "local_notice", "parameters": {}},
        }
        state["selected_query_candidate"] = {"query_id": "wrong"}
        state["candidate_context_refs"] = [{"category": "hotel", "source_run_id": "local"}]
        state["waiting_choice"] = {"task": "taxi_quote", "status": "waiting", "context_id": "ctx"}
        self.apply(self.operation())
        self.assertEqual(set(state["structured_results"]), {"same", "local"})
        self.assertNotIn("selected_query_candidate", state)
        self.assertEqual(state["waiting_choice"], {"task": "taxi_quote", "status": "invalidated"})
        self.assertEqual(len(state["candidate_context_refs"]), 1)

    def test_retraction_keeps_independently_recorded_party_facts(self):
        state = self.session.state
        state["slots"].update(adults={"value": 2}, children={"value": 1}, travelers_total={"value": 3})
        item = self.operation("travelers_total")
        item.update(op="retract", semantic_status="explicit_retraction")
        item.pop("value")
        self.apply(item)
        self.assertEqual(memory.slot_values(state), {"adults": 2, "children": 1})

    def test_total_does_not_leave_conflicting_verified_party(self):
        state = self.session.state
        state["slots"].update(adults={"value": 2, "source": "form_patch", "confirmed_input": True},
                               children={"value": 1, "source": "form_patch", "confirmed_input": True},
                               travelers_total={"value": 3})
        with self.assertRaises(MemoryPatchError) as result:
            self.apply(self.operation("travelers_total", 4))
        self.assertEqual(result.exception.detail["code"], "inconsistent_traveler_count")
        self.assertEqual(memory.slot_values(state)["travelers_total"], 3)
