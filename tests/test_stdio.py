"""Exercise MCP list/call across the actual CLI subprocess."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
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
        with tempfile.TemporaryDirectory() as cwd:
            result = subprocess.run(
                [sys.executable, "-m", "mcp_api_bridge", "demo"],
                check=True, env=env, cwd=cwd, capture_output=True, timeout=25, text=True,
            )
        self.assertEqual(json.loads(result.stdout), {
            "called": "get_book", "tools": ["get_book"],
            "result": {"id": "demo", "title": "The Local Library"},
        })

    def test_demo_binds_numeric_loopback_without_reverse_dns(self) -> None:
        from mcp_api_bridge.demo import run_demo

        with patch("socket.getfqdn", side_effect=AssertionError("Demo must not resolve a loopback name")):
            self.assertEqual(run_demo()["result"], {"id": "demo", "title": "The Local Library"})

    def test_packaged_spec_matches_the_manual_demo(self) -> None:
        from importlib.resources import files

        self.assertEqual(files("mcp_api_bridge").joinpath("demo_openapi.yaml").read_bytes(), SPEC.read_bytes())

    def test_real_mcp_client_and_backend(self) -> None:
        test_gateway.GatewayTest.setUpClass()
        self.addCleanup(test_gateway.GatewayTest.tearDownClass)
        asyncio.run(asyncio.wait_for(self._exercise(), 30))

    def test_serve_uses_the_same_selection_and_keeps_writes_off(self) -> None:
        test_gateway.GatewayTest.setUpClass()
        self.addCleanup(test_gateway.GatewayTest.tearDownClass)
        with tempfile.TemporaryDirectory() as directory:
            spec = Path(directory) / "selected.json"
            spec.write_text(json.dumps({"openapi": "3.1.0", "paths": {
                "/books": {
                    "get": {"operationId": "get_books", "tags": ["library"], "parameters": [
                        {"name": "fields", "in": "query", "schema": {"type": "array", "items": {"type": "string"}}},
                    ]},
                    "post": {"operationId": "create_book", "tags": ["library"]},
                },
                "/unsupported": {"trace": {}},
                "/other": {"get": {"operationId": "get_other", "tags": ["library"]}},
            }}), encoding="utf-8")
            flags = ["--path", "/books", "--method", "get", "--tag", "library",
                     "--omit-optional-query", "fields"]
            # The full, unfiltered source cannot be served as-is.
            unfiltered = subprocess.run(
                [sys.executable, "-m", "mcp_api_bridge", "inspect", str(spec)],
                check=False, capture_output=True, timeout=15, text=True,
            )
            self.assertEqual(unfiltered.returncode, 2)
            expected = subprocess.run(
                [sys.executable, "-m", "mcp_api_bridge", "inspect", str(spec), *flags],
                check=True, capture_output=True, timeout=15, text=True,
            )
            asyncio.run(asyncio.wait_for(self._exercise_selected(spec, flags, json.loads(expected.stdout)), 30))

    async def _exercise_selected(self, spec: Path, flags: list[str], expected: list[dict]) -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mcp_api_bridge", "serve", str(spec), "--base-url", test_gateway.GatewayTest.url, *flags],
        )
        async with (
            stdio_client(params) as (reader, writer),
            ClientSession(reader, writer) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            self.assertEqual([tool.name for tool in tools.tools], ["get_books"])
            self.assertEqual(tools.tools[0].inputSchema, expected[0]["inputSchema"])
            response = await session.call_tool("get_books", {})
            self.assertFalse(response.isError)
            self.assertEqual(json.loads(response.content[0].text), {"path": "/books"})
            self.assertTrue((await session.call_tool("create_book", {})).isError)

    def test_serve_selection_does_not_enable_write_tools(self) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "mcp_api_bridge", "serve", str(SPEC),
             "--base-url", "http://127.0.0.1:1", "--method", "post"],
            check=False, capture_output=True, timeout=15, text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("No tools enabled; write methods require --allow-write", result.stderr)

    def test_mcp_results_preserve_exact_text_and_offer_json_objects(self) -> None:
        test_gateway.GatewayTest.setUpClass()
        self.addCleanup(test_gateway.GatewayTest.tearDownClass)
        asyncio.run(asyncio.wait_for(self._exercise_result_types(), 30))

    async def _exercise_result_types(self) -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mcp_api_bridge", "serve", str(SPEC), "--base-url", test_gateway.GatewayTest.url],
        )
        expected = {
            "/books/json-object": {"title": "Books", "items": [2, None]},
            "/books/json-empty-object": {},
        }
        async with (
            stdio_client(params) as (reader, writer),
            ClientSession(reader, writer) as session,
        ):
            await session.initialize()
            for path, (_, raw) in test_gateway.RAW_RESPONSES.items():
                with self.subTest(path=path):
                    response = await session.call_tool("get_book", {"path": {"book": path.rsplit("/", 1)[1]}})
                    self.assertFalse(response.isError)
                    self.assertEqual(response.content[0].text, raw)
                    self.assertEqual(response.structuredContent, expected.get(path))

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
