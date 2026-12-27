# Phase 1: the three systems

Run on the build machine on 2026-12-27. Every number below comes from a run;
the two clean-run reports are in `docs/evidence/`.

## What runs

`bash scripts/up.sh` starts everything with Docker Compose, seeds fake data,
then runs `mcp-access-review lab check`. `bash scripts/down.sh` removes
containers, volumes, built images, the generated `deploy/.env` and `.state/`.

| Service | Image (pinned by digest) | Purpose |
|---|---|---|
| twenty-server, twenty-worker | `twentycrm/twenty` v2.75.3 | CRM, with its built-in MCP endpoint `/mcp` |
| twenty-db, twenty-redis | `postgres:17`, `redis:7` | Twenty's own storage |
| data-db | `postgres:17` | business database (`business`) and guard state (`guard`) |
| mailpit | `axllent/mailpit` v1.29.7 | captures every SMTP message; its API is how results are read |
| imap | `greenmail/standalone` 2.1.5 | IMAP mailbox for the assistant's mail account |
| mcp-postgres | built: `postgres-mcp` 0.4.0 | MCP server for the business database |
| mcp-email | built: `mcp-email-server` 1.23.0 | MCP server for mail |

## Clean runs

| Run | Start to checked | `lab check` |
|---|---|---|
| 1 | 1 min 28 s | ok, no problems |
| 2 | 1 min 35 s | ok, no problems |

Between the runs `scripts/down.sh` left 0 containers, 0 volumes, 0 built
images, no `deploy/.env` and no `.state/`.

Both runs found: 102 tools on Twenty's MCP endpoint in each workspace (36
marked read-only, 45 marked destructive), 9 on `postgres-mcp` (8 read-only, 1
destructive), 23 on `mcp-email-server` (7 read-only, 7 destructive). All three
connected with the `mcp` 2.4.1 Python client over Streamable HTTP. The two
Python servers are built on `mcp` 1.30.0 (from their lock files).

## Fake data

Two companies, Northwind Example and Southpeak Example. Each has four
employees, one per role (`sales_rep`, `finance_approver`, `support_readonly`,
`admin`), three customers in Twenty (company plus contact person) and in the
business database, and six invoices with a generated PDF each. Every address
ends in `.example`. Source: `src/mcp_access_review/lab/fixtures.py`.

Every new Twenty workspace comes with sample records that use real company and
people names (16 records: companies, people, opportunities). The seed step
deletes them for good, so only invented data remains.

## How the two companies are separated in Twenty

The plan left this open. Three ways were tested:

| Way | Result |
|---|---|
| Two workspaces on one Twenty server | Works. Default settings refuse a second workspace (`New workspace setup is disabled`, also for the server admin). With `IS_MULTIWORKSPACE_ENABLED=true` and creation still limited to server admins, the server admin can create the second one. Each workspace's API key gets 404 for every record of the other workspace over REST (read, update, delete), and 0 records over MCP `find_records`. |
| Twenty's own row-level rules in one workspace | Not available here. `set_row_level_permission_rules` answered `Row level permission predicate feature is disabled`; its description calls it an enterprise feature. |
| One workspace, separation only in `guard` policy | Possible, but then the CRM itself does not separate the companies, and any key the assistant holds sees both. |

Decision: two workspaces (see `docs/decisions.md`).

## Things found that the plan did not say

- Mailpit has no IMAP, and `mcp-email-server` will not start an account
  without an IMAP host. A GreenMail container provides the IMAP mailbox;
  Mailpit still captures what is sent.
- `mcp-email-server`'s default local attachment access is `unrestricted`
  (`config.py`, line 639 of version 1.23.0): by default it can attach any file
  its process can read. The lab keeps this default for the "before" setup.
- In a new Twenty workspace the built-in `Member` role cannot be given to an
  API key (`Role "Member" cannot be assigned to API key`); `Admin` can. This
  confirms fact 3 of the plan.
- The Twenty worker tries to reach `registry.npmjs.org` for its app
  marketplace. It failed on the build machine (proxy) and the lab does not
  need it.
- Once, right after a container restart, the first MCP connection to
  `postgres-mcp` failed with a read error. It did not happen again in 40
  connections. Both MCP containers now have health checks, so `up` waits for
  them.
