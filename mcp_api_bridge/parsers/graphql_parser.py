"""Compile read-only GraphQL tools from a local schema definition."""
from __future__ import annotations

from typing import Any

from graphql import (
    GraphQLError,
    GraphQLInputObjectType,
    GraphQLList,
    GraphQLNonNull,
    Undefined,
    ast_from_value,
    build_ast_schema,
    is_composite_type,
    is_enum_type,
    parse,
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


def _required(type_: Any, default: Any) -> bool:
    return isinstance(type_, GraphQLNonNull) and default is Undefined


class _InputCompiler:
    """Expand only bounded input trees, without emitting unresolved references."""

    def __init__(self) -> None:
        self.remaining = 20_000

    def schema(
        self, type_: Any, *, nullable: bool = True,
        active: tuple[str, ...] = (), depth: int = 0,
    ) -> dict[str, Any]:
        self.remaining -= 1
        if self.remaining < 0 or depth > 12:
            raise ValueError("GraphQL input schema exceeds its depth or expansion budget")
        if isinstance(type_, GraphQLNonNull):
            return self.schema(type_.of_type, nullable=False, active=active, depth=depth)
        if isinstance(type_, GraphQLList):
            result: dict[str, Any] = {
                "type": "array",
                "items": self.schema(type_.of_type, active=active, depth=depth + 1),
            }
        elif isinstance(type_, GraphQLInputObjectType):
            if getattr(type_, "is_one_of", False):
                raise ValueError("OneOf GraphQL input objects are not supported")
            if type_.name in active:
                raise ValueError(f"Recursive GraphQL input object is not supported: {type_.name}")
            nested = (*active, type_.name)
            properties = {
                name: self.schema(field.type, active=nested, depth=depth + 1)
                for name, field in type_.fields.items()
            }
            required = [name for name, field in type_.fields.items() if _required(field.type, field.default_value)]
            result = {"type": "object", "properties": properties, "additionalProperties": False}
            if required:
                result["required"] = required
        elif isinstance(type_, GraphQLEnumType):
            result = {"type": "string", "enum": list(type_.values)}
        elif type_.name in SCALARS:
            result = SCALARS[type_.name].copy()
        else:
            raise ValueError(f"Unsupported GraphQL argument type: {type_.name}")
        return {"anyOf": [result, {"type": "null"}]} if nullable else result


def operations(text: str, path: str) -> list[Operation]:
    path = safe_path(path)
    if PATH_PARAM.search(path):
        raise ValueError("GraphQL endpoint path cannot contain parameters")
    try:
        schema = build_ast_schema(parse(text, max_tokens=25_000))
        errors = validate_schema(schema)
        if errors:
            raise ValueError(f"Invalid GraphQL SDL: {errors[0].message}")
    except (GraphQLError, RecursionError, TypeError) as exc:
        raise ValueError(f"Invalid GraphQL SDL: {exc}") from exc
    if schema.query_type is None:
        raise ValueError("GraphQL SDL needs a query root")
    out: list[Operation] = []
    compiler = _InputCompiler()
    for name, field in schema.query_type.fields.items():
        params: list[Parameter] = []
        declarations: list[str] = []
        args: list[str] = []
        for argname, arg in field.args.items():
            params.append(Parameter(
                argname, "graphql", compiler.schema(arg.type),
                _required(arg.type, arg.default_value),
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
