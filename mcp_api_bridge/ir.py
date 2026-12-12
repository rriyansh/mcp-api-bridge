"""Transport-independent operation definitions and MCP input schemas."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
PLACEHOLDER = re.compile(r"\{([^{}]+)\}")
HEADER = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
GROUPS = {"path": "path", "query": "query", "header": "headers", "graphql": "variables"}
BLOCKED_HEADERS = frozenset({
    "accept", "accept-encoding", "authorization", "connection", "content-encoding",
    "content-length", "content-type", "cookie", "expect", "forwarded", "host",
    "keep-alive", "origin", "proxy-authorization", "proxy-connection", "referer",
    "te", "trailer", "transfer-encoding", "upgrade", "x-api-key",
})
SCHEMA_CHILDREN = {"properties", "patternProperties", "dependentSchemas", "$defs"}
SCHEMA_SINGLE = {"items", "contains", "not", "if", "then", "else", "propertyNames",
                 "additionalProperties", "unevaluatedProperties", "unevaluatedItems"}


class BridgeError(ValueError):
    """A safe diagnostic suitable for the CLI or an MCP client."""


@dataclass(frozen=True, slots=True)
class Parameter:
    name: str
    location: str
    schema: dict[str, Any]
    required: bool = False


@dataclass(frozen=True, slots=True)
class Operation:
    name: str
    description: str
    method: str
    path: str
    parameters: tuple[Parameter, ...] = ()
    body_schema: dict[str, Any] | None = None
    body_required: bool = False
    graphql_query: str | None = None

    @property
    def read_only(self) -> bool:
        return self.method in {"GET", "HEAD", "OPTIONS"} or self.graphql_query is not None

    def input_schema(self) -> dict[str, Any]:
        groups: dict[str, Any] = {}
        for param in self.parameters:
            group = groups.setdefault(
                GROUPS[param.location],
                {"type": "object", "additionalProperties": False, "properties": {}},
            )
            group["properties"][param.name] = param.schema
            if param.required or param.location == "path":
                group.setdefault("required", []).append(param.name)
        if self.body_schema is not None:
            groups["body"] = self.body_schema
        result: dict[str, Any] = {
            "type": "object", "properties": groups, "additionalProperties": False,
        }
        required = [
            key for key, val in groups.items()
            if (key == "body" and self.body_required) or (key != "body" and val.get("required"))
        ]
        if required:
            result["required"] = required
        return result


def check_path(path: str, *, templates: bool = False) -> None:
    if len(path) > 2048 or not path.startswith("/") or "//" in path:
        raise BridgeError("Expected a single-origin absolute path")
    literal = PLACEHOLDER.sub("x", path) if templates else path
    decoded = unquote(literal)
    if any(c in literal for c in "?#{}\\") or not re.fullmatch(
        r"(?:/[A-Za-z0-9._~!$&'()*+,;=:@-]*)+", literal,
    ) or decoded != literal or any(x in {".", ".."} for x in literal.split("/")):
        raise BridgeError("Path contains unsupported characters or dot segments")


def allowed_header(name: str) -> bool:
    low = name.lower()
    return (
        len(name) <= 128 and bool(HEADER.fullmatch(name))
        and low not in BLOCKED_HEADERS and not low.startswith(("x-forwarded-", "proxy-", "sec-"))
    )


def _check_schema(value: Any, depth: int = 0) -> None:
    if depth > 32:
        raise BridgeError("Schema nesting exceeds 32 levels")
    if not isinstance(value, dict):
        return
    if any(k in value for k in ("$ref", "$dynamicRef", "$recursiveRef", "$schema", "pattern",
                                 "patternProperties")):
        raise BridgeError("Input schema must have resolved references and no regex constraints")
    for key, child in value.items():
        if key in SCHEMA_CHILDREN and isinstance(child, dict):
            for nested in child.values():
                _check_schema(nested, depth + 1)
        elif key in SCHEMA_SINGLE:
            _check_schema(child, depth + 1)
        elif key in {"allOf", "oneOf", "anyOf", "prefixItems"} and isinstance(child, list):
            for nested in child:
                _check_schema(nested, depth + 1)


def validate_operations(operations: list[Operation]) -> dict[str, Operation]:
    if not 1 <= len(operations) <= 1000:
        raise BridgeError("Expected between 1 and 1000 operations")
    index: dict[str, Operation] = {}
    for op in operations:
        if not NAME.fullmatch(op.name) or op.name in index:
            raise BridgeError("Operation names must be unique, safe ASCII, and 1–64 characters")
        if op.method not in METHODS or len(op.description) > 4096 or len(op.parameters) > 100:
            raise BridgeError(f"{op.name}: unsupported method or oversized definition")
        check_path(op.path, templates=True)
        if op.graphql_query is not None and (
            op.method != "POST" or not op.graphql_query.startswith("query ")
        ):
            raise BridgeError(f"{op.name}: only generated GraphQL queries are supported")
        path_names = set(PLACEHOLDER.findall(op.path))
        if path_names != {p.name for p in op.parameters if p.location == "path"}:
            raise BridgeError(f"{op.name}: path placeholders and parameters differ")
        seen: set[tuple[str, str]] = set()
        for p in op.parameters:
            if p.location not in GROUPS or not p.name or len(p.name) > 128 or not p.name.isprintable():
                raise BridgeError(f"{op.name}: invalid parameter")
            key = (p.location, p.name.lower() if p.location == "header" else p.name)
            if key in seen:
                raise BridgeError(f"{op.name}: duplicate {p.location} parameter {p.name!r}")
            if p.location == "header" and not allowed_header(p.name):
                raise BridgeError(
                    f"{op.name}: header {p.name!r} is reserved or invalid; "
                    "remove it from tool inputs and configure backend authentication separately"
                )
            if (p.location == "graphql") != (op.graphql_query is not None):
                raise BridgeError(f"{op.name}: invalid GraphQL parameter placement")
            seen.add(key)
            _check_schema(p.schema)
        if op.body_schema is not None:
            if op.graphql_query is not None or op.method in {"GET", "HEAD"}:
                raise BridgeError(f"{op.name}: unexpected request body")
            _check_schema(op.body_schema)
        try:
            Draft202012Validator.check_schema(op.input_schema())
        except SchemaError:
            raise BridgeError(f"{op.name}: invalid JSON Schema") from None
        index[op.name] = op
    return index
