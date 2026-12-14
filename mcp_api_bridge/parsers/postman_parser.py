"""Compile Postman Collection v2.0/v2.1 request templates without credentials."""
from __future__ import annotations

import re
from collections import Counter
from typing import Any
from urllib.parse import SplitResult, parse_qsl, urlsplit

from ..ir import Operation, Parameter, allowed_header
from ._common import (
    PATH_PARAM,
    json_value,
    mapping,
    safe_path,
    sequence,
    slug,
    string,
    verb,
)
from .openapi_parser import description

POSTMAN_SCHEMA = re.compile(r"https?://schema\.getpostman\.com/json/collection/v2\.[01]\.0/collection\.json")
PROTECTED_HEADERS = {
    "authorization", "proxy-authorization", "host", "cookie", "set-cookie",
    "content-length", "content-type", "connection", "transfer-encoding",
    "origin", "referer", "upgrade", "x-api-key",
}


def path_variable(segment: str) -> str:
    if segment.startswith(":"):
        return "{" + segment[1:] + "}"
    return re.sub(r"\{\{([A-Za-z_][A-Za-z0-9_-]*)\}\}", r"{\1}", segment)


def parse_url(value: Any) -> tuple[str, list[str]]:
    if not isinstance(value, dict):
        raw = split_url(string(value, "Postman URL"))
        return raw_path(raw.path), query_names(raw.query)
    if value.get("hash"):
        raise ValueError("URL fragments are not supported")
    raw = None
    if "path" in value:
        parts = sequence(value["path"], "Postman URL path")
        path = "/" + "/".join(path_variable(string(part, "URL segment")) for part in parts)
    else:
        raw = split_url(string(value.get("raw"), "Postman raw URL"))
        path = raw_path(raw.path)
    if "query" not in value:
        if raw is None and "raw" in value:
            raw = split_url(string(value["raw"], "Postman raw URL"))
        return safe_path(path), query_names(raw.query) if raw is not None else []
    query: list[str] = []
    for field in sequence(value["query"], "Postman query"):
        field = mapping(field, "Postman query item")
        if field.get("disabled", False) is not True:
            query.append(string(field.get("key"), "Postman query key"))
    return safe_path(path), query


def raw_path(path: str) -> str:
    return safe_path("/".join(path_variable(part) for part in (path or "/").split("/")))


def split_url(url: str) -> SplitResult:
    url = re.sub(r"^\{\{[A-Za-z_][A-Za-z0-9_-]*\}\}(?=/|[?#]|$)", "https://example.invalid", url)
    parts = urlsplit(url)
    if parts.fragment or parts.username is not None or parts.password is not None:
        raise ValueError("Postman URLs cannot contain credentials or fragments")
    if (parts.scheme or parts.netloc) and (not parts.hostname or parts.scheme not in {"https", "http"}):
        raise ValueError("Postman URL must be relative or HTTP(S)")
    return parts


def query_names(query: str) -> list[str]:
    return [key for key, _ in parse_qsl(query, keep_blank_values=True, max_num_fields=1000)]


def operations(root: dict[str, Any]) -> list[Operation]:
    info = mapping(root.get("info"), "Postman info")
    url = string(info.get("schema"), "Postman schema")
    if not POSTMAN_SCHEMA.fullmatch(url):
        raise ValueError("Expected a Postman Collection v2.0 or v2.1 schema")
    out: list[Operation] = []

    def visit(items: Any, folders: tuple[str, ...] = ()) -> None:
        for item in sequence(items, "Postman items"):
            item = mapping(item, "Postman item")
            title = string(item.get("name"), "Postman item name")
            if "item" in item:
                if "request" in item:
                    raise ValueError("Postman item cannot be a folder and a request")
                visit(item["item"], folders + (title,))
                continue
            req = item.get("request")
            if isinstance(req, str):
                req = {"method": "GET", "url": req}
            req = mapping(req, "Postman request")
            path, query_keys = parse_url(req.get("url"))
            params = [Parameter(name, "path", {"type": "string"}, True)
                      for name in dict.fromkeys(PATH_PARAM.findall(path))]
            for key, count in Counter(query_keys).items():
                schema: dict[str, Any] = {"type": "string"}
                if count > 1:
                    # Empty lists cannot be distinguished from omitted query keys on the wire.
                    schema = {"type": "array", "items": schema, "minItems": 1}
                params.append(Parameter(key, "query", schema))
            seen: set[str] = set()
            for header in sequence(req.get("header", []), "Postman headers"):
                header = mapping(header, "Postman header")
                if header.get("disabled", False) is True:
                    continue
                key = string(header.get("key"), "Header name")
                low = key.lower()
                if low in seen:
                    raise ValueError(f"Duplicate Postman header: {key}")
                seen.add(low)
                if low not in PROTECTED_HEADERS and allowed_header(key):
                    params.append(Parameter(key, "header", {"type": "string"}))
            body: dict[str, Any] | None = None
            if "body" in req:
                payload = mapping(req["body"], "Postman body")
                if not payload.get("disabled", False):
                    options = mapping(payload.get("options", {}), "Postman body options")
                    raw = mapping(options.get("raw", {}), "Postman raw options")
                    is_json = raw.get("language") == "json" or any(
                        isinstance(h, dict) and h.get("disabled", False) is not True
                        and str(h.get("key", "")).lower() == "content-type"
                        and str(h.get("value", "")).partition(";")[0].strip().lower() == "application/json"
                        for h in req.get("header", [])
                    )
                    if payload.get("mode") != "raw" or not is_json:
                        raise ValueError("Only raw JSON Postman bodies are supported")
                    # Samples can contain secrets and are not a contract. Validate but never export values.
                    sample = string(payload.get("raw", ""), "Postman raw body")
                    if sample.strip():
                        try:
                            json_value(sample)
                        except (ValueError, RecursionError) as exc:
                            raise ValueError("Postman raw bodies must be JSON without substitutions") from exc
                    body = {}
            raw_desc = req.get("description", item.get("description", ""))
            if isinstance(raw_desc, dict):
                raw_desc = raw_desc.get("content", "")
            out.append(Operation(
                name=slug("_".join((*folders, title))), description=description({"description": raw_desc}),
                method=verb(req.get("method")), path=path,
                parameters=tuple(params), body_schema=body, body_required=body is not None,
            ))

    visit(root.get("item"))
    return out
