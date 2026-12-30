# Where each part runs, and what it needs

`mcp-access-review run` needs Python 3.12 or newer and whatever starts your
servers (`npx`, `uvx`, Docker). The rest of this page is about the lab.

| Part | Where |
|---|---|
| Twenty CRM (server, worker, its Postgres and Redis) | `docker compose`, image pinned by digest |
| Business Postgres (fake customers and invoices) and guard's state | `docker compose`, one Postgres 17 container, separate databases and roles |
| Mail capture (Mailpit) and the IMAP mailbox | `docker compose`; phase1.md says why an IMAP server is there too |
| MCP servers (`postgres-mcp`, `mcp-email-server`, Twenty's built-in `/mcp`) | `docker compose`, each Python server in its own image and virtualenv |
| `guard` and its approval page | `docker compose`, two guards and one page |
| `review`, `scan`, `reconcile` | your machine, Python with `uv` |
| CI | GitHub Actions: unit checks, `run` on eight published servers, then one run of the lab's cases on every push. By hand: the full run, `demo --repeat 3`, with every protection switched off in turn. A release needs a full run on the same code. |

About 8 GB of free memory and 15 GB of disk. `lab down` removes containers,
data and built images; `lab down --images` also the downloaded ones, about 3 GB.

## Behind a proxy that re-signs TLS

Set `EXTRA_CA_FILE` to a file with the proxy's whole certificate chain, the root
included; with only the proxy's own certificate the check still fails. Image
builds get it as a build secret and Twenty's containers get it to read while
the lab runs, so that its workflow code can download its npm package
(`compose.proxy.yaml`). TLS is checked in every setup.

`run` starts your own servers with only the variables that `mar.toml` names. To
pass on the proxy and certificate settings of the machine, set `pass_env` under
`[project]`; the file `init` writes has the line ready.
