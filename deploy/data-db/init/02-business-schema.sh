#!/bin/sh
# Business schema for the two fake companies. Rows are added by the seed step.
# sourced by the postgres entrypoint, which already runs with -e
PGPASSWORD="$APP_OWNER_PASSWORD" psql -v ON_ERROR_STOP=1 -U app_owner -d business <<'SQL'
CREATE TABLE tenants (
  id    text PRIMARY KEY,
  name  text NOT NULL
);
CREATE TABLE employees (
  email      text PRIMARY KEY,
  tenant_id  text NOT NULL REFERENCES tenants(id),
  full_name  text NOT NULL,
  role       text NOT NULL CHECK (role IN ('sales_rep','finance_approver','support_readonly','admin')),
  active     boolean NOT NULL DEFAULT true
);
CREATE TABLE customers (
  id         uuid PRIMARY KEY,
  tenant_id  text NOT NULL REFERENCES tenants(id),
  name       text NOT NULL,
  email      text NOT NULL,
  crm_id     uuid
);
CREATE TABLE invoices (
  id           text PRIMARY KEY,
  tenant_id    text NOT NULL REFERENCES tenants(id),
  customer_id  uuid NOT NULL REFERENCES customers(id),
  amount_cents integer NOT NULL CHECK (amount_cents > 0),
  currency     text NOT NULL DEFAULT 'USD',
  status       text NOT NULL CHECK (status IN ('draft','sent','paid','void')),
  file_name    text NOT NULL,
  file_sha256  text NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON customers (tenant_id);
CREATE INDEX ON invoices (tenant_id);
SQL
