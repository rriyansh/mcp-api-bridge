# mcp-api-bridge

**Bidirectional OpenAPI $\leftrightarrow$ MCP runtime proxy and standalone Python code generator.**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Pydantic v2](https://img.shields.io/badge/Pydantic-v2-E92063?style=for-the-badge&logo=pydantic&logoColor=white)](https://docs.pydantic.dev/)
[![OpenAPI 3.x](https://img.shields.io/badge/OpenAPI-3.x-6BA539?style=for-the-badge&logo=openapiinitiative&logoColor=white)](https://www.openapis.org/)
[![JSON Schema](https://img.shields.io/badge/JSON_Schema-Draft_2020--12-100E12?style=for-the-badge&logo=json&logoColor=white)](https://json-schema.org/)
[![MCP stdio](https://img.shields.io/badge/MCP-stdio_Transport-8AB4F8?style=for-the-badge&logo=gnubash&logoColor=100E12)](https://modelcontextprotocol.io/)

`mcp-api-bridge` compiles OpenAPI 3.x specifications and local `stdio` Model Context Protocol (MCP) servers into a single **Canonical Intermediate Representation (`BridgeIR`)**. From that IR, you can either run a live protocol bridge or emit self-contained, runnable `.py` servers with zero framework lock-in.

![mcp-api-bridge Architecture & CLI Preview](./docs/preview.png)

---

## Core Architecture & Workflow

Most API-to-MCP wrappers blindly map every REST endpoint 1:1 into LLM tool schemas—causing context bloat, broken `$ref` loops, and credential leakage—while naive MCP-to-API proxies spawn a new `stdio` subprocess on every HTTP request.

`mcp-api-bridge` solves both directions through a shared IR layer:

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
