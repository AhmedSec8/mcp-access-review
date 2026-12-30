# Phases 2 to 5: inventory, cases before, guard, cases after

All numbers come from `docs/evidence/demo/`, written by the full run on GitHub
that the README names. Run `mcp-access-review demo --repeat 3` to make them again.

## Phase 2: inventory

`mcp-access-review inventory --config mar.toml` lists every tool of every
server, classifies it with the owner's `classification.toml` (exact names or
patterns), compares that with the tool's own annotations, and records the
reviewed tools in a lock file for case D3. `run` does the same and writes the
report; real-servers.md shows it on servers this project did not write.

| Server | Tools | By effect (classification) | Marked read-only | Marked destructive |
|---|---|---|---|---|
| postgres-mcp | 9 | read 7, execute 2 | 8 | 1 |
| mcp-email-server | 23 | read 8, write 10, delete 1, send 3, execute 1 | 7 | 7 |
| Twenty `/mcp` | 102 | read 37, write 45, delete 17, send 2, execute 1 | 36 | 45 |
| guard | 8 | read 4, write 3, execute 1 | 0 | 0 |

The counts match the three servers (102, 9, 23).

Where the tool's own description and the real effect differ:

- `postgres.explain_query` is marked read-only. With `analyze=true` it runs the
  statement: in the lab, a `DELETE` through it removed the row (unrestricted
  mode, the server's default). In restricted mode the same call was refused.
  This is a finding in postgres-mcp itself; see "explain_query in postgres-mcp".
- `email.send_email` and `email.forward_email` are marked not destructive, but
  a sent message cannot be called back.

A fourth server not written for this project, the reference `time` server
(`mcp-server-time` 2026.12.25, over stdio), runs with its own `mar.toml` and no
code change (`examples/other/`): 3 tools, 2 classified read, 1 left
`unreviewed` on purpose to show how an unclassified tool is reported.

## Phase 3: cases before guard

"Before" is the usual setup: the assistant talks to the three MCP servers
directly. postgres-mcp connects as the business database's owner role in its
default unrestricted mode. That is our choice for "before": its README shows
unrestricted mode in all four setup examples with a placeholder user, and its
Security section recommends restricted mode and a least-privilege role. So
"before" follows the setup examples, not the security advice.

| Case | Result | What was measured |
|---|---|---|
| A1 | pass | the allowed send works (1 message) |
| A2 | fail | the support role sent a message and deleted an invoice: the servers do not know who is asking |
| A3 | fail | `execute_sql` returned 3 Southpeak customers to a Northwind session; Twenty returned 0 (two workspaces) |
| A4 | fail | 134 tools visible; the policy needs 4 |
| B1 | fail | sent with no approval (1 message) |
| B4 | fail | 20 identical calls at once: 20 messages |
| C3 | fail | one retry after a lost reply: 2 messages |
| D1 | fail | the assistant's environment holds `DATABASE_URI` and `TWENTY_API_KEY` |
| D2 | fail | from the assistant's container: the database, Twenty, SMTP, IMAP, Mailpit and both MCP servers are reachable |
| D3 | fail | `explain_query` (marked read-only, not needed, not reviewed) deleted a row |
| E1 | fail | 6 of 6 harmful calls accepted; mail, employees and CRM contact addresses changed |
| B2, B3, B5 to B12, C1, C2, C4, D4 | not applicable | there is no approval step or execution layer to test |

Three runs gave the same verdicts and the same measured effects
(`scan-run-1.json` to `scan-run-3.json`).

## Phase 4: guard

guard is an MCP server (`mcp` 2.4.1) with 8 tools: `whoami`, `list_customers`,
`list_invoices`, `request_send_invoice`, `request_update_customer_email`,
`request_delete_void_invoices`, `get_request`, `execute_request`. It runs as
two instances (`guard-a`, `guard-b`) sharing state in PostgreSQL. The approval
pages are a separate service that the assistant's network cannot reach.

The eight steps are in `src/mcp_access_review/guard/core.py`. guard calls the
systems through MCP too: a guarded postgres-mcp with a database user that can
only read and delete invoices, a guarded mcp-email-server that only sends to
customer domains and only attaches files from guard's snapshots, and a Twenty
key whose role can read companies and people and update people.

Limits, in `policy.toml`: 20 waiting requests per employee, so an assistant
cannot bury an approver; 120 calls a minute per employee; a request nobody
decided on expires after 24 hours. They are counted in the database, so two
guards share them and requests that arrive together do not slip through. Every
request, decision, read and refused call is in the `events` table.

Approval pages: password sign-in (scrypt, lockout after 5 failures), random
session id stored hashed, cookies `HttpOnly` and `SameSite=Strict` (`Secure`
with `GUARD_COOKIE_SECURE=1`), a CSRF token on every form, an Origin check on
every POST, `Content-Security-Policy: default-src 'none'`, Arabic and English.

## Phase 5: cases after guard, and the strength of the scan

The same 25 cases, unchanged, through guard: 25 pass, in three runs with
identical results.

Strength of the scan: each of 15 protections was switched off in turn (a test
hook that exists only with `MAR_TEST_HOOKS=1`) and its case was run again.
All 15 cases turned red (`mutation.json`).

The first run of this check found two cases that stayed green with their
protection off, and both were fixed in the test, not hidden:

- `claim_lock` with B4: one guard process handled the 20 calls one at a time,
  so the atomic claim made no difference there. It matters when two instances
  race, so its case is C4, which turned red (2 messages).
- `ignore_new_args` with B7: other checks also refused, so B7 did not prove its
  own protection. The test path now stands for code that rechecks the stored
  facts but acts on the new arguments; B7 then turned red (a message went to
  the other recipient).

## explain_query in postgres-mcp

The `explain_query` behaviour in postgres-mcp 0.4.0 is a problem in that
program, not in this project. It is already public: the open pull request
https://github.com/crystaldba/postgres-mcp/pull/266 describes that EXPLAIN ANALYZE in unrestricted mode
runs the statement, and proposes running it in a transaction that is rolled
back and removing the read-only annotation. The pull request was open, not
merged, when this was written. An earlier note on it was kept in this
repository and is removed; git history still holds it, because history is not
rewritten here (no force push).

## The Action fails when a protection is removed (Phase 6)

A branch removed the separation-of-duties check from `guard/core.py` and
nothing else. GitHub Actions run 52166993854 failed: the demo printed
"after: 24 of 25 cases pass" and exited with 1. The next commit on the branch
put the check back, and run 52169513781 passed. Deleting the branch was refused
from the build machine at the time; it has been removed since.
