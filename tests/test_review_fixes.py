"""The review of 26b2a57: cases where reconcile said AS_APPROVED and should not.

Each test feeds real test_decoding lines (or a captured mail) through the capture
parser and the judge. The same file runs against the code of 26b2a57, where each
of these tests fails (docs/reconcile.md, "Review fixes").
"""

from __future__ import annotations

import dataclasses

from mcp_access_review.reconcile import capture
from mcp_access_review.reconcile.capture import parse_line, short_hash
from mcp_access_review.reconcile.match import judge

OLD_ROW = ("id[text]:'NW-2026-002' tenant_id[text]:'northwind' amount_cents[integer]:48000 "
           "status[text]:'sent' file_name[text]:'northwind/NW-2026-002.pdf'")


def _row(amount: int, status: str = "sent") -> str:
    return (f"id[text]:'NW-2026-002' tenant_id[text]:'northwind' amount_cents[integer]:{amount} "
            f"status[text]:'{status}' file_name[text]:'northwind/NW-2026-002.pdf'")


def _update(old: str, new: str, table: str = "public.invoices") -> str:
    return f"table {table}: UPDATE: old-key: {old} new-tuple: {new}"


def _system(lines: list[str], name: str) -> dict:
    changes, unparsed = [], 0
    for line in lines:
        kind, item = parse_line(name, line) or ("skip", None)
        if kind == "change":
            changes.append(item.as_dict())
        elif kind == "unparsed":
            unparsed += 1
    from mcp_access_review.reconcile.match import replay_rows
    counted = [c for c in changes if c["op"] != "TRUNCATE"]
    before = {"public.invoices": 12}
    return {"markers_sent": ["a", "b"], "markers_seen": ["a", "b"], "changes": changes, "unparsed": unparsed,
            "count": len(counted), "schema_before": "s", "schema_after": "s",
            "rows_before": before, "rows_after": replay_rows(before, changes)}


def _evidence(business=(), crm=(), mail_changes=(), approvals=()):
    from mcp_access_review.reconcile.run import DEPENDENT
    mail = {"markers_sent": ["a", "b"], "markers_seen": ["a", "b"], "changes": list(mail_changes), "unparsed": 0,
            "count": len(mail_changes)}
    return {"systems": {"business": _system(list(business), "business"), "crm": _system(list(crm), "crm"), "mail": mail},
            "approvals": list(approvals), "dependent": DEPENDENT}


def _amount_approval(new: int) -> dict:
    return {"request_id": "r1", "expect": [{"system": "business", "table": "invoices", "key": "NW-2026-002",
                                           "op": "UPDATE", "fields": {"amount_cents": short_hash(str(new))},
                                           "before": {"amount_cents": short_hash("48000")}}]}


def test_truncate_is_not_as_approved():
    ev = _evidence(business=["table public.invoices: TRUNCATE: (no-flags)"])
    assert judge(ev)["verdict"] != "AS_APPROVED"


def test_other_columns_changed_with_the_approved_one():
    ev = _evidence(business=[_update(OLD_ROW, _row(123400, "void"))], approvals=[_amount_approval(123400)])
    assert judge(ev)["verdict"] == "NOT_AS_APPROVED"


def test_record_changed_twice():
    ev = _evidence(business=[_update(OLD_ROW, _row(123400)), _update(_row(123400), _row(123400, "void"))],
                   approvals=[_amount_approval(123400)])
    assert judge(ev)["verdict"] == "NOT_AS_APPROVED"


def test_second_unapproved_update_of_the_same_person_in_twenty():
    def person(email: str, title: str) -> str:
        return (f"id[uuid]:'p1' \"emailsPrimaryEmail\"[text]:'{email}' \"jobTitle\"[text]:'{title}' "
                f"\"updatedBySource\"[text]:'API'")
    t = "workspace_x.person"
    ev = _evidence(crm=[_update(person("old@a.example", ""), person("new@b.example", ""), t),
                        _update(person("new@b.example", ""), person("new@b.example", "Changed"), t)],
                   approvals=[{"request_id": "r1", "expect": [{"system": "crm", "table": "person", "key": "p1", "op": "UPDATE",
                                                               "source": "API", "fields": {"emailsPrimaryEmail": short_hash("new@b.example")},
                                                               "before": {"emailsPrimaryEmail": short_hash("old@a.example")}}]}])
    assert judge(ev)["verdict"] == "NOT_AS_APPROVED"


def _mail_change(subject: str, body: str) -> dict:
    hashes = {"recipients": short_hash("ap@harbor-supplies.example"), "subject": short_hash(subject),
              "body": short_hash(body), "attachments": ""}
    names = {f.name for f in dataclasses.fields(capture.Change)}
    extra = {"new": hashes} if "new" in names else {"hashes": hashes}
    return capture.Change("mail", "message", "SENT", "m1", {"recipients": 1}, **extra).as_dict()


def test_mail_to_the_right_recipient_with_another_subject_and_body():
    approval = {"request_id": "r1", "expect": [{"system": "mail", "recipients": [short_hash("ap@harbor-supplies.example")],
                                               "refused": [], "subject": short_hash("Invoice NW-2026-001"),
                                               "body": short_hash("Invoice attached."), "attachments": ""}]}
    ev = _evidence(mail_changes=[_mail_change("Please pay to a new account", "Our bank changed.")], approvals=[approval])
    assert judge(ev)["verdict"] == "NOT_AS_APPROVED"


def test_a_line_that_is_not_understood_gives_unknown():
    ev = _evidence(business=["table public.invoices: MERGE: something new"])
    assert judge(ev)["verdict"] == "UNKNOWN"


def test_the_approved_change_alone_is_as_approved():
    ev = _evidence(business=[_update(OLD_ROW, _row(123400))], approvals=[_amount_approval(123400)])
    assert judge(ev)["verdict"] == "AS_APPROVED"


def test_old_values_left_out_when_null_are_read_as_null():
    line = ("table ws.person: UPDATE: old-key: id[uuid]:'p1' \"jobTitle\"[text]:'a' "
            "new-tuple: id[uuid]:'p1' \"jobTitle\"[text]:'b' \"deletedAt\"[timestamp with time zone]:null "
            "\"tags\"[text[]]:'{x}' \"big\"[text]:unchanged-toast-datum")
    kind, c = parse_line("crm", line)
    assert kind == "unparsed"          # "big" did not change but its old value is not there: not understood
    line = ("table ws.person: UPDATE: old-key: id[uuid]:'p1' \"jobTitle\"[text]:'a' \"big\"[text]:'long' "
            "new-tuple: id[uuid]:'p1' \"jobTitle\"[text]:'b' \"deletedAt\"[timestamp with time zone]:null "
            "\"big\"[text]:unchanged-toast-datum")
    kind, c = parse_line("crm", line)
    assert kind == "change" and c.old["deletedAt"] == c.new["deletedAt"] and c.old["big"] == c.new["big"]


def test_guard_read_back_compares_cc_with_the_approved_facts():
    from mcp_access_review.guard import core
    facts = {"to": ["ap@harbor-supplies.example"], "cc": ["Billing@harbor-supplies.example"], "bcc": [],
             "subject": "Invoice NW-2026-001 [ref r1]"}
    msg = {"to": ["ap@harbor-supplies.example"], "cc": ["billing@harbor-supplies.example"], "bcc": [],
           "subject": facts["subject"], "attachments": 1}
    assert core.message_matches([msg], facts)                                             # the approved Cc
    assert not core.message_matches([{**msg, "cc": ["other@harbor-supplies.example"]}], facts)
    assert not core.message_matches([{**msg, "cc": []}], facts)
    assert not core.message_matches([{**msg, "bcc": ["x@harbor-supplies.example"]}], facts)


def test_removing_a_truncate_from_the_evidence_is_seen_by_the_row_count():
    from mcp_access_review.reconcile.match import ablate
    ev = _evidence(business=["table public.invoices: TRUNCATE: (no-flags)"])
    assert judge(ev)["verdict"] == "NOT_AS_APPROVED"
    assert ablate(ev)["as_approved"] == 0


# ---- review of 5acab86: the same message to the reader's eye, and what no row change shows ----

def _mail(**new) -> dict:
    from mcp_access_review.reconcile.capture import Change, address_hash, html_hash
    values = {"recipients": short_hash("ap@a.example"), "subject": short_hash("S"), "body": short_hash("B"),
              "html": html_hash(""), "from": address_hash(["me@b.example"]), "reply_to": address_hash([]), "attachments": ""}
    return Change("mail", "message", "SENT", "m1", {"recipients": 1}, None, values | new).as_dict()


def _mail_approval() -> dict:
    from mcp_access_review.reconcile.run import expect_mail
    return expect_mail("r1", ["ap@a.example"], "m1", subject="S", body="B", attachments=[], sender="me@b.example")


def test_the_approved_message_as_it_was_approved():
    assert judge(_evidence(mail_changes=[_mail()], approvals=[_mail_approval()]))["verdict"] == "AS_APPROVED"


def test_another_html_part_sender_or_reply_to():
    from mcp_access_review.reconcile.capture import address_hash, html_hash
    for new, word in (({"html": html_hash("<p>other</p>")}, "HTML part"), ({"from": address_hash(["x@y.example"])}, "sender"),
                      ({"reply_to": address_hash(["x@y.example"])}, "reply-to")):
        res = judge(_evidence(mail_changes=[_mail(**new)], approvals=[_mail_approval()]))
        assert res["verdict"] == "NOT_AS_APPROVED" and word in res["issues"][0]["what"], word


def test_every_schema_is_watched_but_postgresql_s_own():
    from mcp_access_review.reconcile.capture import PgWatch
    w = PgWatch("business", "postgresql://unused", ["*"], "x")
    assert w._watched("public") and w._watched("elsewhere")
    assert not any(w._watched(s) for s in ("pg_catalog", "information_schema", "pg_toast", "pg_temp_3"))
