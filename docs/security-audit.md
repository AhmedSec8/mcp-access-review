# Security audit of the code (Phase 7)

Method: the Cloudflare `security-audit` skill, unit review mode, on commit
`20ef4db`. Six units (45 files) were reviewed by six read-only reviewer agents,
then every finding had a second check by separate agents, then one cross-unit
pass. The skill's own scripts planned the units, merged the replies and wrote
the report. Model: claude-opus-5-5 at high effort.

What did not run, and why:

- The skill's isolated reviewer launcher (`run-agents.cjs --harness claude`)
  failed its self-test: the nested CLI is not signed in inside this container.
  The reviewers ran as native subagents instead. Their read-only limit was set
  by the prompt, not by the tool list. Three reviewers report one no-op shell
  command each (`echo`/`true`) that read and changed nothing.
- Not run: the lifecycle pass, the entry-point pass, the variant search, the
  history lens, the dependency checks, and round 2 of the cross-unit pass. The
  skill's report lists these as gaps.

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
| 12 | CI installed the fourth MCP server without hashes | low | fixed: hash-locked list in `examples/other/requirements.lock.txt` |
| 13 | The execution lease was never renewed | low (conditional) | fixed: 5-minute lease, renewed right before acting; a guard that lost the request stops |
| 14 | A tool name listed twice collapsed in the lock file | low | fixed: a duplicate name never matches a reviewed fingerprint (also in guard) |
| 15 | Mailpit API has no login, and guard trusts its read | low (unresolved) | lab only: Mailpit stands in for a mail server; see D-011 |
| - | GitHub Actions pinned by tag | primitive | fixed: pinned by commit SHA |

After the fixes the full demo ran again: after 25 of 25, protections switched
off and caught 15 of 15, exit code 0.

The skill's full report and the baseline file are kept outside the repository,
as the skill advises, because they list defects.
