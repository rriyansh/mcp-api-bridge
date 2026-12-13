"""Entrypoint for the MCP API Bridge command."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from .ir import BridgeError, validate_operations
from .parsers import load_operations

FORMATS = ("auto", "openapi", "swagger", "postman", "rest", "graphql")


def _version() -> str:
    try:
        return version("mcp-api-bridge")
    except PackageNotFoundError:
        return "development checkout"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mcp-api-bridge", description="Compile local API specs into MCP tools.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {_version()}")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="Run an actual sample MCP tool call locally, without credentials")
    for name, help_text in (
        ("inspect", "Validate a local spec and print the MCP tool catalog without network access"),
        ("serve", "Serve the tool catalog over MCP stdio"),
    ):
        cmd = commands.add_parser(name, help=help_text)
        cmd.add_argument("spec", type=Path)
        cmd.add_argument("--format", choices=FORMATS, default="auto")
        cmd.add_argument("--graphql-path", default="/graphql")
        if name == "serve":
            cmd.add_argument("--base-url", required=True)
            cmd.add_argument("--allow-write", action="store_true")
            cmd.add_argument("--timeout", type=float, default=10.0)
            cmd.add_argument("--bearer-env", metavar="VARIABLE")
    args = parser.parse_args(argv)
    try:
        if args.command == "demo":
            from .demo import run_demo

            print(json.dumps(run_demo(), indent=2, sort_keys=True))
            return 0
        ops = validate_operations(load_operations(args.spec, args.format, graphql_path=args.graphql_path))
        if args.command == "inspect":
            catalog = [
                {"name": op.name, "description": op.description, "method": op.method,
                 "path": op.path, "read_only": op.read_only, "inputSchema": op.input_schema()}
                for op in ops.values()
            ]
            print(json.dumps(catalog, indent=2, sort_keys=True, allow_nan=False))
        else:
            from .runtime.api_gateway_runtime import Gateway
            from .runtime.mcp_server_runtime import serve

            gateway = Gateway(args.base_url, timeout=args.timeout, allow_write=args.allow_write,
                              bearer_env=args.bearer_env)
            active = {name: op for name, op in ops.items() if op.read_only or args.allow_write}
            if not active:
                raise BridgeError("No tools enabled; write methods require --allow-write")
            asyncio.run(serve(gateway, active))
    except (OSError, ValueError, RecursionError) as exc:
        print(f"mcp-api-bridge: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
