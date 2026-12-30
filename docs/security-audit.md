# Security audit of the code (Phase 7)

Method: commit `a0a6a58` was split into six units (45 files). Every unit was
read in full, then every finding had a second check, then one pass went across
the units.

Not run: the lifecycle pass, the entry-point pass, the variant search, the
history review, the dependency checks, and round 2 of the cross-unit pass.

## Result and what was done

15 findings after the second check: 0 critical, 0 high, 4 medium, 11 low; one
more was refuted (login lockout race: the login handler runs on one event loop
in one process) and one was judged not a security defect (the D1 probe name
list). All were still changed where cheap.

| # | Finding | Severity | Status |
|---|---|---|---|
| 1 | Recovery after a crash retried the action without the step-5 recheck | medium | fixed: `_reconcile` rechecks before any retry |
| 2 | Delete read-back built SQL from stored invoice ids without the format check | medium (conditional) | fixed: ids are checked when pinned and again in the read-back |
| 3 | Inactive employees could sign in to the approval page and open request details | medium | fixed: login, detail and decide require an active employee |
| 4 | Invoice `file_name` from the database was joined to the folder without a containment check | medium (conditional) | fixed: the file must resolve inside the tenant's own invoice folder |
| 5 | `reject` lacked the active, role and separation checks of `approve` | low | fixed: same checks as `approve` |
| 6 | `get_request` returned facts without the role read check | low | fixed: requester, or a role that may read that data |
| 7 | Login timing told known, unknown and locked emails apart | low | fixed: one scrypt run on every branch |
| 8 | Anyone can lock an approver out with five wrong passwords | low | accepted, see D-011 |
| 9 | Server-supplied text printed to the terminal with control characters | low | fixed: escaped before printing |
| 10 | `MAR_HOME` permissions were assumed, not enforced | low | fixed: owner check and mode 0700 |
| 11 | `tools/list` paging had no limit | low | fixed: page, tool and repeated-cursor limits |
| 12 | CI installed the fourth MCP server without hashes | low | fixed at the time with a hash-locked list; that example is replaced by `examples/published-servers`, with fixed versions |
| 13 | The execution lease was never renewed | low (conditional) | fixed: 5-minute lease, renewed right before acting; a guard that lost the request stops |
| 14 | A tool name listed twice collapsed in the lock file | low | fixed: a duplicate name never matches a reviewed fingerprint (also in guard) |
| 15 | Mailpit API has no login, and guard trusts its read | low (unresolved) | lab only: Mailpit stands in for a mail server; see D-011 |
| - | GitHub Actions pinned by tag | primitive | fixed: pinned by commit SHA |

After the fixes the full demo ran again: after 25 of 25, protections switched
off and caught 15 of 15, exit code 0.

The full report and the baseline file are kept outside the repository, because
they list defects.

## Second pass, for 0.2 (30 December 2026)

A user's test of 0.1.3 gave a list of gaps. Each was repeated on the code
before anything was changed, and the same areas were then checked further.

| Finding | Severity | Status |
|---|---|---|
| The approval page refused every sign-in from a real browser | high, for use | fixed, tested in Chrome (D-022) |
| `init` copied secrets out of arguments and addresses into `mar.toml` | medium | fixed: ten places a secret stands in are tested |
| A change of a tool's own hints or of the server's instructions was not noticed | medium | fixed (D-020) |
| `run` did not look at text for the model, invisible characters or equal tool names | medium | added |
| Wrong passwords that arrive together passed the limit in `Store.check_login` | low, not reachable with one process | fixed (D-021) |
| Waiting requests never expired and had no limit | low | fixed (D-021) |
| Refused calls and reads were not in the audit log | low | fixed |
| The approval page showed any text given in `?error=` | low | fixed: the text comes from guard only |
| One remote server stopped the review of all | usability | fixed (D-019) |
| `${name}` with small letters was not filled in | usability | fixed |

Not changed, on purpose: guard opens a new MCP session for every call and
compares the tool's fingerprint first. Sixty requests at the same moment took
13.5 seconds in the median in that user's test, most of it in postgres-mcp. It
is made for actions a person approves.
