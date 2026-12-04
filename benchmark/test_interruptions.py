import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx2
from benchmark.core import ROOT, NATIVE_LIMITS
from benchmark.evidence import Journal
from benchmark.materials import Materials
from benchmark.results import evidence_stats, aggregate
from benchmark.product import Blocked, exercise_text


class Interruptions(unittest.TestCase):
    def check_fault(self, handler, category, outcome, wall=10):
        with TemporaryDirectory() as folder, patch.dict(NATIVE_LIMITS, case_wall_seconds=wall):
            journal = Journal(Path(folder)/"events")
            with self.assertRaises(Blocked) as caught:
                asyncio.run(exercise_text("B0", ["offline"], Materials(ROOT), {"MAAS_API_KEY":"offline-test"},
                    journal, 3, transport=httpx2.MockTransport(handler)))
            self.assertEqual(caught.exception.category, category)
            rows = journal.rows()
            calls = [r for r in rows if r["kind"]=="request_outcome"]
            self.assertEqual(calls[-1]["outcome"], outcome)
            self.assertEqual([r["retry"] for r in calls],list(range(len(calls))))
            self.assertTrue(all(r["turn"]==1 and r["elapsed_s"]>=0 and r["request_id"] for r in calls))
            for call in calls:
                headers = [e for e in rows if e["kind"] == "response_headers" and e["request_id"] == call["request_id"]]
                if call.get("phase") == "reading_body":
                    self.assertEqual(len(headers), 1)
                    self.assertLess(rows.index(headers[0]), rows.index(call))
                elif call.get("phase") == "waiting_headers":
                    self.assertEqual(headers, [])
            return calls

    def test_provider(self):
        def forbidden(request):
            return httpx2.Response(403,headers={"x-request-id":"provider-id"},json={"error":{}})
        calls=self.check_fault(forbidden,"provider_http","http")
        self.assertEqual((calls[0]["http"],calls[0]["provider_id"]),(403,"provider-id"))

    def test_read(self):
        def read(request):
            raise httpx2.ReadTimeout("offline")
        calls = self.check_fault(read,"network_read_timeout","network_read_timeout")
        self.assertEqual([r["phase"] for r in calls], ["waiting_headers"] * 2)

    def test_timeout_after_headers(self):
        class StalledBody(httpx2.AsyncByteStream):
            async def __aiter__(self):
                yield b"{"
                raise httpx2.ReadTimeout("offline body")
        def handler(request):
            return httpx2.Response(200, headers={"x-request-id":"partial-id"}, stream=StalledBody())
        calls = self.check_fault(handler, "network_read_timeout", "network_read_timeout")
        self.assertEqual([(c["phase"], c["http"], c["provider_id"]) for c in calls],
                         [("reading_body", 200, "partial-id")] * 2)

    def test_legacy_read_timeouts_one_blocked_turn(self):
        events = [{"kind":"turn_started","turn":1,"at":"2026-12-04T00:00:00+00:00"},
                  *[{"kind":"request_outcome","outcome":"network_read_timeout","request_id":str(i)}
                    for i in range(2)],
                  {"kind":"attempt_blocked","category":"network_read_timeout","at":"2026-12-04T00:02:30.500+00:00"}]
        counts = evidence_stats(events)
        self.assertEqual(counts["read_timeout_phases"], {"unknown":2})
        overall = aggregate([{"id":"example","layer":"A","dimensions":[],"status":"BLOCKED","counts":counts}])
        self.assertEqual(overall["counts"]["read_timeouts"],2)
        self.assertEqual(overall["counts"]["blocked_turns"],1)
        self.assertEqual(overall["metrics"]["latency"]["blocked_turn"]["mean"],150.5)
        self.assertEqual(overall["metrics"]["latency"]["turn"]["n"],1)

    def test_runner_deadline(self):
        async def pending(request):
            await asyncio.sleep(5)
        self.check_fault(pending,"runner_deadline","cancelled",wall=0.2)

