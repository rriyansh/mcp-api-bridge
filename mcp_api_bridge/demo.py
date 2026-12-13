"""Run the packaged sample through the same MCP stdio and HTTP path as serve."""
from __future__ import annotations

import asyncio
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import as_file, files
from pathlib import Path
from datetime import timedelta
from threading import Thread

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError
from mcp.types import TextContent

from .ir import BridgeError

BOOK = {"id": "demo", "title": "The Local Library"}
REQUEST_PATH = "/books/demo?language=en"
RESULT_TIMEOUT = 15


class _BookHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path != REQUEST_PATH:
            self.send_error(404)
            return
        payload = json.dumps(BOOK).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, _format: str, *_args: object) -> None:
        pass


async def _call_book(spec: Path, backend: ThreadingHTTPServer) -> dict[str, object]:
    port = backend.server_address[1]
    parameters = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m", "mcp_api_bridge", "serve", str(spec),
            "--base-url", f"http://127.0.0.1:{port}", "--timeout", "3",
        ],
    )
    async with (
        stdio_client(parameters) as (reader, writer),
        ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=RESULT_TIMEOUT)) as session,
    ):
        stage = "initializing MCP stdio"
        try:
            async with asyncio.timeout(RESULT_TIMEOUT):
                await session.initialize()
                stage = "listing MCP tools"
                tools = [item.name for item in (await session.list_tools()).tools]
                if tools != ["get_book"]:
                    raise BridgeError("Demo expected exactly one read-only MCP tool")
                stage = "calling get_book"
                # Spawn and initialize the MCP subprocess before starting a worker
                # thread. Keep the server alive only while the call can reach it.
                thread = Thread(target=backend.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
                thread.start()
                try:
                    response = await session.call_tool(
                        "get_book", {"path": {"book": "demo"}, "query": {"language": "en"}},
                    )
                finally:
                    backend.shutdown()
                    thread.join()
        except TimeoutError:
            # The transport is outside the operation timeout: it can close its
            # stdin and reap the child without inheriting this cancellation.
            raise BridgeError(f"Demo timed out while {stage}") from None
        if response.isError or len(response.content) != 1 or not isinstance(response.content[0], TextContent):
            raise BridgeError("Demo did not receive a book from the MCP tool")
        result = json.loads(response.content[0].text)
        if result != BOOK:
            raise BridgeError("Demo returned an unexpected book payload")
        return {"tools": tools, "called": "get_book", "result": result}


def run_demo() -> dict[str, object]:
    """Start loopback backends only as long as needed for one actual tool call."""
    with (
        as_file(files("mcp_api_bridge").joinpath("demo_openapi.yaml")) as spec,
        ThreadingHTTPServer(("127.0.0.1", 0), _BookHandler) as backend,
    ):
        try:
            return asyncio.run(_call_book(spec, backend))
        except ExceptionGroup as exc:
            # AnyIO may wrap a BridgeError from the session as it exits.
            bridge_errors = exc.subgroup(BridgeError)
            if bridge_errors is not None:
                error = bridge_errors
                while isinstance(error, ExceptionGroup):
                    error = error.exceptions[0]
                raise BridgeError(str(error)) from None
            raise BridgeError("Demo could not complete the local MCP connection") from None
        except (OSError, McpError):
            raise BridgeError("Demo could not complete the local MCP connection") from None
