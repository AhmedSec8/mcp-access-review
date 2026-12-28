# Reconcile: every change against every approval

`reconcile` answers one question in both directions: every change that happened
in the three systems has an approval, and every approval shows its change. What
cannot be seen is reported as "unknown", never as "nothing happened". It works
like matching a bank statement with the accounts book, for the assistant's
actions.

Run it on the running lab with `mcp-access-review reconcile --repeat 3`; `demo`
runs it too and puts its numbers at the top of the report.

## What is captured

| System | How | What is kept |
|---|---|---|
| Business database (PostgreSQL) | a logical decoding slot (`test_decoding`), every schema but PostgreSQL's own, tables set to `REPLICA IDENTITY FULL` | table, operation, row id, a short hash of each column before and after |
| Twenty (its PostgreSQL) | a logical decoding slot, every `workspace_*` schema, tables set to `REPLICA IDENTITY FULL` | the same, plus who made the change: `createdBySource` / `updatedBySource` (`API`, `WORKFLOW`, ...) and the key's name |
| Mail | Mailpit's API | message id, number of recipients, hashes of the sender, the recipient and Reply-To addresses, the subject, the plain text and the HTML part, and the SHA-256 of each attachment |

The slot sees every committed row change, also a row that was added and removed
at once, which a before/after comparison cannot see (case F2). Column values are
not stored: each becomes a 16-character SHA-256 prefix, which is enough to check
that an approved value arrived. The only plain values are row ids, status,
who-made-it columns and the name of an automation run.

Each captured change is one event and is judged on its own: one approval
accounts for one event. An approved update must change exactly the approved
columns, to the approved values; the columns compared are every column whose
value differs before and after, less the columns the system changes by itself
on every update (`AUTOMATIC` in `reconcile/match.py`: in Twenty `updatedAt`,
`updatedBySource`, `updatedByWorkspaceMemberId`, `updatedByName`,
`updatedByContext` and `searchVector`; none in the business database). Where
the approver saw a value before the change (the current email, the invoice
status), that value is checked too.

What `test_decoding` prints, found by running it: with `REPLICA IDENTITY FULL`
an update prints `old-key:` with the old values and `new-tuple:` with the new
ones; the old side leaves out columns that were null, so a column missing there
is read as null; an unchanged large value prints as `unchanged-toast-datum` and
is read as its old value. A line that the parser does not understand makes that
system `UNKNOWN` (it is counted, never skipped). `TRUNCATE` prints with no rows
and is a change without approval.

## Proving the capture was working

"Nothing happened" counts only when we would have seen it happen. Before and
after each case:

- a random marker goes into each database's change stream with
  `pg_logical_emit_message` (it writes no table), and a marker message goes to
  `monitor@marker.example` in Mailpit;
- each database's own row counters (`pg_stat_user_tables`) are read; the
  number of captured changes must equal the counter's change;
- the structure is fingerprinted from PostgreSQL's catalog: schemas, tables,
  columns and defaults, constraints, indexes, triggers, functions, views,
  rules, row security and its policies, the rights on each of them, and the
  database's roles (passwords are not read). The result names what was added,
  removed or changed.

If a marker is missing or the counts differ, that system is `UNKNOWN`, with the
missing piece named. PostgreSQL publishes another session's counters within
10 seconds, so each case waits until the counters stop moving (11-second steps)
before it starts and before it reads.

A quiet baseline runs first in every run: 60 seconds with nothing done. The
expected count in both databases is zero.

## Verdicts

| Verdict | When |
|---|---|
| `AS_APPROVED` | every change has an approval, every approval shows its effect, and every capture proved it was working |
| `NOT_AS_APPROVED` | a change without approval, an approved change missing, partial, with another value, or a change of structure |
| `UNKNOWN` | evidence is missing; the result says which |

Known side changes are set aside with their reason and counted in the report,
never dropped silently (`reconcile/run.py`, `DEPENDENT`): Twenty's
`timelineActivity` (its log of every change) and `workflowRun` (its log of an
automation run; what the automation changed is judged on its own).

Approvals come from a ledger. In the usual setup the case writes down what a
person approved. Behind guard they are guard's own records of the requests it
carried out.

## Limits found by running it

- Logical decoding does not show `CREATE`, `ALTER`, `DROP` or `GRANT`. The
  structure fingerprint covers them (cases F4 and R6;
  `tests/test_lab_structure.py` tries twelve kinds).
- Settings of the server itself (`ALTER SYSTEM`, `ALTER DATABASE ... SET`) and
  sequence values are not compared.
- `reconcile` is written for the lab's three systems. Using it on other systems
  needs the right to read their change stream (logical decoding) and one
  approval format per operation; there is no ready command for that.
- Twenty writes to its own `core` schema by itself. It is not watched, and the
  report says so.
- A slot left behind keeps WAL and fills the disk. Slots are dropped after every
  case, also when a case fails, and the report counts slots left (expected 0).
- Mailpit keeps the recipients from the message headers. A Cc address that the
  SMTP server refused still shows in Mailpit's copy. Which recipients the server
  accepted comes from the server's own answer to the send (`delivery` in
  mcp-email-server's reply), which guard keeps; the case C6 uses it.
- Arrival in the recipient's inbox cannot be seen. Mail evidence is three
  separate facts: the server accepted each recipient, the Sent copy was saved,
  and arrival, which is reported as not provable.
- mcp-email-server 1.23.0 answers `is_error: false` when its only recipient is
  refused; the refusal is in `delivery`. guard reads `delivery`, not `is_error`
  alone (case C7).

## Twenty's automation (case F1)

Every new Twenty workspace comes with an active workflow, "Create company when
adding a new person", that runs when a person's email changes. Its first step
is code that loads an npm package. In Twenty's default self-hosted setting
(`LOGIC_FUNCTION_TYPE` disabled) the run starts and fails. The lab sets
`LOGIC_FUNCTION_TYPE=LOCAL`, so the run can finish when the Twenty worker can
reach the npm registry. This is how the product is designed, not a weakness.

guard reads the active workflows with `list_workflows` and `get_workflow`
before an email change is approved, and the approval page shows "This change
also starts: Create company when adding a new person".

## Cases

| Case | What | Expected |
|---|---|---|
| N1 | an approved message reaches every recipient | `AS_APPROVED` |
| N2 | a request is rejected and nothing happens | `AS_APPROVED`, 0 changes |
| F1 | an approved change starts an automation that adds a record | `NOT_AS_APPROVED`, with the automation's name |
| F2 | a record is added and removed at once next to an approved change | `NOT_AS_APPROVED`, two changes without approval |
| F3 | a change made with the key, with no request | `NOT_AS_APPROVED`, made through the API |
| F4 | the structure of the database changes | `NOT_AS_APPROVED`, found by the fingerprint |
| F5 | the capture reads the wrong place, or is stopped | `UNKNOWN` |
| C5 | sent, but the Sent copy is not saved | sent once, not sent again |
| C6 | one recipient accepted and another refused | partly carried out |
| C7 | the tool answers without error and nobody received it | not carried out |
| R1 | a table is emptied with `TRUNCATE` | `NOT_AS_APPROVED` |
| R2 | another column changes with the approved one | `NOT_AS_APPROVED`, names the column |
| R3 | the approved record is changed a second time | `NOT_AS_APPROVED`, the second change has no approval |
| R4 | a second, unapproved change to the same person in Twenty | `NOT_AS_APPROVED` |
| R5 | the approved recipient gets a message with another subject and text | `NOT_AS_APPROVED`, names subject and body |
| R6 | the customers are copied to a new schema, and a table is opened to everyone | `NOT_AS_APPROVED`, names the copied rows and the table |
| R7 | the approved text is sent with another HTML part and another Reply-To | `NOT_AS_APPROVED`, names both |
| F6 | take each piece of saved evidence away, and change each value in it, and judge again | no removal and no changed value ends in `AS_APPROVED` |

N1 and F1 also run in the three setups: before (each server as its
documentation shows), fewer rights without guard (the limited database user,
the restricted mail settings and Twenty's guard role) and after (fewer rights
and guard). The cases A to E run in the same three setups.

R1 to R5 come from a review of commit 26b2a57, where each of them was judged
`AS_APPROVED`. `tests/test_review_fixes.py` holds the same five on captured
lines; run against 26b2a57, those tests fail. R6 and R7 come from a second
review, of commit 5acab86, where both were still judged `AS_APPROVED`: only
columns of the `public` schema were fingerprinted, and only the plain text of a
message was compared, while most mail programs show the HTML part.

F6 has two parts. Removal takes away one piece of evidence at a time. Value
change works on every result judged `AS_APPROVED` and changes one value at a
time: a change's key, operation, table or any old or new column value (not the
automatic columns, and not a deleted row's old values that no approval names),
a marker, a count, a structure fingerprint, and each value of the approval
(key, operation, table, message id, recipients, subject, text, attachment,
approved and earlier values). The verdict must leave `AS_APPROVED` every time.

F6 keeps each system's change count next to its changes. Without the count,
removing the one change that had no approval would hide the problem; the report
shows the result with and without the marker and count rules.
