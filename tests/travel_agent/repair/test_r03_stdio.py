"""The locked SDK connects to a real local subprocess over stdio."""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from backend.tools.registry import MCPRegistry, MCPRegistryError


class StdioTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.census = self.folder/"census.jsonl"
        fixture = Path(__file__).resolve().parents[1]/"fixtures/repair/fake_mcp_server.py"
        self.registry = MCPRegistry({"fixture":{"command":sys.executable,"args":[str(fixture),str(self.census)]}},
                                    {"fixture":{"fixture_lookup"}},timeout=3)
        self.addAsyncCleanup(self.close_registry)
        self.alias = (await self.registry.discover("fixture"))[0]["alias"]

    async def close_registry(self):
        if close := getattr(self.registry, "aclose", None):
            await close()

    def census_rows(self):
        return [json.loads(line) for line in self.census.read_text(encoding="utf-8").splitlines()]

    async def test_t03_04_discover_and_two_calls_reuse_session(self):
        a = await self.registry.call(self.alias,{})
        b = await self.registry.call(self.alias,{})
        self.assertEqual(a["session"], b["session"])
        self.assertEqual([r["kind"] for r in self.census_rows()].count("initialize"),1)

    async def test_t03_05_disconnect_allows_only_a_fresh_session(self):
        old = await self.registry.call(self.alias,{})
        with self.assertRaises(MCPRegistryError):
            await self.registry.call(self.alias,{"mode":"disconnect"})
        good = await self.registry.call(self.alias,{})
        self.assertNotEqual(old["session"],good["session"])
        self.assertEqual([r["kind"] for r in self.census_rows()].count("initialize"),2)

    async def test_t03_06_changed_configuration_invalidates(self):
        old = await self.registry.call(self.alias,{})
        self.registry.services["fixture"]["args"].append("v2")
        await self.registry.discover("fixture")
        fresh = await self.registry.call(self.alias,{})
        self.assertNotEqual(old["session"],fresh["session"])
        self.assertEqual(fresh["tag"],"v2")
        self.assertEqual([r["kind"] for r in self.census_rows()].count("initialize"),2)

    async def test_t03_07_cancel_and_close_services(self):
        call = asyncio.create_task(self.registry.call(self.alias,{"mode":"hang"}))
        await asyncio.sleep(.15)
        follower = asyncio.create_task(self.registry.call(self.alias,{}))
        call.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await call
        try:
            await asyncio.wait_for(follower,3.5)
        except MCPRegistryError:
            self.assertTrue((await self.registry.call(self.alias,{}))["fixture"])
        await self.close_registry()
        self.assertEqual(self.registry.active_worker_count,0)
        pids = {row["pid"] for row in self.census_rows()}
        if sys.platform == "win32":
            output = subprocess.check_output(["tasklist.exe","/FO","CSV","/NH"],text=True,encoding="utf-8",errors="replace")
            self.assertTrue(all(f'"{pid}"' not in output for pid in pids))

    async def test_t03_08_conversation_scopes_do_not_share(self):
        from backend.tools.registry import MCP_SCOPE
        values = []
        for owner in ("A","B","A"):
            token = MCP_SCOPE.set((owner,"same-test-id"))
            try:
                values.append((await self.registry.call(self.alias,{}))["session"])
            finally:
                MCP_SCOPE.reset(token)
        self.assertEqual(values[0],values[2])
        self.assertNotEqual(values[0],values[1])
