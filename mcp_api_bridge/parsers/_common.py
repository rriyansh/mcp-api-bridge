"""Bounded document input and shared adapter validation."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import yaml
from jsonschema import Draft202012Validator

MAX_BYTES = 2 * 1024 * 1024
NAME = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
PATH_PARAM = re.compile(r"\{([A-Za-z_][A-Za-z0-9_-]*)\}")
METHODS = frozenset({"get", "head", "options", "post", "put", "patch", "delete"})


def mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        raise ValueError(f"{label} must be an object with string keys")
    return value


def sequence(value: Any, label: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{label} must be an array")  # noqa: TRY004
    return value


def string(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")  # noqa: TRY004
    return value


def boolean(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{label} must be a boolean")  # noqa: TRY004
    return value


def read(path: Path, *, max_bytes: int = MAX_BYTES) -> str:
    if not path.is_file():
        raise ValueError(f"Expected a regular local source file: {path}")
    with path.open("rb") as source:
        raw = source.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"Document exceeds {max_bytes // (1024 * 1024)} MiB")
    return raw.decode("utf-8-sig")


def json_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in pairs:
        if key in out:
            raise ValueError(f"Duplicate object key: {key!r}")
        out[key] = val
    return out


def bad_constant(value: str) -> Any:
    raise ValueError(f"Non-finite JSON value: {value}")


def json_value(text: str) -> Any:
    return json.loads(text, object_pairs_hook=json_pairs, parse_constant=bad_constant)


class StrictYAML(yaml.SafeLoader):
    """Only JSON-compatible data, no aliases, tags or implicit timestamps."""

    def compose_node(self, parent: Any, index: Any) -> Any:
        event = self.peek_event()
        if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None) is not None:
            raise ValueError("YAML anchors and aliases are not supported")
        if getattr(event, "tag", None) is not None:
            raise ValueError("Explicit YAML tags are not supported")
        return super().compose_node(parent, index)

    def construct_mapping(self, node: Any, deep: bool = False) -> dict[str, Any]:
        return json_pairs([
            (string(self.construct_object(key, deep=deep), "YAML key"),
             self.construct_object(val, deep=deep)) for key, val in node.value
        ])


StrictYAML.yaml_implicit_resolvers = {
    k: [(tag, pattern) for tag, pattern in resolvers if not tag.endswith((":timestamp", ":bool"))]
    for k, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


StrictYAML.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF"))


# PyYAML's default float resolver misses some YAML 1.2 exponent forms.
StrictYAML.add_implicit_resolver(
    "tag:yaml.org,2002:float",
    re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)[eE][+-]?[0-9]+$"),
    list("+-0123456789."),
)


def document(text: str, yaml_allowed: bool, *, max_nodes: int = 100_000) -> dict[str, Any]:
    try:
        parsed = yaml.load(text, Loader=StrictYAML) if yaml_allowed else json_value(text)
        pending = [(parsed, 1)]
        count = 0
        while pending:
            item, depth = pending.pop()
            count += 1
            if depth > 70 or count > max_nodes:
                raise ValueError("Document exceeds its depth or node budget")
            if isinstance(item, dict):
                pending.extend((child, depth + 1) for child in item.values())
            elif isinstance(item, list):
                pending.extend((child, depth + 1) for child in item)
        json.dumps(parsed, allow_nan=False)
        return mapping(parsed, "Document")
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark is not None else ""
        raise ValueError(f"Invalid YAML{where}") from None
    except (RecursionError, TypeError):
        raise ValueError("Invalid or excessively nested document") from None


def operation_name(value: Any) -> str:
    name = string(value, "Operation name")
    if not NAME.fullmatch(name):
        raise ValueError(f"Invalid operation name: {name!r}")
    return name


def slug(value: str) -> str:
    return operation_name(re.sub(r"[^A-Za-z0-9_-]+", "_", value).strip("_")[:64])


def safe_path(value: Any) -> str:
    path = string(value, "Operation path")
    stripped = PATH_PARAM.sub("param", path)
    if (not stripped.startswith("/") or "//" in stripped or len(path) > 2048
            or re.search(r"[^A-Za-z0-9_./~:@!$&'()*+,;=-]", stripped)
            or any(part in {".", ".."} for part in stripped.split("/"))):
        raise ValueError(f"Unsupported operation path: {path!r}")
    return path


def verb(value: Any) -> str:
    method = string(value, "HTTP method").lower()
    if method not in METHODS:
        raise ValueError(f"Unsupported HTTP method: {method!r}")
    return method.upper()


class SchemaResolver:
    """Resolve local JSON pointers with finite depth and expansion."""

    def __init__(self, root: dict[str, Any]) -> None:
        self.root = root
        self.budget = 100_000

    def object(self, value: Any, chain: tuple[str, ...] = ()) -> dict[str, Any]:
        obj = mapping(value, "Reference target")
        if "$ref" not in obj:
            return obj
        ref = string(obj["$ref"], "$ref")
        if (set(obj) != {"$ref"} or not ref.startswith("#/")
                or ref in chain or len(chain) >= 40):
            raise ValueError(f"Unsupported, external or circular reference: {ref!r}")
        target: Any = self.root
        fragment = ref[1:]
        if re.search(r"%(?![0-9A-Fa-f]{2})", fragment):
            raise ValueError("Malformed percent escape in local reference")
        try:
            pointer = unquote(fragment, errors="strict")
        except UnicodeDecodeError:
            raise ValueError("Local reference is not valid UTF-8") from None
        for token in pointer[1:].split("/"):
            if re.search(r"~(?![01])", token):
                raise ValueError("Malformed JSON pointer escape in local reference")
            key = token.replace("~1", "/").replace("~0", "~")
            if isinstance(target, dict) and key in target:
                target = target[key]
            elif isinstance(target, list) and re.fullmatch(r"0|[1-9][0-9]{0,5}", key) and int(key) < len(target):
                target = target[int(key)]
            else:
                raise ValueError(f"Unknown local reference: {ref!r}")
        return self.object(target, chain + (ref,))

    def schema(self, value: Any) -> dict[str, Any]:
        def walk(node: Any, active: tuple[int, ...] = ()) -> Any:
            self.budget -= 1
            if len(active) > 70 or self.budget < 0:
                raise ValueError("Schema exceeds its depth or expansion budget")
            if isinstance(node, dict):
                obj = self.object(node)
                if id(obj) in active:
                    raise ValueError("Circular schema references are not supported")
                if obj.keys() & {"$dynamicRef", "$recursiveRef", "$schema", "$id", "xml", "file",
                                 "discriminator", "dependencies", "contentEncoding", "contentMediaType"}:
                    raise ValueError("Unsupported JSON schema vocabulary")
                active = active + (id(obj),)
                result = {k: walk(v, active) if k in {
                    "items", "additionalProperties", "not", "allOf", "anyOf", "oneOf",
                    "contains", "if", "then", "else", "prefixItems",
                    "propertyNames", "unevaluatedProperties", "unevaluatedItems",
                } else {n: walk(s, active) for n, s in mapping(v, k).items()}
                    if k in {"properties", "$defs", "patternProperties", "dependentSchemas", "definitions"}
                    else v for k, v in obj.items() if k != "nullable"}
                if "nullable" in obj:
                    nullable = boolean(obj["nullable"], "Schema nullable")
                    if nullable:
                        if not isinstance(result.get("type"), str):
                            raise ValueError("Nullable schemas need an explicit scalar type")
                        result["type"] = [result["type"], "null"]
                if result.get("type") == "file" or result.get("format") in ("binary", "byte"):
                    raise ValueError("Binary or file schemas are not supported")
                for bound in ("Minimum", "Maximum"):
                    flag = "exclusive" + bound
                    if isinstance(result.get(flag), bool) and result.pop(flag):
                        inclusive = bound.lower()
                        if inclusive not in result:
                            raise ValueError(f"{flag} needs {inclusive}")
                        result[flag] = result.pop(inclusive)
                return result
            if isinstance(node, list):
                return [walk(item, active) for item in node]
            return node
        from jsonschema.exceptions import SchemaError

        schema = mapping(walk(value), "JSON schema")
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            raise ValueError(f"Invalid JSON schema: {exc.message}") from exc
        return schema
