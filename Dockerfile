FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /build
COPY pyproject.toml README.md LICENSE ./
COPY mcp_api_bridge/ mcp_api_bridge/
RUN python -m pip install --no-cache-dir . && python -m pip check \
    && rm -rf /build/* \
    && mkdir /work && chown 10001:10001 /work

WORKDIR /work
USER 10001:10001
ENTRYPOINT ["mcp-api-bridge"]
CMD ["--help"]
