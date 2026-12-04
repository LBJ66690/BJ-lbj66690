"""Real loopback HTTP regression for non-streaming ModelArts text baselines."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend.providers.modelarts_runtime import ModelArtsRuntime
from benchmark.core import ROOT, NATIVE_LIMITS
from benchmark.evidence import Journal
from benchmark.materials import Materials
from benchmark.product import Blocked, exercise_text


class TextTimeoutTests(unittest.IsolatedAsyncioTestCase):
    async def exchange(self, *, delay_body):
        payload = json.dumps({"choices":[{"message":{"content":"answer"}}]}).encode()
        async def server(reader, writer):
            try:
                await reader.readuntil(b"\r\n\r\n")
                if not delay_body:
                    await asyncio.sleep(.35)
                writer.write(f"HTTP/1.1 200 OK\r\nContent-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode())
                await writer.drain()
                if delay_body:
                    await asyncio.sleep(.35)
                writer.write(payload)
                await writer.drain()
            except ConnectionError:
                pass
            finally:
                writer.close()

        listener = await asyncio.start_server(server, "127.0.0.1", 0)
        port = listener.sockets[0].getsockname()[1]
        def short_runtime(*args, **kwargs):
            kwargs.update(idle_timeout=.12, total_timeout=1.5)
            return ModelArtsRuntime(*args, **kwargs)
        async with listener:
            with TemporaryDirectory() as tmp, patch.object(ModelArtsRuntime,"endpoint",f"http://127.0.0.1:{port}/chat"), patch(
                    "backend.providers.modelarts_runtime.ModelArtsRuntime", short_runtime), patch.dict(
                    NATIVE_LIMITS,provider_timeout_seconds=1.5):
                journal = Journal(Path(tmp)/"events")
                try:
                    await exercise_text("B1", ["offline"], Materials(ROOT), {"MAAS_API_KEY":"offline-key"}, journal, 2)
                except Blocked:
                    if not delay_body:
                        raise
                return journal.rows()

    async def test_slow_response_headers_fit_shared_deadline(self):
        rows = await self.exchange(delay_body=False)
        self.assertEqual([r["answer"] for r in rows if r["kind"]=="turn_finished"], ["answer"])
        self.assertEqual(sum(r["kind"]=="model_request" for r in rows),1)

    async def test_stalled_body_still_has_short_idle_timeout(self):
        rows = await self.exchange(delay_body=True)
        self.assertEqual([r.get("phase") for r in rows if r["kind"]=="request_outcome"], ["reading_body"]*2)
