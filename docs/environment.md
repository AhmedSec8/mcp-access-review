# Environment (Phase 0)

Checked on 2026-12-27 by running `bash scripts/env-check.sh` and the commands
listed below on the build machine (a Linux cloud container). Every value
here was measured; nothing is estimated.

## Build machine

| Item | Measured | Plan needs |
|---|---|---|
| OS | Ubuntu 24.04.5 LTS, x86_64, kernel 6.18 | — |
| CPU | 4 cores | — |
| Memory | 15 GiB total | 8 GiB |
| Free disk on `/` | 57 GiB | 10 GiB |
| Docker engine | 29.10.2 (daemon started manually with `dockerd`; it was installed but not running) | yes |
| Docker Compose | v5.8.1 | yes |
| `uv` | 0.11.32 | yes |
| Python | 3.12 available (`/usr/bin/python3.12`) | 3.12 |
| `psql` client | present | optional |

Result of `scripts/env-check.sh`: `full local stack can run here`.

## Network reachability from the build machine

| Source | Result |
|---|---|
| Docker Hub (`docker.io`) | works: pulled `postgres:17`, `redis:7`, `axllent/mailpit:v1.29`, `greenmail/standalone:2.1.5`, `python:3.12-slim` and the pinned Twenty image |
| PyPI | works: `postgres-mcp` 0.4.0, `mcp-email-server` 1.23.0 and `mcp` 2.4.1 all exist and install |
| GitHub Container Registry blobs (`ghcr.io`) | blocked by the build machine's proxy (HTTP 403). So `uv` is installed from PyPI inside images, not copied from `ghcr.io/astral-sh/uv` |

## Where each part runs

| Part | Where | Notes |
|---|---|---|
| Twenty CRM (server, worker, its Postgres and Redis) | local `docker compose` on the build machine | image pinned by digest |
| Business Postgres (fake customers and invoices) and guard state | local `docker compose` | one Postgres 17 container, separate databases and roles |
| Mail capture (Mailpit) and the IMAP mailbox | local `docker compose` | see Phase 1 notes on why an IMAP server is added |
| MCP servers (`postgres-mcp`, `mcp-email-server`, Twenty's built-in `/mcp`) | local `docker compose` | each Python server in its own image and virtualenv |
| `review` and `guard` (this project's code) | build machine, Python 3.12 with `uv` | |
| CI | GitHub Actions | runs the same compose stack on every change: unit checks, then `demo --repeat 3` with `MAR_REQUIRE_ALL=1` |

## Known limits of the build machine

- The project folder used for persistence does not keep the executable bit and
  does not allow running files directly from it. Scripts are therefore run as
  `bash scripts/<name>.sh`, and the executable bit is recorded in Git with
  `git update-index --chmod=+x`.
- The GitHub repository `AhmedSec8/mcp-access-review` became reachable once it
  was created and made private; every phase was pushed there after it passed.
- The internet goes through a proxy that re-signs TLS. Image builds get its
  certificate as a build secret (`compose.proxy.yaml`, used only when
  `EXTRA_CA_FILE` is set). Twenty's containers get it to read while the lab
  runs, so that its workflow code can download its npm package. Up to version
  0.1.2 they did not, and case F1 was reported as not run on such a machine
  (D-013).
- GitHub Actions artifacts cannot be downloaded from this machine (their
  storage host is blocked), so CI numbers are read from the job logs.
