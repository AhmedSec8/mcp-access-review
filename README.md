# mcp-access-review

[![review](https://github.com/AhmedSec8/mcp-access-review/actions/workflows/review.yml/badge.svg)](https://github.com/AhmedSec8/mcp-access-review/actions/workflows/review.yml) [العربية](README.ar.md)

**An AI assistant works in your database, CRM and mail. Did it do only what an employee approved?**

The usual check asks whether the approved change arrived. This project also asks what else happened. It reads every change in the three systems and matches it with the approvals in both directions, like a bank statement with the accounts book. What it cannot see it reports as unknown, never as "nothing happened".

One approved change shows why. An employee approves a new email address for a customer's contact. The tool reports no error and the address is the right one. The CRM's own automation has also added a company, which nobody approved. The approval page names that automation before anybody presses Approve:

![The approval page: a new email address for Cedar Clinic, and the automation this change also starts](docs/images/approval-en.png)

It runs on three real programs that this project did not write: [Twenty](https://github.com/twentyhq/twenty) (CRM), [postgres-mcp](https://github.com/crystaldba/postgres-mcp) and [mcp-email-server](https://github.com/ai-zerolab/mcp-email-server). All data is invented and every address ends in `.example`.

## What it does

| Part | Question | Works on |
|---|---|---|
| `review` | What can the assistant really do, tool by tool, and does each tool say so? | your own MCP servers, and the lab |
| `guard` | Was the approved action the one that ran, once? | the lab's three operations |
| `reconcile` | Does every change have an approval, and every approval its change? | the lab's three systems |

## Try it

You need Docker with Compose, [uv](https://docs.astral.sh/uv/), about 8 GB of free memory and 15 GB of disk. No AI key is needed: the assistant is a fixed program, so every run asks for the same things.

```sh
uvx --from git+https://github.com/AhmedSec8/mcp-access-review mcp-access-review demo
```

It starts the lab, runs every case, writes `mar-results/report.en.html` and `mar-results/report.ar.html`, and removes the lab. The first run builds the images. Allow half an hour: most of it is waiting for the databases to publish their own row counters, which are compared with what was captured. `--no-mutation` is shorter, `--keep-lab` leaves the lab running.

## Results

From the full run on GitHub, [52275495104](https://github.com/AhmedSec8/mcp-access-review/actions/runs/52275495104), on commit `eb282b0`: three runs that had to give the same verdicts. The files are in [`docs/evidence/demo`](docs/evidence/demo), with the report in [English](docs/evidence/demo/report.en.html) and [Arabic](docs/evidence/demo/report.ar.html).

| | |
|---|---|
| The usual setup: things the assistant did without the right to | 7 |
| The same cases with fewer rights and no guard | all 9 that apply still failed; one of them (A1) because permitted work stopped too |
| Behind guard | 25 of 25 passed |
| Each guard protection switched off in turn | 15 of 15 noticed by the tests |
| Reconcile cases with the expected verdict | 22 of 22 |
| Changes in those cases: all / approved / not approved / could not confirm | 37 / 14 / 21 / 2 |
| One piece of evidence removed at a time | 0 of 583 still said "as approved" |
| The same without the two rules that prove the capture worked | 82 of 583 |
| One value in the evidence changed at a time | 0 of 1206 still said "as approved" |
| 60 seconds with nothing done | 0 changes in both databases |

"The usual setup" connects postgres-mcp as the database owner in its default unrestricted mode. That is our choice: its README shows this mode in its setup examples, and its security section recommends a restricted one.

`explain_query` in postgres-mcp is marked read-only, but in unrestricted mode with `analyze=true` it runs the statement (case D3). This is already public in [an open pull request](https://github.com/crystaldba/postgres-mcp/pull/266) there.

## How reconcile decides

- **Every change is one event.** PostgreSQL's change stream shows rows with their values before and after, including a row added and removed at once, which a comparison of before and after cannot show. An approval covers one event, and only the approved columns.
- **Structure and rights count too.** A new trigger, a table opened to everyone or a copy in another schema is a change without approval.
- **The whole message is compared:** sender, recipients, Reply-To, subject, plain text, HTML part and attachments.
- **The capture has to prove that it worked.** A random marker goes in before and after each case, and the databases' own counters must agree. If not, the verdict is unknown.

Details, cases and limits: [docs/reconcile.md](docs/reconcile.md).

## How guard works

The assistant can only ask. Guard reads the facts itself (the recipient from the CRM, the file and its SHA-256, the rows a delete would touch), an employee with the right role approves exactly those facts, and guard checks them again right before acting. One database update claims the request, so it runs once. Afterwards guard reads the result back, and after a crash it reads the system before any second try. Details: [docs/phase2-5.md](docs/phase2-5.md).

## Review your own MCP servers

```sh
uvx --from git+https://github.com/AhmedSec8/mcp-access-review mcp-access-review init   # reads .mcp.json
# write in classification.toml what each tool really does
uvx --from git+https://github.com/AhmedSec8/mcp-access-review mcp-access-review run --write-lock
uvx --from git+https://github.com/AhmedSec8/mcp-access-review mcp-access-review run   # later: what changed since
```

`init` never copies a secret; it writes `${NAME}` in its place. `run` lists the tools, compares what each one says about itself with what you wrote, and shows tools that are new or changed. It ends with 0 if nothing is open, 1 if a tool is new, changed or not reviewed, and 2 if a server could not be read, so it can run in CI. It refuses a server on another machine unless `mar.toml` says `i_own_this_test_instance = true`. [`examples/other`](examples/other) reviews another server this way.

## What it does not do

- `guard` and `reconcile` are written for the lab's operations and systems. For another company they need its operations written in `guard/core.py`, and the right to read its databases' change streams. There is no ready command for that.
- It shows that the mail server accepted a message, not that it arrived.
- No language model was run. Twenty's row-level rules are a paid feature and were off.
- Changes in Twenty's own `core` schema are not watched, because Twenty writes there by itself.
- The audit of the code left some passes out; [docs/security-audit.md](docs/security-audit.md) lists them.

## Similar projects

| Project | What it does | When it fits better |
|---|---|---|
| [agent-proof-pack](https://github.com/mhatipog/agent-proof-pack) | compares a database before and after an agent's action with a contract; also Terraform | the action is a database or Terraform change |
| [sekisho](https://github.com/UMEBOSHIISAN/sekisho) | a gate, an approval service and a reconciler | the actions are code pushes and merges |
| [safesink](https://github.com/virajsabhaya23/safesink) | checks whether an MCP server's tools do what their annotations say | one server, checked quickly, without a lab |

We found no published project that puts together matching in both directions, proof that the capture worked and a test that removes the evidence, on a CRM, a database and mail. That says what we found, not that none exists.

## Commands and documents

`demo`, `init`, `run`, `guard`, `inventory`, `lab up|check|seed|down`, and on a running lab `scan --mode before|after`, `mutate` and `reconcile`.

[The lab](docs/phase1.md) · [guard and the cases](docs/phase2-5.md) · [reconcile](docs/reconcile.md) · [decisions](docs/decisions.md) · [environment](docs/environment.md) · [security audit](docs/security-audit.md)

Every push runs the cases once. The full run starts by hand or on a version tag.

MIT license.
