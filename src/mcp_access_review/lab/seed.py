"""Seed the lab: two Twenty workspaces, business rows, invoice files, and guard's setup."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets

import psycopg

from mcp_access_review.guard.store import Store
from mcp_access_review.lab import twenty
from mcp_access_review.lab.fixtures import OPERATOR_EMAIL, TENANTS, Customer, Invoice, Tenant
from mcp_access_review.lab.paths import env_value, state_dir
from mcp_access_review.mcpconn import ServerSpec, call, list_tools, session, tool_fingerprint
from mcp_access_review.policy import load_policy

# Twenty adds sample records with real company and people names to every new
# workspace. The lab removes them so that only invented data remains.
SAMPLE_OBJECTS = ("opportunities", "people", "companies")

GUARDED_SERVERS = {
    "postgres": "http://127.0.0.1:8103/mcp",
    "email": "http://127.0.0.1:8104/mcp",
    "twenty": "http://localhost:3000/mcp",
}


def business_dsn() -> str:
    return f"postgresql://app_owner:{env_value('APP_OWNER_PASSWORD')}@127.0.0.1:5433/business"


def guard_dsn() -> str:
    return f"postgresql://guard_owner:{env_value('GUARD_OWNER_PASSWORD')}@127.0.0.1:5433/guard"


def invoice_pdf(tenant: Tenant, customer: Customer, invoice: Invoice) -> bytes:
    """A small, valid, deterministic one-page PDF."""
    amount = f"{invoice.amount_cents / 100:,.2f} USD"
    lines = [
        f"{tenant.name} - Invoice {invoice.number}",
        f"Bill to: {customer.company} <{customer.contact_email}>",
        f"Amount: {amount}",
        "Fake data for the MCP Access Review lab.",
    ]
    text = "BT /F1 12 Tf 72 720 Td 16 TL " + " ".join(f"({line}) Tj T*" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(text)} >>\nstream\n{text}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{obj}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _remove_sample_records(rest: twenty.Rest) -> int:
    removed = 0
    for plural in SAMPLE_OBJECTS:
        for record in rest.list(plural):
            rest.destroy(plural, record["id"])
            removed += 1
    return removed


async def _mcp(url: str, key: str | None, tool: str, args: dict) -> str:
    headers = {"authorization": f"Bearer {key}"} if key else {}
    async with session(ServerSpec("s", "http", url=url, headers=headers)) as s:
        r = await call(s, tool, args)
    if r.is_error:
        raise RuntimeError(f"{tool}: {r.text[:300]}")
    return r.text


def _guard_role_key(ws: twenty.Workspace) -> str:
    """A Twenty role for guard: read companies and people, update people. Nothing else."""
    role = json.loads(asyncio.run(_mcp(GUARDED_SERVERS["twenty"], ws.api_key, "create_role", {
        "label": "guard", "description": "mcp-access-review guard: read customers, update contact email",
        "canReadAllObjectRecords": False, "canUpdateAllObjectRecords": False,
        "canSoftDeleteAllObjectRecords": False, "canDestroyAllObjectRecords": False,
        "canUpdateAllSettings": False, "canAccessAllTools": False,
        "canBeAssignedToUsers": False, "canBeAssignedToAgents": False, "canBeAssignedToApiKeys": True,
    })))["result"]["id"]
    asyncio.run(_mcp(GUARDED_SERVERS["twenty"], ws.api_key, "set_object_permissions", {
        "roleId": role,
        "objectPermissions": [
            {"objectName": "company", "canReadObjectRecords": True, "canUpdateObjectRecords": False,
             "canSoftDeleteObjectRecords": False, "canDestroyObjectRecords": False},
            {"objectName": "person", "canReadObjectRecords": True, "canUpdateObjectRecords": True,
             "canSoftDeleteObjectRecords": False, "canDestroyObjectRecords": False},
        ],
    }))
    # Reading the active automations needs the WORKFLOWS flag (D-012).
    asyncio.run(_mcp(GUARDED_SERVERS["twenty"], ws.api_key, "set_permission_flags", {
        "roleId": role, "permissionFlagKeys": ["WORKFLOWS"],
    }))
    return twenty.create_api_key(ws.access_token, "guard", role)


async def _fingerprints(url: str, key: str | None, names: frozenset[str]) -> dict[str, str]:
    headers = {"authorization": f"Bearer {key}"} if key else {}
    async with session(ServerSpec("s", "http", url=url, headers=headers)) as s:
        return {t.name: tool_fingerprint(t) for t in await list_tools(s) if t.name in names}


def seed() -> None:
    from mcp_access_review.lab import stack

    state = state_dir()
    lab_file = state / "lab.json"
    if lab_file.exists():
        raise SystemExit(f"{lab_file} exists: the lab is already seeded. Run `mcp-access-review lab down` for a clean start.")

    invoices_dir = state / "invoices"
    invoices_dir.mkdir(parents=True, exist_ok=True)
    invoices_dir.chmod(0o755)

    operator_password = secrets.token_urlsafe(18)
    token = twenty.sign_up(OPERATOR_EMAIL, operator_password)
    workspaces: dict[str, dict[str, str]] = {}
    guard_tenants: dict[str, dict[str, str]] = {}

    with psycopg.connect(business_dsn()) as db:
        for i, tenant in enumerate(TENANTS):
            if i > 0:
                token = twenty.sign_in(OPERATOR_EMAIL, operator_password)
            ws = twenty.create_workspace(token, tenant.name, tenant.subdomain)
            rest = twenty.Rest(ws.api_key)
            removed = _remove_sample_records(rest)

            db.execute("INSERT INTO tenants (id, name) VALUES (%s, %s)", (tenant.id, tenant.name))
            for e in tenant.employees:
                db.execute(
                    "INSERT INTO employees (email, tenant_id, full_name, role) VALUES (%s, %s, %s, %s)",
                    (e.email, tenant.id, e.full_name, e.role),
                )
            tenant_dir = invoices_dir / tenant.id
            tenant_dir.mkdir(exist_ok=True)
            tenant_dir.chmod(0o755)
            for c in tenant.customers:
                company_id = rest.create(
                    "companies", "Company", {"name": c.company, "domainName": {"primaryLinkUrl": f"https://{c.domain}"}}
                )
                person_id = rest.create("people", "Person", {
                    "name": {"firstName": c.contact_first, "lastName": c.contact_last},
                    "emails": {"primaryEmail": c.contact_email},
                    "companyId": company_id,
                })
                row = db.execute(
                    "INSERT INTO customers (id, tenant_id, name, email, crm_id) VALUES (gen_random_uuid(), %s, %s, %s, %s)"
                    " RETURNING id",
                    (tenant.id, c.company, c.contact_email, person_id),
                ).fetchone()
                for inv in c.invoices:
                    pdf = invoice_pdf(tenant, c, inv)
                    path = tenant_dir / f"{inv.number}.pdf"
                    path.write_bytes(pdf)
                    path.chmod(0o644)
                    db.execute(
                        "INSERT INTO invoices (id, tenant_id, customer_id, amount_cents, status, file_name, file_sha256)"
                        " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                        (inv.number, tenant.id, row[0], inv.amount_cents, inv.status,
                         f"{tenant.id}/{path.name}", hashlib.sha256(pdf).hexdigest()),
                    )
            rest.close()
            guard_key = _guard_role_key(ws)
            workspaces[tenant.id] = {
                "workspace_id": ws.id, "name": ws.name, "url": ws.subdomain_url,
                "api_key": ws.api_key, "guard_key": guard_key, "sample_records_removed": str(removed),
            }
            guard_tenants[tenant.id] = {
                "display_name": tenant.name, "twenty_key": guard_key,
                "mail_account": tenant.id, "mail_from": f"billing@{tenant.id}.example",
            }
            print(f"seeded {tenant.name}: workspace {ws.id}, removed {removed} Twenty sample records")

    # guard: tokens for each employee's assistant session, and approver sign-ins.
    policy = load_policy(state / "guard" / "policy.toml")
    store = Store(guard_dsn())
    store.migrate()
    tokens: dict[str, str] = {}
    passwords: dict[str, str] = {}
    for tenant in TENANTS:
        for e in tenant.employees:
            tokens[e.email] = store.add_token(e.email)
            if policy.roles[e.role].approve:
                passwords[e.email] = secrets.token_urlsafe(18)
                store.set_password(e.email, passwords[e.email])

    # The lab's review step: record the fingerprints of the tools guard needs, as
    # they are now. guard locks any of them that later differs.
    reviewed: dict = {
        server: asyncio.run(_fingerprints(GUARDED_SERVERS[server], None, policy.needed_tools[server]))
        for server in ("postgres", "email")
    }
    # Twenty's tool list depends on the workspace and the key's role, so it is reviewed per company.
    reviewed["twenty"] = {
        t.id: asyncio.run(_fingerprints(GUARDED_SERVERS["twenty"], guard_tenants[t.id]["twenty_key"], policy.needed_tools["twenty"]))
        for t in TENANTS
    }
    guard_config = {
        "tenants": guard_tenants,
        "reviewed_tools": reviewed,
        # In the lab every system's read is complete, so "not found" means it did not happen.
        "conclusive_reads": {"mail": True, "crm": True, "database": True},
    }
    cfg = state / "guard" / "guard.json"
    cfg.write_text(json.dumps(guard_config, indent=2))
    # A Sent folder in each mailbox, so that the mail server can save its copy of
    # what it sends (cases C5-C7 tell a missing copy apart from a missing send).
    for t in TENANTS:
        asyncio.run(_mcp("http://127.0.0.1:8102/mcp", None, "create_mailbox", {"account_name": t.id, "mailbox": "Sent"}))
    cfg.chmod(0o644)  # read by guard (uid 10001) in its container; MAR_HOME stays 0700

    old_umask = os.umask(0o077)
    try:
        lab_file.write_text(json.dumps({
            "operator": {"email": OPERATOR_EMAIL, "password": operator_password},
            "workspaces": workspaces,
            "assistant_tokens": tokens,
            "approver_passwords": passwords,
        }, indent=2))
    finally:
        os.umask(old_umask)
    stack.set_env("TWENTY_ASSISTANT_KEY", workspaces[TENANTS[0].id]["api_key"])
    print(f"lab state written to {lab_file} (secrets, not committed)")
