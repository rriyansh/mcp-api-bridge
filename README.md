# MCP API Bridge: OpenAPI to MCP Generator

**Work in progress: an OpenAPI-to-MCP generator and MCP-to-REST API bridge.**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Pydantic v2](https://img.shields.io/badge/Pydantic-v2-E92063?style=for-the-badge&logo=pydantic&logoColor=white)](https://docs.pydantic.dev/)
[![OpenAPI 3.x](https://img.shields.io/badge/OpenAPI-3.x-6BA539?style=for-the-badge&logo=openapiinitiative&logoColor=white)](https://www.openapis.org/)
[![JSON Schema](https://img.shields.io/badge/JSON_Schema-Draft_2020--12-100E12?style=for-the-badge&logo=json&logoColor=white)](https://json-schema.org/)
[![MCP stdio](https://img.shields.io/badge/MCP-stdio_Transport-8AB4F8?style=for-the-badge&logo=gnubash&logoColor=100E12)](https://modelcontextprotocol.io/)

MCP API Bridge is being built to turn an OpenAPI 3.x REST API into tools for a Model Context Protocol (MCP) client, and expose selected tools from a local MCP server as typed REST endpoints. The proposed design uses a shared intermediate representation, BridgeIR, for a runtime bridge and standalone Python code generation.

**Current status:** The repository has a README and package scaffolding. There is no verified runnable release or installation command yet. The architecture below is the intended design.

---

## Design preview

![Proposed MCP API Bridge architecture: OpenAPI or MCP input, parsers, BridgeIR, and planned MCP, REST and Python outputs](docs/architecture.svg)

This drawing is a design preview, not a working demo. There is no installation or runnable quickstart for the current branch.

| Planned area | Scaffold | What must be implemented before use |
| --- | --- | --- |
| CLI and packaging | [cli.py](cli.py), [pyproject.toml](pyproject.toml) | Define the entry point, arguments and dependencies |
| Input and data model | [parsers](mcp_api_bridge/parsers), [ir.py](mcp_api_bridge/ir.py) | Normalize and validate operations, parameters and schemas |
| Runtime and generation | [runtime](mcp_api_bridge/runtime), [codegen](mcp_api_bridge/codegen) | Implement discovery and invocation in both directions, then verify generated code against local fixtures |

An initial acceptance test can use a small local OpenAPI fixture with one read-only operation, then a mock MCP server with one read-only tool. Verify schema validation and clear errors before considering deployment. No test results or supported operation coverage are claimed here.

## Proposed architecture

In the proposed OpenAPI-to-MCP flow, the bridge selects operations and maps their request schemas to tools. In the opposite direction, a gateway reuses a local MCP server session and exposes selected tool calls over HTTP. Both flows start from the same normalized data model:

```mermaid
flowchart LR
    subgraph Inputs
        OAPI[OpenAPI 3.x JSON / YAML]
        MCPIN[Upstream MCP Server<br/>stdio Subprocess]
    end

    subgraph Core["Canonical Compiler"]
        P1[Cycle-Safe $ref & allOf<br/>OpenAPI Parser]
        P2[tools/list<br/>MCP Introspector]
        IR[(BridgeIR<br/>Normalized Capabilities)]
    end

    subgraph Outputs["Execution & Codegen Targets"]
        R1[Live MCP stdio Server<br/>Runtime Auth Injection]
        R2[Live FastAPI Gateway<br/>Persistent stdio Session + Auto-Reconnect]
        C1[Standalone Python Artifacts<br/>generated_mcp_server.py / generated_api_gateway.py]
    end

    OAPI --> P1 --> IR
    MCPIN --> P2 --> IR
    IR --> R1
    IR --> R2
    IR --> C1
```

## When would you use this?

- **Turn an OpenAPI spec into MCP tools:** expose selected REST operations to an MCP client without hand-writing each tool definition.
- **Expose an MCP tool as a REST endpoint:** let an existing HTTP application call a tool from a local MCP server without speaking stdio directly.
- **Generate a starter bridge:** produce Python code that a developer can review, test and adapt before deployment.

**Français :** projet de passerelle entre une API REST décrite en OpenAPI et des outils MCP. Le runtime et la génération de code sont en préparation.

**Hinglish:** OpenAPI wali REST API ko MCP tools mein badalne, ya MCP tools ko REST endpoints ki tarah expose karne ke liye planned bridge.

Related: [AI engineering portfolio](https://iamreyansh.online/#projects) · [Model Context Protocol documentation](https://modelcontextprotocol.io/) · [OpenAPI specification](https://spec.openapis.org/oas/latest.html)
