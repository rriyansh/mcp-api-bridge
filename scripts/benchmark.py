"""Measure compilation and validation of a local synthetic OpenAPI JSON file."""
from __future__ import annotations

import argparse
import json
import platform
import statistics
import tempfile
import time
from pathlib import Path

from mcp_api_bridge.ir import validate_operations
from mcp_api_bridge.parsers import load_operations


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--operations", type=int, default=250)
    parser.add_argument("--runs", type=int, default=7)
    args = parser.parse_args()
    if not 1 <= args.operations <= 512 or not 3 <= args.runs <= 100:
        parser.error("operations must be 1–512 and runs must be 3–100")
    source = {
        "openapi": "3.1.0",
        "info": {"title": "Generated books", "version": "1"},
        "paths": {
            f"/books/{i}": {"get": {"operationId": f"book_{i}", "responses": {
                "200": {"description": "OK"},
            }, "parameters": [{"in": "query", "name": "lang", "schema": {"type": "string"}}]}}
            for i in range(args.operations)
        },
    }
    with tempfile.TemporaryDirectory() as directory:
        spec = Path(directory) / "openapi.json"
        spec.write_text(json.dumps(source), encoding="utf-8")
        def run() -> float:
            start = time.perf_counter()
            compiled_count = len(validate_operations(load_operations(spec)))
            if compiled_count != args.operations:
                raise RuntimeError(f"Expected {args.operations} compiled operations; got {compiled_count}")
            return (time.perf_counter() - start) * 1000.0
        run()
        elapsed = [run() for _ in range(args.runs)]
        print(json.dumps({
            "python": platform.python_version(), "platform": platform.system(),
            "architecture": platform.machine(), "file_bytes": spec.stat().st_size,
            "operations": args.operations, "runs": args.runs,
            "median_ms": round(statistics.median(elapsed), 2),
            "min_ms": round(min(elapsed), 2), "max_ms": round(max(elapsed), 2),
        }, indent=2))


if __name__ == "__main__":
    main()
