"""Exercise schema baselines through the actual offline CLI."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class SchemaContractTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.spec_path = Path(directory.name) / "spec.json"
        self.baseline = Path(directory.name) / "baseline.json"
        self.body = {
            "type": "object",
            "properties": {
                "title": {"type": "string", "enum": ["A", "B"]},
                "details": {
                    "type": "object",
                    "properties": {
                        "writer": {"type": "string", "minLength": 2},
                        "pages": {"type": "integer"},
                        "edition": {"type": "integer", "minimum": 1},
                    },
                    "required": ["writer", "pages"],
                },
            },
            "required": ["title", "details"],
        }
        self.spec = {
            "openapi": "3.1.0",
            "info": {"title": "Library", "version": "1"},
            "paths": {
                "/books": {
                    "get": {"operationId": "list_books", "responses": {"200": {"description": "OK"}}},
                    "post": {
                        "operationId": "create_book",
                        "requestBody": {"content": {"application/json": {"schema": self.body}}},
                        "responses": {"200": {"description": "OK"}},
                    },
                },
            },
        }

    def run_check(self, *flags):
        self.spec_path.write_text(json.dumps(self.spec), encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-m", "mcp_api_bridge", "check", str(self.spec_path), *flags],
            cwd=ROOT, capture_output=True, text=True, check=False, timeout=20,
        )

    def freeze(self, *flags):
        result = self.run_check("--snapshot-schema", *flags)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.baseline.write_text(result.stdout, encoding="utf-8")
        return result.stdout

    def verify(self, *flags):
        return self.run_check("--expect-schema-file", str(self.baseline), *flags)

    def test_reordered_keys_and_set_like_lists_pass_without_exposing_schema_values(self):
        self.body["properties"]["title"]["default"] = "private demonstration value"
        snapshot = self.freeze("--allow-write")
        self.assertNotIn("private demonstration value", snapshot)
        self.assertNotIn('"enum"', snapshot)
        self.body["required"].reverse()
        self.body["properties"] = dict(reversed(list(self.body["properties"].items())))
        self.body["properties"]["details"]["required"].reverse()
        self.body["properties"]["title"]["enum"].reverse()
        result = self.verify("--allow-write")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(json.loads(result.stdout)["schema_changes"], {})
        self.assertEqual(self.freeze("--allow-write"), snapshot)

    def test_distinguishes_nested_add_remove_likely_rename_and_type_change(self):
        self.freeze("--allow-write")
        details = self.body["properties"]["details"]
        fields = details["properties"]
        fields["author"] = fields.pop("writer")
        details["required"] = ["author", "pages"]
        del fields["edition"]
        fields["pages"]["type"] = "number"
        fields["available"] = {"type": "boolean"}
        result = self.verify("--allow-write")
        self.assertEqual((result.returncode, result.stderr), (1, ""))
        change = json.loads(result.stdout)["schema_changes"]["create_book"]
        scope = "/properties/body/properties/details/properties/"
        self.assertEqual(change["added_parameters"], [scope + "available"])
        self.assertEqual(change["removed_parameters"], [scope + "edition"])
        self.assertEqual(change["likely_renamed_parameters"], [{"from": scope + "writer", "to": scope + "author"}])
        self.assertIn(scope + "pages", change["changed_parameters"])
        self.assertNotEqual(change["expected_sha256"], change["actual_sha256"])

    def test_required_only_and_ordered_instance_data_are_drift(self):
        self.body["examples"] = [{"required": ["x", "y"]}]
        self.freeze("--allow-write")
        self.body["examples"][0]["required"].reverse()
        self.assertEqual(self.verify("--allow-write").returncode, 1)
        self.body["examples"][0]["required"].reverse()
        self.body["properties"]["details"]["required"].remove("pages")
        report = json.loads(self.verify("--allow-write").stdout)
        self.assertIn("/properties/body/properties/details/properties/pages",
                      report["schema_changes"]["create_book"]["changed_parameters"])

    def test_rename_requires_unique_same_parent_signature(self):
        fields = self.body["properties"]["details"]["properties"]
        fields["backup_writer"] = copy.deepcopy(fields["writer"])
        self.body["properties"]["details"]["required"].append("backup_writer")
        self.freeze("--allow-write")
        fields["author"] = fields.pop("writer")
        fields["backup_author"] = fields.pop("backup_writer")
        self.body["properties"]["details"]["required"] = ["author", "backup_author", "pages"]
        change = json.loads(self.verify("--allow-write").stdout)["schema_changes"]["create_book"]
        self.assertEqual(change["likely_renamed_parameters"], [])
        self.assertEqual(len(change["removed_parameters"]), 2)
        self.assertEqual(len(change["added_parameters"]), 2)

    def test_selection_and_write_policy_match_serve(self):
        snapshot = json.loads(self.freeze())
        self.assertEqual(set(snapshot["tools"]), {"list_books"})
        self.body["properties"]["title"]["type"] = "number"
        self.assertEqual(self.verify().returncode, 0)
        report = json.loads(self.verify("--allow-write").stdout)
        self.assertEqual(report["unexpected"], ["create_book"])
        report = json.loads(self.verify("--path", "/missing").stdout)
        self.assertEqual(report["missing"], ["list_books"])
        self.assertEqual(json.loads(self.freeze("--method", "post", "--allow-write"))["tools"].keys(),
                         {"create_book"})

    def test_schema_baseline_accepts_a_utf8_bom(self):
        baseline = self.freeze()
        self.baseline.write_text(baseline, encoding="utf-8-sig")
        result = self.verify()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(json.loads(result.stdout)["schema_changes"], {})

    def test_malformed_or_mixed_baseline_is_usage_error(self):
        for content in ('["list_books"]', '{"version":1,"version":1,"tools":{}}',
                        '{"version":true,"tools":{}}',
                        '{"version":1,"tools":{"list_books":{"sha256":"wrong","parameters":{}}}}'):
            with self.subTest(content=content):
                self.baseline.write_text(content, encoding="utf-8")
                result = self.verify()
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn("Invalid schema baseline", result.stderr)
        mixed = self.run_check("--snapshot-schema", "--expect-tool", "list_books")
        self.assertEqual((mixed.returncode, mixed.stdout), (2, ""))
