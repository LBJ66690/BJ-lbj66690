"""Offline contract for safe previews from actual model content fragments."""
import asyncio
import unittest

from backend.agent.answer_stream import AnswerStream, JsonTextReader


class JsonAnswer(unittest.TestCase):
    def test_full_credential_is_redacted_before_bearer_pattern(self):
        from backend.agent_service import public_run_data

        secret = "fixture~suffix-private!"
        text = public_run_data("链接前 Bearer " + secret, (secret,))
        self.assertEqual(text, "链接前 Bearer [redacted]")

    def test_top_level_text_with_nested_patch_and_split_escapes(self):
        reader = JsonTextReader()
        chunks = ('{"memory_patch":{"text":"NEVER"},"te', 'xt":"先去甲秀楼',
                  r'\n再看\uD8', r'3D\uDE', '84","uncertainties":[]}')
        self.assertEqual([reader.feed(chunk) for chunk in chunks], ["", "先去甲秀楼", "\n再看", "", "🚄"])

    def test_rejects_lone_surrogate_and_ambiguous_markdown_wrapper(self):
        for raw in (r'{"text":"\uDE84"}', '```json\n{"text":"未核实"}'):
            self.assertEqual(JsonTextReader().feed(raw), "")


class AnswerEvents(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []
        async def emit(kind, data):
            self.events.append((kind, dict(data)))
        self.answer = AnswerStream(emit, ("仅用于离线验证的凭据",), delay=.015)

    async def asyncTearDown(self):
        await self.answer.reset("aborted")

    async def test_real_characters_publish_immediately_then_flush_without_next_chunk(self):
        content = self.answer.begin(step=1, attempt=1, visible=True)
        await content('{"text":"建议先')
        self.assertEqual([kind for kind, _ in self.events], ["answer.started", "answer.delta"])
        await content("去")
        await content("甲秀楼")
        self.assertEqual(len(self.events), 2)
        await asyncio.sleep(.04)
        self.assertEqual([item["delta"] for kind, item in self.events if kind == "answer.delta"],
                         ["建议先", "去甲秀楼"])

    async def test_cross_fragment_secret_and_url_never_enter_events(self):
        content = self.answer.begin(step=1, attempt=1, visible=True)
        await content('{"text":"贵阳，只有公开信息。仅用于离')
        await content('线验证的凭据和后续文字"}')
        await self.answer.flush()
        self.assertEqual(self.answer.published, "贵阳，只有公开信息。")
        await self.answer.reset("retry")
        other = self.answer.begin(step=1, attempt=2, visible=True)
        await other('{"text":"官方链接是 ht')
        await other('tps://private.invalid/?key=private-value"}')
        await self.answer.flush()
        self.assertEqual(self.answer.published, "官方链接是 ")
        self.assertNotIn("private", repr(self.events))

    async def test_reset_discards_buffer_and_rejects_late_fragments(self):
        first = self.answer.begin(step=1, attempt=1, visible=True)
        await first('{"text":"旧')
        await first("候选")
        await self.answer.reset("repair")
        await first('不应出现"}')
        next_attempt = self.answer.begin(step=2, attempt=1, visible=True)
        await next_attempt('{"text":"新正文"}')
        self.assertEqual([kind for kind, _ in self.events],
                         ["answer.started", "answer.delta", "answer.reset", "answer.started", "answer.delta"])
        self.assertNotIn("旧候选", repr(self.events))
        self.assertNotEqual(self.events[0][1]["answer_id"], self.events[3][1]["answer_id"])

    async def test_ambiguous_tool_turn_is_buffered(self):
        callback = self.answer.begin(step=1, attempt=1, visible=False)
        await callback('{"text":"工具计划不要显示"}')
        await self.answer.flush()
        self.assertEqual(self.events, [])
