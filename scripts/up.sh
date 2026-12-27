#!/usr/bin/env bash
# Start the whole local lab with one command: build, seed fake data, check.
# Behind a TLS-re-signing proxy, set EXTRA_CA_FILE to its CA bundle first.
set -euo pipefail
cd "$(dirname "$0")/.."
uv run --frozen mcp-access-review lab up
