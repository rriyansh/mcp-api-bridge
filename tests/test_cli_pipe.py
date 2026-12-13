import errno
import json
import os
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from mcp_api_bridge.__main__ import _closed_stdout_pipe, _write_json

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
                INSPECT, cwd=ROOT, stdout=writer, stderr=subprocess.PIPE, text=True, timeout=10, check=False,
            )
        finally:
            os.close(writer)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")

    def test_windows_einval_requires_a_pipe_on_stdout(self):
        error = OSError(errno.EINVAL, "Invalid argument")
        with (
            patch("sys.platform", "win32"),
            patch("sys.stdout", Mock(fileno=Mock(return_value=1))),
            patch("os.fstat", return_value=SimpleNamespace(st_mode=stat.S_IFIFO)),
        ):
            self.assertTrue(_closed_stdout_pipe(error))
        with (
            patch("sys.platform", "win32"),
            patch("builtins.print", side_effect=error),
            patch("sys.stdout", Mock(fileno=Mock(return_value=1))),
            patch("os.fstat", return_value=SimpleNamespace(st_mode=stat.S_IFREG)),
            self.assertRaises(OSError) as raised,
        ):
            _write_json([])
        self.assertIs(raised.exception, error)
