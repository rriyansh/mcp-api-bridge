"""Compile read-only GraphQL tools from a local schema definition."""
from __future__ import annotations

from typing import Any

from graphql import (
    GraphQLError,
    GraphQLList,
    GraphQLNonNull,
    Undefined,
    ast_from_value,
    build_schema,
    is_composite_type,
    is_enum_type,
    print_ast,
    validate_schema,
)
from graphql.type import GraphQLEnumType

from ..ir import Operation, Parameter
from ._common import PATH_PARAM, operation_name, safe_path

SCALARS: dict[str, dict[str, Any]] = {
    "String": {"type": "string"},
    "Boolean": {"type": "boolean"},
    "Int": {"type": "integer", "minimum": -(2 ** 31), "maximum": 2 ** 31 - 1},
    "Float": {"type": "number"},
    "ID": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
}


def argument_schema(t: Any, *, nullable: bool = True) -> dict[str, Any]:
    if isinstance(t, GraphQLNonNull):
        return argument_schema(t.of_type, nullable=False)
    if isinstance(t, GraphQLList):
        result: dict[str, Any] = {"type": "array", "items": argument_schema(t.of_type)}
    elif isinstance(t, GraphQLEnumType):
        result = {"type": "string", "enum": list(t.values)}
    elif t.name in SCALARS:
        result = SCALARS[t.name].copy()
    else:
        raise ValueError(f"Unsupported GraphQL argument type: {t.name}")
    return {"anyOf": [result, {"type": "null"}]} if nullable else result


def operations(text: str, path: str) -> list[Operation]:
    path = safe_path(path)
    if PATH_PARAM.search(path):
        raise ValueError("GraphQL endpoint path cannot contain parameters")
    try:
        schema = build_schema(text, max_tokens=25_000)
        errors = validate_schema(schema)
        if errors:
            raise ValueError(f"Invalid GraphQL SDL: {errors[0].message}")
    except (GraphQLError, RecursionError, TypeError) as exc:
        raise ValueError(f"Invalid GraphQL SDL: {exc}") from exc
    if schema.query_type is None:
        raise ValueError("GraphQL SDL needs a query root")
    out: list[Operation] = []
    for name, field in schema.query_type.fields.items():
        params: list[Parameter] = []
        declarations: list[str] = []
        args: list[str] = []
        for argname, arg in field.args.items():
            params.append(Parameter(
                argname, "graphql", argument_schema(arg.type),
                isinstance(arg.type, GraphQLNonNull) and arg.default_value is Undefined,
            ))
            default = ast_from_value(arg.default_value, arg.type) if arg.default_value is not Undefined else None
            suffix = " = " + print_ast(default) if default is not None else ""
            declarations.append(f"${argname}: {arg.type}{suffix}")
            args.append(f"{argname}: ${argname}")
        bare = field.type
        while isinstance(bare, (GraphQLList, GraphQLNonNull)):
            bare = bare.of_type
        selection = ""
        if is_composite_type(bare):
            members = getattr(bare, "fields", {})
            scalars = ["__typename"]
            for key, member in members.items():
                kind = member.type
                while isinstance(kind, (GraphQLList, GraphQLNonNull)):
                    kind = kind.of_type
                if not member.args and (getattr(kind, "name", None) in SCALARS or is_enum_type(kind)):
                    scalars.append(key)
            selection = " { " + " ".join(scalars[:32]) + " }"
        definition = "(" + ", ".join(declarations) + ")" if declarations else ""
        args_call = "(" + ", ".join(args) + ")" if args else ""
        query = f"query BridgeOperation{definition} {{ {name}{args_call}{selection} }}"
        out.append(Operation(
            name=operation_name(name), description=(field.description or "")[:4096],
            method="POST", path=path, parameters=tuple(params), graphql_query=query,
        ))
    return out
