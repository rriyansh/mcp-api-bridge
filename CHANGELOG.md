# Changelog

## Unreleased

- Add a key-free local demo that exercises the packaged OpenAPI sample through
  an actual MCP stdio round trip. Initialize the child before starting the HTTP
  worker and keep the operation deadline separate from transport shutdown.

## 0.1.1

- Add `mcp-api-bridge --version` and verify the npm launcher and installed
  Python distribution report the same version.
- Preserve nested schema mappings and report unresolved local OpenAPI
  references with the operation and path (already on main since 0.1.0).
- Preserve explicit Postman query lists when requests only include a raw
  URL path (already on main since 0.1.0).

## 0.1.0

- Initial deterministic CLI for local OpenAPI, Swagger, Postman, REST
  and GraphQL definitions, with JSON inspection and an MCP stdio server.
