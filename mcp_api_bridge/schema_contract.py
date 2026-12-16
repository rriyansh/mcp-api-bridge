"""Offline, versioned fingerprints of the input contracts advertised by MCP."""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from .ir import NAME, BridgeError, Operation
from .parsers._common import json_value

_VERSION = 1
_MAX_BYTES = 8 * 1024 * 1024
_SHA256 = re.compile(r"[0-9a-f]{64}")
_SCHEMA_MAPS = {
    "properties", "patternProperties", "dependentSchemas", "$defs", "definitions",
}
_SCHEMA_VALUES = {
    "items", "additionalItems", "additionalProperties", "contains", "not", "if", "then", "else",
    "propertyNames", "unevaluatedItems", "unevaluatedProperties", "contentSchema",
}
_SCHEMA_ARRAYS = {"allOf", "anyOf", "oneOf", "prefixItems"}


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("ascii")).hexdigest()


def _normalized(schema: Any) -> Any:
    """Normalize maps and safely unordered keywords, never arbitrary instance data."""
    if not isinstance(schema, dict):
        return schema
    result = {}
    for key, value in schema.items():
        if key in _SCHEMA_MAPS and isinstance(value, dict):
            value = {name: _normalized(child) for name, child in value.items()}
        elif key in _SCHEMA_ARRAYS and isinstance(value, list):
            value = [_normalized(child) for child in value]
        elif key == "items" and isinstance(value, list):
            value = [_normalized(child) for child in value]
        elif key in _SCHEMA_VALUES:
            value = _normalized(value)
        elif key in {"required", "enum", "type"} and isinstance(value, list):
            value = sorted(value, key=_canonical)
        elif key == "dependentRequired" and isinstance(value, dict):
            value = {name: sorted(names, key=_canonical) if isinstance(names, list) else names
                     for name, names in value.items()}
        result[key] = value
    return result


def _pointer_part(name: str) -> str:
    return name.replace("~", "~0").replace("/", "~1")


def _parameters(schema: dict[str, Any]) -> dict[str, str]:
    """Index named object properties, including object fields below array items."""
    result = {}

    def walk(node: Any, path: str, *, root: bool = False) -> None:
        if not isinstance(node, dict):
            return
        required = node.get("required", [])
        for name, value in node.get("properties", {}).items():
            pointer = f"{path}/properties/{_pointer_part(name)}"
            # The sections (path/query/headers/variables) are bridge wrappers,
            # not parameters themselves. A request body is an actual input.
            if not root or name == "body":
                result[pointer] = _digest([name in required, value])
            walk(value, pointer)
        items = node.get("items")
        if isinstance(items, list):
            for index, item in enumerate(items):
                walk(item, f"{path}/items/{index}")
        else:
            walk(items, f"{path}/items")
        for index, item in enumerate(node.get("prefixItems", [])):
            walk(item, f"{path}/prefixItems/{index}")

    walk(schema, "", root=True)
    return result


def snapshot(operations: dict[str, Operation]) -> dict[str, Any]:
    tools = {}
    for name, operation in operations.items():
        schema = _normalized(operation.input_schema())
        tools[name] = {"sha256": _digest(schema), "parameters": _parameters(schema)}
    return {"version": _VERSION, "tools": tools}


def render_snapshot(contract: dict[str, Any]) -> str:
    rendered = json.dumps(contract, indent=2, sort_keys=True, allow_nan=False)
    if len(rendered) + 1 > _MAX_BYTES:
        raise BridgeError("Schema baseline exceeds 8 MiB; narrow selection")
    return rendered


def read_snapshot(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise BridgeError("Expected a regular schema baseline file")
    with path.open("rb") as handle:
        raw = handle.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise BridgeError("Schema baseline exceeds 8 MiB")
    try:
        manifest = json_value(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise BridgeError("Invalid schema baseline: expected UTF-8 JSON with unique keys") from None

    def valid_hash(value: Any) -> bool:
        return isinstance(value, str) and _SHA256.fullmatch(value) is not None

    def valid_entry(value: Any) -> bool:
        return (
            isinstance(value, dict)
            and value.keys() == {"sha256", "parameters"}
            and valid_hash(value["sha256"])
            and isinstance(value["parameters"], dict)
            and all(
                pointer.startswith("/properties/") and not re.search(r"~(?![01])", pointer)
                and valid_hash(digest)
                for pointer, digest in value["parameters"].items()
            )
        )

    if (
        not isinstance(manifest, dict) or manifest.keys() != {"version", "tools"}
        or type(manifest["version"]) is not int or manifest["version"] != _VERSION
        or not isinstance(manifest["tools"], dict) or len(manifest["tools"]) > 512
        or not all(NAME.fullmatch(name) and valid_entry(value) for name, value in manifest["tools"].items())
    ):
        raise BridgeError("Invalid schema baseline: expected version 1 tool names, parameter paths and SHA-256 hashes")
    return manifest


def _top_paths(paths: set[str]) -> set[str]:
    return {
        path for path in paths
        if not any(path[:index] in paths for index, char in enumerate(path) if char == "/")
    }


def compare(baseline: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    before, after = baseline["tools"], current["tools"]
    missing, unexpected = sorted(before.keys() - after.keys()), sorted(after.keys() - before.keys())
    schema_changes = {}
    for tool in sorted(before.keys() & after.keys()):
        old, new = before[tool], after[tool]
        if old == new:
            continue
        left, right = old["parameters"], new["parameters"]
        removed = _top_paths(left.keys() - right.keys())
        added = _top_paths(right.keys() - left.keys())

        def unique_groups(paths: set[str], values: dict[str, str]) -> dict[tuple[str, str], list[str]]:
            groups = defaultdict(list)
            for path in sorted(paths):
                groups[(path.rsplit("/", 1)[0], values[path])].append(path)
            return groups

        old_groups, new_groups = unique_groups(removed, left), unique_groups(added, right)
        renames = []
        for key in sorted(old_groups.keys() & new_groups.keys()):
            from_paths, to_paths = old_groups[key], new_groups[key]
            if len(from_paths) == len(to_paths) == 1:
                source, target = from_paths[0], to_paths[0]
                renames.append({"from": source, "to": target})
                removed.remove(source)
                added.remove(target)

        schema_changes[tool] = {
            "expected_sha256": old["sha256"],
            "actual_sha256": new["sha256"],
            "added_parameters": sorted(added),
            "removed_parameters": sorted(removed),
            "likely_renamed_parameters": sorted(renames, key=lambda rename: rename["from"]),
            "changed_parameters": sorted(path for path in left.keys() & right.keys() if left[path] != right[path]),
        }
    return {"ok": not (missing or unexpected or schema_changes), "missing": missing,
            "unexpected": unexpected, "schema_changes": schema_changes}
