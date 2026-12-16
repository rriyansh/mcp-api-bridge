# MCP API Bridge

**Know what your agent can call before you connect it.** MCP API Bridge compiles OpenAPI, Swagger, Postman, REST and GraphQL definitions into a local Model Context Protocol (MCP) tool catalog. No model or model API key is required to generate, review, or serve the catalog.

![Monochrome terminal preview of the MCP API Bridge inspect and serve commands](docs/preview.svg)

1. **Inspect** the selected tool names and input schemas offline with `inspect`.
2. **Explain** where an input came from and why a tool is enabled, filtered, or blocked with `explain`.
3. **Serve** that reviewed catalog over local stdio. Writes stay off unless explicitly enabled. Only an actual tool call contacts the configured backend, which can still require its own credentials.

Read the [MCP API Bridge case study](https://iamreyansh.online/projects/mcp-api-bridge) for the design and tested loopback demo, or find more tools on [Reyansh Dixit’s GitHub profile](https://github.com/rriyansh).

## Tech stack

| Layer | Technology |
| --- | --- |
| Runtime and packaging | Python 3.11+, Setuptools, and the `mcp-api-bridge` CLI |
| Parsing and validation | PyYAML, graphql-core, and jsonschema; local API definitions become tool descriptions and input schemas |
| Serving and deployment | MCP Python SDK with local stdio; optional non-root Docker image; no LLM required |
| Verification | `unittest` across Linux, macOS, and Windows, a committed input-schema contract check, and offline container smoke tests in GitHub Actions |

## Quickstart & Run Commands

Python 3.11+.

None for the local demo. No `.env.example`. Your own upstream API can separately require credentials.

```bash
git clone --branch main https://github.com/rriyansh/mcp-api-bridge.git && cd mcp-api-bridge
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/mcp-api-bridge demo
```

`demo` already starts the loopback backend and MCP stdio service, calls a real tool, prints a result containing `The Local Library`, and cleans up both processes. It does not contact a model provider.

## Try it with one command

With [uv installed](https://docs.astral.sh/uv/getting-started/installation/), run:

```sh
uvx --from 'git+https://github.com/rriyansh/mcp-api-bridge.git' mcp-api-bridge demo
```

Already installed from this branch? Run `mcp-api-bridge demo`. The command boots a temporary backend bound to loopback, sends an actual MCP stdio request to `get_book`, prints the JSON result containing `The Local Library`, then stops both processes. No account, model key, manual server, or MCP client setup is needed. The initial uv install downloads dependencies; the demo itself uses only the loopback connection. The current `v0.1.1` tag predates this command.

## Use your own specification

With Python 3.11+, Git and a virtual environment:

```sh
git clone https://github.com/rriyansh/mcp-api-bridge.git
cd mcp-api-bridge
python -m pip install .
mcp-api-bridge --version
mcp-api-bridge inspect examples/openapi.yaml
mcp-api-bridge serve examples/openapi.yaml --base-url http://127.0.0.1:8000
```

The sample expects a backend at the URL supplied to `serve`; it does not start a backend. Run `python examples/books_backend.py` in a separate terminal for a local demo. A host can launch the bridge like this, substituting absolute paths:

```json
{
  "mcpServers": {
    "books": {
      "command": "/absolute/path/to/venv/bin/mcp-api-bridge",
      "args": [
        "serve",
        "/absolute/path/to/mcp-api-bridge/examples/openapi.yaml",
        "--base-url", "http://127.0.0.1:8000"
      ]
    }
  }
}
```

The sample exposes `get_book` by default. Call it with `{"path":{"book":"demo"},"query":{"language":"en"}}`. Catalog inspection still shows `create_book` marked `read_only: false`; it is not advertised or callable without `--allow-write`.

### Install from Git or run in a container

```sh
python -m pip install 'git+https://github.com/rriyansh/mcp-api-bridge.git@v0.1.1'
```

With Node.js 20+, Git, Python 3.11+ and `uvx` on PATH (source launcher, not an npm registry package):

```sh
npx --yes --package='git+https://github.com/rriyansh/mcp-api-bridge.git@v0.1.1' mcp-api-bridge inspect ./openapi.yaml
```

With Docker, from the checkout:

```sh
docker build -t mcp-api-bridge .
docker run --rm --network none -v "$PWD/examples:/work:ro" mcp-api-bridge inspect /work/openapi.yaml
```

For a host-launched Docker MCP server, keep stdin open with `-i`, omit `-t`, and give it a reachable backend URL. Container localhost is not the host's localhost. Pin a reviewed commit or tag for team installs. Installation fetches open-source dependencies; compilation needs no Internet after install.

## What it supports

| Input | Example | Scope |
| --- | --- | --- |
| OpenAPI 3.0/3.1 | [openapi.yaml](examples/openapi.yaml) | JSON or YAML, paths/operations, scalar HTTP parameters, exploded query arrays, JSON request bodies, resolvable local references |
| Swagger 2.0 | `inspect swagger.json --format swagger` | JSON or YAML, `basePath`, repeated-key query arrays, JSON payloads |
| Postman 2.0/2.1 | `inspect collection.json --format postman` | Saved requests and folders, JSON bodies; saved credentials and backend hosts are not imported |
| Raw REST | [rest.json](examples/rest.json) | Explicit version-1 operations, methods, paths and schemas. An arbitrary URL does not describe its own operations. |
| GraphQL SDL | [schema.graphql](examples/schema.graphql) | Query root fields, standard scalar/enum/list arguments and bounded input objects, fixed result selection. No endpoint introspection or arbitrary query input. |

**YAML numeric constraints.** Write scientific notation such as `minimum: 1e-3` without quotes for a number. Quoted values remain strings.

**HTTP headers and authentication.** OpenAPI 3.x parameter definitions for `Accept`, `Content-Type` and `Authorization` are ignored (the bridge owns those headers). Restricted headers such as `Host`, `Cookie` and `X-API-Key` cannot be tool arguments. For a backend that accepts a bearer token, use `serve --bearer-env BACKEND_TOKEN` with HTTPS and set the variable outside the MCP tool inputs. Other backend authentication schemes are not automatically configured.

**OpenAPI and Swagger query arrays.** Nonempty arrays of strings, integers,
numbers, or booleans use the default [form and explode serialization](https://spec.openapis.org/oas/v3.1#parameter-object)
in OpenAPI 3.x, or explicit [`collectionFormat: multi`](https://spec.openapis.org/oas/v2.0.html#parameter-object)
in Swagger 2.0.
For example, `{"query":{"tag":["red","blue"]}}` becomes
`?tag=red&tag=blue`. Item schemas and array constraints still apply.
Omit an optional field rather than passing an empty array. Comma-separated,
space-delimited and object arrays, and arrays in headers, paths or REST
manifests remain unsupported.

**Postman imports.** A saved URL's structured query list is authoritative, including disabled items and explicitly empty lists. If the list is missing, the compiler reads the names from the raw URL's query string. Repeated enabled keys are optional string-array inputs, serialized as repeated keys; single keys still take one string. The saved values are never defaults for the tool call. For a typed JSON body contract rather than an untyped Postman example, use OpenAPI or an explicit REST manifest.

For GraphQL use `mcp-api-bridge inspect examples/schema.graphql`, or add
`--graphql-path /api/graphql` to point at a different path when serving.
The bridge generates read-only GraphQL queries and supplies tool inputs
as variables. Input objects accept only their declared fields. Optional values and fields
with defaults can be omitted so the backend applies GraphQL coercion;
explicit null is allowed only for nullable fields. The bridge rejects
recursive input objects, `@oneOf` input objects and custom input scalars.
Mutations and subscriptions are not exposed.

## Explain a generated tool without calling an API

```bash
mcp-api-bridge explain examples/openapi.yaml get_book
mcp-api-bridge explain examples/openapi.yaml create_book
mcp-api-bridge explain examples/openapi.yaml create_book --method get
```

JSON reports the compiled HTTP method and path, where each input parameter comes from,
which inputs are required, and whether the tool would be advertised by `serve` under
the same flags. The three examples report `available`, `requires_allow_write`, and
`excluded_by_selection` respectively. `--allow-write` here only evaluates what the
catalog would expose; it does not send an API request or change any configuration.
Descriptions, examples, defaults, credentials, and response data are not included.
Explaining a tool outside the selected catalog requires a valid unfiltered catalog;
if it cannot compile, the CLI fails rather than guessing. Unknown tool names exit 2.

## Check for unexpected tool exposure in CI

```sh
mcp-api-bridge check examples/openapi.yaml --method get --path '/books/{book}' --expect-tool get_book
```

Repeat `--expect-tool` once for each distinct expected name. For a catalog
used across multiple CI jobs, commit a small UTF-8 JSON file such as
`ci/expected-tools.json` containing `["get_book"]`, then run:

```sh
mkdir -p ci
printf '%s\n' '["get_book"]' > ci/expected-tools.json
mcp-api-bridge check examples/openapi.yaml \
  --method get --path '/books/{book}' \
  --expect-tools-file ci/expected-tools.json
```

The manifest example uses the same filter as the one-tool example above. On a real repository, review and commit the expected names instead of regenerating the baseline in CI. Use either form, not both. The file must contain a nonempty array of distinct
tool names and cannot exceed 64 KiB. Invalid files and duplicate names are
usage errors (exit 2). The command uses the same tool
selection and write policy as `serve`, without contacting an API. It emits
sorted `missing` and `unexpected` names. Exit 0 means an exact match, exit 1
means catalog drift, and exit 2 means invalid input. Reuse your intended
serve filters in this check. `--allow-write` only simulates opting in for the
comparison; it does not start the server or enable writes elsewhere. This
compares names and enabled status; it does not detect changes to a tool's
schema or backend behavior.

### Check for tool input schema drift

Generate a baseline once, review it, and commit it alongside the API spec:

```sh
mcp-api-bridge check examples/openapi.yaml --snapshot-schema > examples/openapi.schema-baseline.json
git diff -- examples/openapi.schema-baseline.json
```

Run the comparison in CI without regenerating the baseline:

```sh
mcp-api-bridge check examples/openapi.yaml --expect-schema-file examples/openapi.schema-baseline.json
```

Use the same flags as `serve`, including path, method and tag filters and
`--allow-write` if intended. Neither command contacts an API. The versioned
baseline contains tool names, JSON Pointer paths and SHA-256 hashes, not raw
schemas, defaults, or example values. Publish it only if those names and paths
are safe to share. IDs, timestamps and absolute paths are not added.

The checker hashes the full compiled input schema. JSON object key order and
ordering within JSON Schema `required`, `enum`, `type` and
`dependentRequired` lists do not affect a hash. Order is preserved for
`prefixItems`, other schema arrays, and instance data such as example arrays.
The output separates missing or unexpected tools from changed input schemas.
For changed tools, it reports added, removed and changed named parameters
(including nested object fields and fields under array items). A same-parent
remove/add with a uniquely matching schema and requiredness is labeled a
**likely** rename, not a proven rename. Changes inside union branches or
elsewhere still affect the full hash even when no individual path is reported.
Exit 0 means match, exit 1 means drift, and exit 2 means invalid input.
The original name-only options still work and have the same output.

### Diagnose a tool missing from the MCP client

Start with the same local spec and path, method, and tag filters that the client
uses for `serve`. If `explain` reports `excluded_by_selection`, review the
filters rather than changing the backend. If it reports `requires_allow_write`,
the operation is not in the default read-only catalog; do not enable writes just
to make a check pass. If it reports `available`, check that the client is
launching the same bridge version and spec with the same flags. Catalog
availability doesn't test the backend URL or credentials.

## Inspect real public OpenAPI specs offline

Follow the [pinned Stripe, GitHub and Swagger Petstore walkthrough](docs/public-openapi.md)
to select exact paths, HTTP methods and operation tags and generate a local
tool catalog without contacting provider APIs. Once you have the intended
catalog, use the same flags with `serve` to expose only that subset instead
of compiling unrelated operations. Quote path templates when starting
the server from a shell:

```sh
mcp-api-bridge inspect examples/openapi.yaml --method get --path '/books/{book}'
mcp-api-bridge serve examples/openapi.yaml --method get --path '/books/{book}' --base-url http://127.0.0.1:8000
```

The server still suppresses write tools unless `--allow-write` is explicit.
Any optional input omissions must be deliberate and use the same flags
when inspecting and serving.

## Architecture

![Monochrome architecture diagram: local definitions become validated tools, then stdio calls reach a configured backend](docs/architecture.svg)

1. Read a local definition, select its adapter and normalize operations in stable name order.
2. Validate tool names, paths and the resulting JSON Schemas. `inspect` emits the catalog and exits.
3. With `serve`, the MCP host lists tools and sends JSON arguments over stdio. Arguments are grouped as `path`, `query`, `headers`, `body` or GraphQL `variables`.
4. Validate arguments before issuing an HTTP request to the operator's backend.
   Return the original bounded UTF-8 response text. For JSON object responses
   with a JSON content type, also populate MCP `structuredContent` so clients
   can consume fields without parsing a text block. JSON arrays, scalars,
   malformed or ambiguous JSON, and plain-text responses remain text-only.
   The bridge does not infer or advertise an output schema.

### Flags and operational limits

| Option | Meaning |
| --- | --- |
| `--version` | Print the installed bridge version without a spec file. |
| `--format auto` | Detect input from its extension and data shape. Explicit values: `openapi`, `swagger`, `postman`, `rest`, `graphql`. |
| `--base-url URL` | Required for `serve`; one explicit HTTP(S) origin and optional path prefix. Server addresses embedded in specs are not trusted. |
| `--timeout SECONDS` | Network socket timeout, 10 seconds default, bounded to 0.1–60 seconds. It is not a total wall-clock deadline. |
| `--path`, `--method`, `--tag` | Select OpenAPI/Swagger operations in `inspect` and `serve`. Repeated values are alternatives within a filter; different filters combine. |
| `--allow-write` | Explicitly enable REST operations outside GET, HEAD and OPTIONS. Only enable it on an approved API. |
| `--bearer-env VARIABLE` | Optional existing backend bearer token read from an environment variable; HTTPS required. Not needed for local inspection or unauthenticated APIs. |
| `--graphql-path PATH` | Fixed GraphQL route, default `/graphql`. |

Input files are normally limited to 2 MiB; filtered OpenAPI or Swagger JSON compilation allows 16 MiB and 350,000 document nodes. The 512-operation cap applies to the selected catalog. Local references may use [JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901) fragment escapes and array indexes. For an invalid operation, start with the method and path shown in the diagnostic; YAML syntax errors include line and column without echoing the source line. HTTP arguments and responses are capped at 1 MiB. Redirects, environment proxies, compressed/binary responses, network references, cyclic schema references, regex constraints, multipart/cookie input and complex REST parameter serialization are not supported. Use local trusted definitions and a least-privilege backend account. Treat upstream results as untrusted data. This is a local stdio tool, not a hosted gateway or an authorization boundary. The bridge does not guarantee that an upstream GET endpoint is side-effect-free.

## Troubleshooting

| Symptom | First check |
| --- | --- |
| The client lists no tools | Run `inspect` against the same absolute definition path and pass the same selection flags in the host configuration. The default server does not advertise write operations. |
| A tool appears, but calls fail | Check the backend URL from the environment running the bridge. For the local demo, start the example server separately. |
| The npm command cannot start | Confirm Node.js 20+, Git, Python 3.11+, and `uvx` are available in the shell that runs it. Try the Python quickstart to isolate launcher issues. |
| The host disconnects | For a containerized stdio server, keep stdin open with `-i` and do not allocate a TTY. Check the host's process log rather than sending diagnostic text to stdio. |

The [CI workflow](.github/workflows/ci.yml) tests Python on Linux, macOS, and Windows and checks the installed wheel, npm launcher, and Docker entry point separately.

## Reproducible benchmark and validation

A synthetic OpenAPI JSON file with **250 operations / 43,865 bytes** took **407 ms median** (373–683 ms, seven timed runs after warm-up) to parse and validate on Linux x86-64, Python 3.12.16. This is in-process compilation, not wall-clock install, CLI startup or API latency.

```sh
python scripts/benchmark.py --operations 250 --runs 7
python -m unittest discover -s tests -v
```

Tests exercise malformed definitions, every input adapter, argument validation, request/response boundaries and an actual MCP subprocess talking to a local HTTP fixture. See [contributing](CONTRIBUTING.md) for the development workflow. Code is [MIT licensed](LICENSE).
