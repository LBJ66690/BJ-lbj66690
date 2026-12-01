"""A failed notice read carries a safe cause without changing its verdict."""
from asyncio import run
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from travel_catalog import public_catalog
from travel_evidence import EvidenceService, ToolResult
from travel_evidence_reader import PublicOriginalReader


class NoticeDiagnostics(unittest.TestCase):
    url = "https://www.hgscn.com/hgs/jqgg/"
    now = staticmethod(lambda: datetime(2026, 12, 1, tzinfo=timezone.utc))

    def test_failed_resolution_is_reported_without_exception_contents(self):
        reader = PublicOriginalReader({"www.hgscn.com"}, clock=self.now, enabled=True, structured=True)
        with patch("travel_evidence_reader.public_addresses", side_effect=ValueError("address detail")):
            outcome = reader.read(self.url)
        self.assertEqual((outcome.status, outcome.reason), ("invalid_response", "public_dns_validation_failed"))
        self.assertNotIn("address detail", repr(outcome))

    def test_authorized_notice_read_propagates_budget_reason(self):
        async def exhausted(url):
            return ToolResult("provider_error", reason="budget_exhausted")

        service = EvidenceService(public_catalog(), clock=self.now, reader=exhausted)
        result = run(service.verify_claim("huangguoshu", "opening", "2026-12-04", known_urls=[self.url]))
        self.assertEqual(result["claim"]["status"], "unconfirmed")
        read, = [row for row in result["stages"] if row["stage"] == "read"]
        self.assertEqual(read["reason"], "budget_exhausted")

    def test_zero_external_budget_produces_supported_result_and_no_http(self):
        from backend.dispatch_budget import use_batch_budget

        reader = PublicOriginalReader({"www.hgscn.com"}, clock=self.now, enabled=True, structured=True)
        limits = dict(max_model_requests=1, max_external_requests=0, max_output_token_allowance=64, max_seconds=10)
        with (use_batch_budget(limits),
              patch("travel_evidence_reader.public_addresses", return_value=["8.8.8.8"]),
              patch("travel_evidence_reader.PinnedHTTPS") as connection):
            outcome = reader.read(self.url)
        self.assertEqual((outcome.status, outcome.reason), ("provider_error", "budget_exhausted"))
        connection.return_value.request.assert_not_called()
