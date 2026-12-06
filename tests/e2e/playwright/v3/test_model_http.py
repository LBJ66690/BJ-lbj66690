import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import httpx2

from backend.providers.modelarts_runtime import MODELARTS_ENDPOINT, ModelArtsRuntime
from tests.e2e.playwright.v3.model_http import ModelHttpLedger, ModelHttpRejected


class ModelHttpLedgerTests(unittest.IsolatedAsyncioTestCase):
    def ledger(self, cap):
        directory = Path(self.enterContext(TemporaryDirectory()))
        return ModelHttpLedger(directory / "requests.jsonl", max_requests=cap,
                               authorization_reference="V3-06 P0 approval")

    async def test_retry_consumes_cap_and_next_physical_send_is_blocked(self):
        sent = []

        async def transport(request):
            sent.append(request)
            return httpx2.Response(503 if len(sent) == 1 else 200, json={
                "usage": {"prompt_tokens": 100, "completion_tokens": 20,
                          "prompt_tokens_details": {"cached_tokens": 60}},
                "choices": [{"finish_reason": "stop", "message": {"content": "answer-marker"}}],
            })

        ledger = self.ledger(2)
        with ledger.install(), ledger.run_scope("run-1", "conversation-1"):
            async with ModelArtsRuntime("offline-key-marker", reasoning_effort="max",
                                       transport=httpx2.MockTransport(transport)) as model:
                status, _ = await model.turn([{"role": "user", "content": "prompt-marker"}], max_tokens=20)
                self.assertEqual(status, 200)
                with self.assertRaises(ModelHttpRejected):
                    await model.turn([], max_tokens=20)

        self.assertEqual(len(sent), 2)
        summary = ledger.summary()
        self.assertEqual(summary["physical_requests"], 2)
        self.assertEqual(summary["http_responses"], 2)
        self.assertEqual(summary["http_successes"], 1)
        self.assertEqual(summary["missing_usage"], 1)
        self.assertEqual(summary["blocked_requests"], 1)
        self.assertEqual(summary["estimated_cost_cny"]["day"], 0.0002424)
        log = ledger.path.read_text(encoding="utf-8")
        for marker in ("offline-key-marker", "prompt-marker", "answer-marker", "Bearer"):
            self.assertNotIn(marker, log)
        events = [json.loads(line) for line in log.splitlines()]
        first_request = next(row for row in events if row["kind"] == "model_request")
        self.assertEqual(first_request["run_id"], "run-1")
        self.assertEqual(first_request["conversation_id"], "conversation-1")
        self.assertEqual(first_request["tool_schema_count"], 0)
        self.assertGreater(first_request["context_tokens_estimated"], 0)

    async def test_exact_endpoint_guard_and_native_sse_usage(self):
        sent = []

        async def transport(request):
            sent.append(request)
            response = [
                {"choices": [{"delta": {"content": "stream-secret"}, "finish_reason": "stop"}]},
                {"usage": {"prompt_tokens": 3, "completion_tokens": 2}},
            ]
            return httpx2.Response(200, headers={"content-type": "text/event-stream"},
                                   text="".join(f"data: {json.dumps(packet)}\n\n" for packet in response)
                                   + "data: [DONE]\n\n")

        ledger = self.ledger(1)
        chunks = []

        async def delta(content):
            chunks.append(content)

        with ledger.install(), ledger.run_scope("run-2", "conversation-2"):
            async with ModelArtsRuntime("offline-key-marker", reasoning_effort="max",
                                       transport=httpx2.MockTransport(transport)) as model:
                model.endpoint = "https://example.org/v2/chat/completions"
                with self.assertRaises(ModelHttpRejected):
                    await model.turn([], max_tokens=20)
                model.endpoint = MODELARTS_ENDPOINT
                status, _ = await model.turn([], max_tokens=20, on_delta=delta)
                self.assertEqual(status, 200)

        self.assertEqual(chunks, ["stream-secret"])
        self.assertEqual(len(sent), 1)
        self.assertEqual(ledger.summary()["missing_usage"], 0)
        cost = ledger.summary()["estimated_cost_cny"]
        self.assertEqual(cost["night"], 0.000011)
        self.assertNotIn("stream-secret", ledger.path.read_text(encoding="utf-8"))
