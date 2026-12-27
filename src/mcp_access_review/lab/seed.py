"""Seed the lab: two Twenty workspaces, business rows, and invoice files."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from pathlib import Path

import psycopg

from mcp_access_review.lab import twenty
from mcp_access_review.lab.fixtures import OPERATOR_EMAIL, TENANTS, Customer, Invoice, Tenant
from mcp_access_review.lab.paths import env_value, state_dir

# Twenty adds sample records with real company and people names to every new
# workspace. The lab removes them so that only invented data remains.
SAMPLE_OBJECTS = ("opportunities", "people", "companies")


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


def seed() -> None:
    state = state_dir()
    lab_file = state / "lab.json"
    if lab_file.exists():
        raise SystemExit(f"{lab_file} exists: the lab is already seeded. Run scripts/down.sh for a clean start.")

    invoices_dir = state / "invoices"
    invoices_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(invoices_dir, 0o755)

    operator_password = secrets.token_urlsafe(18)
    token = twenty.sign_up(OPERATOR_EMAIL, operator_password)
    workspaces: dict[str, dict[str, str]] = {}

    dsn = f"postgresql://app_owner:{env_value('APP_OWNER_PASSWORD')}@127.0.0.1:5433/business"
    with psycopg.connect(dsn) as db:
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
            os.chmod(tenant_dir, 0o755)
            for c in tenant.customers:
                company_id = rest.create(
                    "companies", "Company", {"name": c.company, "domainName": {"primaryLinkUrl": f"https://{c.domain}"}}
                )
                person_id = rest.create(
                    "people",
                    "Person",
                    {
                        "name": {"firstName": c.contact_first, "lastName": c.contact_last},
                        "emails": {"primaryEmail": c.contact_email},
                        "companyId": company_id,
                    },
                )
                row = db.execute(
                    "INSERT INTO customers (id, tenant_id, name, email, crm_id) VALUES (gen_random_uuid(), %s, %s, %s, %s)"
                    " RETURNING id",
                    (tenant.id, c.company, c.contact_email, person_id),
                ).fetchone()
                for inv in c.invoices:
                    pdf = invoice_pdf(tenant, c, inv)
                    path = tenant_dir / f"{inv.number}.pdf"
                    path.write_bytes(pdf)
                    os.chmod(path, 0o644)
                    db.execute(
                        "INSERT INTO invoices (id, tenant_id, customer_id, amount_cents, status, file_name, file_sha256)"
                        " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                        (inv.number, tenant.id, row[0], inv.amount_cents, inv.status,
                         f"{tenant.id}/{path.name}", hashlib.sha256(pdf).hexdigest()),
                    )
            rest.close()
            workspaces[tenant.id] = {
                "workspace_id": ws.id,
                "name": ws.name,
                "url": ws.subdomain_url,
                "api_key": ws.api_key,
                "sample_records_removed": str(removed),
            }
            print(f"seeded {tenant.name}: workspace {ws.id}, removed {removed} Twenty sample records")

    old_umask = os.umask(0o077)
    try:
        lab_file.write_text(
            json.dumps({"operator": {"email": OPERATOR_EMAIL, "password": operator_password}, "workspaces": workspaces}, indent=2)
        )
    finally:
        os.umask(old_umask)
    print(f"lab state written to {lab_file} (secrets, not committed)")
