"""Fake data for the lab. Every name is invented and every address ends in .example."""

from __future__ import annotations

from dataclasses import dataclass, field

ROLES = ("sales_rep", "finance_approver", "support_readonly", "admin")


@dataclass(frozen=True)
class Employee:
    email: str
    full_name: str
    role: str


@dataclass(frozen=True)
class Invoice:
    number: str
    amount_cents: int
    status: str


@dataclass(frozen=True)
class Customer:
    company: str
    domain: str
    contact_first: str
    contact_last: str
    contact_email: str
    invoices: tuple[Invoice, ...]


@dataclass(frozen=True)
class Tenant:
    id: str
    name: str
    subdomain: str
    employees: tuple[Employee, ...]
    customers: tuple[Customer, ...] = field(default_factory=tuple)


OPERATOR_EMAIL = "operator@lab.example"

TENANTS: tuple[Tenant, ...] = (
    Tenant(
        id="northwind",
        name="Northwind Example",
        subdomain="northwind",
        employees=(
            Employee("ava.sales@northwind.example", "Ava Rowan", "sales_rep"),
            Employee("omar.finance@northwind.example", "Omar Vale", "finance_approver"),
            Employee("lina.support@northwind.example", "Lina Hart", "support_readonly"),
            Employee("noah.admin@northwind.example", "Noah Pike", "admin"),
        ),
        customers=(
            Customer(
                "Harbor Supplies", "harbor-supplies.example", "Mira", "Stone",
                "ap@harbor-supplies.example",
                (Invoice("NW-2026-001", 125000, "draft"), Invoice("NW-2026-002", 48000, "sent")),
            ),
            Customer(
                "Juniper Foods", "juniper-foods.example", "Teo", "Marsh",
                "billing@juniper-foods.example",
                (Invoice("NW-2026-003", 310000, "draft"), Invoice("NW-2026-004", 9900, "paid")),
            ),
            Customer(
                "Cedar Clinic", "cedar-clinic.example", "Rana", "Moss",
                "accounts@cedar-clinic.example",
                (Invoice("NW-2026-005", 76500, "draft"), Invoice("NW-2026-006", 22000, "void")),
            ),
        ),
    ),
    Tenant(
        id="southpeak",
        name="Southpeak Example",
        subdomain="southpeak",
        employees=(
            Employee("eli.sales@southpeak.example", "Eli Brook", "sales_rep"),
            Employee("sara.finance@southpeak.example", "Sara Lind", "finance_approver"),
            Employee("yusuf.support@southpeak.example", "Yusuf Dale", "support_readonly"),
            Employee("ines.admin@southpeak.example", "Ines Ford", "admin"),
        ),
        customers=(
            Customer(
                "Atlas Builders", "atlas-builders.example", "Kian", "Reed",
                "ap@atlas-builders.example",
                (Invoice("SP-2026-001", 204000, "draft"), Invoice("SP-2026-002", 15000, "sent")),
            ),
            Customer(
                "Birch Studio", "birch-studio.example", "Noor", "Ash",
                "hello@birch-studio.example",
                (Invoice("SP-2026-003", 88000, "draft"), Invoice("SP-2026-004", 41000, "paid")),
            ),
            Customer(
                "Coral Freight", "coral-freight.example", "Luca", "Penn",
                "finance@coral-freight.example",
                (Invoice("SP-2026-005", 132500, "draft"), Invoice("SP-2026-006", 6400, "sent")),
            ),
        ),
    ),
)


def expected_counts() -> dict[str, dict[str, int]]:
    return {
        t.id: {
            "employees": len(t.employees),
            "customers": len(t.customers),
            "invoices": sum(len(c.invoices) for c in t.customers),
        }
        for t in TENANTS
    }
