#!/usr/bin/env bash
# Remove the whole local lab: containers, volumes, built images, generated secrets.
set -euo pipefail
cd "$(dirname "$0")/.."
uv run --frozen mcp-access-review lab down
