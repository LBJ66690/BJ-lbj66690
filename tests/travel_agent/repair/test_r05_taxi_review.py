"""The quote goal needs a user-selected endpoint before pricing."""
import unittest

import test_r05_skills as support


class TaxiSkillDelivery(unittest.TestCase):
    setUp = support.SkillChat.setUp
    discover = support.SkillChat.discover
    provider = support.SkillChat.provider
    ask = support.SkillChat.ask
    session_state = support.SkillChat.session_state
    model_packet = staticmethod(support.SkillChat.model_packet)
    answer = support.SkillChat.answer

    def test_point_selection_does_not_claim_a_quote(self):
        self.sequence = [("read_skill", {"skill_id": "E2"}),
                         ("taxi_points", {"origin": "贵阳北站", "destination": "青岩古镇北门"})]
        result = self.ask("我从贵阳北站打车去青岩古镇北门，先查一下打车费用。")["result"]
        self.assertEqual(result["result"]["kind"], "candidate_choices")
        missing = self.readbacks["step-0"]["data"]["missing_capabilities"]
        self.assertIn("taxi.quote", missing)
        self.assertNotIn("taxi.points", missing)
        activity, = result["trace"]["skill_activity"]
        self.assertEqual(activity["executed_capabilities"], ["taxi.points"])
        self.assertTrue(activity["related_goal_ids"])
        self.assertTrue(all(not row["parameters"]["businessData"] for row in self.turn_calls
                            if row.get("provider") == "get_taxi_service"))
