"""MCP wire envelopes and discovery rules with the locked SDK types."""
from contextlib import asynccontextmanager
import unittest
from unittest.mock import AsyncMock

from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool

from backend.tools.registry import MCPRegistry, MCPRegistryError


def text(s):
    return TextContent(type="text", text=s)


class RegistryTests(unittest.IsolatedAsyncioTestCase):
    def registry(self, name="fixture", *, output_schema=None):
        self.client = AsyncMock()
        self.client.list_tools.return_value = ListToolsResult(tools=[
            Tool(name=name, input_schema={"type":"object"}, output_schema=output_schema)])
        @asynccontextmanager
        async def session(_service):
            yield self.client
        registry = MCPRegistry({"fixtures":{}}, {"fixtures":{name}}, reuse=False)
        registry._session = session
        return registry

    async def test_t03_01_use_sdk_structured_text_empty_and_error_envelopes(self):
        schema = {"type":"object","required":["rows"],"properties":{"rows":{"type":"array"}}}
        registry = self.registry(output_schema=schema)
        alias = (await registry.discover("fixtures"))[0]["alias"]
        for packet, expected in [
            (CallToolResult(content=[], structured_content={"rows":[1]}), {"rows":[1]}),
            (CallToolResult(content=[text('{"rows":[1]}')]), {"rows":[1]}),
            (CallToolResult(content=[text('{"rows":[]}')]), {"rows":[]}),
        ]:
            self.client.call_tool.return_value = packet
            self.assertEqual(await registry.call(alias, {}), expected)
        for packet, code in [
            (CallToolResult(content=[text("fixture error")], is_error=True), "business"),
            (CallToolResult(content=[text('{"rows":')]), "protocol"),
            (CallToolResult(content=[], structured_content={"other":[]}), "invalid_tool_output"),
        ]:
            self.client.call_tool.return_value = packet
            with self.assertRaises(MCPRegistryError) as ctx:
                await registry.call(alias, {})
            self.assertEqual(ctx.exception.code, code)

    async def test_t03_02_all_discovery_pages_and_allowlist(self):
        registry = self.registry()
        tool = lambda name: Tool(name=name, input_schema={"type":"object"})
        registry.allowed["fixtures"].add("other")
        self.client.list_tools.side_effect = [
            ListToolsResult(tools=[tool("fixture"), tool("denied")], next_cursor="next"),
            ListToolsResult(tools=[tool("other")]),
        ]
        rows = await registry.discover("fixtures")
        self.assertEqual([r["original_name"] for r in rows], ["fixture", "other"])
        self.assertEqual([c.kwargs["params"].cursor for c in self.client.list_tools.await_args_list], [None,"next"])
        with self.assertRaises(MCPRegistryError):
            await registry.call(registry._alias("fixtures", "denied"), {})
        self.client.call_tool.assert_not_awaited()

    async def test_t03_03_multitext_is_never_silently_truncated(self):
        registry = self.registry()
        alias = (await registry.discover("fixtures"))[0]["alias"]
        self.client.call_tool.return_value = CallToolResult(content=[text('{}'),text('{"meaningful":true}')])
        with self.assertRaises(MCPRegistryError) as ctx:
            await registry.call(alias,{})
        self.assertEqual(ctx.exception.code, "protocol")
