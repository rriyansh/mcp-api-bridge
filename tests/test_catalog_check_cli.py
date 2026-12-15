import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_check(*flags):
    return subprocess.run(
        [sys.executable, "-m", "mcp_api_bridge", "check", "examples/openapi.yaml", *flags],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )


class CatalogCheckTests(unittest.TestCase):
    def test_read_only_catalog_exact_match(self):
        run = run_check("--expect-tool", "get_book")
        self.assertEqual((run.returncode, run.stderr), (0, ""))
        self.assertEqual(json.loads(run.stdout), {"ok": True, "missing": [], "unexpected": []})

    def test_catalog_drift_reports_both_directions(self):
        run = run_check("--expect-tool", "create_book")
        self.assertEqual(run.returncode, 1)
        self.assertEqual(json.loads(run.stdout),
                         {"ok": False, "missing": ["create_book"], "unexpected": ["get_book"]})

    def test_filters_and_write_policy_match_serve(self):
        disabled = run_check("--method", "post", "--expect-tool", "create_book")
        self.assertEqual(disabled.returncode, 1)
        self.assertEqual(json.loads(disabled.stdout)["unexpected"], [])
        enabled = run_check("--method", "post", "--allow-write", "--expect-tool", "create_book")
        self.assertEqual(enabled.returncode, 0)
        not_selected = run_check("--path", "/absent", "--expect-tool", "get_book")
        self.assertEqual(not_selected.returncode, 1)
        self.assertEqual(json.loads(not_selected.stdout)["missing"], ["get_book"])

    def test_invalid_expected_name_and_missing_flag_are_usage_errors(self):
        for flags in ((), ("--expect-tool", " ")):
            with self.subTest(flags=flags):
                result = run_check(*flags)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")

    def test_repeated_expected_tool_is_a_usage_error(self):
        result = run_check("--expect-tool", "get_book", "--expect-tool", "get_book")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("Duplicate expected tool names: get_book", result.stderr)
