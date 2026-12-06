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

    async def test_length_repair_uses_more_visible_tokens_with_same_physical_cap(self):
        sent, reserved = [], []

        async def send(request):
            sent.append(json.loads(request.content))
            return httpx2.Response(200, json={"usage": {"completion_tokens": 3000}})

        async with ModelArtsRuntime("fixture", reasoning_effort="max", transport=httpx2.MockTransport(send),
                                    reserve_request=lambda tokens, retry: reserved.append((tokens, retry))) as runtime:
            ordinary = runtime.completion_budget(1600)
            repair = runtime.completion_budget(1600, final_repair=True)
            self.assertEqual((ordinary.visible_tokens, ordinary.reasoning_reserve), (1600, 4096))
            self.assertEqual((repair.visible_tokens, repair.reasoning_reserve), (3200, 2496))
            self.assertEqual(ordinary.provider_max_tokens, repair.provider_max_tokens)
            await runtime.turn([], completion_budget=repair, tool_choice="none")
            await runtime.turn([], completion_budget=ordinary)
        self.assertEqual([body["reasoning_effort"] for body in sent], ["low", "max"])
        self.assertEqual([body["max_tokens"] for body in sent], [5696, 5696])
        self.assertEqual(reserved, [(5696, False), (5696, False)])
        self.assertNotIn("tools", sent[0])

    async def test_length_repair_keeps_thinking_disabled_when_explicitly_selected(self):
        sent = []

        async def send(request):
            sent.append(json.loads(request.content))
            return httpx2.Response(200, json={})

        async with ModelArtsRuntime("fixture", reasoning_effort="max", transport=httpx2.MockTransport(send)) as runtime:
            repair = runtime.completion_budget(1600, reasoning_effort="none", final_repair=True)
            await runtime.turn([], reasoning_effort="none", completion_budget=repair)
        self.assertEqual((repair.visible_tokens, repair.reasoning_reserve, repair.provider_max_tokens), (1600, 0, 1600))
        self.assertEqual((sent[0]["reasoning_effort"], sent[0]["thinking"], sent[0]["max_tokens"]),
                         ("none", {"type": "disabled"}, 1600))

    async def test_answer_phase_reserves_more_for_text_before_any_truncation(self):
        bodies, reserved = [], []

        async def send(request):
            body = json.loads(request.content)
            bodies.append(body)
            exhausted = body["reasoning_effort"] == "max"
            return httpx2.Response(200, json={
                "choices": [{"finish_reason": "length" if exhausted else "stop",
                             "message": {"content": None if exhausted else "{\"text\":\"收到\"}"}}],
                "usage": {"completion_tokens": 5696 if exhausted else 1400,
                          "completion_tokens_details": {"reasoning_tokens": 5696 if exhausted else 850}},
            })

        async with ModelArtsRuntime("fixture", reasoning_effort="max", transport=httpx2.MockTransport(send),
                                    reserve_request=lambda tokens, retry: reserved.append((tokens, retry))) as runtime:
            answer = runtime.completion_budget(1600, answer_phase=True)
            ordinary = runtime.completion_budget(1600)
            self.assertEqual((answer.visible_tokens, answer.reasoning_reserve, answer.provider_max_tokens),
                             (3200, 2496, 5696))
            self.assertEqual(ordinary.reasoning_effort, "max")
            self.assertEqual(runtime.completion_budget(1600, reasoning_effort="none", answer_phase=True)
                             .provider_max_tokens, 1600)
            status, result = await runtime.turn([], completion_budget=answer)
            self.assertEqual(status, 200)
            self.assertEqual(result["choices"][0]["finish_reason"], "stop")
            self.assertEqual(result["choices"][0]["message"]["content"], "{\"text\":\"收到\"}")
            _, ordinary_result = await runtime.turn([], completion_budget=ordinary)
            self.assertEqual(ordinary_result["choices"][0]["finish_reason"], "length")
            self.assertIsNone(ordinary_result["choices"][0]["message"]["content"])
        self.assertEqual([body["reasoning_effort"] for body in bodies], ["low", "max"])
        self.assertEqual([body["max_tokens"] for body in bodies], [5696, 5696])
        self.assertEqual(reserved, [(5696, False), (5696, False)])
        self.assertNotIn("tools", bodies[0])

    async def test_completion_limit_rejects_serialized_cap_before_reserving(self):
        reserved = []
        runtime = ModelArtsRuntime("fixture", provider_max_output_tokens=5500,
                                   reserve_request=lambda tokens, retry: reserved.append((tokens, retry)))
        with self.assertRaisesRegex(ValueError, "configured provider output limit"):
            await runtime.turn([], max_tokens=1600)
        self.assertEqual(reserved, [])
