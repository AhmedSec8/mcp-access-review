"""Fast checks of the parts that need no lab. The lab itself is tested by `demo`."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from mcp_access_review.config import ConfigError, is_local_host, load_project
from mcp_access_review.guard.hooks import disabled
from mcp_access_review.guard.store import canonical_hash, hash_password, verify_password
from mcp_access_review.inventory import classify, diff_lock, mismatches
from mcp_access_review.lab.paths import DEPLOY_DIR
from mcp_access_review.policy import PolicyError, load_policy


def test_lab_policy_loads_and_separates_roles():
    p = load_policy(DEPLOY_DIR / "guard" / "policy.toml")
    assert p.can_request("sales_rep", "send_invoice")
    assert not p.can_approve("sales_rep", "send_invoice")
    assert p.can_approve("finance_approver", "delete_void_invoices")
    assert not p.can_read("support_readonly", "invoices")
    assert sum(len(v) for v in p.needed_tools.values()) == 6


def test_policy_rejects_unknown_operation(tmp_path: Path):
    f = tmp_path / "p.toml"
    f.write_text('[operations.a]\nsystem = "mail"\n[roles.r]\nrequest = ["b"]\n')
    with pytest.raises(PolicyError):
        load_policy(f)


def test_classify_exact_beats_pattern():
    rules = {"s": {"delete_*": "delete", "delete_view": "write"}}
    assert classify("s", "delete_view", rules) == ("write", "exact")
    assert classify("s", "delete_records", rules)[0] == "delete"
    assert classify("s", "other", rules) == ("unreviewed", "none")


def test_mismatch_read_only_hint_that_writes():
    assert mismatches("execute", {"read_only_hint": True}) == ["marked read-only, but its effect is execute"]
    assert mismatches("send", {"destructive_hint": False})[0].startswith("marked not destructive")
    assert mismatches("read", {"read_only_hint": True}) == []


def test_lock_diff_finds_new_changed_removed():
    inv = {"tools": [{"server": "s", "name": "a", "fingerprint": "1"}, {"server": "s", "name": "b", "fingerprint": "9"}]}
    d = diff_lock(inv, {"s": {"b": "2", "c": "3"}})
    assert d == {"new": ["s.a"], "changed": ["s.b"], "removed": ["s.c"]}


def test_remote_server_needs_explicit_ownership(tmp_path: Path):
    f = tmp_path / "mar.toml"
    f.write_text(textwrap.dedent('''
        [project]
        name = "x"
        [[servers]]
        name = "far"
        url = "https://crm.example.com/mcp"
    '''))
    with pytest.raises(ConfigError):
        load_project(f)
    f.write_text(f.read_text().replace('name = "x"', 'name = "x"\ni_own_this_test_instance = true'))
    assert load_project(f).servers[0].name == "far"


def test_local_hosts():
    assert is_local_host("127.0.0.1") and is_local_host("localhost") and is_local_host("::1")
    assert not is_local_host("10.0.0.5") and not is_local_host("example.com")


def test_password_hash_roundtrip():
    h = hash_password("correct horse")
    assert verify_password("correct horse", h)
    assert not verify_password("wrong", h)


def test_canonical_hash_ignores_key_order():
    assert canonical_hash({"a": 1, "b": [1, 2]}) == canonical_hash({"b": [1, 2], "a": 1})


def test_protections_cannot_be_switched_off_without_test_hooks(monkeypatch):
    monkeypatch.delenv("MAR_TEST_HOOKS", raising=False)
    monkeypatch.setenv("MAR_DISABLE", "approval_required")
    assert not disabled("approval_required")
    monkeypatch.setenv("MAR_TEST_HOOKS", "1")
    assert disabled("approval_required")


def test_duplicate_tool_name_never_matches_lock():
    from mcp_access_review.inventory import diff_lock, lock_from
    inv = {"tools": [{"server": "s", "name": "t", "fingerprint": "a"}]}
    lock = lock_from(inv)
    twice = {"tools": [{"server": "s", "name": "t", "fingerprint": "b"}, {"server": "s", "name": "t", "fingerprint": "a"}]}
    assert diff_lock(twice, lock)["changed"] == ["s.t"]


def test_server_text_is_printed_without_control_characters():
    from mcp_access_review.inventory import _safe
    assert "\x1b" not in _safe("delete_x\x1b[8m hidden")
    assert _safe("plain") == "plain"


# ---- reconcile: judge, evidence removal and value changes on saved evidence ----

def _ev(changes=None, approvals=None, count=None, seen=True):
    from mcp_access_review.reconcile.run import DEPENDENT
    changes = changes or []

    def sysd(name, ch):
        d = {"markers_sent": ["a", "b"], "markers_seen": ["a", "b"] if seen else ["a"], "changes": ch, "unparsed": 0,
             "count": len(ch) if count is None else count}
        if name != "mail":
            from mcp_access_review.reconcile.match import replay_rows
            d.update(schema_before="s", schema_after="s", rows_before={}, rows_after=replay_rows({}, ch))
        return d
    return {"systems": {n: sysd(n, [c for c in changes if c["system"] == n]) for n in ("business", "crm", "mail")},
            "approvals": approvals or [], "dependent": DEPENDENT}


def _chg(system, table, op, key, source=None, old=None, new=None, **plain):
    p = dict(plain)
    if source:
        p["createdBySource" if op == "INSERT" else "updatedBySource"] = source
    return {"system": system, "table": table, "op": op, "key": key, "plain": p, "old": old, "new": new, "source": source}


def _email_update():
    from mcp_access_review.reconcile.capture import short_hash
    return _chg("crm", "ws.person", "UPDATE", "p1", "API",
                old={"emailsPrimaryEmail": short_hash("old@x.example"), "jobTitle": short_hash("")},
                new={"emailsPrimaryEmail": short_hash("new@x.example"), "jobTitle": short_hash("")})


def test_reconcile_both_ways():
    from mcp_access_review.reconcile.match import judge
    from mcp_access_review.reconcile.run import expect_crm_email
    upd = _email_update()
    appr = [expect_crm_email("r1", "p1", "new@x.example", "old@x.example")]
    ok = judge(_ev([upd], appr))
    assert ok["verdict"] == "AS_APPROVED" and ok["numbers"] == {"changes": 1, "with_approval": 1, "without_approval": 0, "unsure": 0}
    extra = _chg("crm", "ws.company", "INSERT", "c9", "WORKFLOW", new={"name": "h"})
    run = _chg("crm", "ws.workflowRun", "INSERT", "w1", "WORKFLOW", new={}, name="#3 - Create company when adding a new person")
    bad = judge(_ev([upd, extra, run], appr))
    assert bad["verdict"] == "NOT_AS_APPROVED"
    assert bad["issues"][0]["automation"] == "Create company when adding a new person"
    assert bad["dependent"] == {"crm: workflowRun": 1}
    assert judge(_ev([], appr))["verdict"] == "NOT_AS_APPROVED"


def test_reconcile_unknown_without_working_capture():
    from mcp_access_review.reconcile.match import judge
    assert judge(_ev(seen=False))["verdict"] == "UNKNOWN"
    assert judge(_ev(count=3))["verdict"] == "UNKNOWN"


def test_removing_evidence_never_gives_as_approved():
    from mcp_access_review.reconcile.match import ablate
    from mcp_access_review.reconcile.run import expect_crm_email
    appr = [expect_crm_email("r1", "p1", "new@x.example", "old@x.example")]
    extra = _chg("business", "public.invoices", "INSERT", "NW-1", new={"id": "x"})
    for ev in (_ev([_email_update()], appr), _ev([_email_update(), extra], appr)):
        assert ablate(ev)["as_approved"] == 0
    loose = ablate(_ev([_email_update(), extra], appr), {"markers": False, "counts": False})
    assert loose["as_approved"] >= 1      # without the two rules, deleting the extra change hides it


def test_changing_any_value_moves_as_approved_away():
    from mcp_access_review.reconcile.match import tamper
    from mcp_access_review.reconcile.run import expect_crm_email
    t = tamper(_ev([_email_update()], [expect_crm_email("r1", "p1", "new@x.example", "old@x.example")]))
    assert t["edits"] > 10 and t["as_approved"] == 0, t["still_as_approved"]


def test_changing_any_value_of_a_mail_moves_as_approved_away():
    from mcp_access_review.reconcile.capture import Change, short_hash
    from mcp_access_review.reconcile.match import tamper
    from mcp_access_review.reconcile.run import expect_mail
    m = Change("mail", "message", "SENT", "m1", {"recipients": 1}, None,
               {"recipients": short_hash("a@b.example"), "subject": short_hash("S"), "body": short_hash("B"),
                "attachments": "f1"}).as_dict()
    t = tamper(_ev([m], [expect_mail("r1", ["a@b.example"], "m1", subject="S", body="B", attachments=["f1"])]))
    assert t["edits"] > 10 and t["as_approved"] == 0, t["still_as_approved"]


def test_test_decoding_lines():
    from mcp_access_review.reconcile.capture import parse_line
    kind, c = parse_line("crm", 'table workspace_x.person: UPDATE: old-key: id[uuid]:\'p1\' "updatedBySource"[text]:\'API\' '
                                '"emailsPrimaryEmail"[text]:\'a@b.example\' new-tuple: id[uuid]:\'p1\' "updatedBySource"[text]:\'API\' '
                                '"emailsPrimaryEmail"[text]:\'c@d.example\'')
    assert kind == "change" and c.key == "p1" and c.source == "API" and c.old["emailsPrimaryEmail"] != c.new["emailsPrimaryEmail"]
    assert "a@b.example" not in str(c.as_dict())
    assert parse_line("crm", "message: transactional: 1 prefix: mar-marker, sz: 4 content:abcd") == ("marker", "abcd")
    assert parse_line("crm", "table public.t: TRUNCATE: (no-flags)")[1].op == "TRUNCATE"
    assert parse_line("crm", "something else")[0] == "unparsed"


def test_arabic_evidence_keeps_guard_messages_whole():
    from mcp_access_review.report import evidence_ar
    assert evidence_ar("status: executed; retry: refused: request is executed; it cannot be executed") == \
        "الحالة: executed؛ الإعادة: رُفض: الطلب في حالة executed ولا يمكن تنفيذه"
    assert evidence_ar("support reads invoices: allowed") == "الدعم يقرأ الفواتير: مسموح"
    assert evidence_ar("something new") == "something new"


def test_report_shows_a_repeated_change_once_with_its_count() -> None:
    import json
    import re
    from pathlib import Path

    from mcp_access_review.report import render_html
    rep = json.loads((Path(__file__).parent.parent / "docs/evidence/demo/report.json").read_text())
    for lang, heading in (("en", "Changes without an approval"), ("ar", "تغييرات بدون موافقة")):
        page = render_html(rep, lang)
        table = page[page.index(heading):]
        rows = re.findall(r"<tr>(.*?)</tr>", table[:table.index("</table>")], re.S)
        cells = [re.findall(r"<td[^>]*>(.*?)</td>", r) for r in rows]
        assert len({tuple(c[:4]) for c in cells}) == len(cells)
        assert sum(int(c[4]) for c in cells) == rep["reconcile"]["numbers"]["without_approval"]
