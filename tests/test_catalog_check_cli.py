import json
import subprocess
import sys
import tempfile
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


    def test_expected_tools_file_uses_same_exact_comparison(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "expected.json"
            for names, expected, missing in (
                (["get_book"], 0, []),
                (["create_book"], 1, ["create_book"]),
            ):
                with self.subTest(names=names):
                    manifest.write_text(json.dumps(names), encoding="utf-8")
                    result = run_check("--expect-tools-file", str(manifest))
                    self.assertEqual((result.returncode, result.stderr), (expected, ""))
                    self.assertEqual(json.loads(result.stdout)["missing"], missing)
            mixed = run_check("--expect-tools-file", str(manifest), "--expect-tool", "get_book")
            self.assertEqual(mixed.returncode, 2)
            self.assertEqual(mixed.stdout, "")

    def test_expected_tools_file_accepts_utf8_byte_order_mark(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "expected.json"
            manifest.write_text('["get_book"]', encoding="utf-8-sig")
            result = run_check("--expect-tools-file", str(manifest))
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            self.assertTrue(json.loads(result.stdout)["ok"])

    def test_invalid_expected_tools_files_are_usage_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "expected.json"
            cases = (
                (b'[]', "nonempty list"),
                (b'{"name":"get_book"}', "nonempty list"),
                (b'[1]', "nonempty list"),
                (b'[""]', "nonempty list"),
                (b'[" get_book"]', "surrounding whitespace"),
                (b'["get_book","get_book"]', "Duplicate expected tool names"),
                (b'[', "UTF-8 JSON array"),
                (bytes([255]), "UTF-8 JSON array"),
                (b' ' * (65536 + 1), "exceeds 64 KiB"),
            )
            for content, message in cases:
                with self.subTest(message=message, size=len(content)):
                    manifest.write_bytes(content)
                    result = run_check("--expect-tools-file", str(manifest))
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(message, result.stderr)
