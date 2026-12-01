"""Capability discovery and startup status do not imply usable business data."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from backend.agent_service import ChatService
from backend.tools.registry import MCPRegistryError


class CapabilityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.chat = ChatService(None, root)

    def test_disabled_missing_key_and_partial_discovery(self):
        from backend.config import RuntimeSettings
        self.chat.settings = RuntimeSettings({}, {})
        self.assertEqual(self.chat.discovery_state("rollinggo", {}), "disabled")
        self.chat.settings = RuntimeSettings({"TRAVEL_M19_QUOTES": "1"}, {})
        self.assertEqual(self.chat.discovery_state("rollinggo", {}), "credential_missing")
        self.chat.limits["rollinggo"] = object()
        observed = {"status": "cached", "tools": ["searchHotels"]}
        self.assertEqual(self.chat.discovery_state("rollinggo", observed), "no_allowed_tools")
        observed["tools"].append("getHotelDetail")
        self.assertEqual(self.chat.discovery_state("rollinggo", observed), "ready")

    def test_bridge_reads_configured_project_and_distinguishes_unpriced_flights(self):
        from backend.providers.variflight_mcp import configured_key, flight_options, BEIJING
        from datetime import datetime, timedelta
        project = self.chat.project
        (project / ".env").write_text("VARIFLIGHT_API_KEY=fixture-value", encoding="utf-8")
        with patch.dict("os.environ", {"TRAVEL_VARIFLIGHT_PROJECT": str(project)}, clear=True):
            self.assertEqual(configured_key(), "fixture-value")
        departure = datetime(2026, 12, 4, 11, tzinfo=BEIJING)
        day = departure.date().isoformat()
        start = SimpleNamespace(kind="airport", iata="SHA")
        end = SimpleNamespace(kind="airport", iata="KWE")
        row = dict(flightdepcode=start.iata, flightarrcode=end.iata, depdate=day, stopflag=0,
                   flightno="MU1234", flightdeptimeplandate=departure.timestamp(),
                   flightarrtimeplandate=(departure + timedelta(hours=3)).timestamp(), cabins=[])
        self.assertEqual(flight_options([], start, end, day, "economy", 3), [])
        with self.assertRaisesRegex(ValueError, "unpriced"):
            flight_options([row], start, end, day, "economy", 3)
        row["cabins"] = [{"cabinclass": "Y", "price": 321}]
        self.assertEqual(flight_options([row], start, end, day, "economy", 3)[0]["price"], 321)

    def setup_registry(self, outcome):
        self.chat.limits = {"osm": None}
        self.chat.registry = SimpleNamespace(services={"osm": {}}, allowed={"osm": {"route"}},
                                            discover=AsyncMock(side_effect=outcome))

    async def test_t01_05_configuration_without_discovery(self):
        self.setup_registry(MCPRegistryError("timeout"))
        self.assertEqual(await self.chat.catalog(), [])
        state = self.chat.capability_status()["osm"]
        self.assertTrue(state["configured"])
        self.assertFalse(state["discovered"])
        self.assertEqual(state["failure_code"], "timeout")

    async def test_t01_06_discovery_without_business_call(self):
        async def discovered(_):
            return [{"alias": "route", "service_id": "osm", "original_name": "route",
                     "input_schema": {"type": "object"}}]
        self.setup_registry(discovered)
        await self.chat.catalog()
        state = self.chat.capability_status()["osm"]
        self.assertTrue(state["schema_valid"])
        self.assertEqual(state["last_call_status"], "unknown")

    async def test_t01_07_optional_missing_service_keeps_other_catalog(self):
        async def discovered(_):
            return [{"alias": "route", "service_id": "osm", "original_name": "route",
                     "input_schema": {"type": "object"}}]
        self.setup_registry(discovered)
        entries = await self.chat.catalog({"osm", "rollinggo"})
        self.assertEqual({e["service_id"] for e in entries}, {"osm"})
        self.assertFalse(self.chat.capability_status()["rollinggo"]["configured"])

    async def test_t01_08_malformed_mcp_file_is_diagnosable_and_safe(self):
        (self.chat.project/".mcp.json").write_text("{ repair-test-only-secret", encoding="utf-8")
        with patch.dict("os.environ", {}, clear=True), patch("backend.agent_storage.interrupt_running"):
            async with self.chat:
                self.assertEqual(self.chat.mcp_config["failure_code"], "invalid_mcp_json")
                self.assertIn(".mcp.json", self.chat.mcp_config["action"])
                self.assertNotIn("repair-test-only-secret", repr(self.chat.mcp_config))
