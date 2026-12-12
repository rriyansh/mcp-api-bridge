#!/usr/bin/env node
"use strict";

const { spawnSync } = require("node:child_process");
const { resolve } = require("node:path");
const { constants } = require("node:os");

const project = resolve(__dirname, "..");
const run = spawnSync(
  "uvx",
  [
    "--no-python-downloads", "--python", ">=3.11",
    "--from", project, "mcp-api-bridge", ...process.argv.slice(2),
  ],
  { stdio: "inherit", shell: false },
);

if (run.error) {
  if (run.error.code === "ENOENT") {
    console.error("mcp-api-bridge: uvx is required. Install uv from https://docs.astral.sh/uv/getting-started/installation/ and retry.");
    process.exitCode = 127;
  } else {
    console.error(`mcp-api-bridge: could not start uvx (${run.error.code ?? "unknown error"})`);
    process.exitCode = 1;
  }
} else {
  process.exitCode = run.status ?? (128 + (constants.signals[run.signal] ?? 0));
}
