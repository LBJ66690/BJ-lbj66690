"""Weather data validation protects factual answers without discarding decisions."""
from datetime import datetime
import unittest

from backend.agent.dates import use_time
from backend.agent.forecast_delivery import forecast_text
from backend.agent import forecast_delivery


DAY = "2026-12-04"
QUESTION = "请查明天梵净山东门的降水概率，报一下概率；过半就只安排半天。"
DATA = {"date": DAY, "location": "梵净山东门座标点", "coverage": "东门坐标周边",
        "temperature_c": [8.1, 16.3], "rain_probability_pct": 73}
ROW = {"observed": DATA, "observation_evidence_id": "r1-e1", "parameters": {"place": "梵净山东门"}}
CORRECT = "明天梵净山东门的降水概率为73%，超过一半。上山留半天，下半天留给室内活动，天气不合适就提前下撤。"


class ForecastClaims(unittest.TestCase):
    def setUp(self):
        self.enterContext(use_time(datetime.fromisoformat("2026-12-03T12:00:00+08:00")))

    def test_preserves_untemplated_advice_and_single_requested_measurement(self):
        self.assertTrue(forecast_text(CORRECT, DATA, QUESTION).startswith(CORRECT))

    def test_explicit_wrong_rainfall_amount(self):
        conflicts = forecast_delivery.forecast_claim_conflicts(CORRECT.replace("73%", "30%"), [ROW], QUESTION)
        self.assertEqual(conflicts, [
            {"code": "claim_conflict", "field": "rain_probability_pct", "expected": 73, "actual": 30,
             "evidence_id": "r1-e1"},
        ])

    def test_date_and_location_apply_to_claim_not_travel_advice(self):
        check = forecast_delivery.forecast_claim_conflicts
        self.assertFalse(check(CORRECT + "后天可以在贵阳安排博物馆。", [ROW], QUESTION))
        self.assertEqual(check(CORRECT.replace("明天", "后天"), [ROW], QUESTION)[0]["field"], "date")
        self.assertEqual(check(CORRECT.replace("梵净山东门", "贵阳市区"), [ROW], QUESTION)[0]["field"], "location")

    def test_each_forecast_belongs_to_the_mentioned_scope(self):
        second = {"observed": {**DATA, "location": "贵阳市区", "rain_probability_pct": 30},
                  "observation_evidence_id": "r2-e1"}
        check = forecast_delivery.forecast_claim_conflicts
        self.assertEqual(check("贵阳明天降雨概率73%。", [ROW, second], QUESTION)[0]["evidence_id"], "r2-e1")
        self.assertFalse(check("东门明天降水概率73%。贵阳明天降雨概率30%。", [ROW, second], QUESTION))

    def test_certainty_and_wrong_temperature_are_not_admitted(self):
        check = forecast_delivery.forecast_claim_conflicts
        self.assertEqual(check(CORRECT + "肯定不会下雨。", [ROW], QUESTION)[0]["field"], "rain_certainty")
        self.assertEqual(check(CORRECT + "最高气温8.1℃。", [ROW], QUESTION)[0]["field"], "temperature_high_c")

    def test_daily_forecast_is_not_reused_as_an_hourly_forecast(self):
        check = forecast_delivery.forecast_claim_conflicts
        self.assertFalse(check("降雨概率达到73%，建议上午游览。", [ROW], QUESTION))
        self.assertEqual(check("上午的降雨概率73%。", [ROW], QUESTION)[0]["field"], "rain_probability_period")

    def test_nonweather_degree_and_valid_temperature_comparison_are_preserved(self):
        check = forecast_delivery.forecast_claim_conflicts
        self.assertFalse(check("最高气温低于20℃。沿约30度的缓坡下山。", [ROW], QUESTION))

    def test_missing_forecast_blocks_reported_values_and_preserves_conditional_advice(self):
        check = forecast_delivery.forecast_unverified_claims
        self.assertEqual(check(CORRECT)[0]["field"], "rain_probability_pct")
        self.assertFalse(check("如果降雨概率超过50%，只安排半天。"))
        self.assertFalse(check("如果上午下雨，就改去室内。"))
        self.assertEqual(forecast_delivery.forecast_measurement_fields(CORRECT), {"rain_probability_pct"})
        self.assertFalse(forecast_delivery.forecast_measurement_fields("把户外活动安排得灵活一些。"))
        self.assertFalse(check("预报不代表当天一定下雨，出门前再核对。"))

    def test_comparator_is_not_mistaken_for_reported_probability(self):
        check = forecast_delivery.forecast_claim_conflicts
        self.assertFalse(check("降雨概率超过50%，只排半天比较稳妥。", [ROW], QUESTION))
        self.assertEqual(check("降雨概率低于50%。", [ROW], QUESTION)[0]["expected"], 73)


if __name__ == "__main__":
    unittest.main()
