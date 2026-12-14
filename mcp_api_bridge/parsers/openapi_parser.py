"""Compile JSON HTTP operations from OpenAPI or Swagger."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ..ir import Operation, Parameter
from ._common import (
    METHODS,
    PATH_PARAM,
    SchemaResolver,
    boolean,
    mapping,
    operation_name,
    safe_path,
    sequence,
    slug,
    string,
    verb,
)

SCALARS = {"string", "integer", "number", "boolean"}
# OpenAPI 3.x Parameter Object reserves these names case-insensitively.
OPENAPI_OWNED_HEADERS = {"accept", "content-type", "authorization"}


@dataclass(frozen=True)
class Selection:
    """Select OpenAPI/Swagger operations before compiling the request shapes."""

    paths: frozenset[str] = frozenset()
    methods: frozenset[str] = frozenset()
    tags: frozenset[str] = frozenset()
    omit_query: frozenset[str] = frozenset()
    omit_body: bool = False

    def __post_init__(self) -> None:
        if not (self.paths or self.methods or self.tags):
            raise ValueError("Choose a path, method or tag to select operations")
        if (self.omit_body or self.omit_query) and (len(self.paths) != 1 or len(self.methods) != 1):
            raise ValueError("Omitting optional inputs requires exactly one --path and --method")
        if self.omit_body and not self.methods <= {"get", "head"}:
            raise ValueError("Omitting an optional body is limited to GET and HEAD")


def description(obj: dict[str, Any]) -> str:
    return string(obj.get("description", obj.get("summary", "")), "Description")[:4096]


def parameter(
    raw: Any, resolver: SchemaResolver, swagger: bool, *, manifest: bool = False,
) -> Parameter:
    p = resolver.object(raw)
    location = string(p.get("in"), "Parameter location")
    if location not in {"path", "query", "header"}:
        raise ValueError(f"Unsupported parameter location: {location!r}")
    name = string(p.get("name"), "Parameter name")
    required = boolean(p.get("required", manifest and location == "path"), "Parameter required")
    if location == "path" and not required:
        raise ValueError("Path parameters must be required")
    swagger_multi = (
        swagger and location == "query" and p.get("type") == "array"
        and p.get("collectionFormat") == "multi"
    )
    if ("content" in p or p.get("allowReserved") or p.get("allowEmptyValue")
            or ("collectionFormat" in p and not swagger_multi)):
        raise ValueError("Non-default parameter serialization is not supported")
    if "style" in p and p["style"] != ("form" if location == "query" else "simple"):
        raise ValueError("Non-default parameter serialization is not supported")
    if swagger:
        keys = {"type", "format", "enum", "default", "minimum", "maximum",
                "exclusiveMinimum", "exclusiveMaximum", "minLength", "maxLength",
                "multipleOf", "pattern"}
        if swagger_multi:
            keys |= {"items", "minItems", "maxItems", "uniqueItems"}
        raw_schema = {k: p[k] for k in keys & p.keys()}
    else:
        raw_schema = p.get("schema")
    schema = resolver.schema(raw_schema)
    parameter_description = p.get("description")
    if "description" not in schema and isinstance(parameter_description, str):
        schema["description"] = parameter_description[:4096]
    t = schema.get("type")
    if swagger_multi or (t == "array" and location == "query" and not (swagger or manifest)):
        if not swagger_multi and p.get("explode", True) is not True:
            raise ValueError("OpenAPI query arrays require form serialization with explode=true")
        items = schema.get("items")
        item_type = items.get("type") if isinstance(items, dict) else None
        if not isinstance(item_type, str) or item_type not in SCALARS or "prefixItems" in schema:
            raise ValueError("Query arrays need one scalar item type")
        if schema.get("maxItems") == 0:
            raise ValueError("Query arrays need at least one serializable item")
        # Repeated keys cannot distinguish an empty array from an absent field.
        schema["minItems"] = max(1, schema.get("minItems", 0))
    elif not isinstance(t, str) or t not in SCALARS:
        raise ValueError("HTTP parameters must have a scalar type")
    return Parameter(name=name, location=location, schema=schema, required=required)


def groups(
    values: Any, resolver: SchemaResolver, *, openapi: bool = False,
) -> dict[tuple[str, str], dict[str, Any]]:
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for value in sequence(values, "Parameters"):
        p = resolver.object(value)
        location = string(p.get("in"), "Parameter location")
        name = string(p.get("name"), "Parameter name")
        key = location, name.lower() if location == "header" else name
        if openapi and location == "header" and key[1] in OPENAPI_OWNED_HEADERS:
            continue
        if key in out:
            raise ValueError(f"Duplicate parameter: {key!r}")
        out[key] = p
    return out


def json_body_v3(raw: Any, resolver: SchemaResolver) -> tuple[dict[str, Any], bool]:
    body = resolver.object(raw)
    content = mapping(body.get("content"), "Request body content")
    if "application/json" not in content:
        raise ValueError("Only application/json request bodies are supported")
    media = mapping(content["application/json"], "Application/json media type")
    return resolver.schema(media.get("schema")), boolean(
        body.get("required", False), "Request body required",
    )


def operations(root: dict[str, Any], *, swagger: bool, selection: Selection | None = None) -> list[Operation]:
    if swagger:
        if selection and selection.omit_body:
            raise ValueError("Omitting an optional body requires OpenAPI 3.x")
        if root.get("swagger") != "2.0":
            raise ValueError("Expected Swagger 2.0")
    else:
        version = string(root.get("openapi"), "OpenAPI version")
        if not re.fullmatch(r"3\.[01]\.\d+", version):
            raise ValueError("Expected OpenAPI 3.0.x or 3.1.x")
        if "jsonSchemaDialect" in root:
            raise ValueError("Custom OpenAPI schema dialects are not supported")
    resolver = SchemaResolver(root)
    out: list[Operation] = []
    for path, raw_path in mapping(root.get("paths"), "Paths").items():
        if path.startswith("x-") or (selection and selection.paths and path not in selection.paths):
            continue
        if selection is None:
            safe_path(path)
        common = resolver.object(raw_path)
        common_parameters = None if selection else groups(common.get("parameters", []), resolver, openapi=not swagger)
        for method, raw_op in common.items():
            if selection and selection.methods and method not in selection.methods:
                continue
            if method not in METHODS:
                if method == "trace":
                    raise ValueError("TRACE operations are not supported")
                continue
            try:
                op = resolver.object(raw_op)
                if selection and selection.tags:
                    tags = sequence(op.get("tags", []), "Operation tags")
                    if not selection.tags.intersection(string(tag, "Operation tag") for tag in tags):
                        continue
                if common_parameters is None:
                    common_parameters = groups(common.get("parameters", []), resolver, openapi=not swagger)
                out.append(operation(
                    path, method, op, common_parameters, root, resolver, swagger=swagger, selection=selection,
                ))
            except ValueError as exc:
                raise ValueError(f"{method.upper()} {path}: {exc}") from None
    return out


def operation(
    path: str, method: str, op: dict[str, Any], common_parameters: dict[tuple[str, str], dict[str, Any]],
    root: dict[str, Any], resolver: SchemaResolver, *, swagger: bool, selection: Selection | None,
) -> Operation:
    combined = common_parameters | groups(op.get("parameters", []), resolver, openapi=not swagger)
    if selection:
        for name in sorted(selection.omit_query):
            key = ("query", name)
            if key not in combined or boolean(combined[key].get("required", False), "Parameter required"):
                raise ValueError(f"Cannot omit missing or required query parameter {name!r}")
            del combined[key]
    body_schema: dict[str, Any] | None = None
    body_required = False
    if swagger:
        payload = [p for (location, _), p in combined.items() if location == "body"]
        if len(payload) > 1:
            raise ValueError("Swagger operation has more than one body")
        if payload:
            if "application/json" not in sequence(
                op.get("consumes", root.get("consumes", [])), "Swagger consumes",
            ):
                raise ValueError("Swagger body must declare application/json")
            body_schema = resolver.schema(payload[0].get("schema"))
            body_required = boolean(payload[0].get("required", False), "Body required")
    elif selection and selection.omit_body:
        if "requestBody" not in op:
            raise ValueError("Cannot omit a missing request body")
        body = resolver.object(op["requestBody"])
        if boolean(body.get("required", False), "Request body required"):
            raise ValueError("Cannot omit a required request body")
    elif "requestBody" in op:
        body_schema, body_required = json_body_v3(op["requestBody"], resolver)
    parameters = tuple(parameter(p, resolver, swagger) for (location, _), p in combined.items()
                       if not (location == "body" and swagger))
    base = root.get("basePath", "") if swagger else ""
    base = safe_path(base).rstrip("/") if base else ""
    actual_path = safe_path(base + path)
    represented = {p.name for p in parameters if p.location == "path"}
    if represented != set(PATH_PARAM.findall(actual_path)):
        raise ValueError(f"Path parameter mismatch for {actual_path!r}")
    operation_id = op["operationId"] if "operationId" in op else slug(method + "_" + path)
    if selection and isinstance(operation_id, str) and re.fullmatch(r"[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)+", operation_id):
        operation_id = operation_id.replace("/", "_")
    name = operation_name(operation_id)
    return Operation(
        name=name, description=description(op), method=verb(method), path=actual_path,
        parameters=parameters, body_schema=body_schema, body_required=body_required,
    )


def rest_manifest(root: dict[str, Any]) -> list[Operation]:
    if type(root.get("version")) is not int or root.get("version") != 1:
        raise ValueError("REST manifest requires integer version 1")
    resolver = SchemaResolver(root)
    out: list[Operation] = []
    for value in sequence(root.get("operations"), "REST operations"):
        op = mapping(value, "REST operation")
        if unexpected := set(op) - {
            "name", "description", "method", "path", "parameters", "body", "bodyRequired",
        }:
            raise ValueError(f"Unknown REST operation fields: {', '.join(sorted(unexpected))}")
        parameters = tuple(parameter(p, resolver, False, manifest=True)
                           for p in groups(op.get("parameters", []), resolver).values())
        path = safe_path(op.get("path"))
        represented = {p.name for p in parameters if p.location == "path"}
        if represented != set(PATH_PARAM.findall(path)):
            raise ValueError(f"Path parameter mismatch for {path!r}")
        body = resolver.schema(op["body"]) if "body" in op else None
        required = boolean(op.get("bodyRequired", False), "Body required")
        if required and body is None:
            raise ValueError("bodyRequired needs a body schema")
        out.append(Operation(
            name=operation_name(op.get("name")), description=description(op),
            method=verb(op.get("method")), path=path, parameters=parameters,
            body_schema=body, body_required=required,
        ))
    return out
