"""Cover daily and period forecast receipts through the authenticated chat entry point."""
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from backend.agent_service import ChatService
from backend.app import create_service
from scripts.travel_agent.run_repair_ui_fixture import Fixtures
from tests.travel_agent.form_client import FormTestClient


QUESTION = "查一下 12 月 7 日周一贵阳下午的天气，主要看会不会下雨、气温多少，我好决定带不带伞和厚外套。"
DAY = "2026-12-07"
DAILY_ADVICE = "贵阳当日气温9.8–25℃，最大降雨概率31%。下午的逐时预报待核实，可以备折叠伞，外套按出门时的体感增减。"
PERIOD_ADVICE = "贵阳下午气温15–19.4℃，最高降雨概率20%。可以带轻便折叠伞，怕冷就带一件可增减的外套。"


RECORDED_ADVICE = (
    "12月7日贵阳下午（12:00–17:00）气温18.8–24.9℃，降雨概率0%，整个下午基本不会下雨；"
    "全天最高25℃、最低约10℃。"
    "下午可以带一把小伞备用，厚外套用不上，穿薄外套就够。"
)


class WeatherDelivery(unittest.TestCase):
    def exercise(self, *, hourly, provider_hourly, complete_period=True, temperatures=None,
                 probabilities=None, answer=None):
        fixtures = Fixtures()
        model_requests = []
        provider_requests = []

        async def provider_reply(name, args):
            self.assertEqual(name, "weather_forecast")
            provider_requests.append(args)
            raw = {"timezone": "Asia/Shanghai", "daily": {"time": [DAY],
                "temperature_2m_min": [9.8], "temperature_2m_max": [25], "precipitation_probability_max": [31]},
                "daily_units": {"temperature_2m_min": "°C", "temperature_2m_max": "°C",
                                "precipitation_probability_max": "%"}}
            if provider_hourly:
                count = 6 if complete_period else 5
                temperatures_read = temperatures or [15, 16.5, 18, 19.4, 18.6, 16]
                probabilities_read = probabilities or [5, 15, 20, 16, 15, 8]
                raw.update(hourly={"time": [f"{DAY}T{hour}:00" for hour in range(12, 18)],
                                   "temperature_2m": temperatures_read,
                                   "precipitation_probability": probabilities_read},
                           hourly_units={"temperature_2m": "°C", "precipitation_probability": "%"})
                raw["hourly"] = {field: values[:count] for field, values in raw["hourly"].items()}
            return raw

        async def model_reply(messages, **options):
            body = {"messages": messages, **options}
            model_requests.append(body)
            receipt = next((row for row in body["messages"] if row["role"] == "tool"), None)
            if receipt is None:
                tools = {s["function"]["name"]: s["function"] for s in body["tools"]}
                tool = tools["weather_forecast"]
                if hourly:
                    self.assertIn("hourly", tool["parameters"]["properties"])
                args = {"place": "贵阳", "date": DAY}
                if hourly:
                    args["hourly"] = True
                message = {"tool_calls": [{"id": "weather-1", "type": "function", "function": {
                    "name": "weather_forecast", "arguments": json.dumps(args, ensure_ascii=False)}}]}
                finish = "tool_calls"
            elif any(s["function"]["name"] == "finish_answer" for s in body.get("tools") or ()):
                message = {"tool_calls": [{"id": "finish-1", "type": "function", "function": {
                    "name": "finish_answer", "arguments": "{}"}}]}
                finish = "tool_calls"
            else:
                observation = json.loads(receipt["content"])
                self.assertEqual(observation["data"]["date"], DAY)
                self.assertEqual(observation["data"]["temperature_c"], [9.8, 25])
                periods = observation["data"].get("weather_periods", {})
                if hourly and provider_hourly and complete_period:
                    self.assertEqual(periods["下午"], {"from": "12:00", "through": "17:00",
                        "temperature_c": [min(temperatures or [15, 19.4]), max(temperatures or [15, 19.4])],
                        "rain_probability_pct": max(probabilities) if probabilities else 20})
                else:
                    self.assertEqual(periods, {})
                content = {"kind": "answer", "text": answer or (PERIOD_ADVICE if periods else DAILY_ADVICE),
                           "uncertainties": [], "evidence_ids": [observation["evidence_id"]]}
                message = {"content": json.dumps(content, ensure_ascii=False)}
                finish = "stop"
            return 200, {"choices": [{"finish_reason": finish, "message": message}]}

        async def startup(chat):
            await fixtures.startup(chat)
            chat.model.turn = model_reply
            chat.registry.call = provider_reply
            return chat

        origin = "http://127.0.0.1:8769"
        frozen = datetime.fromisoformat("2026-12-06T11:00:00+08:00").astimezone(timezone.utc)
        with (TemporaryDirectory() as folder, patch.object(ChatService, "__aenter__", startup),
              FormTestClient(create_service(Path(folder), 8769), base_url=origin,
                             headers={"Origin": origin}) as client):
            account = client.post("/api/v2/auth/register", json={"username": "weatherfixture", "password": uuid4().hex})
            client.headers["X-CSRF-Token"] = account.json()["csrf_token"]
            conversation = client.post("/api/v2/conversations", json={}).json()["id"]
            with patch("backend.agent_storage.now", return_value=frozen.isoformat()):
                submitted = client.post(f"/api/v2/conversations/{conversation}/messages", json={
                    "client_request_id": uuid4().hex, "text": QUESTION})
                self.assertEqual(submitted.status_code, 202, submitted.text)
                run = submitted.json()["run_id"]
                client.get(f"/api/v2/runs/{run}/events")
                result = client.get(f"/api/v2/runs/{run}").json()["result"]
        return result, model_requests, provider_requests

    def test_afternoon_forecast_with_different_daily_probability(self):
        result, model_requests, provider_requests = self.exercise(hourly=True, provider_hourly=True)
        self.assertEqual(len(provider_requests), 1, result["trace"])
        self.assertEqual(provider_requests[0]["hourly"], ["temperature_2m", "precipitation_probability"])
        self.assertEqual(provider_requests[0]["start_date"], DAY)
        self.assertTrue(result["assistant_text"].startswith(PERIOD_ADVICE), result)
        self.assertFalse(model_requests[-1].get("tools"))
        self.assertEqual(result["trace"]["answer_delivery"]["repair_count"], 0)

    def test_recorded_afternoon_advice_survives_daily_forecast_validation(self):
        result, requests, providers = self.exercise(
            hourly=True, provider_hourly=True, temperatures=[18.8, 24.9, 23.8, 22.6, 20.2, 19.1],
            probabilities=[0] * 6, answer=RECORDED_ADVICE)
        self.assertEqual(len(providers), 1)
        self.assertTrue(result["assistant_text"].startswith(RECORDED_ADVICE), result["assistant_text"])
        self.assertEqual(result["trace"]["answer_delivery"]["repair_count"], 0)
        self.assertEqual(sum(not request.get("tools") for request in requests), 1)

    def test_missing_hourly_response_retains_daily_and_conditional_advice(self):
        result, _, provider_requests = self.exercise(hourly=True, provider_hourly=False)
        self.assertEqual(len(provider_requests), 1, result["trace"])
        self.assertTrue(result["assistant_text"].startswith(DAILY_ADVICE), result)

    def test_incomplete_afternoon_does_not_claim_a_complete_period(self):
        result, _, provider_requests = self.exercise(hourly=True, provider_hourly=True, complete_period=False)
        self.assertEqual(len(provider_requests), 1, result["trace"])
        self.assertTrue(result["assistant_text"].startswith(DAILY_ADVICE), result)

    def test_daily_compatibility_and_exact_temperature(self):
        result, _, provider_requests = self.exercise(hourly=False, provider_hourly=False)
        self.assertEqual(len(provider_requests), 1, result["trace"])
        self.assertNotIn("hourly", provider_requests[0])
        self.assertTrue(result["assistant_text"].startswith(DAILY_ADVICE), result)
