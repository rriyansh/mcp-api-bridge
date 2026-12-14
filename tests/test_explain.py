"""Exercise the public CLI without a live API server."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/openapi.yaml"


class ExplainTest(unittest.TestCase):
    def cli(self, tool, *flags):
        return subprocess.run(
            [sys.executable, "-m", "mcp_api_bridge", "explain", str(EXAMPLE), tool, *flags],
            cwd=ROOT, text=True, capture_output=True, check=False,
        )

    def report(self, tool, *flags):
        result = self.cli(tool, *flags)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return json.loads(result.stdout)

    def test_reports_source_and_required_inputs_without_descriptions(self):
        report = self.report("get_book")
        self.assertEqual(report["source"], {"kind": "http", "method": "GET", "path": "/books/{book}"})
        self.assertEqual(report["parameters"], [
            {"name": "book", "origin": "path", "required": True},
            {"name": "language", "origin": "query", "required": False},
        ])
        self.assertEqual(report["reason"], "available")
        self.assertNotIn("description", report)
        self.assertNotIn("inputSchema", report)

    def test_write_gate_and_excluded_selection_are_separate(self):
        blocked = self.report("create_book")
        self.assertTrue(blocked["selected"])
        self.assertFalse(blocked["enabled"])
        self.assertEqual(blocked["reason"], "requires_allow_write")
        self.assertTrue(blocked["body"]["required"])
        self.assertTrue(self.report("create_book", "--allow-write")["enabled"])
        for flags in (("--method", "get"), ("--path", "/does-not-exist")):
            report = self.report("create_book", "--allow-write", *flags)
            self.assertEqual(report["reason"], "excluded_by_selection")
            self.assertFalse(report["selected"])
            self.assertFalse(report["enabled"])

    def test_unknown_tool_is_an_error(self):
        result = self.cli("not_a_tool")
        self.assertEqual(result.returncode, 2)
        self.assertIn("No compiled tool", result.stderr)
        self.assertEqual(result.stdout, "")
