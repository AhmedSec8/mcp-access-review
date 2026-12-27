#!/usr/bin/env bash
# Remove the whole local lab: containers, volumes, built images, secrets, state.
# Usage: bash scripts/down.sh
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
envfile="$root/deploy/.env"
args=(-f "$root/deploy/compose.yaml")
[ -f "$envfile" ] && args+=(--env-file "$envfile")
docker compose "${args[@]}" down --volumes --remove-orphans --rmi local
rm -f "$envfile"
rm -rf "$root/.state"
echo "lab removed"
