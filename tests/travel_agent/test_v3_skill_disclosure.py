"""Skill browsing and actual reads through the native chat runtime."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from backend.agent.runtime import run_agent
from backend.skills.registry import RegistryError, load_registry
from backend.skills.runtime import read_skill
from tests.travel_agent.test_v3_final_delivery import final
from tests.travel_agent.test_v3_runtime_disclosure import call, offered, tools


class SkillDisclosure(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, responses, question="想了解可以如何规划贵州的亲子行程。"):
        model = AsyncMock(side_effect=responses)
        registry = AsyncMock()
        emit = AsyncMock()
        result = await run_agent(question, SimpleNamespace(turn=model), SimpleNamespace(call=registry),
                                 [], run_id="skill-v3", emit=emit, free_chat=True)
        registry.assert_not_awaited()
        return result, model.await_args_list, emit.await_args_list

    async def test_greeting_has_a_compact_directory_and_never_reads_a_body(self):
        with patch("backend.skills.runtime._read_document", side_effect=AssertionError("unexpected read")):
            result, requests, events = await self.exercise([final("你好。")], question="你好")
        self.assertEqual(result["assistant_text"], "你好。")
        self.assertEqual(len(requests), 1)
        self.assertIn("read_skill", offered(requests[0]))
        prompt = requests[0].args[0][0]["content"]
        self.assertIn('"id":"S1"', prompt)
        self.assertNotIn('"tasks":', prompt)
        self.assertNotIn('"context_store":', prompt)
        self.assertFalse([ev for ev in events if ev.args[0].startswith("skill.read.")])

    async def test_requested_skill_has_read_events_and_versioned_local_body(self):
        entry = load_registry()["S1"]
        result, requests, events = await self.exercise([
            tools(call("read_skill", {"skill_id": "S1"}, "skill-1")), final("先确定天数和休息节奏。"),
        ])
        body = requests[0].args[0][0]["content"]
        self.assertNotIn(entry["document"], body)
        readback = next(json.loads(m["content"])["data"] for m in requests[1].args[0] if m["role"] == "tool")
        self.assertEqual((readback["body"], readback["version"], readback["content_hash"]),
                         (entry["document"], entry["version"], entry["content_hash"]))
        self.assertFalse(readback["truncated"])
        reads = [event.args for event in events if event.args[0].startswith("skill.read.")]
        self.assertEqual([event for event, _ in reads], ["skill.read.started", "skill.read.finished"])
        self.assertEqual(reads[0][1]["origin"], "model_requested")
        self.assertEqual(reads[1][1]["bytes"], len(entry["document"].encode("utf-8")))
        self.assertEqual(result["trace"]["skill_reads"][0]["origin"], "model_requested")

    async def test_unreadable_skill_does_not_enable_reader(self):
        only_unreadable = {"S1": {**load_registry()["S1"], "readable": False}}
        with (patch("backend.skills.runtime._read_document", side_effect=AssertionError("unexpected read")),
              self.assertRaises(RegistryError)):
            read_skill("S1", registry=only_unreadable)
        with patch("backend.agent.runtime.load_runtime_registry", return_value=only_unreadable):
            _, requests, _ = await self.exercise([final("你好。")])
        self.assertNotIn("read_skill", offered(requests[0]))
