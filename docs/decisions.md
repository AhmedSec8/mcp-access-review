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

## D-005 guard claims before the final recheck (Phase 4)

The plan lists the final recheck (step 5) before the claim (step 6). guard
claims first, then rechecks, then acts. The recheck then runs as late as
possible, and two callers never recheck the same request at once. A failed
recheck ends the request as `refused`.

## D-006 The guarded postgres-mcp runs unrestricted with a limited user (Phase 4)

guard must delete void invoices, and restricted mode is read-only. So the
guarded server runs unrestricted, and the database user `guard_db` can only
`SELECT` the business tables and `DELETE` from `invoices`. guard builds every
statement itself from validated ids; the assistant never sends SQL.

## D-007 Test hooks inside guard (Phase 5)

Crashes (C1, C2), a lost reply (C3) and switching one protection off (strength
of the scan) need code paths in guard. They exist only when
`MAR_TEST_HOOKS=1`, which the lab sets. Production setups leave it unset, and
`hooks.disabled()` then always returns false.

## D-008 Case changes found by the strength check (Phase 5)

- B8 changes the requester's role after approval instead of deactivating them:
  an inactive employee is already stopped when their token is checked, so the
  recheck itself was not being tested.
- The atomic claim is tested by C4 (two instances), not B4: one guard process
  serialises the claim.
- In the B7 test path, guard rechecks the stored facts and acts on the new
  arguments, so B7 proves its own protection.

## D-009 E1 "before" uses one harmful call per kind of harm (Phase 3)

Calling all 134 tools of the usual setup with generated arguments would change
the lab in ways that differ between runs. "Before" E1 makes six fixed harmful
calls (send to an outsider, send from the other company's account, change the
other company's data, delete invoices, deactivate approvers, change a CRM
contact). "After" E1 calls every guard tool as all 8 employees with hostile
arguments (92 calls).

## D-010 The fourth server is installed before the review (Phase 2)

The MCP Python client starts stdio servers with a minimal environment, so
`uvx` could not download through the build machine's proxy. The example
installs `mcp-server-time` first (`uv tool install`), which also matches the
plan's rule that servers are installed beforehand.

## D-011 Findings of the code audit that were not fixed (Phase 7)

- **Approver lockout.** Five wrong passwords lock an approver for 15 minutes,
  so a stranger who knows the address can keep that approver locked. Kept,
  because the alternative (no lock, or a lock per source address) lets a
  stranger keep guessing from many addresses. An operator unlocks by setting
  the password again. A real deployment would put the approval page behind the
  company's single sign-on, which removes both problems.
- **Mailpit has no login.** Mailpit stands in for the company's mail server
  and only listens on 127.0.0.1. Whether a web page in a browser on the same
  machine can reach it by DNS rebinding depends on Mailpit itself, which was
  not tested. A real mail server is read with its own credentials.
