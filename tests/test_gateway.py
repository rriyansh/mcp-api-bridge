"""Loopback integration tests for the backend transport."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from mcp_api_bridge.ir import BridgeError, Operation, Parameter, validate_operations
from mcp_api_bridge.parsers import load_operations
from mcp_api_bridge.runtime.api_gateway_runtime import Gateway
from mcp_api_bridge.runtime.mcp_server_runtime import build_server

STRING = {"type": "string"}
DETAIL = Operation(
    "get_book", "Get a book", "GET", "/books/{book}",
    (Parameter("book", "path", STRING, True), Parameter("lang", "query", STRING)),
)
WRITE = Operation("edit_book", "Create a book", "POST", "/write", body_schema={"type": "object"},
                  body_required=True)


RAW_RESPONSES = {
    "/books/json-object": ("application/vnd.bridge+json", ' { "title": "Books", "items": [2, null] }\n'),
    "/books/json-empty-object": ("application/json", "{}"),
    "/books/json-array": ("application/json", "[1, 2]"),
    "/books/json-scalar": ("application/json", "42"),
    "/books/json-nonfinite": ("application/json", '{"number": 1e999}'),
    "/books/json-duplicate": ("application/json", '{"entry": {"id": 1, "id": 2}}'),
    "/books/json-surrogate": ("application/json", r'{"s": "\ud800"}'),
    "/books/json-malformed": ("application/json", '{"title":'),
    "/books/plain-object": ("text/plain", '{"title": "Books"}'),
}


class Handler(BaseHTTPRequestHandler):
    def do_HEAD(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", "24")
        self.end_headers()

    def do_GET(self) -> None:
        if self.path in {"/complete-text", "/short-text"}:
            body = b"complete text"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body) + (4 if self.path == "/short-text" else 0)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path in RAW_RESPONSES:
            content_type, text = RAW_RESPONSES[self.path]
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.end_headers()
            self.wfile.write(text.encode("utf-8"))
            return
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/should-not-be-followed")
            self.end_headers()
            return
        if self.path == "/big":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"x" * (1024 * 1024 + 1))
            return
        self.reply({"path": self.path})

    def do_POST(self) -> None:
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.startswith("/items/"):
            self.reply({"path": self.path, "data": data, "request_id": self.headers.get("X-Request-ID")})
        else:
            self.reply({"data": data})

    def do_PUT(self) -> None:
        self.do_POST()

    def reply(self, value: dict) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())

    def log_message(self, _format: str, *_args: object) -> None:
        pass


class GatewayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def test_uses_configured_prefix_and_encodes_query(self) -> None:
        result = Gateway(self.url + "/api").call(DETAIL, {"path": {"book": "one"}, "query": {"lang": "en GB"}})
        self.assertEqual(json.loads(result)["path"], "/api/books/one?lang=en+GB")

    def test_validates_arguments_before_request(self) -> None:
        for value in ({}, {"path": {"book": ".."}}, {"path": {"book": "a/b"}}, {"other": 1}):
            with self.subTest(value=value), self.assertRaises(BridgeError):
                Gateway(self.url).call(DETAIL, value)

    def test_write_opt_in_required(self) -> None:
        with self.assertRaisesRegex(BridgeError, "disabled"):
            Gateway(self.url).call(WRITE, {"body": {}})
        self.assertEqual(json.loads(Gateway(self.url, allow_write=True).call(
            WRITE, {"body": {"title": "One"}},
        )), {"data": {"title": "One"}})

    def test_openapi_form_arrays_preserve_items_and_are_encoded_individually(self) -> None:
        operation = self._compile({
            "openapi": "3.1.0",
            "paths": {"/items": {"get": {"parameters": [
                {"in": "query", "name": "name", "required": True,
                 "schema": {"type": "array", "maxItems": 2, "items": {
                     "type": "string", "enum": ["a & b", "c,d"],
                 }}},
                {"in": "query", "name": "active", "style": "form", "explode": True,
                 "schema": {"type": "array", "items": {"type": "boolean"}}},
            ]}}},
        })
        gateway = Gateway(self.url)
        result = gateway.call(operation, {"query": {"name": ["a & b", "c,d"], "active": [False, True]}})
        self.assertEqual(json.loads(result), {"path": "/items?name=a+%26+b&name=c%2Cd&active=false&active=true"})
        for value in ([], "c,d", ["other"], ["c,d"] * 3):
            with self.subTest(value=value), self.assertRaisesRegex(BridgeError, "input schema"):
                gateway.call(operation, {"query": {"name": value}})
        self.assertEqual(json.loads(gateway.call(operation, {"query": {"name": ["c,d"]}})),
                         {"path": "/items?name=c%2Cd"})

    def test_swagger_multi_query_arrays_preserve_constraints_and_repeated_keys(self) -> None:
        operation = self._compile({
            "swagger": "2.0", "basePath": "/v2",
            "paths": {"/items": {"get": {"parameters": [
                {"in": "query", "name": "tag", "type": "array", "collectionFormat": "multi",
                 "uniqueItems": True, "maxItems": 2,
                 "items": {"type": "string", "enum": ["a & b", "c,d"]}},
            ]}}},
        })
        gateway = Gateway(self.url)
        result = gateway.call(operation, {"query": {"tag": ["a & b", "c,d"]}})
        self.assertEqual(json.loads(result), {"path": "/v2/items?tag=a+%26+b&tag=c%2Cd"})
        for tags in ([], ["other"], ["c,d", "c,d"], ["a & b", "c,d", "c,d"]):
            with self.subTest(tags=tags), self.assertRaisesRegex(BridgeError, "input schema"):
                gateway.call(operation, {"query": {"tag": tags}})
        self.assertEqual(json.loads(gateway.call(operation, {})), {"path": "/v2/items"})

    def test_swagger_rejects_other_query_array_serialization(self) -> None:
        array = {"in": "query", "name": "tag", "type": "array", "items": {"type": "string"}}
        for change in ({}, {"collectionFormat": "csv"}, {"collectionFormat": "pipes"},
                       {"collectionFormat": "multi", "in": "header"},
                       {"collectionFormat": "multi", "items": {"type": "array", "items": {"type": "string"}}}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "serialization|scalar"):
                self._compile({"swagger": "2.0", "paths": {"/items": {"get": {
                    "parameters": [array | change],
                }}}})

    def test_postman_repeated_query_keys_use_string_arrays(self) -> None:
        raw = "https://example.invalid/items?tag=saved-a&tag=saved-b&limit=5"
        for url in (raw, {"raw": raw, "query": [
            {"key": "tag", "value": "saved-a"}, {"key": "limit", "value": "5"},
            {"key": "tag", "value": "saved-b"},
            {"key": "limit", "value": "ignored", "disabled": True},
        ]}):
            with self.subTest(url=url):
                operation = self._compile({
                    "info": {"schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
                    "item": [{"name": "list items", "request": {"method": "GET", "url": url}}],
                })
                self.assertEqual(operation.input_schema()["properties"]["query"]["properties"], {
                    "tag": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                    "limit": {"type": "string"},
                })
                gateway = Gateway(self.url)
                result = gateway.call(operation, {"query": {"tag": ["a & b", "c,d"], "limit": "2"}})
                self.assertEqual(json.loads(result), {"path": "/items?tag=a+%26+b&tag=c%2Cd&limit=2"})
                self.assertEqual(json.loads(gateway.call(operation, {})), {"path": "/items"})
                for invalid in ([], "only", [False]):
                    with self.subTest(invalid=invalid), self.assertRaisesRegex(BridgeError, "input schema"):
                        gateway.call(operation, {"query": {"tag": invalid}})

    def test_postman_query_and_body_reach_the_loopback_backend(self) -> None:
        operation = self._compile({
            "info": {"schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
            "item": [{"name": "update", "request": {
                "method": "PUT",
                "url": {"path": ["items", ":id"], "raw": "https://example.invalid/items/:id?search=sample"},
                "header": [{"key": "X-Request-ID", "value": "example"}],
                "body": {"mode": "raw", "raw": '{"title":"sample"}', "options": {"raw": {"language": "json"}}},
            }}],
        })
        result = Gateway(self.url, allow_write=True).call(operation, {
            "path": {"id": "demo"}, "query": {"search": "a & b"},
            "body": {"title": "Local"}, "headers": {"X-Request-ID": "test-id"},
        })
        self.assertEqual(json.loads(result), {
            "path": "/items/demo?search=a+%26+b", "data": {"title": "Local"}, "request_id": "test-id",
        })

    def test_rest_manifest_preserves_typed_query_and_body(self) -> None:
        operation = self._compile({"version": 1, "operations": [{
            "name": "update", "method": "PUT", "path": "/items/demo",
            "parameters": [{"in": "query", "name": "draft", "schema": {"type": "boolean"}, "required": True}],
            "body": {"type": "object", "properties": {"count": {"type": "integer"}}, "required": ["count"]},
            "bodyRequired": True,
        }]})
        gateway = Gateway(self.url, allow_write=True)
        self.assertEqual(json.loads(gateway.call(operation, {"query": {"draft": False}, "body": {"count": 2}})), {
            "path": "/items/demo?draft=false", "data": {"count": 2}, "request_id": None,
        })
        with self.assertRaisesRegex(BridgeError, "input schema"):
            gateway.call(operation, {"query": {"draft": "false"}, "body": {"count": 2}})

    def test_credentials_are_not_accepted_as_tool_inputs(self) -> None:
        for name in ("Authorization", "X-API-Key", "Cookie"):
            with self.subTest(name=name), self.assertRaisesRegex(BridgeError, "Restricted header"):
                operation = Operation("read", "", "GET", "/items", (Parameter(name, "header", STRING),))
                Gateway(self.url).call(operation, {"headers": {name: "example"}})

    def test_configured_bearer_needs_https_without_echoing_the_token(self) -> None:
        with patch.dict("os.environ", {"BRIDGE_TEST_TOKEN": "synthetic-bearer-token"}):
            with self.assertRaisesRegex(BridgeError, "needs HTTPS") as caught:
                Gateway(self.url, bearer_env="BRIDGE_TEST_TOKEN")
            self.assertNotIn("synthetic-bearer-token", str(caught.exception))

    def _compile(self, document: dict) -> Operation:
        with tempfile.TemporaryDirectory() as directory:
            spec = Path(directory) / "source.json"
            spec.write_text(json.dumps(document), encoding="utf-8")
            operation, = validate_operations(load_operations(spec)).values()
        return operation

    def test_does_not_follow_redirects(self) -> None:
        with self.assertRaisesRegex(BridgeError, "302"):
            Gateway(self.url).call(Operation("redirect", "", "GET", "/redirect"), {})

    def test_rejects_response_that_ends_before_declared_length(self) -> None:
        gateway = Gateway(self.url)
        with self.assertRaisesRegex(BridgeError, "ended before its declared length"):
            gateway.call(Operation("short", "", "GET", "/short-text"), {})

    def test_accepts_exact_length_and_bodyless_head_responses(self) -> None:
        gateway = Gateway(self.url)
        self.assertEqual(gateway.call(Operation("complete", "", "GET", "/complete-text"), {}), "complete text")
        self.assertEqual(gateway.call(Operation("head", "", "HEAD", "/complete-text"), {}), "")

    def test_caps_response(self) -> None:
        with self.assertRaisesRegex(BridgeError, "1 MiB"):
            Gateway(self.url).call(Operation("big", "", "GET", "/big"), {})

    def test_graphql_uses_fixed_query_and_variables_without_write_opt_in(self) -> None:
        query = "query Read($id: String!) { book(id: $id) }"
        opt = Operation("book", "", "POST", "/graphql", (Parameter("id", "graphql", STRING, True),),
                        graphql_query=query)
        result = Gateway(self.url).call(opt, {"variables": {"id": "one"}})
        self.assertEqual(json.loads(result), {"data": {"query": query, "variables": {"id": "one"}}})

    def test_graphql_input_objects_are_forwarded_as_variables_without_rewriting(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            spec = Path(directory) / "source.graphql"
            spec.write_text("""
                input Filter { name: String! limit: Int! = 10 }
                type Query { search(filter: Filter!): Int }
            """, encoding="utf-8")
            operation, = validate_operations(load_operations(spec)).values()
        variables = {"filter": {"name": "Books"}}
        payload = json.loads(Gateway(self.url).call(operation, {"variables": variables}))
        self.assertEqual(payload["data"], {
            "query": "query BridgeOperation($filter: Filter!) { search(filter: $filter) }",
            "variables": variables,
        })
        with self.assertRaisesRegex(BridgeError, "input schema"):
            Gateway(self.url).call(operation, {"variables": {"filter": {"limit": 20}}})

    def test_rejects_unusable_base_urls(self) -> None:
        for url in ("ftp://example.com", "https://u:p@example.com", "https://example.com?a=1",
                    "https://example.com/a/../b", "https://example.com/a%2Fbc", "http://example.com:0"):
            with self.subTest(url=url), self.assertRaises(BridgeError):
                Gateway(url)

    def test_catalog_validation(self) -> None:
        for op in (Operation("bad", "", "GET", "//example.test"),
                   Operation("bad", "", "GET", "/items/{id}"),
                   Operation("bad", "", "GET", "/ok", (Parameter("Host", "header", STRING),)),
                   Operation("bad", "", "POST", "/graphql", graphql_query="mutation { bad }"),
                   Operation("bad", "", "GET", "/ok", (Parameter("unsafe", "query", {"$ref": "ref.json"}),))):
            with self.subTest(op=op), self.assertRaises(BridgeError):
                validate_operations([op])

    def test_builds_mcp_server(self) -> None:
        self.assertEqual(build_server(Gateway(self.url), validate_operations([DETAIL])).name, "mcp-api-bridge")


if __name__ == "__main__":
    unittest.main()
