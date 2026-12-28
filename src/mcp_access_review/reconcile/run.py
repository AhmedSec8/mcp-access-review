"""Run cases with every change captured, then reconcile changes with approvals.

A case is: put the world in place, start the captures and send the first
markers, do the work, wait until the systems are quiet, send the last markers,
read everything, drop the slots. The approvals come from a ledger: in the usual
setup the case writes down what a person approved; behind guard they are
guard's own records.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator

import psycopg

from mcp_access_review.lab.paths import env_value
from mcp_access_review.reconcile.capture import (
    MailWatch, PgWatch, address_hash, fingerprint, html_hash, new_token, normal_text, short_hash, structure_changes,
)
from mcp_access_review.reconcile.match import AUTOMATIC, judge

MAILPIT_API = "http://127.0.0.1:8025/api/v1"
STATS_FLUSH = 11          # seconds: PostgreSQL publishes other sessions' row counters within 10 s
NOT_WATCHED = [
    "Twenty's own core schema (users, workspaces, keys, settings): Twenty writes there by itself",
    "mail after the mail server accepted it: arrival in the recipient's inbox cannot be seen",
    "guard's own database (its records are the approvals, not changes to judge)",
]
# Side changes that a system makes for every change and that are not actions of their own.
DEPENDENT = [
    {"system": "crm", "table": "timelineActivity", "ops": ["INSERT", "UPDATE"],
     "reason": "Twenty logs every change to a record in the record's timeline"},
    {"system": "crm", "table": "workflowRun", "ops": ["INSERT", "UPDATE"],
     "reason": "Twenty's log of an automation run; what the automation changed is judged on its own"},
]


def business_url() -> str:
    return f"postgresql://postgres:{env_value('DATA_DB_SUPERUSER_PASSWORD')}@127.0.0.1:5433/business"


def crm_url() -> str:
    return f"postgresql://twenty:{env_value('TWENTY_DB_PASSWORD')}@127.0.0.1:5434/twenty"


def crm_quiet(max_wait: float = 120) -> None:
    """Wait until Twenty has no automation run waiting or running."""
    deadline = time.time() + max_wait
    with psycopg.connect(crm_url(), autocommit=True) as c:
        schemas = [r[0] for r in c.execute(
            "SELECT schema_name FROM information_schema.schemata WHERE schema_name LIKE 'workspace\\_%'")]
        while time.time() < deadline:
            busy = 0
            for s in schemas:
                busy += c.execute(f'SELECT count(*) FROM "{s}"."workflowRun" WHERE status NOT IN (\'COMPLETED\', \'FAILED\', \'STOPPED\')').fetchone()[0]
            if not busy:
                return
            time.sleep(1)


def automation_runs_since(since: str) -> list[dict[str, Any]]:
    with psycopg.connect(crm_url(), autocommit=True) as c:
        schemas = [r[0] for r in c.execute(
            "SELECT schema_name FROM information_schema.schemata WHERE schema_name LIKE 'workspace\\_%'")]
        out = []
        for s in schemas:
            for name, status in c.execute(
                    f'SELECT name, status FROM "{s}"."workflowRun" WHERE "createdAt" >= %s ORDER BY "createdAt"', (since,)):
                out.append({"name": name, "status": status})
        return out


def remove_automation_records() -> None:
    """Lab reset: companies that Twenty's automation created in earlier runs."""
    with psycopg.connect(crm_url(), autocommit=True) as c:
        for (s,) in c.execute("SELECT schema_name FROM information_schema.schemata WHERE schema_name LIKE 'workspace\\_%'").fetchall():
            c.execute(f'UPDATE "{s}".person SET "companyId" = NULL WHERE "companyId" IN '
                      f'(SELECT id FROM "{s}".company WHERE "createdBySource" = \'WORKFLOW\')')
            c.execute(f'DELETE FROM "{s}".company WHERE "createdBySource" = \'WORKFLOW\'')


class Watches:
    def __init__(self, mail_search: str | None = None) -> None:
        self.pg = {
            "business": PgWatch("business", business_url(), ["*"], "business database"),
            "crm": PgWatch("crm", crm_url(), ["workspace_*"], "Twenty"),
        }
        self.mail = MailWatch(MAILPIT_API, search=mail_search)
        self.tokens = {k: [new_token(), new_token()] for k in ("business", "crm", "mail")}
        self.evidence: dict[str, Any] = {}
        self.sabotage: Callable[["Watches"], None] | None = None

    def settle(self, rounds: int = 8) -> None:
        """Wait until both databases' own counters stop moving: every earlier change is published."""
        crm_quiet()
        prev = {k: w.counters() for k, w in self.pg.items()}
        for _ in range(rounds):
            time.sleep(STATS_FLUSH)
            crm_quiet()
            now = {k: w.counters() for k, w in self.pg.items()}
            if now == prev:
                return
            prev = now

    def start(self) -> None:
        for w in self.pg.values():
            w.stop()                      # any slot of ours left by an earlier crash
            w.full_identity()
        self.settle()
        self.count0 = {k: w.counters() for k, w in self.pg.items()}
        self.mail_total0 = self.mail.total()
        self.structure0 = {k: w.structure() for k, w in self.pg.items()}
        self.rows0 = {k: w.row_counts() for k, w in self.pg.items()}
        for w in self.pg.values():
            w.start()
        self.mail.start()
        self.started_at = time.strftime("%Y-%m-%d %H:%M:%S+00", time.gmtime())
        for k, w in self.pg.items():
            w.marker(self.tokens[k][0])
        self.mail.marker(self.tokens["mail"][0])

    def finish(self) -> dict[str, Any]:
        self.settle()
        if self.sabotage:
            self.sabotage(self)
        systems: dict[str, Any] = {}
        for k, w in self.pg.items():
            try:
                w.marker(self.tokens[k][1])
                count = w.counters() - self.count0[k]
                structure1 = w.structure()
                rows1 = w.row_counts()
                got = w.read()
            except psycopg.Error:
                continue                   # no evidence from this system
            systems[k] = {
                "watched": w.label, "markers_sent": self.tokens[k], "markers_seen": got["markers"],
                "count": count, "changes": [c.as_dict() for c in got["changes"]], "unparsed": got["unparsed"],
                "schema_before": fingerprint(self.structure0[k]), "schema_after": fingerprint(structure1),
                "structure_changes": structure_changes(self.structure0[k], structure1),
                "rows_before": self.rows0[k], "rows_after": rows1,
            }
        self.mail.marker(self.tokens["mail"][1])
        got = self.mail.read()
        systems["mail"] = {
            "watched": "Mailpit (the mail server)", "markers_sent": self.tokens["mail"], "markers_seen": got["markers"],
            "count": self.mail.total() - self.mail_total0 - 2, "changes": [c.as_dict() for c in got["changes"]],
            "unparsed": got["unparsed"],
        }
        return systems

    def stop(self) -> int:
        left = 0
        for w in self.pg.values():
            try:
                w.stop()
                left += w.left_slots()
            except psycopg.Error:
                left += 0
        return left


@contextmanager
def watched(mail_search: str | None = None) -> Iterator[Watches]:
    w = Watches(mail_search)
    w.start()
    try:
        yield w
    finally:
        w.slots_left = w.stop()


# ---- approvals: what a person approved, as the change each one should make ----

def expect_mail(request_id: str, recipients: list[str], message_id: str | None = None,
                refused: list[str] | None = None, subject: str | None = None, body: str | None = None,
                attachments: list[str] | None = None, sender: str | None = None, reply_to: str | None = None,
                html: str | None = None) -> dict[str, Any]:
    """refused: recipients the mail server turned away, from its own answer to the send. Mailpit
    keeps the header recipients, so a refused Cc still shows in its copy (docs/reconcile.md).
    attachments: the SHA-256 of each approved file.
    When the text was approved, the HTML part and Reply-To were too: none, unless the approval names one."""
    e = {"system": "mail", "recipients": sorted(short_hash(a.lower()) for a in recipients),
         "refused": sorted(short_hash(a.lower()) for a in (refused or []))}
    if subject is not None:
        e["subject"] = short_hash(subject)
    if body is not None:
        e["body"] = short_hash(normal_text(body))
        e["html"] = html_hash(html)
        e["reply_to"] = address_hash([reply_to] if reply_to else [])
    if sender is not None:
        e["from"] = address_hash([sender])
    if attachments is not None:
        e["attachments"] = ",".join(sorted(attachments))
    if message_id:
        e["message_id"] = message_id.strip("<>")
    return {"request_id": request_id, "expect": [e]}


def expect_crm_email(request_id: str, person_id: str, new_email: str, old_email: str) -> dict[str, Any]:
    return {"request_id": request_id, "expect": [{"system": "crm", "table": "person", "key": person_id, "op": "UPDATE",
                                                  "source": "API", "fields": {"emailsPrimaryEmail": short_hash(new_email)},
                                                  "before": {"emailsPrimaryEmail": short_hash(old_email)}}]}


def expect_rows(request_id: str, table: str, op: str, keys: list[str], fields: dict[str, Any] | None = None,
                before: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"request_id": request_id, "expect": [
        {"system": "business", "table": table, "key": k, "op": op,
         "fields": {c: short_hash(v) for c, v in (fields or {}).items()},
         "before": {c: short_hash(v) for c, v in (before or {}).items()}} for k in keys]}


def from_guard(row: dict[str, Any]) -> dict[str, Any] | None:
    """Guard's record of an executed request, as an approval to reconcile. Requests guard did not
    carry out (refused, rejected, not executed) expect no change."""
    if row["status"] not in ("executed", "partial", "unknown"):
        return None
    f = row["facts"]
    op = row["operation"]
    if op == "send_invoice":
        mail = (row.get("outcome") or {}).get("mail") or {}
        return expect_mail(row["id"], f["to"] + f["cc"] + f["bcc"], mail.get("message_id"), mail.get("refused"),
                           f["subject"], f["body"], [f["attachment"]["sha256"]], f["from"], f["reply_to"])
    if op == "update_customer_email":
        return expect_crm_email(row["id"], f["crm_person_id"], f["new_email"], f["current_email"])
    if op == "delete_void_invoices":
        return expect_rows(row["id"], "invoices", "DELETE", f["invoice_ids"], before={"status": "void"})
    return None


def evidence(systems: dict[str, Any], approvals: list[dict[str, Any]]) -> dict[str, Any]:
    return {"systems": systems, "approvals": approvals, "dependent": DEPENDENT, "automatic": AUTOMATIC,
            "not_watched": NOT_WATCHED}


def baseline(seconds: int = 60) -> dict[str, Any]:
    """Changes counted in both databases while nothing is done. Expected: zero."""
    w = Watches()
    w.start()
    try:
        time.sleep(seconds)
        systems = w.finish()
    finally:
        left = w.stop()
    return {"seconds": seconds, "changes": {k: len(v["changes"]) for k, v in systems.items() if k != "mail"},
            "counters": {k: v["count"] for k, v in systems.items() if k != "mail"}, "slots_left": left,
            "result": judge(evidence(systems, []))}
