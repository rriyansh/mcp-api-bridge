"""Loopback integration tests for the backend transport."""
from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mcp_api_bridge.ir import BridgeError, Operation, Parameter, validate_operations
from mcp_api_bridge.runtime.api_gateway_runtime import Gateway
from mcp_api_bridge.runtime.mcp_server_runtime import build_server

STRING = {"type": "string"}
DETAIL = Operation(
    "get_book", "Get a book", "GET", "/books/{book}",
    (Parameter("book", "path", STRING, True), Parameter("lang", "query", STRING)),
)
WRITE = Operation("edit_book", "Create a book", "POST", "/write", body_schema={"type": "object"},
                  body_required=True)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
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
        self.reply({"data": data})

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

    def test_does_not_follow_redirects(self) -> None:
        with self.assertRaisesRegex(BridgeError, "302"):
            Gateway(self.url).call(Operation("redirect", "", "GET", "/redirect"), {})

    def test_caps_response(self) -> None:
        with self.assertRaisesRegex(BridgeError, "1 MiB"):
            Gateway(self.url).call(Operation("big", "", "GET", "/big"), {})

    def test_graphql_uses_fixed_query_and_variables_without_write_opt_in(self) -> None:
        query = "query Read($id: String!) { book(id: $id) }"
        opt = Operation("book", "", "POST", "/graphql", (Parameter("id", "graphql", STRING, True),),
                        graphql_query=query)
        result = Gateway(self.url).call(opt, {"variables": {"id": "one"}})
        self.assertEqual(json.loads(result), {"data": {"query": query, "variables": {"id": "one"}}})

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
