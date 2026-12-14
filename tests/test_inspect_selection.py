"""Verify filtered tool catalogs through the CLI."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from mcp_api_bridge.__main__ import main


class InspectSelectionTest(unittest.TestCase):
    def inspect(self, paths, *flags, version=None, **extra):
        with tempfile.TemporaryDirectory() as cwd:
            spec = Path(cwd) / "source.json"
            spec.write_text(json.dumps({**(version or {"openapi": "3.0.3"}), "paths": paths, **extra}), encoding="utf-8")
            with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                code = main(["inspect", str(spec), *flags])
        return code, out.getvalue(), err.getvalue()

    def test_matches_before_compiling_unselected_operations(self):
        bad = {"operationId": "bad", "requestBody": {}}
        paths = {
            "/zen": {"get": {"operationId": "meta/get-zen", "tags": ["meta"]}, "post": bad},
            "/other": {"get": {**bad, "tags": ["other"]}},
        }
        code, out, err = self.inspect(paths, "--tag", "meta", "--method", "GET")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([x["name"] for x in json.loads(out)], ["meta_get-zen"])
        self.assertEqual(self.inspect(paths)[0], 2)
        self.assertIn("No operations matched selection filters", self.inspect(paths, "--tag", "missing")[2])

    def test_filtered_json_is_still_bounded(self):
        paths = {"/root": {"get": {}}}
        medium = {"info": {"description": "a" * (2 * 1024 * 1024)}}
        self.assertIn("Document exceeds 2 MiB", self.inspect(paths, **medium)[2])
        self.assertEqual(self.inspect(paths, "--path", "/root", **medium)[0], 0)
        huge = {"info": {"description": "a" * (16 * 1024 * 1024)}}
        self.assertIn("Document exceeds 16 MiB", self.inspect(paths, "--path", "/root", **huge)[2])

    def test_normalized_ids_cannot_collide(self):
        paths = {"/old": {"get": {"operationId": "meta_zen"}}, "/new": {"get": {"operationId": "meta/zen"}}}
        self.assertIn("Duplicate operation name", self.inspect(paths, "--method", "GET")[2])

    def test_optional_omissions_are_explicit_and_required_inputs_are_retained(self):
        paths = {"/balance": {"get": {
            "operationId": "get_balance",
            "parameters": [{"in": "query", "name": "expand", "style": "deepObject",
                            "schema": {"type": "array", "items": {"type": "string"}}}],
            "requestBody": {"content": {"application/x-www-form-urlencoded": {"schema": {"type": "object"}}}},
        }}}
        flags = ("--path", "/balance", "--method", "GET", "--omit-optional-query", "expand", "--omit-optional-body")
        code, out, err = self.inspect(paths, *flags)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)[0]["inputSchema"]["properties"], {})
        self.assertIn("Choose a path", self.inspect(paths, *flags[4:])[2])
        paths["/balance"]["get"]["requestBody"]["required"] = True
        self.assertIn("Cannot omit a required request body", self.inspect(paths, *flags)[2])
        paths["/balance"]["get"]["parameters"][0]["required"] = True
        self.assertIn("Cannot omit missing or required query parameter", self.inspect(paths, *flags)[2])

    def test_parameter_descriptions_survive_openapi_and_swagger_inspection(self):
        days = {"in": "query", "name": "days", "description": "Days, not hours."}
        for version, type_details in [
            ({"openapi": "3.0.3"}, {"schema": {"type": "integer"}}),
            ({"swagger": "2.0"}, {"type": "integer"}),
        ]:
            with self.subTest(version=version):
                parameters = [{**days, **type_details}]
                if "openapi" in version:
                    parameters.append({
                        "in": "query", "name": "count", "description": "Fallback count.",
                        "schema": {"type": "integer", "description": "Explicit count."},
                    })
                paths = {"/books": {"get": {"operationId": "list_books", "parameters": parameters}}}
                code, out, err = self.inspect(paths, version=version)
                self.assertEqual((code, err), (0, ""))
                query = json.loads(out)[0]["inputSchema"]["properties"]["query"]["properties"]
                self.assertEqual(query["days"].get("description"), "Days, not hours.")
                if "openapi" in version:
                    self.assertEqual(query["count"]["description"], "Explicit count.")
