"""guard's state in PostgreSQL: requests, tokens, approver logins, sessions, audit log."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from contextlib import contextmanager
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
  id                   text PRIMARY KEY,
  tenant_id            text NOT NULL,
  requester            text NOT NULL,
  operation            text NOT NULL,
  params               jsonb NOT NULL,
  facts                jsonb NOT NULL,
  facts_hash           text NOT NULL,
  status               text NOT NULL CHECK (status IN
                         ('pending','approved','rejected','expired','executing','executed','partial','not_executed','refused','unknown')),
  created_at           timestamptz NOT NULL DEFAULT now(),
  approver             text,
  approved_at          timestamptz,
  approval_expires_at  timestamptz,
  claimed_by           text,
  lease_until          timestamptz,
  attempts             integer NOT NULL DEFAULT 0,
  finished_at          timestamptz,
  outcome              jsonb,
  test_fault           text
);
-- 'partial' and 'not_executed' came with the mail delivery check (C6, C7), 'expired' with 0.2; widen an older table.
ALTER TABLE requests DROP CONSTRAINT IF EXISTS requests_status_check;
ALTER TABLE requests ADD CONSTRAINT requests_status_check CHECK (status IN
  ('pending','approved','rejected','expired','executing','executed','partial','not_executed','refused','unknown'));
-- Used only by the lab's test path with the claim lock switched off (C4); empty otherwise.
CREATE TABLE IF NOT EXISTS test_claim_barrier (
  request_id text,
  claimer    text,
  PRIMARY KEY (request_id, claimer)
);
CREATE TABLE IF NOT EXISTS events (
  id          bigserial PRIMARY KEY,
  request_id  text,
  at          timestamptz NOT NULL DEFAULT now(),
  actor       text NOT NULL,
  event       text NOT NULL,
  detail      jsonb NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS assistant_tokens (
  token_hash  text PRIMARY KEY,
  employee    text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS approver_logins (
  employee       text PRIMARY KEY,
  password_hash  text NOT NULL,
  failed         integer NOT NULL DEFAULT 0,
  locked_until   timestamptz
);
CREATE TABLE IF NOT EXISTS calls (
  employee  text NOT NULL,
  minute    timestamptz NOT NULL,
  n         integer NOT NULL,
  PRIMARY KEY (employee, minute)
);
CREATE TABLE IF NOT EXISTS sessions (
  id_hash     text PRIMARY KEY,
  employee    text NOT NULL,
  csrf        text NOT NULL,
  expires_at  timestamptz NOT NULL
);
"""


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1)
    return hmac.compare_digest(digest.hex(), digest_hex)


_DUMMY_HASH = hash_password("timing-equaliser")


WRONG_PASSWORDS = 5


class Store:
    def __init__(self, url: str) -> None:
        self.url = url

    @contextmanager
    def conn(self) -> Iterator[psycopg.Connection]:
        with psycopg.connect(self.url, row_factory=dict_row, autocommit=True) as c:
            yield c

    def migrate(self) -> None:
        with self.conn() as c:
            # Two guard processes may start together; the advisory lock serialises this.
            c.execute("SELECT pg_advisory_lock(424242)")
            try:
                c.execute(SCHEMA)
            finally:
                c.execute("SELECT pg_advisory_unlock(424242)")

    # ---- audit log ----
    def event(self, request_id: str | None, actor: str, event: str, detail: dict[str, Any] | None = None) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO events (request_id, actor, event, detail) VALUES (%s, %s, %s, %s)",
                (request_id, actor, event, Jsonb(detail or {})),
            )

    # ---- requests ----
    def create_request(self, row: dict[str, Any], waiting_at_most: int) -> bool:
        """False if this employee already has that many requests waiting. Counted and written under one lock,
        so requests that arrive together, at any number of guard processes, cannot pass the limit."""
        with self.conn() as c, c.transaction():
            c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))", (row["requester"],))
            waiting = c.execute("SELECT count(*) AS n FROM requests WHERE requester = %s AND status = 'pending'", (row["requester"],)).fetchone()["n"]
            if waiting >= waiting_at_most:
                return False
            c.execute(
                "INSERT INTO requests (id, tenant_id, requester, operation, params, facts, facts_hash, status)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending')",
                (row["id"], row["tenant_id"], row["requester"], row["operation"], Jsonb(row["params"]),
                 Jsonb(row["facts"]), row["facts_hash"]),
            )
            return True

    def expire_pending(self, operation: str, minutes: int) -> list[str]:
        """A request nobody decided on does not wait for ever."""
        with self.conn() as c:
            rows = c.execute(
                "UPDATE requests SET status = 'expired', finished_at = now() WHERE status = 'pending' AND operation = %s"
                " AND created_at < now() - make_interval(mins => %s) RETURNING id", (operation, minutes)).fetchall()
        for r in rows:
            self.event(r["id"], "guard", "expired", {"after_minutes": minutes})
        return [r["id"] for r in rows]

    def count_call(self, employee: str) -> int:
        """This employee's calls in the running minute, this one included; one counter for all guard processes."""
        with self.conn() as c:
            n = c.execute(
                "INSERT INTO calls (employee, minute, n) VALUES (%s, date_trunc('minute', now()), 1)"
                " ON CONFLICT (employee, minute) DO UPDATE SET n = calls.n + 1 RETURNING n", (employee,)).fetchone()["n"]
            if n == 1:
                c.execute("DELETE FROM calls WHERE minute < now() - interval '1 hour'")
            return n

    def get(self, request_id: str) -> dict[str, Any] | None:
        with self.conn() as c:
            return c.execute("SELECT * FROM requests WHERE id = %s", (request_id,)).fetchone()

    def pending_for_tenant(self, tenant_id: str, limit: int, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        """One page of the waiting requests, the oldest first, and how many there are."""
        with self.conn() as c:
            n = c.execute("SELECT count(*) AS n FROM requests WHERE tenant_id = %s AND status = 'pending'", (tenant_id,)).fetchone()["n"]
            rows = c.execute(
                "SELECT * FROM requests WHERE tenant_id = %s AND status = 'pending' ORDER BY created_at, id LIMIT %s OFFSET %s",
                (tenant_id, limit, offset)).fetchall()
            return rows, n

    def recent_for_tenant(self, tenant_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self.conn() as c:
            return c.execute(
                "SELECT * FROM requests WHERE tenant_id = %s ORDER BY created_at DESC LIMIT %s", (tenant_id, limit)
            ).fetchall()

    def approve(self, request_id: str, approver: str, ttl_minutes: int) -> bool:
        with self.conn() as c:
            row = c.execute(
                "UPDATE requests SET status = 'approved', approver = %s, approved_at = now(),"
                " approval_expires_at = now() + make_interval(mins => %s)"
                " WHERE id = %s AND status = 'pending' RETURNING id",
                (approver, ttl_minutes, request_id),
            ).fetchone()
            return row is not None

    def reject(self, request_id: str, approver: str) -> bool:
        with self.conn() as c:
            row = c.execute(
                "UPDATE requests SET status = 'rejected', approver = %s, finished_at = now()"
                " WHERE id = %s AND status = 'pending' RETURNING id",
                (approver, request_id),
            ).fetchone()
            return row is not None

    def claim(self, request_id: str, claimer: str, allowed_statuses: tuple[str, ...], atomic: bool = True) -> dict[str, Any] | None:
        """Step 6: one UPDATE moves the request to 'executing', so only one caller wins."""
        with self.conn() as c:
            if atomic:
                return c.execute(
                    "UPDATE requests SET status = 'executing', claimed_by = %s, lease_until = now() + interval '5 minutes',"
                    " attempts = attempts + 1 WHERE id = %s AND status = ANY(%s) RETURNING *",
                    (claimer, request_id, list(allowed_statuses)),
                ).fetchone()
            # Test-only path used to prove the atomic claim matters: read, then write, as code
            # without a lock does. A barrier in the database holds every caller between the read and
            # the write until a second guard instance has also read, so the race happens every time
            # and not only when the timing is right (C4).
            row = c.execute("SELECT * FROM requests WHERE id = %s", (request_id,)).fetchone()
            if not row or row["status"] not in allowed_statuses:
                return None
            self._race_barrier(c, request_id, claimer)
            c.execute(
                "UPDATE requests SET status = 'executing', claimed_by = %s, lease_until = now() + interval '5 minutes',"
                " attempts = attempts + 1 WHERE id = %s",
                (claimer, request_id),
            )
            return c.execute("SELECT * FROM requests WHERE id = %s", (request_id,)).fetchone()

    BARRIER_TIMEOUT = 60.0

    def _race_barrier(self, c: psycopg.Connection, request_id: str, claimer: str) -> None:
        import time

        c.execute("INSERT INTO test_claim_barrier VALUES (%s, %s) ON CONFLICT DO NOTHING", (request_id, claimer))
        end = time.monotonic() + self.BARRIER_TIMEOUT
        while time.monotonic() < end:
            n = c.execute("SELECT count(*) AS n FROM test_claim_barrier WHERE request_id = %s",
                          (request_id,)).fetchone()["n"]
            if n >= 2:
                return
            time.sleep(0.05)

    def reclaim_stale(self, request_id: str, claimer: str, my_prefix: str) -> dict[str, Any] | None:
        """Take over an 'executing' request whose owner died (lease over, or my own earlier boot)."""
        with self.conn() as c:
            return c.execute(
                "UPDATE requests SET claimed_by = %s, lease_until = now() + interval '5 minutes'"
                " WHERE id = %s AND status = 'executing'"
                " AND (lease_until < now() OR (claimed_by LIKE %s AND claimed_by <> %s)) RETURNING *",
                (claimer, request_id, my_prefix + "/%", claimer),
            ).fetchone()

    def renew_lease(self, request_id: str, claimer: str) -> bool:
        """Right before acting: extend the lease, and stop if another instance has taken the request over."""
        with self.conn() as c:
            row = c.execute(
                "UPDATE requests SET lease_until = now() + interval '5 minutes'"
                " WHERE id = %s AND status = 'executing' AND claimed_by = %s RETURNING id",
                (request_id, claimer),
            ).fetchone()
            return row is not None

    def stale_executing(self, my_prefix: str, claimer: str) -> list[str]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT id FROM requests WHERE status = 'executing'"
                " AND (lease_until < now() OR (claimed_by LIKE %s AND claimed_by <> %s))",
                (my_prefix + "/%", claimer),
            ).fetchall()
            return [r["id"] for r in rows]

    def finish(self, request_id: str, status: str, outcome: dict[str, Any]) -> None:
        with self.conn() as c:
            c.execute(
                "UPDATE requests SET status = %s, outcome = %s, finished_at = now(), lease_until = NULL WHERE id = %s",
                (status, Jsonb(outcome), request_id),
            )

    def take_fault(self, request_id: str, name: str) -> bool:
        with self.conn() as c:
            row = c.execute(
                "UPDATE requests SET test_fault = NULL WHERE id = %s AND test_fault = %s RETURNING id", (request_id, name)
            ).fetchone()
            return row is not None

    # ---- assistant tokens ----
    def employee_for_token(self, token: str) -> str | None:
        with self.conn() as c:
            row = c.execute("SELECT employee FROM assistant_tokens WHERE token_hash = %s", (token_hash(token),)).fetchone()
            return row["employee"] if row else None

    def add_token(self, employee: str) -> str:
        token = "mar_" + secrets.token_urlsafe(32)
        with self.conn() as c:
            c.execute("INSERT INTO assistant_tokens (token_hash, employee) VALUES (%s, %s)", (token_hash(token), employee))
        return token

    # ---- approver logins and sessions ----
    def set_password(self, employee: str, password: str) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO approver_logins (employee, password_hash) VALUES (%s, %s)"
                " ON CONFLICT (employee) DO UPDATE SET password_hash = EXCLUDED.password_hash, failed = 0, locked_until = NULL",
                (employee, hash_password(password)),
            )

    def check_login(self, employee: str, password: str) -> bool:
        """Five wrong passwords close the sign-in for 15 minutes. The try is counted before the password is checked,
        so tries that arrive together cannot pass the limit."""
        with self.conn() as c:
            row = c.execute(
                "UPDATE approver_logins SET"
                " failed = CASE WHEN locked_until IS NULL THEN failed + 1 ELSE 1 END,"
                " locked_until = CASE WHEN locked_until IS NULL AND failed + 1 >= %s THEN now() + interval '15 minutes' END"
                " WHERE employee = %s AND (locked_until IS NULL OR locked_until <= now()) RETURNING password_hash",
                (WRONG_PASSWORDS, employee),
            ).fetchone()
            if not row:
                verify_password(password, _DUMMY_HASH)  # same work as a real check, so timing tells nothing
                return False
            if not verify_password(password, row["password_hash"]):
                return False
            c.execute("UPDATE approver_logins SET failed = 0, locked_until = NULL WHERE employee = %s", (employee,))
            return True

    def new_session(self, employee: str) -> tuple[str, str]:
        sid = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        with self.conn() as c:
            c.execute("DELETE FROM sessions WHERE expires_at < now()")
            c.execute(
                "INSERT INTO sessions (id_hash, employee, csrf, expires_at) VALUES (%s, %s, %s, now() + interval '30 minutes')",
                (token_hash(sid), employee, csrf),
            )
        return sid, csrf

    def session(self, sid: str) -> dict[str, Any] | None:
        with self.conn() as c:
            return c.execute(
                "SELECT employee, csrf FROM sessions WHERE id_hash = %s AND expires_at > now()", (token_hash(sid),)
            ).fetchone()

    def end_session(self, sid: str) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM sessions WHERE id_hash = %s", (token_hash(sid),))


def canonical_hash(facts: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(facts, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
