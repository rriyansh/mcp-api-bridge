# Inspect public OpenAPI specs offline

![Workflow from pinned definitions to a local JSON tool catalog](public-openapi.svg)

Install from this checkout; v0.1.1 predates these filters. Save the following
public Git repository files once. Inspection then runs locally, without model
keys or provider calls.

```sh
curl -fLS https://raw.githubusercontent.com/stripe/openapi/7d19ec6c85c678e9f812b7188cea3fc5fe79970e/openapi/spec3.json -o stripe.json
curl -fLS https://raw.githubusercontent.com/github/rest-api-description/0c949b6ae5e662b4f8bbb697f0a73bb543e400fc/descriptions/api.github.com/api.github.com.json -o github.json
curl -fLS https://raw.githubusercontent.com/swagger-api/swagger-petstore/5cb909fc7780bc708151bce0014939acba8b212a/src/main/resources/openapi.yaml -o petstore.yaml

mcp-api-bridge inspect stripe.json --method GET --path /v1/balance --omit-optional-query expand --omit-optional-body
mcp-api-bridge inspect github.json --method GET --tag meta --path /zen
mcp-api-bridge inspect petstore.yaml --method GET --tag pet --path '/pet/{petId}'
```

| Local catalog | Tool | Selected inputs |
| --- | --- | --- |
| Stripe, GET /v1/balance | `GetBalance` | None after explicit omissions |
| GitHub, GET /zen | `meta_get-zen` | None |
| Petstore, GET /pet/{petId} | `getPetById` | Required integer `path.petId` |

File SHA-256 hashes:

- Stripe: `7cff4cc46d0654101a36a3302f7544640f5f73e4f3cad6f264f0e23c19fa1776`
- GitHub: `9d7042f31b6b3a52eb271a15c7ccba0e9422efb2cbd1cc3c0696023c11a90de5`
- Petstore: `65cfe2e8826c81db0eea34c51d18da3a305ae4840f1a778cd63b89d396efb687`

Repeat a filter for alternatives; across different filters all conditions must
match. Tags and path templates are exact. Filtered catalogs map slashes in
namespaced IDs to underscores and reject collisions. Stripe declares an
optional `deepObject` expand array and optional URL-encoded request body.
The example explicitly omits both because neither format is supported. An
omission requires one path and method and cannot drop required input; body
omission is for GET/HEAD in OpenAPI 3.x only.

These are selected inspection results, not whole-spec or live API
compatibility. Pass the same flags explicitly to `serve` to expose that
subset at your configured backend. Write tools still require `--allow-write`.
For an actual MCP round trip without credentials, use the
[local fixture](../README.md#quickstart).
