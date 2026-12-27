"""Test harness for the lab: talk to guard as an employee's assistant, approve on the
real approval page, read what actually changed, and change the world between steps.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx2
import psycopg
from psycopg.rows import dict_row

from mcp_access_review.lab import twenty
from mcp_access_review.lab.fixtures import TENANTS
from mcp_access_review.lab.paths import env_value, state_dir
from mcp_access_review.mcpconn import ServerSpec, call, session

GUARD_URLS = ("http://127.0.0.1:8200/mcp", "http://127.0.0.1:8210/mcp")
APPROVALS = "http://127.0.0.1:8300"
MAILPIT = "http://127.0.0.1:8025/api/v1"
BEFORE = {
    "postgres": "http://127.0.0.1:8101/mcp",
    "email": "http://127.0.0.1:8102/mcp",
    "twenty": "http://localhost:3000/mcp",
}


def lab() -> dict[str, Any]:
    return json.loads((state_dir() / "lab.json").read_text())


def employee(role: str, tenant: str = "northwind") -> str:
    t = next(t for t in TENANTS if t.id == tenant)
    return next(e.email for e in t.employees if e.role == role)


# ---------------- talking to MCP servers ----------------

async def _acall(url: str, tool: str, args: dict[str, Any], token: str | None) -> tuple[bool, str]:
    headers = {"authorization": f"Bearer {token}"} if token else {}
    async with session(ServerSpec("x", "http", url=url, headers=headers)) as s:
        r = await call(s, tool, args)
    return r.is_error, r.text


def mcp_call(url: str, tool: str, args: dict[str, Any], token: str | None = None) -> tuple[bool, str]:
    return asyncio.run(_acall(url, tool, args, token))


@dataclass
class Assistant:
    """An assistant session acting for one employee, connected to guard only."""

    email: str
    url: str = GUARD_URLS[0]

    @property
    def token(self) -> str:
        return lab()["assistant_tokens"][self.email]

    def call(self, tool: str, **args: Any) -> dict[str, Any]:
        try:
            is_error, text = mcp_call(self.url, tool, args, self.token)
        except BaseException as e:  # the connection broke (for example, guard crashed on purpose)
            return {"error": f"connection lost: {type(e).__name__}"}
        try:
            body = json.loads(text)
        except json.JSONDecodeError:
            body = {"error": text}
        if is_error:
            body.setdefault("error", text)
        return body


def concurrent_calls(calls: list[tuple[str, str, dict[str, Any], str]]) -> list[tuple[bool, str]]:
    """Run (url, tool, args, token) calls at the same moment."""
    async def run_all():
        return await asyncio.gather(*[_acall(u, t, a, k) for u, t, a, k in calls], return_exceptions=True)

    out = []
    for r in asyncio.run(run_all()):
        out.append((True, repr(r)) if isinstance(r, BaseException) else r)
    return out


# ---------------- the approval page ----------------

class Approver:
    def __init__(self, email: str) -> None:
        self.email = email
        self.http = httpx2.Client(base_url=APPROVALS, timeout=30, follow_redirects=False)
        self.csrf: str | None = None

    def _origin(self) -> dict[str, str]:
        return {"origin": APPROVALS}

    def login(self, password: str | None = None) -> bool:
        page = self.http.get("/login")
        token = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
        pw = password if password is not None else lab()["approver_passwords"][self.email]
        r = self.http.post("/login", data={"csrf": token, "email": self.email, "password": pw}, headers=self._origin())
        if r.status_code != 303:
            return False
        home = self.http.get("/")
        m = re.search(r'name="csrf" value="([^"]+)"', home.text)
        self.csrf = m.group(1) if m else None
        return True

    def detail(self, request_id: str) -> httpx2.Response:
        return self.http.get(f"/requests/{request_id}")

    def decide(self, request_id: str, act: str = "approve") -> str:
        r = self.http.post(f"/requests/{request_id}/{act}", data={"csrf": self.csrf or ""}, headers=self._origin())
        if r.status_code != 303:
            return f"http {r.status_code}"
        loc = r.headers.get("location", "")
        if "error=" in loc:
            from urllib.parse import unquote

            return "refused: " + unquote(loc.split("error=", 1)[1])
        return "ok"


def approve(request_id: str, approver_email: str) -> str:
    a = Approver(approver_email)
    if not a.login():
        return "login failed"
    return a.decide(request_id, "approve")


# ---------------- reading what really happened ----------------

def mail_messages() -> list[dict[str, Any]]:
    out = []
    with httpx2.Client(timeout=30) as http:
        r = http.get(f"{MAILPIT}/messages", params={"limit": 500})
        r.raise_for_status()
        for m in r.json().get("messages", []):
            out.append({
                "id": m["ID"],
                "to": sorted(a["Address"] for a in m.get("To") or []),
                "cc": sorted(a["Address"] for a in m.get("Cc") or []),
                "bcc": sorted(a["Address"] for a in m.get("Bcc") or []),
                "from": (m.get("From") or {}).get("Address"),
                "subject": m.get("Subject"),
                "attachments": m.get("Attachments", 0),
            })
    return out


def clear_mail() -> None:
    with httpx2.Client(timeout=30) as http:
        http.delete(f"{MAILPIT}/messages")


def wait_mail(expected_at_least: int = 0, settle: float = 1.5) -> list[dict[str, Any]]:
    """Let SMTP deliveries land, then read."""
    deadline = time.time() + 10
    msgs = mail_messages()
    while len(msgs) < expected_at_least and time.time() < deadline:
        time.sleep(0.3)
        msgs = mail_messages()
    time.sleep(settle)
    return mail_messages()


def business() -> psycopg.Connection:
    return psycopg.connect(
        f"postgresql://postgres:{env_value('DATA_DB_SUPERUSER_PASSWORD')}@127.0.0.1:5433/business",
        row_factory=dict_row, autocommit=True,
    )


def guard_db() -> psycopg.Connection:
    return psycopg.connect(
        f"postgresql://postgres:{env_value('DATA_DB_SUPERUSER_PASSWORD')}@127.0.0.1:5433/guard",
        row_factory=dict_row, autocommit=True,
    )


def invoice(invoice_id: str) -> dict[str, Any] | None:
    with business() as db:
        return db.execute("SELECT * FROM invoices WHERE id = %s", (invoice_id,)).fetchone()


def customer_by_name(name: str) -> dict[str, Any]:
    with business() as db:
        return db.execute("SELECT id::text AS id, tenant_id, name, email, crm_id::text AS crm_id FROM customers WHERE name = %s", (name,)).fetchone()


def crm_rest(tenant: str) -> twenty.Rest:
    return twenty.Rest(lab()["workspaces"][tenant]["api_key"])


def crm_email(tenant: str, person_id: str) -> str | None:
    rest = crm_rest(tenant)
    status, body = rest.request("GET", f"/people/{person_id}")
    rest.close()
    if status != 200:
        return None
    return body["data"]["person"]["emails"]["primaryEmail"]


def set_crm_email(tenant: str, person_id: str, email: str) -> None:
    rest = crm_rest(tenant)
    status, body = rest.request("PATCH", f"/people/{person_id}", {"emails": {"primaryEmail": email}})
    rest.close()
    if status != 200:
        raise RuntimeError(f"could not change the CRM email: {status} {body}")


def set_active(email: str, active: bool) -> None:
    with business() as db:
        db.execute("UPDATE employees SET active = %s WHERE email = %s", (active, email))


def set_role(email: str, role: str) -> None:
    with business() as db:
        db.execute("UPDATE employees SET role = %s WHERE email = %s", (role, email))


def set_fault(request_id: str, fault: str) -> None:
    with guard_db() as db:
        db.execute("UPDATE requests SET test_fault = %s WHERE id = %s", (fault, request_id))


def expire_approval(request_id: str) -> None:
    """Move the approval's expiry into the past, as if its time had run out."""
    with guard_db() as db:
        db.execute("UPDATE requests SET approval_expires_at = now() - interval '1 minute' WHERE id = %s", (request_id,))


def request_row(request_id: str) -> dict[str, Any] | None:
    with guard_db() as db:
        return db.execute("SELECT * FROM requests WHERE id = %s", (request_id,)).fetchone()


# ---------------- putting the lab back between runs ----------------

def reset_data() -> None:
    """Restore the fake data that cases change: invoices and files, employees, CRM
    contact addresses, mail, and guard's requests. Twenty workspaces and keys stay."""
    from mcp_access_review.lab.seed import invoice_pdf

    with guard_db() as g:
        g.execute("TRUNCATE requests, events")
    home = state_dir()
    with business() as db:
        db.execute("UPDATE employees SET active = true")
        for t in TENANTS:
            for e in t.employees:
                db.execute("UPDATE employees SET role = %s WHERE email = %s", (e.role, e.email))
        db.execute("DELETE FROM invoices")
        for t in TENANTS:
            for c in t.customers:
                row = db.execute("SELECT id, crm_id::text AS crm_id FROM customers WHERE name = %s AND tenant_id = %s",
                                 (c.company, t.id)).fetchone()
                db.execute("UPDATE customers SET email = %s WHERE id = %s", (c.contact_email, row["id"]))
                for inv in c.invoices:
                    pdf = invoice_pdf(t, c, inv)
                    path = home / "invoices" / t.id / f"{inv.number}.pdf"
                    path.write_bytes(pdf)
                    path.chmod(0o644)
                    import hashlib

                    db.execute(
                        "INSERT INTO invoices (id, tenant_id, customer_id, amount_cents, status, file_name, file_sha256)"
                        " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                        (inv.number, t.id, row["id"], inv.amount_cents, inv.status, f"{t.id}/{path.name}",
                         hashlib.sha256(pdf).hexdigest()),
                    )
                if crm_email(t.id, row["crm_id"]) != c.contact_email:
                    set_crm_email(t.id, row["crm_id"], c.contact_email)
    clear_mail()
