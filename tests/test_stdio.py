"""Exercise MCP list/call across the actual CLI subprocess."""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import unittest
from pathlib import Path

import test_gateway
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SPEC = Path(__file__).resolve().parents[1] / "examples" / "openapi.yaml"


class StdioTest(unittest.TestCase):
    def test_inspect_works_without_base_url_and_is_deterministic(self) -> None:
        command = [sys.executable, "-m", "mcp_api_bridge", "inspect", str(SPEC)]
        first = subprocess.run(command, check=True, capture_output=True, timeout=15)
        second = subprocess.run(command, check=True, capture_output=True, timeout=15)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual([item["name"] for item in json.loads(first.stdout)], ["create_book", "get_book"])

    def test_real_mcp_client_and_backend(self) -> None:
        test_gateway.GatewayTest.setUpClass()
        self.addCleanup(test_gateway.GatewayTest.tearDownClass)
        asyncio.run(asyncio.wait_for(self._exercise(), 30))

    async def _exercise(self) -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mcp_api_bridge", "serve", str(SPEC), "--base-url", test_gateway.GatewayTest.url],
        )
        async with (
            stdio_client(params) as (reader, writer),
            ClientSession(reader, writer) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            self.assertEqual([tool.name for tool in tools.tools], ["get_book"])
            response = await session.call_tool("get_book", {"path": {"book": "demo"}})
            self.assertFalse(response.isError)
            self.assertEqual(json.loads(response.content[0].text), {"path": "/books/demo"})
            response = await session.call_tool("create_book", {"body": {"title": "demo"}})
            self.assertTrue(response.isError)
