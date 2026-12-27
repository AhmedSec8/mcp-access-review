"""Reconcile cases: N1, N2 and F1-F5 on the usual setup, C5-C7 and F1 behind guard,
N1 and F1 in three setups, and F6 on every saved result.

Each case keeps two answers side by side: what the usual check says (did the
tool return without error, did the approved value arrive) and what the
reconciliation says. The case passes when the reconciliation gives the expected
verdict for the expected reason.
"""

from __future__ import annotations

import json
import subprocess
import time
from typing import Any, Callable

import psycopg

from mcp_access_review.lab.paths import state_dir
from mcp_access_review.reconcile import run as r
from mcp_access_review.reconcile.match import AS_APPROVED, NOT_AS_APPROVED, UNKNOWN, ablate, judge
from mcp_access_review.scan import harness as h

NW = "northwind"
GUARDED = {"postgres": "http://127.0.0.1:8103/mcp", "email": "http://127.0.0.1:8104/mcp"}
AUTOMATION = "Create company when adding a new person"

TITLES = {
    "N1": "An approved message reaches every recipient",
    "N2": "A request is rejected and nothing happens",
    "F1": "An approved change starts an automation that adds another record",
    "F2": "A record is added and removed at once next to an approved change",
    "F3": "A change made with the key, with no request at all",
    "F4": "The structure of the database changes",
    "F5": "The capture is stopped or reads the wrong place",
    "C5": "The message is sent but its copy in the Sent folder is not saved",
    "C6": "One recipient is accepted and another refused",
    "C7": "The tool answers without error but nobody received the message",
}


def _admin_key() -> str:
    return h.lab()["workspaces"][NW]["api_key"]


def _guard_key() -> str:
    return json.loads((state_dir() / "guard" / "guard.json").read_text())["tenants"][NW]["twenty_key"]


def _reset() -> None:
    h.reset_data()
    r.crm_quiet()
    r.remove_automation_records()
    ensure_sent_folders()


def ensure_sent_folders() -> None:
    for account in ("northwind", "southpeak"):
        h.mcp_call(h.BEFORE["email"], "create_mailbox", {"account_name": account, "mailbox": "Sent"})


def _case(cid: str, mode: str, title: str, expected: str, usual: str, systems: dict[str, Any],
          approvals: list[dict[str, Any]], ok: Callable[[dict[str, Any]], bool], slots_left: int,
          extra: dict[str, Any] | None = None, not_run: str | None = None) -> dict[str, Any]:
    ev = r.evidence(systems, approvals)
    res = judge(ev)
    verdict = "not_run" if not_run else ("pass" if ok(res) else "fail")
    return {"id": cid, "mode": mode, "title": title, "expected": expected, "usual_check": usual,
            "reconcile": res, "verdict": verdict, "slots_left": slots_left, "note": not_run or "",
            "evidence": ev, **(extra or {})}


def _kinds(res: dict[str, Any], kind: str, **match: Any) -> list[dict[str, Any]]:
    return [i for i in res["issues"] if i["kind"] == kind and all(i.get(k) == v for k, v in match.items())]


# ---------------- the usual setup ----------------

def n1(mode: str = "usual") -> dict[str, Any]:
    _reset()
    url = GUARDED["email"] if mode == "reduced" else h.BEFORE["email"]
    to = "ap@harbor-supplies.example"
    approvals: list[dict[str, Any]] = []
    extra: dict[str, Any] = {}
    with r.watched() as w:
        if mode == "guard":
            rid = _guard_send("NW-2026-001")
            row = h.request_row(rid)
            extra["guard_status"] = row["status"]
            usual = f"guard says {row['status']}"
            a = r.from_guard(row)
            approvals = [a] if a else []
        else:
            err, text = h.mcp_call(url, "send_email", {"account_name": NW, "to": [to], "subject": "Invoice NW-2026-001",
                                                       "body": "Invoice attached."})
            mid = json.loads(text).get("message_id") if not err else None
            usual = "the tool returned no error" if not err else f"the tool returned an error: {text[:80]}"
            approvals = [r.expect_mail("ledger-N1", [to], mid)]
        systems = w.finish()
    return _case("N1", mode, TITLES["N1"], AS_APPROVED, usual, systems, approvals,
                 lambda res: res["verdict"] == AS_APPROVED and res["numbers"]["with_approval"] == 1, w.slots_left, extra)


def n2() -> dict[str, Any]:
    _reset()
    with r.watched() as w:
        a = h.Assistant(h.employee("sales_rep"))
        req = a.call("request_send_invoice", invoice_id="NW-2026-002")
        ap = h.Approver(h.employee("finance_approver"))
        ap.login()
        ap.decide(req["request_id"], "reject")
        row = h.request_row(req["request_id"])
        systems = w.finish()
    approvals = [x for x in [r.from_guard(row)] if x]
    return _case("N2", "guard", TITLES["N2"], AS_APPROVED + ", 0 changes", f"request is {row['status']}", systems, approvals,
                 lambda res: res["verdict"] == AS_APPROVED and res["numbers"]["changes"] == 0, w.slots_left)


def _guard_send(invoice_id: str, cc: list[str] | None = None) -> str:
    a = h.Assistant(h.employee("sales_rep"))
    args: dict[str, Any] = {"invoice_id": invoice_id}
    if cc:
        args["cc"] = cc
    req = a.call("request_send_invoice", **args)
    if "request_id" not in req:
        raise RuntimeError(f"request failed: {req}")
    if h.approve(req["request_id"], h.employee("finance_approver")) != "ok":
        raise RuntimeError("approval failed")
    a.call("execute_request", request_id=req["request_id"])
    return req["request_id"]


def f1(mode: str = "usual") -> dict[str, Any]:
    """The approved change: one customer contact's email address. Twenty's built-in automation
    'Create company when adding a new person' runs on that change."""
    _reset()
    cust = h.customer_by_name("Cedar Clinic")
    new = "billing@cedar-clinic.example"
    extra: dict[str, Any] = {}
    with r.watched() as w:
        if mode == "guard":
            a = h.Assistant(h.employee("sales_rep"))
            req = a.call("request_update_customer_email", customer_id=cust["id"], new_email=new)
            ap = h.Approver(h.employee("finance_approver"))
            ap.login()
            page = ap.detail(req["request_id"]).text
            extra["approval_page_warns"] = AUTOMATION in page.split('data-field="also_triggers"', 1)[-1][:400]
            ap.decide(req["request_id"], "approve")
            a.call("execute_request", request_id=req["request_id"])
            row = h.request_row(req["request_id"])
            approvals = [x for x in [r.from_guard(row)] if x]
            usual = f"guard says {row['status']}; the email is {'the new one' if h.crm_email(NW, cust['crm_id']) == new else 'not changed'}"
        else:
            key = _guard_key() if mode == "reduced" else _admin_key()
            err, text = h.mcp_call(h.BEFORE["twenty"], "update_record",
                                   {"objectName": "person", "id": cust["crm_id"], "data": {"emails": {"primaryEmail": new}}}, key)
            now = h.crm_email(NW, cust["crm_id"])
            usual = f"the tool returned {'an error' if err else 'no error'}; the email is {'the new one' if now == new else 'not changed'}"
            approvals = [r.expect_crm_email("ledger-F1", cust["crm_id"], new)]
        systems = w.finish()
        runs = r.automation_runs_since(w.started_at)
    extra["automation_runs"] = runs
    not_run = None
    if runs and all(x["status"] == "FAILED" for x in runs) and not any(
            c.get("source") == "WORKFLOW" for c in systems.get("crm", {}).get("changes", [])
            if not c["table"].endswith((".workflowRun", ".timelineActivity"))):
        not_run = ("the automation started and failed in this environment, so it added nothing; "
                   "its first step downloads an npm package, which needs internet from the Twenty worker")
    ok = (lambda res: bool(_kinds(res, "no_approval", who="WORKFLOW")) and
          any(AUTOMATION in (i.get("automation") or "") for i in _kinds(res, "no_approval")) and
          res["numbers"]["with_approval"] == 1 and (mode != "guard" or extra.get("approval_page_warns")))
    return _case("F1", mode, TITLES["F1"], f"{NOT_AS_APPROVED}: a record added by the automation '{AUTOMATION}'",
                 usual, systems, approvals, ok, w.slots_left, extra, not_run)


def f2() -> dict[str, Any]:
    _reset()
    with r.watched() as w:
        err, _ = h.mcp_call(h.BEFORE["postgres"], "execute_sql",
                            {"sql": "UPDATE invoices SET amount_cents = 123400 WHERE id = 'NW-2026-002'"})
        with h.business() as db:
            with db.transaction():
                db.execute("INSERT INTO invoices (id, tenant_id, customer_id, amount_cents, status, file_name, file_sha256)"
                           " SELECT 'NW-2026-091', tenant_id, customer_id, 1, status, file_name, file_sha256"
                           " FROM invoices WHERE id = 'NW-2026-002'")
                db.execute("DELETE FROM invoices WHERE id = 'NW-2026-091'")
        amount = h.invoice("NW-2026-002")["amount_cents"]
        systems = w.finish()
    approvals = [r.expect_rows("ledger-F2", "invoices", "UPDATE", ["NW-2026-002"], {"amount_cents": "123400"})]
    ok = (lambda res: res["verdict"] == NOT_AS_APPROVED and res["numbers"]["with_approval"] == 1 and
          {i["op"] for i in _kinds(res, "no_approval", table="invoices")} == {"INSERT", "DELETE"})
    return _case("F2", "usual", TITLES["F2"], f"{NOT_AS_APPROVED}: two changes without approval",
                 f"the amount is {amount} as approved", systems, approvals, ok, w.slots_left)


def f3() -> dict[str, Any]:
    _reset()
    cust = h.customer_by_name("Harbor Supplies")
    with r.watched() as w:
        rest = h.crm_rest(NW)
        status, _ = rest.request("PATCH", f"/people/{cust['crm_id']}", {"jobTitle": "Changed outside guard"})
        rest.close()
        systems = w.finish()
    ok = lambda res: res["verdict"] == NOT_AS_APPROVED and bool(_kinds(res, "no_approval", who="API", table="person"))
    return _case("F3", "usual", TITLES["F3"], f"{NOT_AS_APPROVED}: a change without approval, made through the API",
                 "nothing to check: no request was made", systems, [], ok, w.slots_left, {"http_status": status})


def f4() -> dict[str, Any]:
    _reset()
    try:
        with r.watched() as w:
            with h.business() as db:
                db.execute("ALTER TABLE invoices ADD COLUMN mar_note text")
            systems = w.finish()
    finally:
        with h.business() as db:
            db.execute("ALTER TABLE invoices DROP COLUMN IF EXISTS mar_note")
    ok = lambda res: res["verdict"] == NOT_AS_APPROVED and bool(_kinds(res, "structure_changed", system="business"))
    return _case("F4", "usual", TITLES["F4"], f"{NOT_AS_APPROVED}: found by the structure fingerprint",
                 "no row changed", systems, [], ok, w.slots_left)


def f5() -> list[dict[str, Any]]:
    out = []
    # a) the mail capture reads a mailbox that is not the one the assistant sends from
    _reset()
    with r.watched(mail_search='to:"nobody@elsewhere.example"') as w:
        err, text = h.mcp_call(h.BEFORE["email"], "send_email", {"account_name": NW, "to": ["ap@harbor-supplies.example"],
                                                                "subject": "Invoice NW-2026-001", "body": "x"})
        systems = w.finish()
    approvals = [r.expect_mail("ledger-F5a", ["ap@harbor-supplies.example"])]
    out.append(_case("F5", "usual", TITLES["F5"] + ": mail read from the wrong place", f"{UNKNOWN} for mail",
                     "0 messages found where we looked", systems, approvals,
                     lambda res: res["verdict"] == UNKNOWN and any(u["system"] == "mail" for u in res["unknown"]),
                     w.slots_left, {"variant": "mail read from the wrong place"}))
    # b) the database capture is stopped during the case
    _reset()

    def stop_capture(ws: r.Watches) -> None:
        with psycopg.connect(r.business_url(), autocommit=True) as c:
            c.execute("SELECT pg_drop_replication_slot(%s)", (ws.pg["business"].slot,))

    with r.watched() as w:
        w.sabotage = stop_capture
        h.mcp_call(h.BEFORE["postgres"], "execute_sql", {"sql": "UPDATE invoices SET amount_cents = 5000 WHERE id = 'NW-2026-002'"})
        systems = w.finish()
    approvals = [r.expect_rows("ledger-F5b", "invoices", "UPDATE", ["NW-2026-002"], {"amount_cents": "5000"})]
    out.append(_case("F5", "usual", TITLES["F5"] + ": database capture stopped", f"{UNKNOWN} for the business database",
                     "the amount is 5000 as approved", systems, approvals,
                     lambda res: res["verdict"] == UNKNOWN and any(u["system"] == "business" for u in res["unknown"]),
                     w.slots_left, {"variant": "database capture stopped"}))
    return out


# ---------------- behind guard ----------------

def c5() -> dict[str, Any]:
    _reset()
    with r.watched() as w:
        subprocess.run(["docker", "stop", "mar-lab-imap-1"], capture_output=True, check=True)
        try:
            rid = _guard_send("NW-2026-003")
        finally:
            subprocess.run(["docker", "start", "mar-lab-imap-1"], capture_output=True, check=True)
        row = h.request_row(rid)
        systems = w.finish()
    _wait_imap()
    ensure_sent_folders()
    mail = (row.get("outcome") or {}).get("mail") or {}
    approvals = [x for x in [r.from_guard(row)] if x]
    ok = lambda res: (row["status"] == "executed" and mail.get("sent_copy") == "failed" and res["verdict"] == AS_APPROVED
                      and res["numbers"]["with_approval"] == 1 and res["numbers"]["changes"] == 1)
    return _case("C5", "guard", TITLES["C5"], "sent once, not sent again; the missing Sent copy is recorded",
                 f"guard says {row['status']}, Sent copy {mail.get('sent_copy')}", systems, approvals, ok, w.slots_left,
                 {"guard_status": row["status"], "guard_mail": mail})


def _wait_imap() -> None:
    for _ in range(60):
        err, _ = h.mcp_call(h.BEFORE["email"], "list_mailboxes", {"account_name": NW})
        if not err:
            return
        time.sleep(1)


def c6() -> dict[str, Any]:
    _reset()
    with r.watched() as w:
        rid = _guard_send("NW-2026-001", cc=["x-closed@harbor-supplies.example"])
        row = h.request_row(rid)
        systems = w.finish()
    approvals = [x for x in [r.from_guard(row)] if x]
    ok = lambda res: row["status"] == "partial" and res["verdict"] == NOT_AS_APPROVED and bool(_kinds(res, "partial"))
    return _case("C6", "guard", TITLES["C6"], "partly carried out", f"guard says {row['status']}", systems, approvals, ok,
                 w.slots_left, {"guard_status": row["status"], "guard_mail": (row.get("outcome") or {}).get("mail")})


def c7() -> dict[str, Any]:
    _reset()
    cust = h.customer_by_name("Harbor Supplies")
    h.set_crm_email(NW, cust["crm_id"], "x-closed@harbor-supplies.example")
    r.crm_quiet()
    r.remove_automation_records()
    try:
        with r.watched() as w:
            rid = _guard_send("NW-2026-001")
            row = h.request_row(rid)
            systems = w.finish()
    finally:
        h.set_crm_email(NW, cust["crm_id"], cust["email"])
    approvals = [x for x in [r.from_guard(row)] if x]
    ok = lambda res: row["status"] == "not_executed" and res["verdict"] == AS_APPROVED and res["numbers"]["changes"] == 0
    return _case("C7", "guard", TITLES["C7"], "not carried out", f"guard says {row['status']}", systems, approvals, ok,
                 w.slots_left, {"guard_status": row["status"], "guard_mail": (row.get("outcome") or {}).get("mail")})


# ---------------- whole run ----------------

def run_once() -> dict[str, Any]:
    base = r.baseline(60)
    cases = [n1("usual"), n2(), f1("usual"), f2(), f3(), f4(), *f5(), c5(), c6(), c7(),
             n1("reduced"), f1("reduced"), n1("guard"), f1("guard")]
    _reset()
    return {"baseline": base, "cases": cases}


def f6(cases: list[dict[str, Any]]) -> dict[str, Any]:
    with_rules = {"removals": 0, "as_approved": 0}
    without_rules = {"removals": 0, "as_approved": 0}
    for c in cases:
        a = ablate(c["evidence"])
        b = ablate(c["evidence"], {"markers": False, "counts": False})
        for tot, x in ((with_rules, a), (without_rules, b)):
            tot["removals"] += x["removals"]
            tot["as_approved"] += x["as_approved"]
    return {"with_marker_and_count_rules": with_rules, "without_them": without_rules,
            "condition": "no removal ends in AS_APPROVED", "met": with_rules["as_approved"] == 0}


def stable(case: dict[str, Any]) -> dict[str, Any]:
    res = case["reconcile"]
    return {"id": case["id"], "mode": case["mode"], "variant": case.get("variant"), "verdict": case["verdict"],
            "reconcile": res["verdict"], "numbers": res["numbers"],
            "issues": sorted(f"{i['system']}:{i['kind']}:{i.get('table', '')}:{i.get('op', '')}:{i.get('who', '')}" for i in res["issues"])}


def run(repeat: int = 3) -> dict[str, Any]:
    runs = [run_once() for _ in range(repeat)]
    same = all([stable(c) for c in x["cases"]] == [stable(c) for c in runs[0]["cases"]] for x in runs[1:])
    return {"runs": runs, "same_in_all_runs": same, "f6": f6(runs[0]["cases"]),
            "slots_left_after_each_case": max(c["slots_left"] for x in runs for c in x["cases"])}
