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

    def test_hedged_afternoon_rain_and_rounded_temperature_keep_exact_checks(self):
        timed = {**ROW, "observed": {**DATA, "weather_periods": {
            "下午": {"from": "12:00", "through": "17:00",
                   "temperature_c": [12.4, 16], "rain_probability_pct": 0}}}}
        check = forecast_delivery.forecast_claim_conflicts
        self.assertFalse(check("下午降雨概率0%，基本不会下雨。最低气温约8℃。", [timed]))
        self.assertEqual(check("下午降雨概率0%，肯定不会下雨。", [timed])[0]["field"], "rain_certainty")
        self.assertEqual(check("下午基本不会下雨。", [ROW])[0]["field"], "rain_probability_period")
        self.assertEqual(check("基本不会下雨。", [timed])[0]["expected"], {"rain_probability_pct": 73})
        self.assertEqual(check("最低气温8℃。", [timed])[0]["field"], "temperature_low_c")
        self.assertEqual(check("最低气温约9℃。", [timed])[0]["field"], "temperature_low_c")

    def test_daily_forecast_is_not_reused_as_an_hourly_forecast(self):
        check = forecast_delivery.forecast_claim_conflicts
        self.assertFalse(check("降雨概率达到73%，建议上午游览。", [ROW], QUESTION))
        self.assertEqual(check("上午的降雨概率73%。", [ROW], QUESTION)[0]["field"], "rain_probability_period")
        self.assertEqual(check("当天下午气温8.1–16.3℃。", [ROW], QUESTION)[0]["field"], "temperature_period")

    def test_period_measurements_use_period_receipt(self):
        observations = [{**ROW, "observed": {**DATA, "weather_periods": {
            "下午": {"from": "12:00", "through": "17:00",
                   "temperature_c": [12.4, 16], "rain_probability_pct": 28}}}}]
        check = forecast_delivery.forecast_claim_conflicts
        self.assertFalse(check("东门明天下午气温12.4–16℃，最高降雨概率28%。", observations, QUESTION))
        self.assertFalse(check("下午最高降雨概率28%，全天最高降雨概率73%。", observations, QUESTION))
        self.assertEqual(check("下午最高降雨概率73%。", observations, QUESTION)[0]["expected"], 28)
        self.assertEqual(check("下午气温8.1–16.3℃。", observations, QUESTION)[0]["expected"], [12.4, 16])
        self.assertEqual(check("后天下午降雨概率28%。", observations, QUESTION)[0]["field"], "date")
        self.assertEqual(check("贵阳下午降雨概率28%。", observations, QUESTION)[0]["field"], "location")

    def test_hourly_ranges_in_the_real_guizhou_afternoon_draft(self):
        observed = {"date": "2026-12-07", "location": "贵阳市区", "coverage": "甲秀楼附近参考点的预报网格",
                    "temperature_c": [9.8, 25], "rain_probability_pct": 31, "weather_periods": {
                        "上午": {"from": "06:00", "through": "11:00",
                                "temperature_c": [9.9, 17.1], "rain_probability_pct": 0},
                        "下午": {"from": "12:00", "through": "17:00",
                                "temperature_c": [18.8, 24.9], "rain_probability_pct": 0},
                        "晚上": {"from": "18:00", "through": "23:00",
                                "temperature_c": [13.9, 20.5], "rain_probability_pct": 31}}}
        reply = ("贵阳 12 月 7 日（周一）下午 12:00–17:00 的预报：气温约 18.8–24.9℃，降雨概率 0%，"
                 "下午基本不用担心下雨，伞可以不带，厚外套下午也用不上。\n\n"
                 "需要留意的是全天温差很大：早晨 6:00–11:00 只有 9.9–17.1℃，晚上 18:00–23:00 "
                 "降到 13.9–20.5℃，而晚上的降雨概率是 31%（全天 31% 的雨基本都集中在夜里）。"
                 "所以建议带一件薄外套或抓绒，早晚穿；如果晚上在户外待得久，可以带把折叠伞备用。\n\n"
                 "以上数据来自甲秀楼附近参考点的预报网格，代表贵阳市区，具体到你要去的某个区或景区，"
                 "山区可能更凉、雨的概率也会有出入；到当天早上再确认一次会更稳妥。")
        check = forecast_delivery.forecast_claim_conflicts
        self.assertEqual(check(reply, [observed]), [])
        parenthesized = reply.replace("下午 12:00–17:00 的预报", "下午（12:00–17:00）预报").replace(
            "18.8–24.9℃", "18.8℃ 至 24.9℃")
        self.assertEqual(check(parenthesized, [observed]), [])
        self.assertEqual(check(parenthesized.replace("下午（12:00–17:00）", "凌晨（12:00–17:00）"),
                               [observed])[0]["field"], "temperature_period")
        self.assertEqual(check(reply.replace("18.8–24.9℃", "9.8–25℃"), [observed])[0]["expected"], [18.8, 24.9])
        self.assertEqual(check(reply.replace("12:00–17:00", "12:00–16:00"), [observed])[0]["field"],
                         "temperature_period")
        self.assertFalse(check("建议12:00–17:00去室内，气温9.8–25℃。", [observed]))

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

    def test_existing_verified_fallback_retains_available_hourly_readback(self):
        from backend.agent.runtime import partial_from_observations

        periods = {"下午": {"from": "12:00", "through": "17:00",
                            "temperature_c": [12.4, 16], "rain_probability_pct": 28}}
        rows = [{**ROW, "name": "weather_forecast", "status": "PASS",
                 "observed": {**DATA, "weather_periods": periods}}]
        text = partial_from_observations(rows, ending="")
        self.assertIn("下午（12:00–17:00）12.4–16 ℃，最大降雨概率 28%", text)
        self.assertIn("全天", text)


if __name__ == "__main__":
    unittest.main()
