"""The itinerary wire contract and HTML export preserve model time blocks."""
import unittest
from types import SimpleNamespace

from travel_contract import ContractError, REPLY, _validate_timeline
from travel_guidebook import render_book

DATE = "2026-12-08"
SECOND = "2026-12-09"


def day_with_rest(day=DATE):
    return {
        "date": day,
        "day_id": day,
        "window": {"starts_at": day + "T11:00:00+08:00", "ends_at": day + "T18:30:00+08:00"},
        "stops": [],
        "next_stop_id": None,
        "time_blocks": [
            {"block_id": day + "-lunch", "kind": "meal", "starts_at": day + "T12:00:00+08:00",
             "ends_at": day + "T13:00:00+08:00", "location_ref": None, "source": "model_proposal"},
            {"block_id": day + "-rest", "kind": "rest", "starts_at": day + "T13:00:00+08:00",
             "ends_at": day + "T14:30:00+08:00", "location_ref": None, "source": "model_proposal"},
        ],
        "lodging_plan": {"area_hint": "甲秀楼附近 <待确认>", "same_as_previous": day == SECOND,
                         "source": "model_proposal"},
    }


def result_for(*days):
    return {"kind": "itinerary", "data_mode": "snapshot", "days": list(days),
            "map_points": [], "pending": [],
            "budget": {"items": [], "cap_fen": None, "known_lower_fen": 0, "total_fen": None,
                       "missing_costs": []}}


class PlanningProjection(unittest.TestCase):
    def test_contract_supports_no_visit_and_rejects_overlapping_blocks(self):
        first, second = day_with_rest(), day_with_rest(SECOND)
        day_schema = REPLY.schema["$defs"]["itinerary"]["properties"]["days"]["items"]
        REPLY.evolve(schema=day_schema).validate(first)
        result = result_for(first, second)
        _validate_timeline(result)
        first["time_blocks"][1]["starts_at"] = DATE + "T12:59:00+08:00"
        with self.assertRaisesRegex(ContractError, "overlapping_activities"):
            _validate_timeline(result)

    def test_return_anchor_uses_final_rest_end_without_inventing_location(self):
        from travel_contract import planned_return_origin

        day = day_with_rest()
        self.assertEqual(planned_return_origin(day), ("start-unconfirmed", DATE + "T14:30:00+08:00"))
        day["time_blocks"][-1]["location_ref"] = "lodging-entry"
        self.assertEqual(planned_return_origin(day), ("lodging-entry", DATE + "T14:30:00+08:00"))

    def test_guidebook_exports_blocks_and_unbooked_lodging_intent(self):
        version = SimpleNamespace(revision=2, fields={"destination": "贵阳"},
                                  timeline={"result": result_for(day_with_rest(), day_with_rest(SECOND)),
                                            "evidence": []})
        html = render_book(version).decode("utf-8")
        for text in ("12:00 – 13:00", "13:00 – 14:30", "用餐", "休息", "与前一晚住同一家",
                     "甲秀楼附近 &lt;待确认&gt;", "未预订"):
            self.assertIn(text, html)
        self.assertLess(html.index("12:00 – 13:00"), html.index("13:00 – 14:30"))
