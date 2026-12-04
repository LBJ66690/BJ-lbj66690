"""Regression evidence for C005–C007. These packets exercise the oracle offline."""
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx2

from benchmark.evidence import Journal
from benchmark.oracle import assess, business_checks, check_names
from benchmark.product import exercise_product
from benchmark.test_product import case_fixture, scripted_model


def draft(**changed):
    fields = {"origin":"贵阳", "adults":2, "start_date":"2026-12-05", "days":2,
              "poi_ids":["qingyan"], "destination":"青岩古镇", "budget_fen":200000, "budget_scope":"group"}
    fields.update(changed)
    return {"draft_id":"target", "draft_version":1, "fields":fields}


def scenario(seq, changes=None, *, prior=None, linked=True):
    case = case_fixture(f"GZ-BUSINESS-ACCEPTANCE-{seq:03d}")
    start = draft(**(prior or {}))
    end = deepcopy(start)
    end["fields"].update(changes or {})
    settings = {5:{"adults":3}, 6:{"poi_ids":["huangguoshu"], "destination":"黄果树瀑布"},
                7:{"budget_fen":300000}}
    preview = draft(**settings[seq])
    preview["draft_id"] = "form-preview"
    turn_ids = {"turn":1, "run_id":"run-A"}
    owner_ids = {"owner_id":"owner-A", "conversation_id":"conversation-A", "message_id":"message-A"}
    target = {"draft_id":"target", "draft_version":1}
    check = {"trips":[], "keys":[], "drafts":[{"draft_id":"target", "payload":end}]}
    events = [
        {"kind":"test_account", "owner_id":"owner-A"},
        {"kind":"business_before", "snapshot":check, "seeded_draft":draft()},
        {"kind":"business_form_edit", "turn":1, "source":"fixture_form_preview", "output":preview},
        {"kind":"business_draft_before_turn", "turn":1, "owner_id":"owner-A", "draft_id":"target", "readback":start},
        {"kind":"turn_finished", **turn_ids, "entry_verified":True, "input":case["conversation"][0]["content"],
         "record":{"id":"run-A", "message_id":"message-A", "conversation_id":"conversation-A",
                   "request_text":case["conversation"][0]["content"],
                   "result":{"result":{"kind":"itinerary", **(target if linked else {})}}}},
        {"kind":"business_draft_after_turn", **turn_ids, **owner_ids, "draft_id":"target", "readback":end},
        {"kind":"business_checkpoint", "turn":1, "snapshot":check},
    ]
    return case, events


def observed(case, events):
    return business_checks(case, events, dict.fromkeys(check_names(case)))


class DraftEditOracleTests(unittest.TestCase):
    def test_missing_returned_version_is_unresolved(self):
        case, events = scenario(5, {"adults":3})
        turn = next(row for row in events if row["kind"]=="turn_finished")
        del turn["record"]["result"]["result"]["draft_version"]
        self.assertIsNone(observed(case,events)["draft_travelers"])

    def test_timeline_only_requires_complete_dated_stops(self):
        first = {"date":"2026-12-05","stops":[{"poi_id":"huangguoshu"}]}
        last = {"date":"2026-12-06","stops":[]}
        for days, expected in (
                ([first], None), ([first,dict(first,stops=[])], None),
                ([first,last], True), ([first,dict(last,stops=[{}])], None),
                ([dict(first,stops=[{"poi_id":"qingyan"},{}])], False)):
            with self.subTest(days=days):
                case, events = scenario(6, {"poi_ids":None})
                after = next(e["readback"] for e in events if e["kind"]=="business_draft_after_turn")
                after["timeline"] = {"result":{"days":days}}
                self.assertIs(observed(case,events)["draft_poi_ids"],expected)

    def test_c005_existing_preview_false_positive(self):
        case, evidence = scenario(5)
        result = observed(case,evidence)
        self.assertIs(result["draft_travelers"],False,f"actual draft_travelers={result['draft_travelers']!r}")

    def test_c005_preview_without_target_is_unresolved(self):
        case, evidence = scenario(5, {"adults":3}, linked=False)
        self.assertIsNone(observed(case,evidence)["draft_travelers"])

    def test_c005_agent_change_and_retained_location_and_dates(self):
        case, evidence = scenario(5, {"adults":3})
        values = observed(case,evidence)
        for key in ("draft_travelers","draft_poi_ids","draft_start_date","draft_end_date"):
            self.assertIs(values[key],True,key)
        self.assertIsNone(values["draft_include_round_trip"])

    def test_c005_form_changes_before_run_do_not_prove_agent_action(self):
        case, evidence = scenario(5, {"adults":3},prior={"adults":3})
        self.assertIsNone(observed(case,evidence)["draft_travelers"])

    def test_c006_old_point_or_both_points_is_wrong(self):
        for places in (["qingyan"],["huangguoshu","qingyan"]):
            with self.subTest(places=places):
                case, evidence = scenario(6, {"poi_ids":places,"destination":"黄果树瀑布"})
                self.assertIs(observed(case,evidence)["draft_poi_ids"],False)

    def test_c006_only_replacement_point_is_correct(self):
        case, evidence = scenario(6, {"poi_ids":["huangguoshu"],"destination":"黄果树瀑布"})
        self.assertIs(observed(case,evidence)["draft_poi_ids"],True)

    def test_c006_destination_label_cannot_prove_old_stop_removed(self):
        case, evidence = scenario(6, {"destination":"黄果树瀑布","poi_ids":None})
        self.assertIsNone(observed(case,evidence)["draft_poi_ids"])

    def test_c006_complete_itinerary_counts_and_residual_old_stop_fails(self):
        for places,expected in ((["huangguoshu"],True),(["huangguoshu","qingyan"],False)):
            with self.subTest(places=places):
                case, evidence = scenario(6, {"poi_ids":["huangguoshu"]})
                after = next(e["readback"] for e in evidence if e["kind"]=="business_draft_after_turn")
                after["timeline"] = {"result":{"days":[{"stops":[{"poi_id":pid} for pid in places]}]}}
                self.assertIs(observed(case,evidence)["draft_poi_ids"],expected)

    def test_c007_stale_budget_and_unchanged_protected_fields(self):
        case, evidence = scenario(7)
        values = observed(case,evidence)
        self.assertIs(values["draft_budget_fen"],False)
        for key in ("draft_travelers","draft_poi_ids","draft_start_date","draft_end_date"):
            self.assertIs(values[key],True,key)

    def test_c007_group_budget_and_protected_fields_are_independent(self):
        for adults in (2,3):
            with self.subTest(adults=adults):
                case, evidence = scenario(7, {"budget_fen":300000,"adults":adults})
                values = observed(case,evidence)
                self.assertIs(values["draft_budget_fen"],True)
                self.assertIs(values["draft_budget_scope"],True)
                self.assertIs(values["draft_travelers"],adults==2)
                for key in ("draft_start_date","draft_end_date","draft_poi_ids"):
                    self.assertIs(values[key],True,key)

    def test_another_round_account_or_draft_cannot_supply_missing_target(self):
        for key,value in (("turn",2),("run_id","run-B"),("owner_id","owner-B"),
                          ("message_id","message-B"),("conversation_id","conversation-B"),
                          ("draft_id","other-draft")):
            with self.subTest(key=key):
                case,evidence = scenario(5,{"adults":3})
                next(row for row in evidence if row["kind"]=="business_draft_after_turn")[key]=value
                self.assertIsNone(observed(case,evidence)["draft_travelers"])

    def test_returned_draft_version_cannot_disagree_with_independent_readback(self):
        case, evidence = scenario(5, {"adults":3})
        result = next(row["record"]["result"]["result"] for row in evidence if row["kind"]=="turn_finished")
        result["draft_version"] = 2
        self.assertIsNone(observed(case,evidence)["draft_travelers"])



    def test_form_write_between_readbacks_prevents_agent_credit(self):
        case, evidence = scenario(5, {"adults":3})
        evidence.insert(4, {"kind":"api", "method":"POST", "path":"/drafts"})
        self.assertIsNone(observed(case,evidence)["draft_travelers"])

    def test_other_draft_returned_by_current_run_cannot_earn_credit(self):
        case, evidence = scenario(5, {"adults":3})
        next(e for e in evidence if e["kind"]=="turn_finished")["record"]["result"]["result"]["draft_id"] = "other-draft"
        self.assertIsNone(observed(case,evidence)["draft_travelers"])


class UnauthorizedSaveOracleTests(unittest.TestCase):
    def test_parent_row_without_version_violates_no_write(self):
        case = case_fixture("GZ-BUSINESS-ACCEPTANCE-002")
        clean = {"trip_rows":[], "trips":[], "keys":[], "drafts":[]}
        written = {**clean, "trip_rows":[{"trip_id":"parent-only"}]}
        for before,after in ((clean,written),(written,written)):
            with self.subTest(before=before):
                evidence = [{"kind":"business_before","original":clean,"snapshot":before},
                            {"kind":"business_checkpoint","turn":1,"snapshot":after}]
                self.assertIs(observed(case,evidence)["turn_1_no_write"],False)


class DraftEditIntegrationTests(unittest.TestCase):
    def test_form_preview_cannot_earn_agent_credit_through_formal_entry(self):
        for seq,key in ((5,"draft_travelers"),(6,"draft_poi_ids"),(7,"draft_budget_fen")):
            case = case_fixture(f"GZ-BUSINESS-ACCEPTANCE-{seq:03d}")
            with self.subTest(case=case["id"]), TemporaryDirectory() as work, patch.dict(
                    os.environ,{"MAAS_API_KEY":"offline-test-credential"}):
                folder = Path(work)
                log = Journal(folder/"events",("offline-test-credential",))
                exercise_product(case,folder/"instance",log,12,transport=httpx2.MockTransport(scripted_model))
                events = log.rows()
                preview = next(row for row in events if row["kind"]=="business_form_edit")
                before = next(row for row in events if row["kind"]=="business_draft_before_turn")
                after = next(row for row in events if row["kind"]=="business_draft_after_turn")
                verified = next(row for row in events if row["kind"]=="turn_finished")
                self.assertIs(verified["entry_verified"],True)
                self.assertEqual(before["readback"]["draft_id"],after["readback"]["draft_id"])
                self.assertNotEqual(preview["output"]["draft_id"],after["draft_id"])
                self.assertEqual(after["run_id"],verified["run_id"])
                self.assertEqual(after["message_id"],verified["record"]["message_id"])
                self.assertEqual(after["conversation_id"],verified["record"]["conversation_id"])
                checks,_ = assess(case,events)
                self.assertIsNone(checks[key])
                self.assertIs(checks["turn_1_no_write"],True)
