"""Injected native calls traverse the production decision loop."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from backend.agent.runtime import run_agent


def call(identifier, name="resolve_airports", query="Shanghai", raw=None):
    return {"id": identifier, "type": "function",
            "function": {"name": name, "arguments": raw if raw is not None else json.dumps({"query": query})}}


def message(*calls, finish=None, text=None):
    return 200, {"choices": [{"finish_reason": finish or ("tool_calls" if calls else "stop"),
                             "message": {"tool_calls": list(calls), "content": text}}]}


FINAL = json.dumps({"kind": "answer", "text": "已核对机场。", "uncertainties": [], "evidence_ids": []})
CATALOG = [{"service_id":"flights", "original_name":"resolve_airports", "alias":"resolve_airports",
            "description":"机场目录", "input_schema":{"type":"object","properties":{"query":{"type":"string"}},
                                                     "required":["query"],"additionalProperties":False}}]
AIRPORT = {"airports": [{"iata": "SHA"}]}


class LoopTests(unittest.IsolatedAsyncioTestCase):
    async def execute(self, model, result=AIRPORT):
        requests = []
        async def scripted(messages, **kwargs):
            from copy import deepcopy
            requests.append((deepcopy(messages), kwargs))
            return model(requests)
        runtime = SimpleNamespace(turn=scripted, provider="modelarts")
        registry = SimpleNamespace(call=AsyncMock(return_value=result))
        reply = await run_agent("核对两座城市的机场代码", runtime, registry, CATALOG, run_id="test")
        return reply, requests, registry.call

    @staticmethod
    def readback(request):
        return [row["tool_call_id"] for row in request[0] if row["role"] == "tool"]

    async def test_t02_04_dependent_calls_read_previous_result(self):
        def model(r):
            if len(r) == 2:
                self.assertIn("SHA", r[-1][0][-1]["content"])
            return [message(call("first")), message(call("second",query="Beijing")), message(text=FINAL)][len(r)-1]
        _, requests, commands = await self.execute(model)
        self.assertEqual(self.readback(requests[1]), ["first"])
        self.assertEqual(self.readback(requests[2]), ["first", "second"])
        self.assertEqual(commands.await_count, 2)

    async def test_t02_05_multi_call_readback_covers_success_and_failure(self):
        _, requests, commands = await self.execute(lambda r: message(
            call("good"), call("bad", name="unapproved")) if len(r) == 1 else message(text=FINAL))
        self.assertEqual(self.readback(requests[1]), ["good", "bad"])
        self.assertEqual(commands.await_count, 1)

    async def test_t02_06_protocol_errors_never_dispatch_and_truncation_repairs(self):
        batches = [message(call("x"),call("x")), message(call("x",name="unapproved")),
                   message(call("x",raw='{"query":')),
                   message(call("x"),finish="length")]
        for batch in batches:
            with self.subTest(batch=batch):
                _, requests, commands = await self.execute(lambda r: batch if len(r) == 1 else message(text=FINAL))
                self.assertEqual(commands.await_count, 0)
                if batch[1]["choices"][0]["finish_reason"] == "length":
                    self.assertEqual(len(requests), 2)
                    self.assertEqual(self.readback(requests[1]), [])

    async def test_t02_07_final_repair_reuses_observation(self):
        def model(r):
            if len(r) == 1:
                return message(call("first"))
            if len(r) == 2:
                return message(text='{"kind":', finish="length")
            observation = next(json.loads(m["content"]) for m in r[-1][0] if m["role"]=="tool")
            self.assertEqual(r[-1][1]["tool_choice"], "none")
            return message(text=json.dumps({"kind":"answer","text":"已核对机场。","uncertainties":[],
                                            "evidence_ids":[observation["evidence_id"]]}))
        reply, requests, commands = await self.execute(model)
        self.assertEqual((len(requests), commands.await_count), (3, 1))
        self.assertEqual(self.readback(requests[-1]), ["first"])
        self.assertEqual(len(reply["evidence_ids"]), 1)
