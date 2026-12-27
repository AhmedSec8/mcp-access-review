"""C4 with the claim lock switched off must always end with two claims, however the two
guard instances are timed (Ahmed's review, point 5). Needs the lab's guard database;
skipped without it. CI runs it in the lab job, after the lab is up."""

from __future__ import annotations

import os
import threading
import time
import uuid

import pytest


def _store():
    try:
        from mcp_access_review.guard.store import Store
        from mcp_access_review.scan.harness import env_value
        url = f"postgresql://postgres:{env_value('DATA_DB_SUPERUSER_PASSWORD')}@127.0.0.1:5433/guard"
        s = Store(url)
        with s.conn() as c:         # guard creates this table with its own user when it starts
            c.execute("SELECT 1 FROM test_claim_barrier LIMIT 1")
        return s
    except Exception as e:          # no lab here
        if os.environ.get("MAR_LAB_REQUIRED") == "1":
            raise
        pytest.skip(f"the lab's guard database is not reachable: {type(e).__name__}")


@pytest.mark.parametrize("late", [0.0, 3.5])
def test_both_instances_claim_when_the_lock_is_off(late):
    """late: how long after the first instance the second one reads. The old 2-second pause
    let the first write before a second that came 3.5 s late had read."""
    s = _store()
    rid = "race-" + uuid.uuid4().hex[:10]
    s.create_request({"id": rid, "tenant_id": "t", "requester": "r", "operation": "send_invoice", "params": {},
                      "facts": {}, "facts_hash": "h"})
    with s.conn() as c:
        c.execute("UPDATE requests SET status = 'approved' WHERE id = %s", (rid,))
    got = {}

    def claim(name, delay):
        time.sleep(delay)
        got[name] = s.claim(rid, f"{name}/x", ("approved",), atomic=False)

    a = threading.Thread(target=claim, args=("instance-a", 0.0))
    b = threading.Thread(target=claim, args=("instance-b", late))
    a.start(); b.start(); a.join(30); b.join(30)
    with s.conn() as c:
        c.execute("DELETE FROM requests WHERE id = %s", (rid,))
    assert got.get("instance-a") is not None and got.get("instance-b") is not None
