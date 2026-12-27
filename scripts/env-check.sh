#!/usr/bin/env bash
# Phase 0: report what this machine can run. Read-only; changes nothing.
set -u
need_mem_gb=8
need_disk_gb=10

echo "== docker"
if docker info >/dev/null 2>&1; then
  docker version --format 'engine {{.Server.Version}}'
  docker compose version
else
  echo "docker engine: NOT reachable"
fi

echo "== memory"
mem_kb=$(awk '/MemTotal/ {print $2}' /proc/meminfo)
mem_gb=$((mem_kb / 1024 / 1024))
echo "total ${mem_gb} GiB (need ${need_mem_gb})"

echo "== disk (free on /)"
disk_gb=$(df -BG --output=avail / | tail -1 | tr -dc '0-9')
echo "free ${disk_gb} GiB (need ${need_disk_gb})"

echo "== cpu"
nproc

echo "== tools"
for t in uv python3.12 git psql; do printf '%-10s ' "$t"; command -v "$t" || echo missing; done

ok=1
docker info >/dev/null 2>&1 || ok=0
[ "$mem_gb" -ge "$need_mem_gb" ] || ok=0
[ "$disk_gb" -ge "$need_disk_gb" ] || ok=0
if [ "$ok" = 1 ]; then echo "RESULT: full local stack can run here"; else echo "RESULT: run the full stack in GitHub Actions"; fi
