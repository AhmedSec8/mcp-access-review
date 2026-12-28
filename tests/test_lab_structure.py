"""The structure fingerprint sees every kind of change that alters what the database does or who
may use it, and returns to the same value when the change is undone. Needs the lab's database;
skipped without it. CI runs it in the lab job, after the lab is up."""

from __future__ import annotations

import os

import pytest

CHANGES = {
    "column": ("ALTER TABLE invoices ADD COLUMN zz_c int", "ALTER TABLE invoices DROP COLUMN zz_c"),
    "default": ("ALTER TABLE invoices ALTER COLUMN currency SET DEFAULT 'EUR'",
                "ALTER TABLE invoices ALTER COLUMN currency SET DEFAULT 'USD'"),
    "constraint": ("ALTER TABLE invoices DROP CONSTRAINT invoices_amount_cents_check",
                   "ALTER TABLE invoices ADD CONSTRAINT invoices_amount_cents_check CHECK (amount_cents >= 0)"),
    "index": ("CREATE INDEX zz_i ON invoices (status)", "DROP INDEX zz_i"),
    "function": ("CREATE FUNCTION zz_f() RETURNS int LANGUAGE sql AS 'SELECT 1'", "DROP FUNCTION zz_f()"),
    "trigger": ("CREATE FUNCTION zz_g() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RETURN new; END';"
                " CREATE TRIGGER zz_t BEFORE UPDATE ON invoices FOR EACH ROW EXECUTE FUNCTION zz_g()",
                "DROP TRIGGER zz_t ON invoices; DROP FUNCTION zz_g()"),
    "view": ("CREATE VIEW zz_v AS SELECT id FROM invoices", "DROP VIEW zz_v"),
    "rights": ("GRANT SELECT ON invoices TO PUBLIC", "REVOKE SELECT ON invoices FROM PUBLIC"),
    "row security": ("ALTER TABLE invoices ENABLE ROW LEVEL SECURITY", "ALTER TABLE invoices DISABLE ROW LEVEL SECURITY"),
    "policy": ("CREATE POLICY zz_p ON invoices USING (true)", "DROP POLICY zz_p ON invoices"),
    "schema": ("CREATE SCHEMA zz_s", "DROP SCHEMA zz_s"),
    "role": ("CREATE ROLE zz_r LOGIN", "DROP ROLE zz_r"),
}


def _watch():
    try:
        from mcp_access_review.reconcile.capture import PgWatch
        from mcp_access_review.reconcile.run import business_url
        w = PgWatch("business", business_url(), ["*"], "business database")
        w.structure()
        return w
    except Exception as e:          # no lab here
        if os.environ.get("MAR_LAB_REQUIRED") == "1":
            raise
        pytest.skip(f"the lab's database is not reachable: {type(e).__name__}")


@pytest.mark.parametrize("kind", CHANGES)
def test_the_fingerprint_sees(kind):
    from mcp_access_review.reconcile.capture import structure_changes
    w = _watch()
    do, undo = CHANGES[kind]
    before, first = w.structure(), w.schema_fingerprint()
    with w._conn() as c:
        c.execute(do)
    try:
        after, second = w.structure(), w.schema_fingerprint()
    finally:
        with w._conn() as c:
            c.execute(undo)
    assert second != first
    assert structure_changes(before, after)
    # A right that was given and taken back leaves an explicit list where there was none: the same
    # rights, written another way. Everything else returns to the first value.
    if kind != "rights":
        assert w.schema_fingerprint() == first
