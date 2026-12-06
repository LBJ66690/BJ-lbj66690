"""Authenticated 06A/07D Agent event replay and terminal authority."""
import asyncio
from contextlib import contextmanager
from pathlib import Path
import json
import os
from tempfile import TemporaryDirectory
import time
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx2

from backend import agent_storage
from backend.agent_service import budget_for_turn
from backend.providers.modelarts_runtime import ModelArtsRuntime

from benchmark.evidence import Journal
from benchmark.product import Chat, instrument, loopback
from tests.travel_agent.test_v2_stream_transport import Body, DONE, frame, tool

import test_r04_conditions as cases


class StreamModel(ModelArtsRuntime):
    async def turn(self, messages, *, on_delta=None, **options):
        self.calls += 1
        text = self.texts[min(self.calls - 1, len(self.texts) - 1)]
        packet = {"kind": getattr(self, "kind", "answer"), "text": text,
                  "uncertainties": getattr(self, "uncertainties", []), "evidence_ids": []}
        encoded = json.dumps(packet, ensure_ascii=any(0xD800 <= ord(char) <= 0xDFFF for char in text))
        first = encoded.index('"text": "') + len('"text": "') + 5
        if on_delta:
            await on_delta(encoded[:first])
            for char in encoded[first:first + 6]:
                await on_delta(char)
        self.entered.set()
        while not self.release.is_set():
            await asyncio.sleep(.005)
        if on_delta:
            await on_delta(encoded[first + 6:])
        return 200, {"choices": [{"message": {"content": encoded}, "finish_reason": "stop"}],
                     "_stream_mode": "stream" if on_delta else "buffered"}


class StreamChat(unittest.TestCase):
    setUp = cases.fixture.setUp
    discover = cases.fixture.discover
    provider = cases.fixture.provider
    answer = cases.fixture.answer

    def connect_model(self, texts):
        model = self.chat.model = StreamModel("offline-only")
        model.entered, model.release = Event(), Event()
        model.calls, model.texts = 0, texts
        self.addCleanup(model.release.set)
        return model

    @contextmanager
    def reserved_terminal(self, calls=1):
        def limited(*args, **kwargs):
            budget = budget_for_turn(*args, **kwargs)
            # Force the existing reserved final-turn path. No test-specific tool filter.
            budget.max_logical_tool_calls = 0
            budget.max_model_requests = calls
            can_model = budget.can_model
            budget.can_model = lambda tokens, *, final=False: final and can_model(tokens, final=True)
            return budget
        with patch("backend.agent_service.budget_for_turn", side_effect=limited):
            yield

    def post(self):
        response = self.client.post(f"/api/v2/conversations/{self.cid}/messages", json={
            "text": "贵阳的老街值得去吗？", "client_request_id": uuid4().hex})
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["run_id"]

    def stored_events(self, run):
        with self.chat.repo.connection() as db:
            rows = db.execute("SELECT seq, type, payload FROM run_events WHERE run_id=? ORDER BY seq", (run,))
            return [(seq, kind, json.loads(payload)) for seq, kind, payload in rows]

    def await_terminal(self, run):
        for _ in range(300):
            status = self.client.get(f"/api/v2/runs/{run}").json()
            if status["state"] != "running":
                return status
            time.sleep(.01)
        self.fail("run did not finish")

    def test_preview_precedes_completion_and_replay_uses_same_sequence_and_final(self):
        model = self.connect_model(["建议先到老街散步，挑一家店坐一会儿。"])
        with self.reserved_terminal():
            run = self.post()
            self.assertTrue(model.entered.wait(4), "模型没有到达首段")
            early = self.stored_events(run)
            delta = [row for row in early if row[1] == "answer.delta"]
            self.assertTrue(delta, early)
            self.assertEqual(self.client.get(f"/api/v2/runs/{run}").json()["state"], "running")
            self.assertLess(len(delta), 7)
            self.assertNotIn("answer.completed", [kind for _, kind, _ in early])
            model.release.set()
            final = self.await_terminal(run)
        self.assertEqual(final["result"]["assistant_text"], model.texts[0])
        complete_seq = next(seq for seq, kind, _ in self.stored_events(run) if kind == "answer.completed")
        self.assertEqual(final["disclosure_activity"], [{"seq": complete_seq, "label": "答复已整理"}])
        replay = self.client.get(f"/api/v2/runs/{run}/events", headers={"Last-Event-ID": str(delta[0][0])})
        self.assertEqual(replay.status_code, 200)
        self.assertIn("event: answer.delta", replay.text)
        self.assertIn("event: answer.completed", replay.text)
        self.assertLess(replay.text.index("event: answer.completed"), replay.text.index("event: run.completed"))
        self.assertIn("答复已整理", replay.text)
        self.assertNotIn("tool_schema_hashes", replay.text)
        self.assertNotIn('"trace":', replay.text)
        self.assertEqual(model.calls, 1)

    def test_cancel_discards_active_preview_before_terminal_and_accepts_no_late_deltas(self):
        model = self.connect_model(["建议先在老街附近散步。"])
        with self.reserved_terminal():
            run = self.post()
            self.assertTrue(model.entered.wait(4))
            self.assertTrue(any(kind == "answer.delta" for _, kind, _ in self.stored_events(run)))
            stopped = self.client.post(f"/api/v2/runs/{run}/cancel")
            self.assertEqual(stopped.json()["state"], "cancelled")
            model.release.set()
        status = self.await_terminal(run)
        self.assertIsNone(status["result"])
        events = self.stored_events(run)
        self.assertNotIn("answer.completed", [kind for _, kind, _ in events])
        self.assertEqual([kind for _, kind, _ in events[-2:]], ["answer.reset", "run.cancelled"])
        self.assertEqual(events[-2][2]["reason"], "aborted")


    def test_interruption_resets_candidate_and_leaves_no_success_history(self):
        model = self.connect_model(["建议到老街走走。"])
        with self.reserved_terminal():
            run = self.post()
            self.assertTrue(model.entered.wait(4))
            agent_storage.interrupt_running(self.chat.repo)
            model.release.set()
        self.assertEqual(self.await_terminal(run)["state"], "interrupted")
        replay = self.client.get(f"/api/v2/runs/{run}/events")
        self.assertIn("event: answer.reset", replay.text)
        self.assertIn("event: run.interrupted", replay.text)
        self.assertNotIn("event: run.completed", replay.text)

    def test_repair_resets_candidate_and_replaces_the_final(self):
        model = self.connect_model(["我已经替你付款了。", "这次可以先比较街区，再决定去哪一处。"])
        model.release.set()
        with self.reserved_terminal(calls=2):
            run = self.post()
            status = self.await_terminal(run)
        self.assertEqual(status["result"]["assistant_text"], model.texts[-1])
        self.assertEqual(model.calls, 2)
        events = self.stored_events(run)
        candidates = [(kind, row["answer_id"]) for _, kind, row in events
                      if kind in {"answer.started", "answer.reset"}]
        self.assertEqual([kind for kind, _ in candidates], ["answer.started", "answer.reset", "answer.started"])
        self.assertEqual(candidates[0][1], candidates[1][1])
        self.assertNotEqual(candidates[1][1], candidates[2][1])

    def test_lonely_surrogate_is_rejected_and_uses_the_original_repair(self):
        model = self.connect_model(["带\ud800无效字符。", "建议慢慢走，累了可以先休息。"])
        model.release.set()
        with self.reserved_terminal(calls=2):
            run = self.post()
            final = self.await_terminal(run)
        self.assertEqual(model.calls, 2)
        self.assertEqual(final["state"], "completed")
        self.assertEqual(final["result"]["assistant_text"], model.texts[-1])

    def test_short_configured_credential_is_protected_across_provider_fragments(self):
        self.chat.child_credentials["fixture"] = "1239876"
        model = self.connect_model(["这里写了1239876，要核对吗？"])
        model.kind = "clarification"
        model.uncertainties = ["参考内容1239876待核实"]
        model.release.set()
        with self.reserved_terminal():
            run = self.post()
            final = self.await_terminal(run)
        self.assertNotIn("1239876", repr(self.stored_events(run)))
        self.assertNotIn("1239876", repr(final))
        self.assertIn("[redacted]", final["result"]["assistant_text"])
        self.assertEqual(final["result"]["result"]["question"], final["result"]["assistant_text"])
        self.assertIn("[redacted]", final["result"]["uncertainties"][0])
        replay = self.client.get(f"/api/v2/runs/{run}/events")
        self.assertNotIn("1239876", replay.text)


class HttpStreamChat(unittest.TestCase):
    reserved_terminal = StreamChat.reserved_terminal

    def test_real_http_stream_disconnect_and_resume_while_provider_is_paused(self):
        self.exercise_http_stream()

    def test_sse_reads_sqlite_if_an_in_process_notification_is_missed(self):
        with patch("backend.agent_service.ChatService.notify_events"):
            self.exercise_http_stream()

    def exercise_http_stream(self):
        """Actual provider adapter and localhost API, with no external provider transport."""
        release = Event()
        requests = []
        text = "建议慢慢走：" + "从老街慢慢步行到河边。" * 8
        encoded = json.dumps({"kind": "answer", "text": text, "uncertainties": [], "evidence_ids": []},
                             ensure_ascii=False)
        boundary = encoded.index(text) + 11

        class ModelBody(httpx2.AsyncByteStream):
            async def __aiter__(self):
                yield frame(delta={"content": encoded[:boundary], "reasoning_content": "不会进入公开事件"})
                while not release.is_set():
                    await asyncio.sleep(.005)
                for char in encoded[boundary:]:
                    yield frame(delta={"content": char})
                yield frame(finish="stop")
                yield frame(usage={"prompt_tokens": 50, "completion_tokens": 55})
                yield DONE

        async def send(request):
            requests.append(json.loads(request.content))
            return httpx2.Response(200, headers={"content-type": "text/event-stream"}, stream=ModelBody())

        def events(response):
            row = []
            for line in response.iter_lines():
                if line:
                    row.append(line)
                    continue
                if row:
                    yield json.loads(next(part[6:] for part in row if part.startswith("data: ")))
                    row = []

        with TemporaryDirectory() as scratch, patch.dict(os.environ, {
            "TRAVEL_MODEL_PROVIDER": "modelarts", "MAAS_API_KEY": "local-stream-fixture-only",
            "TRAVEL_MODEL_REASONING_EFFORT": "max",
        }):
            directory = Path(scratch)
            journal = Journal(directory / "stream-fixture.jsonl")
            with self.reserved_terminal(), instrument(
                    journal, 1, transport=httpx2.MockTransport(send)):
                with loopback(directory) as base, httpx2.Client(base_url=base, timeout=6, trust_env=False,
                                                               headers={"Origin": base}) as client:
                    chat = Chat(client, base, directory / "travel.sqlite3", journal)
                    chat.register()
                    cid = chat.create()
                    started = time.monotonic()
                    posted = chat.require("POST", f"/conversations/{cid}/messages", {
                        "text": "贵阳的老街值得去吗？", "client_request_id": uuid4().hex}, expected=202)
                    run = posted["run_id"]
                    event_url = f"/api/v2/runs/{run}/events"
                    try:
                        with client.stream("GET", event_url) as response:
                            self.assertEqual(response.status_code, 200)
                            first = next((event for event in events(response) if event["type"] == "answer.delta"), None)
                            self.assertIsNotNone(first, client.get(f"/api/v2/runs/{run}").json())
                            first_visible_ms = round((time.monotonic() - started) * 1000)
                            self.assertEqual(client.get(f"/api/v2/runs/{run}").json()["state"], "running")
                    finally:
                        release.set()
                    with client.stream("GET", event_url, headers={"Last-Event-ID": str(first["seq"])}) as response:
                        tail = list(events(response))
                    self.assertTrue(all(row["seq"] > first["seq"] for row in tail))
                    deltas = [first, *(row for row in tail if row["type"] == "answer.delta")]
                    self.assertEqual("".join(row["payload"]["delta"] for row in deltas), text)
                    self.assertEqual(tail[-1]["payload"]["result"]["assistant_text"], text.strip())
                    status = client.get(f"/api/v2/runs/{run}").json()
                    counters = status["result"]["trace"]["answer_stream"]
                    self.assertGreater(counters["provider_text_fragments"], 40)
                    self.assertLess(counters["delta_events"], counters["provider_text_fragments"] / 4)
                    self.assertEqual(status["result"]["trace"]["dispatch_budget"]["model_requests"], 1)
                    self.assertNotIn("不会进入公开事件", repr(tail))
                    records = journal.rows()
                    self.assertEqual(sum(row["kind"] == "model_request" for row in records), 1)
                    self.assertEqual(sum(row["kind"] == "model_response" for row in records), 1)
                    self.assertNotIn("不会进入公开事件", repr(records))
                    if os.environ.get("V2_OFFLINE_STREAM_METRICS") == "1":
                        print({"first_visible_ms": first_visible_ms, **counters})
        self.assertEqual(len(requests), 1)
        self.assertTrue(requests[0]["stream"])


    def test_fragmented_function_call_batch_runs_once_before_final_candidate(self):
        requests = []
        question = "请核对花溪公园的地点，再查本地报道怎么从公园走到十字街。"
        final = "可以沿花溪河一带步行往十字街，过桥前核对现场指示。"

        def limited(*args, **kwargs):
            budget = budget_for_turn(*args, **kwargs)
            budget.max_model_requests = 2
            return budget

        async def send(request):
            body = json.loads(request.content)
            requests.append(body)
            if len(requests) == 1:
                chunks = [
                    frame(delta={"reasoning_content": "离线内部思考", "content": "尚未读取的工具计划。",
                                 "tool_calls": [
                        tool(0, "kb-", "search_guizhou_", '{"query":"花溪公园', "function"),
                        tool(1, "poi-", "resolve_guizhou_", '{"query":"花溪', "function"),
                    ]}),
                    frame(delta={"tool_calls": [
                        tool(1, "one", "place", '公园"}'),
                        tool(0, "one", "knowledge", ' 十字街 花溪河"}'),
                    ]}, finish="tool_calls"),
                    DONE,
                ]
            elif len(requests) == 2:
                reads = [json.loads(message["content"]) for message in body["messages"] if message["role"] == "tool"]
                self.assertEqual({row["tool"] for row in reads}, {"search_guizhou_knowledge", "resolve_guizhou_place"})
                refs = [row["evidence_id"] for row in reads if row.get("evidence_id")]
                output = json.dumps({"kind": "answer", "text": final, "uncertainties": [], "evidence_ids": refs},
                                    ensure_ascii=False)
                chunks = [frame(delta={"content": output[:40]}), frame(delta={"content": output[40:]},
                                                                      finish="stop"), DONE]
            else:
                self.fail("unexpected model dispatch")
            return httpx2.Response(200, headers={"content-type": "text/event-stream"}, stream=Body(chunks))

        with TemporaryDirectory() as scratch, patch.dict(os.environ, {
            "TRAVEL_MODEL_PROVIDER": "modelarts", "MAAS_API_KEY": "local-stream-fixture-only",
            "TRAVEL_MODEL_REASONING_EFFORT": "max",
        }), patch("backend.agent_service.budget_for_turn", side_effect=limited):
            directory = Path(scratch)
            journal = Journal(directory / "stream-fixture.jsonl")
            with instrument(journal, 2, transport=httpx2.MockTransport(send)), loopback(directory) as base:
                with httpx2.Client(base_url=base, timeout=6, trust_env=False, headers={"Origin": base}) as client:
                    chat = Chat(client, base, directory / "travel.sqlite3", journal)
                    chat.register()
                    cid = chat.create()
                    posted = chat.require("POST", f"/conversations/{cid}/messages", {
                        "text": question, "client_request_id": uuid4().hex}, expected=202)
                    run = posted["run_id"]
                    replay = client.get(f"/api/v2/runs/{run}/events")
                    status = client.get(f"/api/v2/runs/{run}").json()
                    self.assertTrue(status["result"]["assistant_text"].startswith(final), status)
                    rows = status["result"]["trace"]["tools"]
                    self.assertEqual([(row["id"], row["status"]) for row in rows],
                                     [("kb-one", "PASS"), ("poi-one", "PASS")])
                    self.assertEqual(status["result"]["trace"]["dispatch_budget"]["model_requests"], 2)
                    self.assertIn("event: answer.delta", replay.text)
                    self.assertNotIn("尚未读取的工具计划", replay.text)
                    self.assertNotIn("离线内部思考", replay.text)
                    self.assertLess(replay.text.index("event: tool.finished"), replay.text.index("event: answer.started"))
        self.assertEqual([body["stream"] for body in requests], [True, True])
