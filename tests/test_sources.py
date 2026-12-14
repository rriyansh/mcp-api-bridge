import json
import tempfile
import unittest
from pathlib import Path

from graphql import build_schema, graphql_sync, parse, validate
from jsonschema import Draft202012Validator

from mcp_api_bridge.ir import validate_operations
from mcp_api_bridge.parsers import load_operations


class TestSources(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def load(self, value, suffix=".json", kind="auto", **kwargs):
        path = Path(self.temp.name) / ("source" + suffix)
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")
        operations = load_operations(path, kind, **kwargs)
        validate_operations(operations)
        return operations

    def test_openapi_yaml(self):
        op, = self.load("""
openapi: 3.1.0
paths:
  /pets/{id}:
    parameters:
      - $ref: '#/components/parameters/ID'
    get:
      operationId: read_pet
      summary: Read a pet
      parameters:
        - name: detail
          in: query
          schema: {type: boolean}
components:
  parameters:
    ID:
      name: id
      in: path
      required: true
      schema: {type: integer}
""", ".yaml")
        self.assertEqual(op.name, "read_pet")
        self.assertEqual(op.input_schema()["required"], ["path"])
        self.assertEqual(op.input_schema()["properties"]["query"]["properties"]["detail"], {"type": "boolean"})

    def test_openapi_query_arrays_reject_ambiguous_or_unsupported_shapes(self):
        param = {"in": "query", "name": "filter", "schema": {
            "type": "array", "items": {"type": "string"},
        }}
        for change in (
            {"explode": False}, {"explode": "true"}, {"style": "spaceDelimited"},
            {"in": "header"}, {"allowReserved": True},
            {"schema": {"type": "array", "items": {"type": "object"}}},
            {"schema": {"type": "array", "items": {"type": "string"}, "prefixItems": [{"type": "boolean"}]}},
            {"schema": {"type": "array", "items": {"type": "string"}, "maxItems": 0}},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.load({"openapi": "3.1.0", "paths": {
                    "/items": {"get": {"parameters": [param | change]}},
                }})
        with self.assertRaisesRegex(ValueError, "scalar"):
            self.load({"version": 1, "operations": [{
                "name": "read_items", "method": "GET", "path": "/items", "parameters": [param],
            }]})

    def test_openapi_nullable_body_and_references(self):
        op, = self.load({
            "openapi": "3.0.3",
            "paths": {"/person": {"post": {"requestBody": {"content": {
                "application/json": {"schema": {"$ref": "#/components/schemas/person"}},
            }, "required": True}}}},
            "components": {"schemas": {"person": {"type": "object", "properties": {
                "nickname": {"type": "string", "nullable": True},
            }}}},
        })
        self.assertEqual(op.body_schema["properties"]["nickname"]["type"], ["string", "null"])
        self.assertTrue(op.body_required)
        self.assertFalse(op.read_only)

    def test_nested_refs_resolve_without_erasing_required_fields(self):
        op, = self.load({
            "openapi": "3.1.0",
            "paths": {"/books": {"post": {"requestBody": {"$ref": "#/components/requestBodies/Books"}}}},
            "components": {
                "requestBodies": {"Books": {"required": True, "content": {
                    "application/json": {"schema": {"$ref": "#/components/schemas/Shelf"}},
                }}},
                "schemas": {
                    "Shelf": {"type": "object", "properties": {
                        "books": {"type": "array", "items": {"$ref": "#/components/schemas/Book"}},
                    }, "required": ["books"]},
                    "Book": {"allOf": [{"$ref": "#/components/schemas/BookBase"}, {
                        "type": "object", "properties": {"isbn": {"$ref": "#/components/schemas/ISBN"}},
                        "required": ["isbn"],
                    }]},
                    "BookBase": {"type": "object", "properties": {"title": {"type": "string"}},
                                 "required": ["title"]},
                    "ISBN": {"type": "string", "minLength": 10},
                },
            },
        })
        self.assertNotIn("$ref", json.dumps(op.input_schema()))
        validator = Draft202012Validator(op.input_schema())
        self.assertTrue(validator.is_valid({"body": {"books": [{"title": "Test", "isbn": "1234567890"}]}}))
        self.assertFalse(validator.is_valid({"body": {"books": [{"title": "Test"}]}}))
        self.assertFalse(validator.is_valid({"body": {"books": [{"isbn": "1234567890"}]}}))

    def test_openapi_ignores_protocol_owned_headers_at_both_levels(self):
        for version in ("3.0.3", "3.1.0"):
            with self.subTest(version=version):
                op, = self.load({
                    "openapi": version,
                    "paths": {"/books": {
                        "parameters": [{"in": "header", "name": "AUTHORIZATION", "required": True}],
                        "get": {"parameters": [
                            {"in": "header", "name": "accept"},
                            {"in": "header", "name": "Content-Type"},
                            {"in": "header", "name": "X-Request-ID", "schema": {"type": "string"}},
                        ]},
                    }},
                })
                self.assertEqual([(p.location, p.name) for p in op.parameters], [("header", "X-Request-ID")])

    def test_rest_manifest_cannot_offer_a_credential_as_an_input(self):
        for name in ("Authorization", "X-Api-Key", "Cookie"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "configure backend authentication"):
                self.load({"version": 1, "operations": [{
                    "name": "find", "method": "get", "path": "/items",
                    "parameters": [{"name": name, "in": "header", "schema": {"type": "string"}}],
                }]})

    def test_swagger_2(self):
        op, = self.load({
            "swagger": "2.0", "basePath": "/v2", "consumes": ["application/json"],
            "paths": {"/pets/{id}": {"put": {"parameters": [
                {"in": "path", "name": "id", "type": "integer", "required": True,
                 "minimum": 0, "exclusiveMinimum": True},
                {"in": "body", "name": "pet", "schema": {"type": "object"}},
            ]}}},
        })
        self.assertEqual(op.path, "/v2/pets/{id}")
        self.assertEqual(op.parameters[0].schema, {"type": "integer", "exclusiveMinimum": 0})
        self.assertEqual(op.body_schema, {"type": "object"})

    def test_openapi_local_pointer_with_utf8_object_key_and_array_index(self):
        op, = self.load({
            "openapi": "3.1.0",
            "paths": {"/books": {"get": {"parameters": [
                {"$ref": "#/x-local/caf%C3%A9~1books/0"},
            ]}}},
            "x-local": {"café/books": [
                {"in": "query", "name": "title", "schema": {"type": "string"}},
            ]},
        })
        self.assertEqual(op.parameters[0].name, "title")

    def test_openapi_diagnostic_identifies_the_operation(self):
        with self.assertRaisesRegex(ValueError, "POST /pets: Only application/json"):
            self.load({"openapi": "3.1.0", "paths": {"/pets": {"post": {
                "requestBody": {"content": {"text/plain": {"schema": {"type": "string"}}}},
            }}}})

    def test_yaml_openapi_scientific_notation_is_numeric_unless_quoted(self):
        op, = self.load("""openapi: 3.0.3
paths:
  /metrics:
    get:
      parameters:
        - in: query
          name: step
          schema: {type: number, multipleOf: 1e-3, minimum: -1E+3, description: '1e-3'}
""", ".yaml")
        self.assertEqual(op.parameters[0].schema, {
            "type": "number", "multipleOf": 0.001, "minimum": -1000.0, "description": "1e-3",
        })

    def test_bad_yaml_error_has_location_without_document_excerpt(self):
        with self.assertRaisesRegex(ValueError, "Invalid YAML at line") as caught:
            self.load("openapi: 3.1.0\nprivate-marker: [oops\n", ".yaml")
        self.assertNotIn("private-marker", str(caught.exception))

    def test_reject_external_reference(self):
        with self.assertRaisesRegex(ValueError, "external"):
            self.load({"openapi": "3.0.3", "paths": {"/pet": {"$ref": "https://example.org/openapi.json"}}})

    def test_reject_recursive_schema(self):
        with self.assertRaisesRegex(ValueError, "Circular"):
            self.load({
                "version": 1,
                "operations": [{"name": "p", "method": "post", "path": "/p",
                                "body": {"$ref": "#/definitions/p"}}],
                "definitions": {"p": {"type": "object", "properties": {"p": {"$ref": "#/definitions/p"}}}},
            })

    def test_reject_unspecified_path_placeholder(self):
        with self.assertRaisesRegex(ValueError, "mismatch"):
            self.load({"version": 1, "operations": [{"name": "p", "method": "get", "path": "/{p}"}]})

    def test_reject_path_with_encoded_separator(self):
        with self.assertRaisesRegex(ValueError, "Unsupported operation path"):
            self.load({"version": 1, "operations": [{"name": "p", "method": "get", "path": "/%2fp"}]})

    def test_reject_duplicate_json_and_yaml_keys(self):
        for source, suffix in [('{"x":1,"x":2}', ".json"), ("x: 1\nx: 2", ".yaml")]:
            with self.subTest(suffix=suffix), self.assertRaisesRegex(ValueError, "Duplicate"):
                self.load(source, suffix)

    def test_reject_yaml_alias(self):
        with self.assertRaisesRegex(ValueError, "anchors and aliases"):
            self.load("x: &a true\ny: *a", ".yaml")

    def test_reject_doc_budget(self):
        with self.assertRaisesRegex(ValueError, "exceeds 2 MiB"):
            self.load(" " * (2 * 1024 * 1024 + 1))

    def test_reject_duplicate_operation_names(self):
        with self.assertRaisesRegex(ValueError, "Duplicate operation"):
            op = {"name": "p", "method": "get", "path": "/p"}
            self.load({"version": 1, "operations": [op, op]})

    def test_rest_manifest(self):
        op, = self.load({"version": 1, "operations": [{
            "name": "search", "method": "GET", "path": "/items",
            "parameters": [{"name": "q", "in": "query", "schema": {"type": "string"}, "required": True}],
        }]})
        self.assertTrue(op.read_only)
        self.assertEqual(["query"], op.input_schema()["required"])

    def test_postman(self):
        op, = self.load({
            "info": {"schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
            "item": [{"name": "Inventory", "item": [{"name": "Update item", "request": {
                "method": "PUT", "url": "{{baseUrl}}/items/:id?depth=example",
                "header": [{"key": "Authorization", "value": "secret"}, {"key": "X-Trace", "value": "example"}],
                "body": {"mode": "raw", "raw": '{"secret":"example"}',
                         "options": {"raw": {"language": "json"}}},
            }}]}],
        })
        self.assertEqual(op.name, "Inventory_Update_item")
        self.assertEqual(op.path, "/items/{id}")
        self.assertEqual([(p.location, p.name) for p in op.parameters],
                         [("path", "id"), ("query", "depth"), ("header", "X-Trace")])
        self.assertEqual(op.body_schema, {})
        self.assertNotIn("secret", repr(op))

    def test_postman_uses_raw_query_only_when_structured_query_is_absent(self):
        for explicit, expected in (
            ({}, ["page", "search"]),
            ({"query": [{"key": "disabledKey", "disabled": True}, {"key": "page"}]}, ["page"]),
            ({"query": []}, []),
        ):
            with self.subTest(explicit=explicit):
                op, = self.load({
                    "info": {"schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
                    "item": [{"name": "find", "request": {
                        "method": "GET",
                        "url": {"path": ["v1", "items"], "raw": "https://example.invalid/ignored?page=1&search=",
                                **explicit},
                    }}],
                })
                self.assertEqual(op.path, "/v1/items")
                self.assertEqual([p.name for p in op.parameters if p.location == "query"], expected)
                self.assertNotIn("example.invalid", repr(op))

    def test_postman_structured_query_controls_a_raw_only_path(self):
        op, = self.load({
            "info": {"schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
            "item": [{"name": "find", "request": {
                "method": "GET", "url": {
                    "raw": "{{baseUrl}}/items/:id?disabledKey=example",
                    "query": [{"key": "disabledKey", "disabled": True}],
                },
            }}],
        })
        self.assertEqual(op.path, "/items/{id}")
        self.assertEqual([(p.location, p.name) for p in op.parameters], [("path", "id")])

    def test_postman_ignores_disabled_content_type(self):
        with self.assertRaisesRegex(ValueError, "Only raw JSON"):
            self.load({
                "info": {"schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
                "item": [{"name": "create", "request": {
                    "method": "POST", "url": "/items",
                    "header": [{"key": "Content-Type", "value": "application/json", "disabled": True}],
                    "body": {"mode": "raw", "raw": "{}"},
                }}],
            })

    def test_graphql_sdl_preserves_parse_token_budget(self):
        sdl = "type Query {\n" + "\n".join(f"field{i}: String" for i in range(9000)) + "\n}"
        with self.assertRaisesRegex(ValueError, "more than 25000 tokens"):
            self.load(sdl, ".graphql")

    def test_graphql(self):
        sdl = """
            enum Level { BRIEF FULL }
            type User { id: ID! name: String profile: User }
            type Query { user(id: ID!, level: Level! = BRIEF): User }
            type Mutation { delete(id: ID!): Boolean }
        """
        op, = self.load(sdl, ".graphql", graphql_path="/query")
        self.assertEqual(op.path, "/query")
        self.assertTrue(op.read_only)
        self.assertIn("__typename id name", op.graphql_query)
        self.assertIn("Level! = BRIEF", op.graphql_query)
        self.assertFalse(op.parameters[1].required)
        self.assertEqual(validate(build_schema(sdl), parse(op.graphql_query)), [])

    def test_graphql_nested_input_lists_keep_required_default_and_null_semantics(self):
        sdl = """
            enum Sort { ASC DESC }
            input Range { start: Int! end: Int }
            input Filter { ranges: [Range!]! order: Sort! = ASC }
            type Query { search(filter: Filter!, fallback: Filter = {ranges: []}): Int }
        """
        op, = self.load(sdl, ".graphql")
        schema = build_schema(sdl)
        self.assertEqual(validate(schema, parse(op.graphql_query)), [])
        observed = []
        def search(root, info, **kwargs):
            observed.append(kwargs)
            return 1
        schema.query_type.fields["search"].resolve = search
        for supplied in ({"filter": {"ranges": []}}, {"filter": {"ranges": []}, "fallback": None}):
            result = graphql_sync(schema, op.graphql_query, variable_values=supplied)
            self.assertIsNone(result.errors)
        self.assertEqual(observed, [
            {"filter": {"ranges": [], "order": "ASC"}, "fallback": {"ranges": [], "order": "ASC"}},
            {"filter": {"ranges": [], "order": "ASC"}, "fallback": None},
        ])
        validator = Draft202012Validator(op.input_schema())
        for variables in (
            {"filter": {"ranges": [{"start": 0}, {"start": 1, "end": None}]}},
            {"filter": {"ranges": [], "order": "DESC"}, "fallback": None},
        ):
            with self.subTest(variables=variables):
                self.assertTrue(validator.is_valid({"variables": variables}))
        for variables in (
            {"filter": None}, {}, {"filter": {}}, {"filter": {"ranges": [None]}},
            {"filter": {"ranges": [{"end": 1}]}}, {"filter": {"ranges": [{"start": 0, "extra": 1}]}},
            {"filter": {"ranges": [], "order": None}}, {"filter": {"ranges": [], "order": "BAD"}},
        ):
            with self.subTest(variables=variables):
                self.assertFalse(validator.is_valid({"variables": variables}))

    def test_graphql_input_objects_reject_unsupported_fields_and_recursive_shapes(self):
        for sdl, error in (
            ("input Input { next: Input } type Query { f(i: Input): Int }", "Recursive GraphQL input object"),
            ("input A { b: B } input B { a: [A] } type Query { f(i: A): Int }", "Recursive GraphQL input object"),
            ("scalar Date input Input { x: Date } type Query { f(i: Input): Int }", "Unsupported GraphQL argument"),
            ("input Input @oneOf { x: Int y: Int } type Query { f(i: Input): Int }", "GraphQL SDL|OneOf"),
        ):
            with self.subTest(sdl=sdl), self.assertRaisesRegex(ValueError, error):
                self.load(sdl, ".graphql")

    def test_graphql_input_object_nesting_and_expansion_are_bounded(self):
        nested = " ".join(f"input I{i} {{ next: I{i+1}! }}" for i in range(15))
        with self.assertRaisesRegex(ValueError, "GraphQL input schema exceeds"):
            self.load(nested + " input I15 { value: Int } type Query { f(i: I0): Int }", ".graphql")
        branching = " ".join(f"input I{i} {{ a: I{i+1}! b: I{i+1}! c: I{i+1}! }}" for i in range(9))
        with self.assertRaisesRegex(ValueError, "GraphQL input schema exceeds"):
            self.load(branching + " input I9 { value: Int } type Query { f(i: I0): Int }", ".graphql")
