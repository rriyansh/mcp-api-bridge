"""Small local backend for the README's key-free demo."""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit


class BookHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if urlsplit(self.path).path != "/books/demo":
            self.send_error(404)
            return
        payload = json.dumps({"id": "demo", "title": "The Local Library"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


if __name__ == "__main__":
    print("Books demo listening at http://127.0.0.1:8000", flush=True)
    with HTTPServer(("127.0.0.1", 8000), BookHandler) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
