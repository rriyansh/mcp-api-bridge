"""Constrained HTTP execution for an explicitly configured backend."""
from __future__ import annotations

import http.client
import json
import math
import os
import re
import ssl
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from ..ir import PLACEHOLDER, BridgeError, Operation, allowed_header, check_path

MAX_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class GatewayResult:
    text: str
    json_object: dict[str, Any] | None = None


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicate JSON object key")
    return value


def _as_structured_object(text: str, media_type: str) -> dict[str, Any] | None:
    if not media_type.endswith(("/json", "+json")):
        return None
    try:
        value = json.loads(text, object_pairs_hook=_unique_object)
        if not isinstance(value, dict):
            return None
        # Non-finite numbers and unpaired surrogates cannot be forwarded as
        # structured JSON on MCP stdio, even if Python accepted the input.
        json.dumps(value, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError):
        return None
    return value


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and not math.isfinite(value):
        raise BridgeError("Expected a finite number")
    if isinstance(value, (str, int, float)):
        return str(value)
    raise BridgeError("Expected a scalar for an HTTP parameter")


def _json_bytes(data: Any) -> bytes:
    try:
        value = json.dumps(data, allow_nan=False, ensure_ascii=True).encode("ascii")
    except (TypeError, ValueError, RecursionError):
        raise BridgeError("Arguments must be finite JSON data") from None
    if len(value) > MAX_BYTES:
        raise BridgeError("Arguments exceed the 1 MiB limit")
    return value


class Gateway:
    """Requests never follow redirects, use environment proxies, or switch host."""

    def __init__(
        self, base_url: str, *, timeout: float = 10.0, allow_write: bool = False,
        bearer_env: str | None = None,
    ) -> None:
        try:
            url = urlsplit(base_url)
            port = url.port
        except ValueError:
            raise BridgeError("Invalid base URL") from None
        if (
            url.scheme not in {"http", "https"} or not url.hostname
            or url.username is not None or url.password is not None
            or len(base_url) > 2048 or any(ord(c) <= 32 or ord(c) >= 127 for c in base_url)
            or any(c in base_url for c in "?#\\") or port == 0
        ):
            raise BridgeError("Use an explicit HTTP(S) base URL without credentials, query, or fragment")
        if not math.isfinite(timeout) or not 0.1 <= timeout <= 60.0:
            raise BridgeError("Timeout must be between 0.1 and 60 seconds")
        check_path(url.path or "/")
        self.host = url.hostname
        self.port = port
        self.secure = url.scheme == "https"
        self.prefix = url.path.rstrip("/")
        self.timeout = timeout
        self.allow_write = allow_write
        self._bearer: str | None = None
        if bearer_env is not None:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", bearer_env):
                raise BridgeError("Invalid bearer environment variable name")
            token = os.environ.get(bearer_env, "")
            if not self.secure or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,8192}", token):
                raise BridgeError("Bearer authentication needs HTTPS and a valid configured token")
            self._bearer = token

    def call(self, op: Operation, arguments: dict[str, Any]) -> str:
        return self.call_result(op, arguments).text

    def call_result(self, op: Operation, arguments: dict[str, Any]) -> GatewayResult:
        if not self.allow_write and not op.read_only:
            raise BridgeError("This operation is disabled unless writes are explicitly enabled")
        _json_bytes(arguments)
        try:
            Draft202012Validator(op.input_schema()).validate(arguments)
        except (ValidationError, RecursionError):
            raise BridgeError("Arguments do not match the input schema") from None

        def substitute(match: re.Match[str]) -> str:
            value = _scalar(arguments["path"][match.group(1)])
            if not re.fullmatch(r"[A-Za-z0-9_~.-]{1,512}", value) or value in {".", ".."}:
                raise BridgeError("Path values must be simple identifiers, without traversal or separators")
            return quote(value, safe="")

        path = self.prefix + PLACEHOLDER.sub(substitute, op.path)
        query = [
            (name, _scalar(item))
            for name, value in arguments.get("query", {}).items()
            for item in (value if isinstance(value, list) else [value])
        ]
        target = path + ("?" + urlencode(query) if query else "")
        if len(target) > 8192:
            raise BridgeError("Encoded request target exceeds 8 KiB")
        headers = {"Accept": "application/json, text/plain;q=0.9", "Accept-Encoding": "identity"}
        for name, raw in arguments.get("headers", {}).items():
            value = _scalar(raw)
            if not allowed_header(name) or not re.fullmatch(r"[ -~]{0,4096}", value):
                raise BridgeError("Restricted header or invalid header value")
            headers[name] = value
        if self._bearer:
            headers["Authorization"] = "Bearer " + self._bearer
        body = None
        if op.graphql_query is not None:
            body = _json_bytes({"query": op.graphql_query, "variables": arguments.get("variables", {})})
        elif "body" in arguments:
            body = _json_bytes(arguments["body"])
        if body is not None:
            headers["Content-Type"] = "application/json"
        conn = (
            http.client.HTTPSConnection(self.host, self.port, timeout=self.timeout,
                                        context=ssl.create_default_context())
            if self.secure else http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        )
        try:
            conn.request(op.method, target, body, headers)
            with conn.getresponse() as response:
                if not 200 <= response.status < 300:
                    raise BridgeError(f"Backend returned HTTP {response.status}; no redirect was followed")
                if response.getheader("Content-Encoding", "identity").lower() != "identity":
                    raise BridgeError("Compressed backend responses are unsupported")
                raw = response.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise BridgeError("Backend response exceeds 1 MiB")
                # A bounded read may return early EOF without raising IncompleteRead.
                # http.client tracks the remaining length for fixed-size bodies only.
                if response.length:
                    raise BridgeError("Backend response ended before its declared length")
                media_type = response.headers.get_content_type()
                if raw and not (media_type.startswith("text/") or media_type.endswith(("/json", "+json"))):
                    raise BridgeError("Backend response is not text or JSON")
        except (OSError, http.client.HTTPException, UnicodeError):
            raise BridgeError("Backend request failed or timed out") from None
        finally:
            conn.close()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise BridgeError("Backend response is not UTF-8") from None
        if op.graphql_query is not None:
            try:
                payload = json.loads(text)
            except (ValueError, RecursionError):
                raise BridgeError("Backend did not return valid GraphQL JSON") from None
            if not isinstance(payload, dict) or payload.get("errors") or "data" not in payload:
                raise BridgeError("GraphQL backend returned errors or no data")
        return GatewayResult(text, _as_structured_object(text, media_type))
