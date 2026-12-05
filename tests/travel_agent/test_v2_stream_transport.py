"""Provider streaming uses the original function-call envelope and dispatch budget."""
import asyncio
import json
import time
import unittest

import httpx2

from backend.dispatch_budget import ACTIVE_BUDGET, DispatchBudget
from backend.providers.modelarts_runtime import ModelArtsRuntime
from backend.providers.radeon import RadeonError


def frame(*, delta=None, finish=None, message=None, usage=None):
    choice = {"index": 0, "finish_reason": finish}
    choice["message" if message is not None else "delta"] = message if message is not None else (delta or {})
    payload = {"id": "recorded-run", "choices": [choice] if usage is None else [], "model": "fixture-model"}
    if usage is not None:
        payload["usage"] = usage
    return ("data: " + json.dumps(payload, ensure_ascii=False) + "\r\n\r\n").encode("utf-8")


def tool(index, ident=None, name=None, arguments=None, kind=None):
    fields = {key: value for key, value in {"name": name, "arguments": arguments}.items() if value is not None}
    return {key: value for key, value in {"index": index, "id": ident, "type": kind,
                                         "function": fields}.items() if value is not None}


class Body(httpx2.AsyncByteStream):
    def __init__(self, chunks, gate=None):
        self.chunks = chunks
        self.gate = gate
        self.closed = False

    async def __aiter__(self):
        for index, chunk in enumerate(self.chunks):
            if index and self.gate is not None:
                await self.gate.wait()
            # Feed the real transport fragmented bytes, including Unicode and CRLF.
            for offset in range(0, len(chunk), 7):
                yield chunk[offset:offset + 7]

    async def aclose(self):
        self.closed = True


DONE = b"data: [DONE]\r\n\r\n"


class StreamTransport(unittest.IsolatedAsyncioTestCase):
    async def test_choice_zero_interleaved_calls_and_complete_snapshot(self):
        body = Body([
            frame(delta={"reasoning_content": "内部推理", "tool_calls": [
                tool(0, "call-", "wea", '{"地点":', "func"),
                tool(1, "call-trip", "route", '{"mode":', "function"),
            ]}),
            frame(delta={"tool_calls": [
                tool(1, arguments='"walk"}'),
                tool(0, "weather", "ther", '"贵阳"}', "tion"),
            ]}),
            frame(message={"role": "assistant", "content": None, "reasoning_content": "内部推理",
                           "tool_calls": [tool(0, "call-weather", "weather", '{"地点":"贵阳"}', "function"),
                                          tool(1, "call-trip", "route", '{"mode":"walk"}', "function")]},
                  finish="tool_calls"),
            frame(usage={"prompt_tokens": 20, "completion_tokens": 12}),
            DONE,
        ])
        requests, deltas = [], []

        async def send(request):
            requests.append(json.loads(request.content))
            return httpx2.Response(200, headers={"Content-Type": "text/event-stream"}, stream=body)

        async def receive(fragment):
            deltas.append(fragment)

        budget = DispatchBudget(deadline=time.monotonic() + 10, max_external_requests=0, max_model_requests=1)
        token = ACTIVE_BUDGET.set(budget)
        try:
            async with ModelArtsRuntime("fixture", reasoning_effort="max", transport=httpx2.MockTransport(send)) as model:
                status, result = await model.turn([], max_tokens=500, on_delta=receive, tool_choice="auto",
                    tools=[{"type": "function", "function": {"name": "weather"}}],
                    response_format={"type": "json_object"})
        finally:
            ACTIVE_BUDGET.reset(token)
        request, = requests
        self.assertEqual((request["stream"], request["tool_choice"], request["response_format"]),
                         (True, "auto", {"type": "json_object"}))
        self.assertEqual((request["tools"][0]["function"]["name"], request["max_tokens"], request["thinking"]),
                         ("weather", 4596, {"type": "enabled"}))
        self.assertEqual((status, result["_stream_mode"]), (200, "stream"))
        choice, = result["choices"]
        self.assertEqual(choice["finish_reason"], "tool_calls")
        self.assertEqual(choice["message"]["reasoning_content"], "内部推理")
        self.assertEqual(choice["message"]["tool_calls"], [
            {"id": "call-weather", "type": "function", "function":
                {"name": "weather", "arguments": '{"地点":"贵阳"}'}},
            {"id": "call-trip", "type": "function", "function":
                {"name": "route", "arguments": '{"mode":"walk"}'}},
        ])
        self.assertEqual(deltas, [])
        self.assertTrue(body.closed)
        counts = budget.summary()
        self.assertEqual((counts["model_requests"], counts["output_tokens"]), (1, 12))

    async def test_cumulative_complete_delta_does_not_duplicate_tool_fields(self):
        call = tool(0, "call-example", "lookup", '{"city":"贵阳"}', "function")
        stream = Body([
            frame(delta={"tool_calls": [tool(0, "call-", "look", '{"city":', "func")]}),
            frame(delta={"tool_calls": [call]}),
            frame(delta={"tool_calls": [call]}, finish="tool_calls"),
            DONE,
        ])

        async def send(_):
            return httpx2.Response(200, headers={"Content-Type": "text/event-stream"}, stream=stream)

        async def no_fragment(_):
            self.fail("tool fragments cannot appear as candidate content")

        async with ModelArtsRuntime("fixture", transport=httpx2.MockTransport(send)) as model:
            _, result = await model.turn([], on_delta=no_fragment)
        call.pop("index")
        self.assertEqual(result["choices"][0]["message"]["tool_calls"], [call])
        self.assertTrue(stream.closed)

    async def test_content_arrives_before_completion_and_cancel_releases_slot(self):
        gate, first = asyncio.Event(), asyncio.Event()
        slow = Body([frame(delta={"content": '{"text":"贵', "reasoning_content": "私有"}), DONE], gate)
        quick = Body([frame(delta={"content": "贵州"}, finish="stop"), DONE])
        bodies = iter((slow, quick))
        fragments = []

        async def send(_):
            return httpx2.Response(200, headers={"Content-Type": "text/event-stream"}, stream=next(bodies))

        async def receive(fragment):
            fragments.append(fragment)
            first.set()

        async with ModelArtsRuntime("fixture", max_concurrency=1, transport=httpx2.MockTransport(send)) as model:
            task = asyncio.create_task(model.turn([], tool_choice="none", on_delta=receive))
            await asyncio.wait_for(first.wait(), 2)
            self.assertFalse(task.done())
            self.assertEqual(fragments, ['{"text":"贵'])
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertTrue(slow.closed)
            _, result = await asyncio.wait_for(model.turn([], on_delta=receive), 2)
        self.assertEqual(result["choices"][0]["message"]["content"], "贵州")
        self.assertTrue(quick.closed)

    async def test_missing_finish_or_done_cannot_yield_an_executable_native_call(self):
        for chunks in ([frame(delta={"content": "unfinished"}, finish="stop")],
                       [frame(delta={"content": "unfinished"}), DONE],
                       [frame(delta={"tool_calls": [tool(0, "call-0", "weather", "{", "function")]},
                              finish="stop"), DONE]):
            with self.subTest(chunks=chunks):
                body = Body(chunks)
                async def send(_):
                    return httpx2.Response(200, headers={"Content-Type": "text/event-stream"}, stream=body)

                async def ignore(_):
                    pass

                async with ModelArtsRuntime("fixture", transport=httpx2.MockTransport(send)) as model:
                    with self.assertRaises(RadeonError):
                        await model.turn([], on_delta=ignore)
                self.assertTrue(body.closed)

    async def test_http_declines_stream_and_json_response_reuses_same_request(self):
        requests = []

        async def send(request):
            requests.append(json.loads(request.content))
            if len(requests) == 1:
                return httpx2.Response(400, json={"error": {"param": "stream", "message": "Streaming not supported"}})
            return httpx2.Response(200, json={
                "choices": [{"message": {"content": "原始完整正文"}, "finish_reason": "stop"}]})

        async def no_fragment(_):
            self.fail("a buffered reply cannot produce deltas")

        async with ModelArtsRuntime("fixture", transport=httpx2.MockTransport(send)) as model:
            status, rejected = await model.turn([], on_delta=no_fragment)
            accepted, buffered = await model.turn([], on_delta=no_fragment)
        self.assertEqual((status, rejected["error"]["code"]), (400, "unsupported_stream"))
        self.assertEqual((accepted, buffered["_stream_mode"]), (200, "buffered"))
        self.assertEqual([request["stream"] for request in requests], [True, True])
