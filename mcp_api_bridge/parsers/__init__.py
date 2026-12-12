"""Deterministic local-source compiler."""
from __future__ import annotations

from pathlib import Path

from ..ir import Operation
from . import graphql_parser, openapi_parser, postman_parser
from ._common import document, read

FORMATS = ("auto", "openapi", "swagger", "postman", "rest", "graphql")


def load_operations(
    path: Path, format: str = "auto", *, graphql_path: str = "/graphql",
) -> list[Operation]:
    """Read a local source; never query a network endpoint during compilation."""
    if format not in FORMATS:
        raise ValueError(f"Unsupported source format: {format}")
    text = read(path)
    ext = path.suffix.lower()
    if format == "graphql" or (format == "auto" and ext in {".graphql", ".gql", ".graphqls"}):
        operations = graphql_parser.operations(text, graphql_path)
    else:
        root = document(text, ext in {".yml", ".yaml"})
        if format == "auto":
            indicators = [
                candidate for key, candidate in (
                    ("openapi", "openapi"), ("swagger", "swagger"),
                    ("info", "postman"), ("operations", "rest"),
                ) if key in root and not (candidate == "postman" and "item" not in root)
            ]
            if len(indicators) != 1:
                raise ValueError("Unknown or ambiguous source; pass an explicit format")
            format = indicators[0]
        if format in {"openapi", "swagger"}:
            operations = openapi_parser.operations(root, swagger=format == "swagger")
        elif format == "postman":
            operations = postman_parser.operations(root)
        else:
            operations = openapi_parser.rest_manifest(root)
    if not operations:
        raise ValueError("No supported operations found")
    if len(operations) > 512:
        raise ValueError("Source has more than 512 operations")
    names = {operation.name for operation in operations}
    if len(names) != len(operations):
        raise ValueError("Duplicate operation name")
    return sorted(operations, key=lambda operation: operation.name)
