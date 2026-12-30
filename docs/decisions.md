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
could not be pulled. Images install `uv==0.14.0` from PyPI instead. An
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

## D-012 guard reads Twenty's automations with the WORKFLOWS flag (addendum, Phase 4)

`list_workflows` and `get_workflow` need the role flag `WORKFLOWS`. Twenty has
no flag that reads workflows without also allowing changes to them, so guard's
Twenty role gets that flag. guard itself only calls the four tools in its
reviewed list (`find_records`, `update_record`, `list_workflows`,
`get_workflow`), and its tool lock refuses any other. The key's extra rights
matter only if the key leaves guard.

## D-013 The lab runs Twenty's workflow code (addendum, Phase 3)

`LOGIC_FUNCTION_TYPE=LOCAL` on the Twenty server and worker, so that the
built-in automation can really add a company (case F1). Its first step installs
an npm package, so F1 needs the npm registry from the Twenty worker. On GitHub
Actions the containers have it. Behind a proxy that re-signs TLS the worker
reaches the registry but does not trust the certificate it is shown, so
`compose.proxy.yaml` gives Twenty the file named in `EXTRA_CA_FILE` to read, and
F1 runs there too. TLS is checked in every setup. If the download still fails,
F1 is reported as "not run here", not as a pass, with the reason: the lab asks
the registry from inside the worker and says whether the certificate or the
network is in the way.

## D-014 Counting changes independently (addendum, Phase 3)

The count that the captured changes must match comes from PostgreSQL's own row
counters (`pg_stat_user_tables`), not from the slot. Other sessions publish
those within 10 seconds, so each case waits until they stop moving. This costs
about 25 seconds a case, and a run of all the reconcile cases took about 20 minutes; a shorter wait
gave false `UNKNOWN` results when Twenty's worker wrote late.

For mail, the count is Mailpit's total, less the two markers.

## D-015 Copies on an invoice email (addendum, Phase 4)

`request_send_invoice` takes optional `cc` addresses, up to five, only at the
customer's own domain. They are pinned with the request, shown on the approval
page and checked at execution like every other field. Case C6 needs a second
recipient that the mail server refuses, and copies are an ordinary need.

## D-016 A barrier, not a pause, for the claim race (review of 26b2a57)

C4 with the claim lock switched off must show two sends every time. The test
path used to read, wait 2 seconds and write, so it caught the race only when
the second instance read within those 2 seconds; one CI run caught 14 of 15
protections. The test path now writes its arrival to `test_claim_barrier` in
guard's database and waits until a second guard instance has also read, then
writes. `tests/test_lab_claim_race.py` starts the second instance 3.5 seconds
late: it fails on the old pause and passes with the barrier. The table is
created with the schema and stays empty outside the lab's test path.

## D-017 Quick run on every push, full run before a release (review of 26b2a57)

The full run (three runs, every protection switched off) takes about 50
minutes. It runs by hand (Run workflow), on a tag `v*` and on a push to a
`release/**` branch. Every other push runs the quick one: one run of the three
setups and the reconcile cases, with no protection switched off. Both fail on
any failed case, any reconcile case that does not run, and any capture slot
left behind.

## D-018 Wider structure check and whole-message comparison (review of 5acab86)

The structure fingerprint read only the columns of the `public` schema, so a new
trigger, a right given to everyone, or a copy of a table in another schema was
judged as approved. It now reads the catalog (docs/reconcile.md lists what), and
every schema of the business database is watched. A message is compared with its
approval in full: sender, Reply-To and HTML part as well as subject, plain text
and attachments. mcp-email-server refuses a sender that is not the account's own,
so R7 changes the HTML part and Reply-To only; the sender is covered by a unit
test.

## D-019 `run` lists tools of any server, also a remote one (0.2)

Up to 0.1.3 one remote server in `mar.toml` stopped the whole review, with the
reason that the review calls tools and can change data. That was not true:
`run` and `inventory` connect and list, as every client does when it starts,
and never call a tool. They now read every server in the file. Only the lab's
own commands call tools, and only at the lab's fixed local addresses. The
setting `i_own_this_test_instance` has no effect any more.

For a server with a token `run` also asks for the list once without it, to say
whether the server needs it.

## D-020 The lock file holds what was reviewed, not a hash of it (0.2)

The first lock file held one hash per tool, of name, description and input. It
could say that a tool had changed, not what, and it missed a change of the
tool's own hints: a tool that turns from "destructive" to "read-only" may run
without a question in some clients. The lock file now holds the whole
definition, the server's instructions, and what the report showed, so the
report can put the old text beside the new one and Git shows the same in a
pull request. guard compares the whole definition too. An old lock file still
counts for what it held, but the result is not clean until a person has
written a new one.

What is shown once under "To look at" is not a failure for ever: `--write-lock`
records it, and it comes back only when it changes.

## D-021 guard's limits, and a counter that is written first (0.2)

A request waits 24 hours at most, an employee has at most 20 waiting, and an
assistant makes at most 120 calls a minute. All three are counted in the
database and not in one guard's memory.

The sign-in counter used to be read before the password was checked and
written after it. Twenty wrong tries that arrived together were all checked,
measured on `Store.check_login`. The approval page runs in one process that
handles one sign-in at a time, so it did not happen there; the audit had
refuted it for that reason. The try is now counted before the check, so it
does not depend on how the page is run.

The sign-in page tells everybody about the pause after five wrong passwords.
It does not say that this one address is locked, because that would tell a
stranger which addresses exist.

## D-022 The approval page is tested in a browser (0.2)

Up to 0.1.3 nobody could sign in to the approval page with a browser. The page
sent `Referrer-Policy: no-referrer`; with it browsers send `Origin: null` with
every form, and the page's own Origin check refused it. All tests used an HTTP
client that writes the header itself, so all of them passed. The policy is now
`same-origin`, and `tests/test_lab_browser.py` signs in, approves, rejects and
signs out in Chrome.

## D-023 One server that cannot be read does not stop the review (0.2)

A variable that was not set ended the whole run with an error, so a developer
without the key of one server could not review the others. Now that server
counts as not read, the report names the variable, and the exit code stays 2.
`--write-lock` records the servers that were read and keeps what was reviewed
of the others, so nobody has to choose between all and nothing. With a lock
file from before 0.2 it writes nothing, because that file holds only hashes.

## D-024 How `init` recognises a secret (0.2)

It first looked at the names of variables and headers and at whole arguments.
Of twenty ways to write a secret into a client file, seventeen got through,
for example a password with an `@` in a database address, `--header
"Authorization: Bearer ..."`, or a value inside a JSON argument. It now
searches the text of every argument and address: by the name in front of the
value, by the known beginnings of keys, and by shape. What it takes out is
replaced letter for letter, so the server starts as before.

It still guesses. `-pSECRET` written together is taken for a password only
behind commands that are known to use it so, such as `mysql`. The first lines
of `mar.toml` therefore ask for a look before it is committed.
