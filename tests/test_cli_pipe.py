import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
INSPECT = [sys.executable, "-m", "mcp_api_bridge", "inspect", "examples/openapi.yaml"]


class TestInspectOutput(unittest.TestCase):
    def test_inspect_writes_complete_json_when_consumer_is_open(self):
        result = subprocess.run(INSPECT, cwd=ROOT, capture_output=True, text=True, timeout=10, check=True)
        self.assertEqual(result.stderr, "")
        catalog = json.loads(result.stdout)
        self.assertTrue(catalog and catalog[0]["name"])

    def test_inspect_exits_quietly_when_consumer_closes_the_pipe(self):
        reader, writer = os.pipe()
        os.close(reader)
        try:
            result = subprocess.run(
                INSPECT, cwd=ROOT, stdout=writer, stderr=subprocess.PIPE, text=True, timeout=10,
            )
        finally:
            os.close(writer)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
