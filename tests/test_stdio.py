"""Exercise MCP list/call across the actual CLI subprocess."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

import test_gateway
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SPEC = Path(__file__).resolve().parents[1] / "examples" / "openapi.yaml"


class StdioTest(unittest.TestCase):
    def test_version_matches_installed_package_without_a_spec(self) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "mcp_api_bridge", "--version"],
            check=True, capture_output=True, timeout=15, text=True,
        )
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.strip(), f"mcp-api-bridge {version('mcp-api-bridge')}")

    def test_inspect_works_without_base_url_and_is_deterministic(self) -> None:
        command = [sys.executable, "-m", "mcp_api_bridge", "inspect", str(SPEC)]
        # Keep only platform startup settings; provider and backend credentials are not inherited.
        env = {key: os.environ[key] for key in ("PATH", "SystemRoot", "WINDIR") if key in os.environ}
        first = subprocess.run(command, check=True, capture_output=True, timeout=15, env=env)
        second = subprocess.run(command, check=True, capture_output=True, timeout=15, env=env)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual([item["name"] for item in json.loads(first.stdout)], ["create_book", "get_book"])

    def test_inspect_reports_auth_configuration_instead_of_asking_for_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            spec = Path(directory) / "rest.json"
            spec.write_text(json.dumps({"version": 1, "operations": [{
                "name": "lookup", "method": "GET", "path": "/items",
                "parameters": [{"in": "header", "name": "X-API-Key", "schema": {"type": "string"}}],
            }]}), encoding="utf-8")
            result = subprocess.run([sys.executable, "-m", "mcp_api_bridge", "inspect", str(spec)],
                                    capture_output=True, text=True, check=False, timeout=15)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("lookup: header 'X-API-Key' is reserved", result.stderr)
        self.assertIn("configure backend authentication separately", result.stderr)

    def test_packaged_demo_uses_no_credentials_or_checkout_paths(self) -> None:
        env = {key: os.environ[key] for key in ("PATH", "SystemRoot", "WINDIR") if key in os.environ}
        command = [sys.executable, "-m", "mcp_api_bridge", "demo"]
        if sys.platform == "darwin":
            # Capture an actionable stack dump before the outer CI guard can
            # kill a stalled process. Run the same module entry point.
            command = [
                sys.executable, "-c",
                "import faulthandler, runpy; faulthandler.dump_traceback_later(12); "
                "runpy.run_module('mcp_api_bridge', run_name='__main__', alter_sys=True)",
                "demo",
            ]
        with tempfile.TemporaryDirectory() as cwd:
            try:
                result = subprocess.run(
                    command, check=False, env=env, cwd=cwd, capture_output=True, timeout=25, text=True,
                )
            except subprocess.TimeoutExpired as exc:
                self.fail(f"Demo process failed to exit: stdout={exc.stdout!r}, stderr={exc.stderr!r}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "called": "get_book", "tools": ["get_book"],
            "result": {"id": "demo", "title": "The Local Library"},
        })

    def test_demo_rpc_deadline_leaves_transport_cleanup_uncancelled(self) -> None:
        from mcp_api_bridge.demo import run_demo
        from mcp_api_bridge.ir import BridgeError

        events: list[str] = []

        @asynccontextmanager
        async def transport(_params):
            events.append("transport entered")
            try:
                yield None, None
            finally:
                await asyncio.sleep(0.01)
                events.append("transport closed")

        class StalledSession:
            def __init__(self, *_args, **_kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_exc):
                pass

            async def initialize(self):
                events.append("initializing")
                await asyncio.Future()

        with (
            patch("mcp_api_bridge.demo.stdio_client", transport),
            patch("mcp_api_bridge.demo.ClientSession", StalledSession),
            patch("mcp_api_bridge.demo.Thread") as thread,
            patch("mcp_api_bridge.demo.RESULT_TIMEOUT", 0.05),
            self.assertRaisesRegex(BridgeError, "Demo timed out while initializing MCP stdio"),
        ):
            try:
                run_demo()
            finally:
                thread.assert_not_called()
                self.assertEqual(events, ["transport entered", "initializing", "transport closed"])

    def test_packaged_spec_matches_the_manual_demo(self) -> None:
        from importlib.resources import files

        self.assertEqual(files("mcp_api_bridge").joinpath("demo_openapi.yaml").read_bytes(), SPEC.read_bytes())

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
