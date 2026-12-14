"""Deterministic local-source compiler."""
from __future__ import annotations

from pathlib import Path

from ..ir import Operation
from . import graphql_parser, openapi_parser, postman_parser
from ._common import MAX_BYTES, document, read
from .openapi_parser import Selection

FORMATS = ("auto", "openapi", "swagger", "postman", "rest", "graphql")


def load_operations(
    path: Path, format: str = "auto", *, graphql_path: str = "/graphql",
    selection: Selection | None = None, allow_empty_selection: bool = False,
) -> list[Operation]:
    """Read a local source; never query a network endpoint during compilation."""
    if format not in FORMATS:
        raise ValueError(f"Unsupported source format: {format}")
    ext = path.suffix.lower()
    if selection and format not in {"auto", "openapi", "swagger"}:
        raise ValueError("Selection filters require OpenAPI or Swagger")
    large_json = selection is not None and ext == ".json"
    text = read(path, max_bytes=16 * 1024 * 1024 if large_json else MAX_BYTES)
    if format == "graphql" or (format == "auto" and ext in {".graphql", ".gql", ".graphqls"}):
        if selection:
            raise ValueError("Selection filters require OpenAPI or Swagger")
        operations = graphql_parser.operations(text, graphql_path)
    else:
        root = document(text, ext in {".yml", ".yaml"}, max_nodes=350_000 if large_json else 100_000)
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
            operations = openapi_parser.operations(root, swagger=format == "swagger", selection=selection)
        elif selection:
            raise ValueError("Selection filters require OpenAPI or Swagger")
        elif format == "postman":
            operations = postman_parser.operations(root)
        else:
            operations = openapi_parser.rest_manifest(root)
    if not operations:
        if selection is not None and allow_empty_selection:
            return []
        raise ValueError("No operations matched selection filters" if selection else "No supported operations found")
    if len(operations) > 512:
        raise ValueError("Source has more than 512 operations")
    names = {operation.name for operation in operations}
    if len(names) != len(operations):
        raise ValueError("Duplicate operation name")
    return sorted(operations, key=lambda operation: operation.name)
