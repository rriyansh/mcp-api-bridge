# Contributing to MCP API Bridge

Use Python 3.11 or newer. From a clean checkout:

```sh
python -m venv .venv
# PowerShell: .venv\Scripts\Activate.ps1
. .venv/bin/activate
python -m pip install -e .
python -m unittest discover -s tests -v
python -m pip check
python -m compileall -q mcp_api_bridge tests
```

## Changes and review

- Open an issue with the observed behavior, expected behavior, and minimum
  synthetic API specification needed to reproduce it. Do not post secrets,
  internal endpoint addresses, real customer data, or private API documents.
- Work on a focused branch. Add a regression test for a bug and at least one
  useful failure-path test for new behavior. Prefer local fixtures and no live
  provider accounts in automated tests.
- Keep parsing deterministic and independent of model providers or a remote
  service. Document which constructs are unsupported instead of silently
  assigning them different behavior.
- Open a pull request with the public behavior change, exact verification
  commands, and any limits or compatibility implications. Keep packaging
  launcher output off MCP stdio; diagnostic messages belong on stderr.

Use GitHub's private vulnerability reporting if enabled. Do not share
potentially sensitive details in a public issue.
