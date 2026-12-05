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
