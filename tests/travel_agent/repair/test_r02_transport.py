"""Native provider envelope and serialized output budget."""
import json
import unittest

import httpx2

from backend.providers.modelarts_runtime import ModelArtsRuntime


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_t02_01_null_content_with_native_call_survives(self):
        call = {"id": "local-1", "type": "function", "function": {"name": "lookup", "arguments": "{}"}}
        async def send(request):
            body = json.loads(request.content)
            self.assertEqual(body["tool_choice"], "auto")
            self.assertEqual(body["tools"][0]["function"]["name"], "lookup")
            return httpx2.Response(200, json={"choices": [{"finish_reason": "tool_calls",
                "message": {"content": None, "tool_calls": [call]}}]})
        tools = [{"type": "function", "function": {"name": "lookup"}}]
        async with ModelArtsRuntime("fixture", transport=httpx2.MockTransport(send)) as runtime:
            status, payload = await runtime.turn([{"role": "user", "content": "lookup"}], tools=tools, tool_choice="auto")
        self.assertEqual(status, 200)
        self.assertEqual(payload["choices"][0]["message"], {"content": None, "tool_calls": [call]})

    async def test_t02_02_http_errors_differ_and_hide_response_body(self):
        for status, code in [(400, "unsupported_response_format"), (401, "auth_failed"),
                             (429, "rate_limited"), (503, "service_unavailable")]:
            with self.subTest(status=status):
                async def send(request):
                    return httpx2.Response(status, headers={"X-Request-Id": "req-test-42", "Retry-After": "2"},
                                           json={"error": {"code": "provider_detail",
                                                           "message": "unsupported response_format; private-fixture-secret"}})
                async with ModelArtsRuntime("fixture", max_attempts=1, transport=httpx2.MockTransport(send)) as runtime:
                    actual, payload = await runtime.turn([], response_format={"type":"json_schema"})
                self.assertEqual(actual, status)
                self.assertEqual(payload["error"]["code"], code)
                self.assertEqual(payload["error"]["request_id"], "req-test-42")
                self.assertEqual(payload["error"]["retry_after"], 2)
                self.assertNotIn("private-fixture-secret", repr(payload))

    async def test_t02_03_retry_reserves_effective_tokens_on_every_dispatch(self):
        reserved, sent = [], []
        async def send(request):
            sent.append(json.loads(request.content)["max_tokens"])
            return httpx2.Response(429, headers={"Retry-After":"0"}) if len(sent) == 1 else httpx2.Response(200, json={})
        async with ModelArtsRuntime("fixture", reasoning_effort="max", transport=httpx2.MockTransport(send),
                                    reserve_request=lambda tokens, retry: reserved.append((tokens, retry))) as runtime:
            self.assertEqual(runtime.effective_max_tokens(1600), 5696)
            status, _ = await runtime.turn([], max_tokens=1600)
        self.assertEqual((status, sent, reserved), (200, [5696,5696], [(5696,False),(5696,True)]))
