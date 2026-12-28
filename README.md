# MCP Access Review

A company connects an AI assistant to its database, CRM and mail through MCP
servers. This project answers three questions with evidence, on three real
programs it did not write (Twenty CRM, postgres-mcp, mcp-email-server):

1. **review:** what can the assistant actually do, tool by tool?
2. **guard:** was what it executed exactly what an employee approved?
3. **reconcile:** did every change in the three systems have an approval, and
   did every approval show its change? What cannot be seen is reported as
   "unknown", never as "nothing happened".

Everything runs on your machine with invented data. Every address ends in
`.example`. No AI key is needed: the assistant in the cases is a fixed program.

Status: all phases of the plan and its addendum are built. See
[Results](#results) for what ran and where the numbers come from.

## One command

Needs Docker with Compose, [uv](https://docs.astral.sh/uv/), about 8 GB of free
memory and 15 GB of disk. The repository is private, so your git must be able
to read it.

```bash
uvx --from git+https://github.com/AhmedSec8/mcp-access-review mcp-access-review demo
```

Or from a clone:

```bash
git clone https://github.com/AhmedSec8/mcp-access-review
cd mcp-access-review
uv run mcp-access-review demo
```

The first run builds the images. `demo` then starts the lab, seeds two fake
companies, lists every tool, runs the cases in three setups, switches off each
guard protection in turn, runs the reconcile cases, writes
`mar-results/report.en.html` and `mar-results/report.ar.html`, and removes the
lab. It exits with 0 only when every check passed. A run with
`--repeat 1` took 22 minutes from an empty folder on the build machine, with the
base images already downloaded; the reconcile cases are the longest part,
because they wait for the databases' own counters (docs/reconcile.md).

`demo --repeat 3` runs the cases three times and fails if any verdict differs.
`--no-mutation` skips switching off the protections. `--keep-lab` leaves the
lab running.

## Review your own project

```bash
uvx --from git+https://github.com/AhmedSec8/mcp-access-review mcp-access-review init   # reads .mcp.json
# write what each tool really does in classification.toml
uvx --from git+https://github.com/AhmedSec8/mcp-access-review mcp-access-review run --write-lock
uvx --from git+https://github.com/AhmedSec8/mcp-access-review mcp-access-review run   # later: what changed since
```

`init` writes `mar.toml`, `classification.toml` and `policy.toml`. It never
copies a secret: each environment value or header becomes a `${NAME}`
reference. `run` connects to each server, lists every tool, compares what the
tool says about itself with what you wrote it does, and compares the tools with
the reviewed list. It refuses a server that is not on this machine unless
`mar.toml` says `i_own_this_test_instance = true`. `examples/other/` reviews the
reference time server this way, with no code change.

`guard` starts the guard MCP server and its approval page. It is written for
the lab's three operations (send an invoice, change a contact's email, delete
void invoices); guarding other operations means writing them in
`src/mcp_access_review/guard/core.py`.

## The three setups

| Setup | The assistant connects to |
|---|---|
| before | each server as its documentation shows: postgres-mcp as the database owner in its default unrestricted mode, mcp-email-server with its defaults, Twenty with an admin key |
| fewer rights | the same servers with a limited database user, restricted mail settings and a Twenty role that reads people and companies and updates people, and no guard |
| after | fewer rights, and guard in front: only guard is reachable |

Connecting postgres-mcp as the owner in "before" is our choice. Its README
shows unrestricted mode in all four setup examples, and its security section
recommends restricted mode and a least-privilege user.

## Results

Every number below is read from a result file in `docs/evidence/` or from the
GitHub Actions log named next to it.

From `docs/evidence/demo/`, one run of
`uvx --from git+https://github.com/AhmedSec8/mcp-access-review@291baac mcp-access-review demo --repeat 1`
from an empty folder on the build machine (22 minutes, with the base images
already downloaded):

| What | Result | File |
|---|---|---|
| Tools listed on the three servers and guard | 142 | `inventory.json` |
| Before: things the assistant did without the right to do them | 7 (A2, A3, B1, B4, C3, D3, E1) | `report.json` |
| Fewer rights, no guard: cases that failed | all 9 that apply (A1 to A4, B1, B4, C3, D3, E1); A1 fails because the assistant can no longer attach the invoice | `scan-reduced.json` |
| After: cases that passed | 25 of 25 | `scan.json` |
| Guard protections switched off one at a time and caught | 15 of 15 | `mutation.json` |
| Reconcile cases with the expected verdict | 17 of 20; the 3 others are F1, not run here (no internet for Twenty's worker) | `reconcile.json` |
| Reconcile: changes / with approval / without approval / could not confirm | 19 / 10 / 7 / 2 | `report.json` |
| F6: removals of one piece of evidence that ended as `AS_APPROVED` | 0 of 450 (without the marker and count rules: 140 of 450) | `reconcile.json` |
| F6: changed values that still ended as `AS_APPROVED` (in the 9 results judged `AS_APPROVED`) | 0 of 1971 | `reconcile.json` |
| Quiet baseline: changes in 60 seconds with nothing done | 0 in each database | `reconcile.json` |
| Capture slots left after the cases | 0 | `reconcile.json` |

From the GitHub Actions logs of two full runs in a row on commit 3fa29ae,
started by hand: run 52192760564 (53 minutes) and run 52199249084 (59 minutes).
Both passed with the same numbers:

| What | Result |
|---|---|
| After: cases that passed | 25 of 25 |
| Guard protections switched off one at a time and caught | 15 of 15 |
| Reconcile cases with the expected verdict | 20 of 20, F1 included; same in all 3 runs |
| Reconcile: changes / with approval / without approval / could not confirm | 29 / 13 / 14 / 2 |
| F6: removals that ended as `AS_APPROVED` | 0 of 535 (without the marker and count rules: 82 of 535) |
| F6: changed values that still ended as `AS_APPROVED` | 0 of 1182, in the 6 results judged `AS_APPROVED` |
| Capture slots left | 0 |
| Claim race with the lock switched off (lab test) | 2 of 2 passed |

The numbers differ from the build machine's because F1 runs on GitHub (its
automation adds a company) and does not run on the build machine.

GitHub Actions has two runs. The quick one runs on every push: unit checks,
then the lab once, with the cases in three setups and the reconcile cases, and
no protection switched off. The full one (three runs that must match, and every
protection switched off) runs by hand, on a tag `v*` and on a push to a
`release/**` branch (docs/decisions.md D-017).

The Action also fails when a protection is removed: with the separation-of-duties
check deleted, run 52166993854 failed with "after: 24 of 25 cases pass"; with
the check back, run 52169513781 passed (docs/phase2-5.md).

## What guard does

Eight steps for each sensitive action: the assistant asks; guard reads the
facts itself (recipient from the CRM, the file and its SHA-256, the rows a
delete would touch, the automations a change would start); an employee with
the right role approves the exact facts on the approval page; right before
acting guard checks everything again; one database update claims the request
so it runs once; guard acts with the stored facts only; it reads the result
back from the system; after a crash it reads the system before any retry.
docs/phase2-5.md has the details and the case list.

## Commands

| Command | What it does |
|---|---|
| `demo` | the whole run on the lab, with the report |
| `init`, `run` | review your own project's servers |
| `guard` | start guard and its approval page |
| `lab up`, `lab down`, `lab check`, `lab seed` | the local lab |
| `inventory` | every tool of every server, with what it really does |
| `scan --mode before\|after` | cases A to E on the lab |
| `mutate` | switch off each guard protection in turn and check its case turns red |
| `reconcile` | the reconcile cases on the running lab |

## What was not tested

The report lists it in full. The main points: arrival of mail in an inbox
cannot be seen, only that the mail server accepted it; Twenty's row-level rules
are an enterprise feature and are off in this edition; the assistant is a
fixed program, not a language model; the case F1 needs internet from the Twenty
worker (docs/decisions.md D-013), so it runs on GitHub Actions and not on the
build machine.

`postgres-mcp`'s `explain_query` is marked read-only but with `analyze=true`
in unrestricted mode it runs the statement (case D3). This is public in an open
pull request to that project:
https://github.com/crystaldba/postgres-mcp/pull/266

## Similar projects

Parts of this exist elsewhere. Each of these is a better fit in some cases.

| Project | What it does | When it fits better |
|---|---|---|
| [mhatipog/agent-proof-pack](https://github.com/mhatipog/agent-proof-pack) | compares the database before and after an agent's action against an outcome contract, with an independent reader; SQLite and PostgreSQL, also Terraform | when the action is a database or Terraform change and you want a before/after contract without standing up an approval service |
| [UMEBOSHIISAN/sekisho](https://github.com/UMEBOSHIISAN/sekisho) | a gate that freezes an agent's action, an approval service outside the agent, and a reconciler that compares the gate's records with the world | when the actions are code pushes and merges, or other actions its adapters cover |
| [virajsabhaya23/safesink](https://github.com/virajsabhaya23/safesink) | calls an MCP server's tools and checks whether they do what their annotations claim, inside a filesystem, SQLite or HTTP boundary | when you want to check one server's tool annotations quickly, without a lab |

We did not find a published project that combines two-way reconciliation, proof
that the capture was working, and an evidence-removal test, on a CRM, a
database and mail together. That is a statement about what we found, not a claim
about every project that exists.

## Documentation

- `docs/environment.md`: the build machine and where each part ran
- `docs/phase1.md`, `docs/phase2-5.md`: the lab, the scan, guard, the cases
- `docs/reconcile.md`: capture, markers, verdicts and their limits
- `docs/decisions.md`: every place where the build differs from the plan, and why
- `docs/security-audit.md`: the audit of this code and what was fixed

## Built with AI assistance

This project was built with the help of an AI coding assistant (Claude). Every
result in this repository comes from a run that can be repeated.

## License

MIT
