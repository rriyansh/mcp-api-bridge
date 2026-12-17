"""Entrypoint for the MCP API Bridge command."""
from __future__ import annotations

import argparse
import asyncio
import errno
import json
import os
import stat
import sys
from collections import Counter
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from . import schema_contract
from .ir import BridgeError, Operation, validate_operations
from .parsers import load_operations
from .parsers.openapi_parser import Selection

FORMATS = ("auto", "openapi", "swagger", "postman", "rest", "graphql")


def _version() -> str:
    try:
        return version("mcp-api-bridge")
    except PackageNotFoundError:
        return "development checkout"


def _closed_stdout_pipe(exc: OSError) -> bool:
    if isinstance(exc, BrokenPipeError):
        return True
    # On Windows, the CRT can report a closed anonymous pipe as EINVAL.
    # Do not reinterpret EINVAL on ordinary files, consoles, or unknown fds.
    if sys.platform != "win32" or exc.errno != errno.EINVAL:
        return False
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _write_json(value: object) -> None:
    _write_output(json.dumps(value, indent=2, sort_keys=True, allow_nan=False))


def _write_output(payload: str) -> None:
    try:
        print(payload, flush=True)
    except OSError as exc:
        if not _closed_stdout_pipe(exc):
            raise
        # A pipeline consumer may deliberately stop reading early. Prevent
        # Python from retrying the buffered write when it flushes on exit.
        with open(os.devnull, "wb") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())


def _explain(op: Operation, *, selected: bool, allow_write: bool) -> dict[str, object]:
    reason = "available"
    if not selected:
        reason = "excluded_by_selection"
    elif not op.read_only and not allow_write:
        reason = "requires_allow_write"
    return {
        "name": op.name,
        "source": {"method": op.method, "path": op.path,
                   "kind": "graphql_query" if op.graphql_query is not None else "http"},
        "selected": selected,
        "enabled": reason == "available",
        "read_only": op.read_only,
        "reason": reason,
        "parameters": [
            {"name": param.name, "origin": param.location,
             "required": param.required or param.location == "path"}
            for param in sorted(op.parameters, key=lambda p: (p.location, p.name))
        ],
        "body": {"present": op.body_schema is not None, "required": op.body_required},
    }


def _active_tools(operations: dict[str, Operation], *, allow_write: bool) -> dict[str, Operation]:
    return {name: operation for name, operation in operations.items() if operation.read_only or allow_write}


def _expected_catalog_names(names: list[str] | None, manifest: Path | None) -> set[str]:
    if manifest is not None:
        limit = 64 * 1024
        with manifest.open("rb") as handle:
            raw = handle.read(limit + 1)
        if len(raw) > limit:
            raise BridgeError("Expected tools file exceeds 64 KiB")
        try:
            names = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise BridgeError("Expected tools file must contain a UTF-8 JSON array") from None
    if not isinstance(names, list) or not names or any(
        not isinstance(name, str) or not name.strip() or name != name.strip() for name in names
    ):
        raise BridgeError("Expected tool names must be a nonempty list of strings without surrounding whitespace")
    duplicates = sorted(name for name, count in Counter(names).items() if count > 1)
    if duplicates:
        raise BridgeError(f"Duplicate expected tool names: {', '.join(duplicates)}")
    return set(names)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mcp-api-bridge", description="Compile local API specs into MCP tools.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {_version()}")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="Run an actual sample MCP tool call locally, without credentials")
    for name, help_text in (
        ("inspect", "Validate a local spec and print the MCP tool catalog without network access"),
        ("serve", "Serve the tool catalog over MCP stdio"),
        ("explain", "Explain one generated tool and its selection policy offline"),
        ("check", "Verify the exact served tool catalog without a network request"),
    ):
        cmd = commands.add_parser(name, help=help_text)
        cmd.add_argument("spec", type=Path)
        cmd.add_argument("--format", choices=FORMATS, default="auto")
        cmd.add_argument("--graphql-path", default="/graphql")
        if name == "explain":
            cmd.add_argument("tool", help="Compiled tool name (from inspect)")
        if name == "check":
            expected = cmd.add_mutually_exclusive_group(required=True)
            expected.add_argument("--expect-tool", action="append", metavar="NAME",
                                  help="Expected enabled tool name; repeat for each tool in the catalog")
            expected.add_argument("--expect-tools-file", type=Path, metavar="JSON",
                                  help="Read expected enabled tool names from a local JSON array")
            expected.add_argument("--snapshot-schema", action="store_true",
                                  help="Print a JSON baseline for the enabled input schemas")
            expected.add_argument("--expect-schema-file", type=Path, metavar="JSON",
                                  help="Check enabled input schemas against a JSON baseline")
        if name in {"serve", "explain", "check"}:
            cmd.add_argument("--allow-write", action="store_true")
        if name == "serve":
            cmd.add_argument("--base-url", required=True)
            cmd.add_argument("--timeout", type=float, default=10.0)
            cmd.add_argument("--bearer-env", metavar="VARIABLE")
        cmd.add_argument("--tag", action="append", help="Match an OpenAPI/Swagger tag (repeat for alternatives)")
        cmd.add_argument("--method", type=str.lower, action="append",
                         choices=("get", "head", "options", "post", "put", "patch", "delete"))
        cmd.add_argument("--path", action="append", help="Match an exact OpenAPI/Swagger path template")
        cmd.add_argument("--omit-optional-query", action="append", metavar="NAME",
                         help="Omit an optional query input; requires one path and method")
        cmd.add_argument("--omit-optional-body", action="store_true",
                         help="Omit an optional GET/HEAD body; requires one path and method")
    args = parser.parse_args(argv)
    try:
        if args.command == "demo":
            from .demo import run_demo

            _write_json(run_demo())
            return 0
        selection = None
        if any((args.tag, args.method, args.path, args.omit_optional_query, args.omit_optional_body)):
            selection = Selection(
                frozenset(args.path or ()), frozenset(args.method or ()), frozenset(args.tag or ()),
                frozenset(args.omit_optional_query or ()), args.omit_optional_body,
            )
        if args.command == "check":
            use_contract = args.snapshot_schema or args.expect_schema_file is not None
            expected_names = None if use_contract else _expected_catalog_names(args.expect_tool, args.expect_tools_file)
            baseline = schema_contract.read_snapshot(args.expect_schema_file) if args.expect_schema_file else None
            selected_ops = load_operations(
                args.spec, args.format, graphql_path=args.graphql_path, selection=selection,
                allow_empty_selection=True,
            )
            operations = validate_operations(selected_ops) if selected_ops else {}
            active = _active_tools(operations, allow_write=args.allow_write)
            if use_contract:
                contract = schema_contract.snapshot(active)
                if baseline is None:
                    _write_output(schema_contract.render_snapshot(contract))
                    return 0
                result = schema_contract.compare(baseline, contract)
                _write_json(result)
                return 0 if result["ok"] else 1
            assert expected_names is not None
            active_names = set(active)
            missing = sorted(expected_names - active_names)
            unexpected = sorted(active_names - expected_names)
            ok = not missing and not unexpected
            _write_json({"ok": ok, "missing": missing, "unexpected": unexpected})
            return 0 if ok else 1
        if args.command == "explain":
            selected_ops = load_operations(
                args.spec, args.format, graphql_path=args.graphql_path, selection=selection,
                allow_empty_selection=True,
            )
            candidates = validate_operations(selected_ops) if selected_ops else {}
            operation = candidates.get(args.tool)
            selected = operation is not None
            if operation is None and selection is not None:
                baseline = validate_operations(load_operations(
                    args.spec, args.format, graphql_path=args.graphql_path,
                ))
                operation = baseline.get(args.tool)
            if operation is None:
                raise BridgeError("No compiled tool with that name; run inspect to list tool names")
            _write_json(_explain(operation, selected=selected, allow_write=args.allow_write))
            return 0
        ops = validate_operations(load_operations(
            args.spec, args.format, graphql_path=args.graphql_path, selection=selection,
        ))
        if args.command == "inspect":
            catalog = [
                {"name": op.name, "description": op.description, "method": op.method,
                 "path": op.path, "read_only": op.read_only, "inputSchema": op.input_schema()}
                for op in ops.values()
            ]
            _write_json(catalog)
        else:
            from .runtime.api_gateway_runtime import Gateway
            from .runtime.mcp_server_runtime import serve

            gateway = Gateway(args.base_url, timeout=args.timeout, allow_write=args.allow_write,
                              bearer_env=args.bearer_env)
            active = _active_tools(ops, allow_write=args.allow_write)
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
