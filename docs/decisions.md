# Decisions

Each entry: what was decided, why, and what was tested.

## D-001 Two Twenty workspaces for the two companies (Phase 1)

The plan offered two workspaces or a `guard` policy. Twenty's own row-level
rules were also tried. Two workspaces is the only way where the CRM itself
keeps the companies apart, and it was tested: cross-workspace reads, updates
and deletes all got 404, and MCP `find_records` returned 0 records. Cost: the
lab sets `IS_MULTIWORKSPACE_ENABLED=true`, and a neutral operator account
(`operator@lab.example`) creates both workspaces. `guard` still checks the
company of every request, because the business database holds both companies
in one schema. Details: `docs/phase1.md`.

## D-002 GreenMail for IMAP next to Mailpit (Phase 1)

`mcp-email-server` needs an IMAP account to start, and Mailpit has no IMAP.
GreenMail 2.1.5 provides the mailbox. Mailpit stays the place where sent
messages are read, as the plan says.

## D-003 MCP servers built from hash-locked requirements (Phase 1)

`postgres-mcp` needs `mcp<2.0` and this project needs `mcp==2.4.1`, so they
cannot share an environment (`uv` refused the combination). Each server gets
its own image and virtualenv, installed at build time from a lock file with
hashes, so nothing is downloaded when a server starts.

## D-004 uv installed from PyPI in images (Phase 1)

The build machine's proxy blocks `ghcr.io` blobs, so the official uv image
could not be pulled. Images install `uv==0.11.32` from PyPI instead. An
optional build secret (`deploy/compose.proxy.yaml`) adds a proxy CA for
machines behind a TLS-re-signing proxy; nothing of it stays in the image, and
CI does not use it.
