# Changelog

## Unreleased

- Keep the GraphQL token limit compatible with graphql-core 3.2.6.

- Add an offline CI gate for exact tool exposure under the serve policy.

- Explain a compiled tool's source, required inputs, and availability offline.

- Read YAML scientific notation in numeric constraints without coercing quoted strings.

- Import repeated Postman query keys as array inputs without using saved values.

- Support primitive Swagger 2.0 query arrays with explicit
  `collectionFormat: multi`, preserving validation and repeated keys.

- Expose JSON object tool results as MCP structured content without changing
  the original text response used by existing clients.

- Compile bounded, non-recursive GraphQL input objects for read queries.
  Preserve nested field requirements and leave omitted defaults to the backend.

## 0.2.0 (source; not tagged)

- Compile primitive OpenAPI 3 query arrays using standard repeated query
  keys and preserve their item schemas and size limits.

- Serve the same selected OpenAPI/Swagger tools shown by filtered inspection,
  without enabling write tools by default.

- Add `mcp-api-bridge demo`, a credential-free walkthrough that calls a
  packaged OpenAPI example over MCP stdio. Bind the demo's loopback HTTP
  server without reverse DNS so startup never blocks on the OS resolver.
- Filter OpenAPI or Swagger inspection by tag, HTTP method and exact path.
  Add reproducible offline catalogs using public Stripe, GitHub and Swagger
  Petstore definitions with explicit optional-input omissions where needed.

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
