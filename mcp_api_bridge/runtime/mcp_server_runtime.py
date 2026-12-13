"""Local MCP stdio transport."""
from __future__ import annotations

import asyncio
from typing import Any

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from ..ir import BridgeError, Operation
from .api_gateway_runtime import Gateway


def build_server(gateway: Gateway, operations: dict[str, Operation]) -> Server:
    server = Server("mcp-api-bridge")

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [
            types.Tool(name=op.name, description=op.description, inputSchema=op.input_schema(),
                       annotations=types.ToolAnnotations(readOnlyHint=op.read_only))
            for op in operations.values()
        ]

    @server.call_tool(validate_input=False)
    async def call_tool(
        name: str, arguments: dict[str, Any],
    ) -> list[types.TextContent] | tuple[list[types.TextContent], dict[str, Any]]:
        operation = operations.get(name)
        if operation is None:
            raise BridgeError("Unknown or disabled tool")
        result = await asyncio.to_thread(gateway.call_result, operation, arguments)
        content = [types.TextContent(type="text", text=result.text)]
        if result.json_object is not None:
            return content, result.json_object
        return content

    return server


async def serve(gateway: Gateway, operations: dict[str, Operation]) -> None:
    server = build_server(gateway, operations)
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())
