"""The public reply protocol only accepts a memory update on a bound run."""
import json
import unittest

from backend.agent.protocol import decode_final, memory_final_instructions


class FinalMemoryPatch(unittest.TestCase):
    def test_opt_in_patch_accepts_any_json_key_order(self):
        patch = {"base_version": 2, "operations": [
            {"op": "set", "field": "destination", "value": "梵净山西门",
             "source_message_id": "m2", "quote": "确认单写西门", "semantic_status": "explicit_correction"}
        ]}
        raw = json.dumps({"memory_patch": patch, "evidence_ids": [], "kind": "answer",
                          "text": "按梵净山西门调整。", "uncertainties": []}, ensure_ascii=False)
        self.assertEqual(decode_final(raw, set(), allow_memory_patch=True)["memory_patch"], patch)
        with self.assertRaises(ValueError):
            decode_final(raw, set())

    def test_memory_cannot_add_unrecognized_public_fields(self):
        raw = '{"kind":"answer","text":"收到。","uncertainties":[],"evidence_ids":[],"memory_patch":{},"owner":"x"}'
        with self.assertRaises(ValueError):
            decode_final(raw, set(), allow_memory_patch=True)

    def test_optional_patch_does_not_change_existing_final_shape(self):
        raw = '{"kind":"answer","text":"收到。","uncertainties":[],"evidence_ids":[]}'
        self.assertNotIn("memory_patch", decode_final(raw, set(), allow_memory_patch=True))

    def test_active_final_prompt_binds_canonical_example_to_current_message(self):
        guide = memory_final_instructions(14, "current_message")
        self.assertIn('"memory_patch":{"base_version":14', guide)
        self.assertIn('"source_message_id":"current_message"', guide)
        self.assertIn("原话明确新增、纠正或撤回", guide)
        self.assertIn("仅在讨论假设、备选或建议时", guide)

    def test_final_prompt_declares_canonical_place_and_age_value_types(self):
        guide = memory_final_instructions(14, "current_message")
        self.assertIn("must_visit、excluded_places 用字符串", guide)
        self.assertIn("多个地点用顿号", guide)
        self.assertIn("child_ages 用整数数组", guide)

    def test_round_trip_and_child_rest_are_saved_without_assumed_dates_or_party_counts(self):
        guide = memory_final_instructions(14, "current_message")
        for clause in ("往返约束用 return_constraint", "本轮明确确认的日历日期",
                       "推断的成人数或儿童数只用于讨论", "休息要求用 pace", "保留时长和时段"):
            self.assertIn(clause, guide)

    def test_requested_draft_schedules_rest_before_sightseeing_and_preserves_hypotheses(self):
        guide = memory_final_instructions(14, "current_message")
        for clause in ("先留出完整的休息时段", "每个适用日", "查询意向和假设保持条件式",
                       "餐厅距离只沿用回执中的原始起点", "逐日写明午休安排",
                       "到达日和返程日也要交代", "查到候选不等于游客选定",
                       "助手历史正文不证明游客已选择", "去程估时不能当作返程估时"):
            self.assertIn(clause, guide)

    def test_planning_keeps_the_full_rest_block_when_departure_is_unknown(self):
        guide = memory_final_instructions(14, "current_message")
        self.assertIn("连续午休是行程约束", guide)
        self.assertIn("先留足午休再倒推出发条件", guide)
        self.assertIn("缩短午休不能作为默认方案", guide)

    def test_plan_omits_an_unconfirmed_station_and_its_connection(self):
        guide = memory_final_instructions(14, "current_message")
        self.assertIn("车站待定，接驳待核实", guide)
        self.assertIn("省略具体站名及该站接驳估时", guide)
        self.assertIn("只有用户确实选定", guide)
