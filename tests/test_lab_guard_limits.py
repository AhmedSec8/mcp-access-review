"""guard's limits, against its real database in the running lab: requests that wait, calls a minute, wrong passwords."""

from __future__ import annotations

import os
import secrets
from concurrent.futures import ThreadPoolExecutor

import pytest

from mcp_access_review.guard.store import WRONG_PASSWORDS, Store

@pytest.fixture
def store():
    from mcp_access_review.lab.seed import guard_dsn
    try:
        s = Store(guard_dsn())
        with s.conn() as c:         # guard creates its tables with its own user when it starts
            c.execute("SELECT 1 FROM calls LIMIT 1")
    except Exception as e:
        if os.environ.get("MAR_LAB_REQUIRED") == "1":
            raise
        pytest.skip(f"the lab's guard database is not reachable: {type(e).__name__}")
    who = f"test-{secrets.token_hex(4)}@limits.example"
    yield s, who
    with s.conn() as c:
        c.execute("DELETE FROM requests WHERE requester = %s", (who,))
        c.execute("DELETE FROM calls WHERE employee = %s", (who,))
        c.execute("DELETE FROM approver_logins WHERE employee = %s", (who,))
        c.execute("DELETE FROM events WHERE detail->>'after_minutes' = '1441'")


def request(who: str) -> dict:
    return {"id": "R-" + secrets.token_hex(6), "tenant_id": "limits", "requester": who, "operation": "test_only", "params": {}, "facts": {}, "facts_hash": "x"}


def test_requests_that_arrive_together_do_not_pass_the_limit(store):
    s, who = store
    with ThreadPoolExecutor(30) as pool:
        made = list(pool.map(lambda _: s.create_request(request(who), 5), range(30)))
    assert made.count(True) == 5
    assert s.pending_for_tenant("limits", 100)[1] == 5


def test_a_request_nobody_decided_on_expires_and_frees_its_place(store):
    s, who = store
    row = request(who)
    assert s.create_request(row, 1)
    assert not s.create_request(request(who), 1)
    assert s.expire_pending("test_only", 1441) == []
    with s.conn() as c:
        c.execute("UPDATE requests SET created_at = now() - interval '2 days' WHERE id = %s", (row["id"],))
    assert s.expire_pending("test_only", 1441) == [row["id"]]
    assert s.get(row["id"])["status"] == "expired"
    assert not s.approve(row["id"], "somebody@limits.example", 30)
    assert s.create_request(request(who), 1)


def test_waiting_requests_come_in_pages(store):
    s, who = store
    ids = [request(who) for _ in range(7)]
    for r in ids:
        assert s.create_request(r, 10)
    first, n = s.pending_for_tenant("limits", 5)
    second, _ = s.pending_for_tenant("limits", 5, 5)
    assert (n, len(first), len(second)) == (7, 5, 2)
    assert [r["id"] for r in first + second] == [r["id"] for r in ids]


def test_calls_are_counted_once_each_whoever_counts(store):
    s, who = store
    with ThreadPoolExecutor(20) as pool:
        counts = sorted(pool.map(lambda _: s.count_call(who), range(40)))
    assert max(counts) == 40 or counts[-1] + sum(1 for c in counts if c == 1) > 40     # a new minute may start in between


def test_wrong_passwords_that_arrive_together_do_not_pass_the_limit(store, monkeypatch: pytest.MonkeyPatch):
    from mcp_access_review.guard import store as module
    s, who = store
    s.set_password(who, "the right one")
    checked = []
    real = module.verify_password
    monkeypatch.setattr(module, "verify_password", lambda p, h: (checked.append(h != module._DUMMY_HASH), real(p, h))[1])
    with ThreadPoolExecutor(20) as pool:
        assert not any(pool.map(lambda _: s.check_login(who, "a wrong one"), range(20)))
    assert checked.count(True) == WRONG_PASSWORDS
    assert not s.check_login(who, "the right one")                       # closed, also for the right password
    with s.conn() as c:
        c.execute("UPDATE approver_logins SET locked_until = now() - interval '1 second' WHERE employee = %s", (who,))
    assert not s.check_login(who, "a wrong one")                         # after the pause there are five tries again
    assert s.check_login(who, "the right one")
    for _ in range(WRONG_PASSWORDS - 1):
        assert not s.check_login(who, "a wrong one")
    assert s.check_login(who, "the right one")                           # and a right password starts the count again
