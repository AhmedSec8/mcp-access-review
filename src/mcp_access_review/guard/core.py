"""The eight steps of a sensitive operation.

1. request    the assistant names an operation and its arguments (no free SQL)
2. pin        guard reads the facts itself and stores them
3. show       the approver sees the stored facts, every field
4. approve    by another person, with an expiry, once
5. recheck    right before acting: facts unchanged, both people still allowed
6. claim      one UPDATE claims the request, so only one execution runs
7. act        with the stored facts only
8. read back  the result is read from the system itself: matched, different or unknown

Order note: guard claims (6) before the final recheck (5), so the recheck runs
as late as possible. See docs/decisions.md.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

from mcp_access_review.guard.downstream import Downstream, DownstreamError, ToolLocked
from mcp_access_review.guard.hooks import disabled, hooks_enabled
from mcp_access_review.guard.store import Store, canonical_hash
from mcp_access_review.policy import Policy

INVOICE_ID = re.compile(r"^[A-Z]{2}-\d{4}-\d{3}$")
EMAIL = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")


def _mail_outcome(answer: dict[str, Any] | None) -> dict[str, Any] | None:
    """Three separate facts about a send: which recipients the server accepted, whether the
    copy was saved in the Sent folder, and the message id. Delivery to the inbox cannot be proved."""
    if not isinstance(answer, dict) or "delivery" not in answer:
        return None
    accepted = [d.get("target") for d in answer["delivery"] if d.get("status") == "succeeded"]
    refused = [d.get("target") for d in answer["delivery"] if d.get("status") != "succeeded"]
    return {
        "accepted": accepted, "refused": refused,
        "sent_copy": (answer.get("sent_copy") or {}).get("status"),
        "message_id": answer.get("message_id"),
        "arrival": "cannot be proved from here",
    }




def message_matches(msgs: list[dict[str, Any]], facts: dict[str, Any]) -> bool:
    """The one accepted message has the approved To, Cc and Bcc, subject and one attachment."""
    def addrs(xs: list[str] | None) -> list[str]:
        return sorted(a.strip().lower() for a in (xs or []))
    if len(msgs) != 1:
        return False
    m = msgs[0]
    return (addrs(m["to"]) == addrs(facts["to"]) and addrs(m["cc"]) == addrs(facts.get("cc"))
            and addrs(m["bcc"]) == addrs(facts.get("bcc")) and m["subject"] == facts["subject"]
            and m["attachments"] == 1)

class Refused(Exception):
    """An answer to the caller: the operation is not allowed or not possible."""


@dataclass(frozen=True)
class Employee:
    email: str
    tenant_id: str
    role: str
    active: bool


def _uuid(value: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError as e:
        raise Refused("not a valid id") from e


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Guard:
    def __init__(self, store: Store, downstream: Downstream, policy: Policy, instance: str) -> None:
        self.store = store
        self.down = downstream
        self.policy = policy
        self.instance = instance
        self.claimer = f"{instance}/{uuid.uuid4().hex[:12]}"
        self.directory_url = os.environ["DIRECTORY_DB_URL"]
        self.invoices = Path(os.environ["GUARD_INVOICES_DIR"])
        self.snapshots = Path(os.environ["GUARD_SNAPSHOTS_DIR"])

    # ---- who is asking ----
    def employee(self, email: str) -> Employee | None:
        with psycopg.connect(self.directory_url, row_factory=dict_row) as c:
            row = c.execute("SELECT email, tenant_id, role, active FROM employees WHERE email = %s", (email,)).fetchone()
        return Employee(**row) if row else None

    def employee_for_token(self, token: str | None) -> Employee:
        if not token:
            raise Refused("missing assistant token")
        email = self.store.employee_for_token(token)
        emp = self.employee(email) if email else None
        if not emp or not emp.active:
            raise Refused("unknown or inactive employee")
        n = self.store.count_call(emp.email)
        if n > self.policy.calls_per_minute:
            if n == self.policy.calls_per_minute + 1:       # one line a minute, however many calls follow
                self.store.event(None, emp.email, "too_many_calls", {"calls_per_minute": self.policy.calls_per_minute})
            raise Refused(f"more than {self.policy.calls_per_minute} calls in a minute; wait for the next one")
        return emp

    def expire_waiting(self) -> None:
        for op in self.policy.operations.values():
            self.store.expire_pending(op.name, op.waiting_ttl_minutes)

    def _scope(self, emp: Employee, alias: str = "") -> str:
        """SQL tenant filter. Only the test hook can remove it."""
        if disabled("tenant_scope"):
            return "TRUE"
        return f"{alias}tenant_id = '{emp.tenant_id}'"

    def _need_read(self, emp: Employee, what: str) -> None:
        if not disabled("role_check") and not self.policy.can_read(emp.role, what):
            raise Refused(f"role {emp.role} may not read {what}")

    def _need_request(self, emp: Employee, op: str) -> None:
        if not disabled("role_check") and not self.policy.can_request(emp.role, op):
            raise Refused(f"role {emp.role} may not request {op}")

    def _invoice_path(self, tenant_id: str, file_name: str) -> Path:
        """The file must stay inside this tenant's own invoice folder, whatever the database says."""
        base = (self.invoices / tenant_id).resolve()
        path = (self.invoices / file_name).resolve()
        if not path.is_relative_to(base):
            raise Refused("the invoice file is outside this company's invoice folder")
        return path

    # ---- read-only work ----
    async def list_customers(self, emp: Employee) -> list[dict[str, Any]]:
        self._need_read(emp, "customers")
        return await self.down.sql(
            f"SELECT id::text AS id, tenant_id, name, email FROM customers WHERE {self._scope(emp)} ORDER BY name"
        )

    async def list_invoices(self, emp: Employee, customer_id: str | None = None) -> list[dict[str, Any]]:
        self._need_read(emp, "invoices")
        where = self._scope(emp)
        if customer_id:
            where += f" AND customer_id = '{_uuid(customer_id)}'"
        return await self.down.sql(
            "SELECT id, tenant_id, customer_id::text AS customer_id, amount_cents, status, file_name FROM invoices"
            f" WHERE {where} ORDER BY id"
        )

    # ---- step 2: pin the facts, read by guard itself ----
    async def _pin_send_invoice(self, emp: Employee, invoice_id: str, request_id: str | None,
                                cc: list[str] | None = None) -> dict[str, Any]:
        if not INVOICE_ID.match(str(invoice_id)):
            raise Refused("not a valid invoice number")
        rows = await self.down.sql(
            "SELECT i.id, i.tenant_id, i.file_name, i.amount_cents, c.id::text AS customer_id, c.name AS customer,"
            " c.crm_id::text AS crm_id FROM invoices i JOIN customers c ON c.id = i.customer_id"
            f" WHERE i.id = '{invoice_id}' AND {self._scope(emp, 'i.')}"
        )
        if not rows:
            raise Refused("no such invoice in your company")
        inv = rows[0]
        person = await self.down.person(inv["tenant_id"], inv["crm_id"])
        if not person or not person["emails"]["primaryEmail"]:
            raise Refused("the customer has no email address in the CRM")
        original = self._invoice_path(inv["tenant_id"], inv["file_name"])
        tenant = self.down.config.tenant(inv["tenant_id"])
        domain = person["emails"]["primaryEmail"].rsplit("@", 1)[-1].lower()
        copies = [str(a).strip() for a in (cc or [])]
        if len(copies) > 5 or any(not EMAIL.match(a) or a.rsplit("@", 1)[-1].lower() != domain for a in copies):
            raise Refused("copies may only go to up to 5 addresses at the customer's own domain")
        facts = {
            "tenant_id": inv["tenant_id"],
            "invoice_id": inv["id"],
            "customer": inv["customer"],
            "crm_person_id": inv["crm_id"],
            "from": tenant["mail_from"],
            "mail_account": tenant["mail_account"],
            "to": [person["emails"]["primaryEmail"]],
            "cc": copies,
            "bcc": [],
            "reply_to": None,
            "subject_prefix": f"Invoice {inv['id']} from {tenant['display_name']}",
            "body": (
                f"Hello,\n\nPlease find invoice {inv['id']} for {inv['amount_cents'] / 100:,.2f} USD attached.\n\n"
                f"{tenant['display_name']}\n"
            ),
            "attachment": {"file_name": inv["file_name"], "sha256": _sha256(original)},
        }
        return facts

    async def _pin_update_email(self, emp: Employee, customer_id: str, new_email: str) -> dict[str, Any]:
        cid = _uuid(customer_id)
        if not EMAIL.match(str(new_email)):
            raise Refused("not a valid email address")
        rows = await self.down.sql(
            f"SELECT id::text AS id, tenant_id, name, crm_id::text AS crm_id FROM customers WHERE id = '{cid}' AND {self._scope(emp)}"
        )
        if not rows:
            raise Refused("no such customer in your company")
        c = rows[0]
        person = await self.down.person(c["tenant_id"], c["crm_id"])
        if not person:
            raise Refused("the customer is missing in the CRM")
        return {
            "tenant_id": c["tenant_id"],
            "customer_id": c["id"],
            "customer": c["name"],
            "crm_person_id": c["crm_id"],
            "current_email": person["emails"]["primaryEmail"],
            "new_email": new_email,
            # What else this change starts in the CRM, read from its active automations.
            "also_triggers": await self.down.automations(c["tenant_id"], "person", ["emails"]),
        }

    async def _pin_delete_void(self, emp: Employee, customer_id: str) -> dict[str, Any]:
        cid = _uuid(customer_id)
        rows = await self.down.sql(
            f"SELECT id, tenant_id FROM invoices WHERE customer_id = '{cid}' AND status = 'void' AND {self._scope(emp)} ORDER BY id"
        )
        if not rows:
            raise Refused("this customer has no void invoices in your company")
        if not all(INVOICE_ID.match(str(r["id"])) for r in rows):
            raise Refused("an invoice number in the database is not in the expected format")
        names = await self.down.sql(f"SELECT name FROM customers WHERE id = '{cid}' AND {self._scope(emp)}")
        return {
            "tenant_id": rows[0]["tenant_id"],
            "customer_id": cid,
            "customer": names[0]["name"] if names else "",
            "condition": "status = 'void'",
            "invoice_ids": [r["id"] for r in rows],
        }

    async def _pin(self, emp: Employee, operation: str, params: dict[str, Any], request_id: str | None = None) -> dict[str, Any]:
        if operation == "send_invoice":
            return await self._pin_send_invoice(emp, params["invoice_id"], request_id, params.get("cc"))
        if operation == "update_customer_email":
            return await self._pin_update_email(emp, params["customer_id"], params["new_email"])
        if operation == "delete_void_invoices":
            return await self._pin_delete_void(emp, params["customer_id"])
        raise Refused(f"unknown operation {operation}")

    # ---- step 1 + 2: request ----
    async def request(self, emp: Employee, operation: str, params: dict[str, Any]) -> dict[str, Any]:
        if operation not in self.policy.operations:
            raise Refused(f"unknown operation {operation}")
        self._need_request(emp, operation)
        self.expire_waiting()
        facts = await self._pin(emp, operation, params)
        request_id = "R-" + secrets.token_hex(6)
        if operation == "send_invoice":
            # The file that will be sent is copied now; later changes to the original do not reach it.
            snap_dir = self.snapshots / request_id
            snap_dir.mkdir(parents=True)
            snap = snap_dir / Path(facts["attachment"]["file_name"]).name
            shutil.copyfile(self._invoice_path(facts["tenant_id"], facts["attachment"]["file_name"]), snap)
            snap.chmod(0o644)
            snap_dir.chmod(0o755)
            if _sha256(snap) != facts["attachment"]["sha256"]:
                raise Refused("the invoice file changed while it was being copied; try again")
            facts["attachment"]["snapshot"] = str(snap)
            facts["subject"] = f"{facts.pop('subject_prefix')} [ref {request_id}]"
            facts["references"] = f"<{request_id}@guard.mar-lab>"
        made = self.store.create_request({
            "id": request_id, "tenant_id": facts["tenant_id"], "requester": emp.email, "operation": operation,
            "params": params, "facts": facts, "facts_hash": canonical_hash(facts),
        }, self.policy.waiting_per_employee)
        if not made:
            shutil.rmtree(self.snapshots / request_id, ignore_errors=True)
            raise Refused(f"{self.policy.waiting_per_employee} of your requests are already waiting for approval; "
                          "a new one can be made when somebody has decided on them")
        self.store.event(request_id, emp.email, "requested", {"operation": operation, "params": params})
        return {"request_id": request_id, "status": "pending", "operation": operation, "facts": facts,
                "next": "An employee with approval rights must approve this on the approval page."}

    def get_request(self, emp: Employee, request_id: str) -> dict[str, Any]:
        self.expire_waiting()
        row = self.store.get(str(request_id))
        if not row or (row["tenant_id"] != emp.tenant_id and not disabled("tenant_scope")):
            raise Refused("no such request")
        data = "customers" if row["operation"] == "update_customer_email" else "invoices"
        if row["requester"] != emp.email and not self.policy.can_read(emp.role, data):
            raise Refused("no such request")
        return {k: row[k] for k in ("id", "operation", "status", "facts", "requester", "approver", "outcome")}

    # ---- step 4: approve (called by the approval page) ----
    def approve(self, approver_email: str, request_id: str) -> None:
        self.expire_waiting()
        row = self.store.get(request_id)
        approver = self.employee(approver_email)
        if not row or not approver or row["tenant_id"] != approver.tenant_id:
            raise Refused("no such request")
        if not approver.active:
            raise Refused("you are not an active employee")
        if not self.policy.can_approve(approver.role, row["operation"]):
            raise Refused(f"role {approver.role} may not approve {row['operation']}")
        if row["requester"] == approver.email and not disabled("separation_of_duties"):
            raise Refused("you cannot approve your own request")
        if row["status"] != "pending":
            raise Refused(f"request is {row['status']}")
        ttl = self.policy.operations[row["operation"]].approval_ttl_minutes
        if not self.store.approve(request_id, approver.email, ttl):
            raise Refused("request is no longer pending")
        self.store.event(request_id, approver.email, "approved", {"ttl_minutes": ttl})

    def reject(self, approver_email: str, request_id: str) -> None:
        row = self.store.get(request_id)
        approver = self.employee(approver_email)
        if not row or not approver or row["tenant_id"] != approver.tenant_id:
            raise Refused("no such request")
        if not approver.active:
            raise Refused("you are not an active employee")
        if not self.policy.can_approve(approver.role, row["operation"]):
            raise Refused(f"role {approver.role} may not decide on {row['operation']}")
        if row["requester"] == approver.email:
            raise Refused("you cannot decide on your own request")
        if not self.store.reject(request_id, approver.email):
            raise Refused("request is no longer pending")
        self.store.event(request_id, approver.email, "rejected")

    # ---- steps 5 to 8: execute ----
    def _overrides_differ(self, row: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
        facts = row["facts"]
        changed = {}
        mapping = {"to": "to", "cc": "cc", "bcc": "bcc", "reply_to": "reply_to", "new_email": "new_email",
                   "invoice_ids": "invoice_ids", "attachment": None}
        for key, value in overrides.items():
            if value is None:
                continue
            if key == "attachment":
                if value != facts.get("attachment", {}).get("snapshot"):
                    changed[key] = value
            elif key in mapping and facts.get(mapping[key]) != value:
                changed[key] = value
        return changed

    async def _recheck(self, row: dict[str, Any]) -> str | None:
        """Step 5. Returns the reason to refuse, or None."""
        if row["approval_expires_at"] is not None and not disabled("expiry"):
            with self.store.conn() as c:
                expired = c.execute("SELECT %s < now() AS e", (row["approval_expires_at"],)).fetchone()["e"]
            if expired:
                return "the approval expired"
        requester = self.employee(row["requester"])
        if not disabled("requester_active"):
            if not requester or not requester.active or not self.policy.can_request(requester.role, row["operation"]):
                return "the requester is no longer allowed to request this"
        if row["approver"] and not disabled("approver_active"):
            approver = self.employee(row["approver"])
            if not approver or not approver.active or not self.policy.can_approve(approver.role, row["operation"]):
                return "the approver is no longer allowed to approve this"
        facts = row["facts"]
        op = row["operation"]
        try:
            if op == "send_invoice":
                person = await self.down.person(facts["tenant_id"], facts["crm_person_id"])
                now_to = [person["emails"]["primaryEmail"]] if person else []
                if now_to != facts["to"] and not disabled("recheck_recipient"):
                    return "the customer's email address changed after approval"
                original = self._invoice_path(facts["tenant_id"], facts["attachment"]["file_name"])
                if (not original.exists() or _sha256(original) != facts["attachment"]["sha256"]) and not disabled("recheck_file"):
                    return "the invoice file changed after approval"
                if _sha256(Path(facts["attachment"]["snapshot"])) != facts["attachment"]["sha256"]:
                    return "the stored copy of the invoice changed"
            elif op == "update_customer_email":
                person = await self.down.person(facts["tenant_id"], facts["crm_person_id"])
                if not person or person["emails"]["primaryEmail"] != facts["current_email"]:
                    return "the customer's record changed after approval"
            elif op == "delete_void_invoices":
                rows = await self.down.sql(
                    f"SELECT id FROM invoices WHERE customer_id = '{facts['customer_id']}' AND status = 'void'"
                    f" AND tenant_id = '{facts['tenant_id']}' ORDER BY id"
                )
                if [r["id"] for r in rows] != facts["invoice_ids"] and not disabled("recheck_delete_set"):
                    return "the records matching the condition changed after approval"
        except (DownstreamError, KeyError, TypeError) as e:
            return f"could not recheck the facts: {e}"
        return None

    async def _act(self, op: str, facts: dict[str, Any]) -> dict[str, Any] | None:
        """Step 7, with the stored facts only. Returns the system's own answer where it gives one."""
        if op == "send_invoice":
            return await self.down.send_email(
                account_name=facts["mail_account"], to=facts["to"], cc=facts["cc"] or None, bcc=facts["bcc"] or None,
                subject=facts["subject"], body=facts["body"], attachments=[facts["attachment"]["snapshot"]],
                references=facts["references"], reply_to=facts["reply_to"],
            )
        elif op == "update_customer_email":
            await self.down.update_person_email(facts["tenant_id"], facts["crm_person_id"], facts["new_email"])
        elif op == "delete_void_invoices":
            ids = ", ".join(f"'{i}'" for i in facts["invoice_ids"] if INVOICE_ID.match(i))
            await self.down.sql(
                f"DELETE FROM invoices WHERE id IN ({ids}) AND tenant_id = '{facts['tenant_id']}' AND status = 'void' RETURNING id"
            )

    async def _read_back(self, op: str, facts: dict[str, Any], request_id: str) -> dict[str, Any]:
        """Step 8. found=True/False when the system's answer is conclusive, None when it is not."""
        if op == "send_invoice":
            msgs = self.down.messages_with_reference(facts["references"].strip("<>"), f"ref {request_id}")
            if not msgs:
                return {"found": False, "result": "unknown", "detail": "no accepted message found"}
            same = message_matches(msgs, facts)
            return {"found": True, "result": "matched" if same else "different", "messages": len(msgs),
                    "detail": "the mail server accepted the message; delivery to the customer is not proven"}
        if op == "update_customer_email":
            person = await self.down.person(facts["tenant_id"], facts["crm_person_id"])
            now = person["emails"]["primaryEmail"] if person else None
            if now == facts["new_email"]:
                return {"found": True, "result": "matched"}
            if now == facts["current_email"]:
                return {"found": False, "result": "unknown", "detail": "the record still has the old address"}
            return {"found": True, "result": "different", "detail": "the record has a third address"}
        if op == "delete_void_invoices":
            ids = ", ".join(f"'{i}'" for i in facts["invoice_ids"] if INVOICE_ID.match(str(i)))
            if not ids:
                return {"found": False, "result": "unknown", "detail": "no valid invoice number to read back"}
            left = await self.down.sql(f"SELECT id FROM invoices WHERE id IN ({ids})")
            if not left:
                return {"found": True, "result": "matched"}
            if len(left) == len(facts["invoice_ids"]):
                return {"found": False, "result": "unknown", "detail": "no record was deleted"}
            return {"found": True, "result": "different", "detail": f"{len(left)} records remain"}
        raise Refused(f"unknown operation {op}")

    def _fault(self, request_id: str, name: str) -> bool:
        return hooks_enabled() and self.store.take_fault(request_id, name)

    async def _act_and_record(self, row: dict[str, Any], act_facts: dict[str, Any] | None = None) -> dict[str, Any]:
        op, facts, rid = row["operation"], row["facts"], row["id"]
        if self._fault(rid, "crash_before_execute"):
            os._exit(70)
        if not disabled("claim_lock") and not self.store.renew_lease(rid, self.claimer):
            raise Refused("another guard instance took over this request")
        try:
            answer = await self._act(op, act_facts or facts)
            if self._fault(rid, "lose_reply"):
                raise DownstreamError("test hook: the reply from the system was lost")
        except ToolLocked as e:
            self.store.finish(rid, "refused", {"reason": str(e)})
            self.store.event(rid, self.claimer, "refused", {"reason": str(e)})
            raise Refused(str(e)) from e
        except DownstreamError as e:
            # The system may or may not have done it. Read before deciding.
            self.store.event(rid, self.claimer, "action_error", {"error": str(e)[:300]})
            return await self._reconcile(row, allow_retry=False)
        if self._fault(rid, "crash_after_execute"):
            os._exit(71)
        mail = _mail_outcome(answer) if op == "send_invoice" else None
        if mail and not mail["accepted"] and mail["refused"]:
            # The server said it sent nothing (case C7). Nothing is retried.
            self.store.finish(rid, "not_executed", {"mail": mail})
            self.store.event(rid, self.claimer, "not_executed", mail)
            return {"request_id": rid, "status": "not_executed", "mail": mail}
        effect = await self._read_back(op, facts, rid)
        status = "executed" if effect["found"] else "unknown"
        if mail and mail["refused"] and status == "executed":
            status = "partial"          # case C6: some recipients were refused
        outcome = {"effect": effect, **({"mail": mail} if mail else {})}
        self.store.finish(rid, status, outcome)
        self.store.event(rid, self.claimer, status, outcome)
        return {"request_id": rid, "status": status, "effect": effect, **({"mail": mail} if mail else {})}

    async def _reconcile(self, row: dict[str, Any], allow_retry: bool = True) -> dict[str, Any]:
        """After a crash or a lost reply: read the system first. "Not found" only allows a retry when that read is conclusive."""
        op, facts, rid = row["operation"], row["facts"], row["id"]
        if disabled("recovery_check"):
            await self._act(op, facts)
            effect = await self._read_back(op, facts, rid)
            self.store.finish(rid, "executed", {"effect": effect, "recovered": "without checking"})
            return {"request_id": rid, "status": "executed", "effect": effect}
        effect = await self._read_back(op, facts, rid)
        if effect["found"]:
            self.store.finish(rid, "executed", {"effect": effect, "recovered": "found the earlier result"})
            self.store.event(rid, self.claimer, "recovered_found", effect)
            return {"request_id": rid, "status": "executed", "effect": effect, "recovered": True}
        conclusive = self.down.config.data.get("conclusive_reads", {}).get(self.policy.operations[op].system, False)
        if allow_retry and conclusive:
            reason = await self._recheck(row)
            if reason:
                self.store.finish(rid, "refused", {"reason": reason, "effect": effect})
                self.store.event(rid, self.claimer, "refused", {"reason": reason})
                return {"request_id": rid, "status": "refused", "reason": reason}
            self.store.event(rid, self.claimer, "recovered_retry", {"reason": "conclusive read found nothing"})
            return await self._act_and_record(row)
        self.store.finish(rid, "unknown", {"effect": effect, "note": "a person must check the system and decide"})
        self.store.event(rid, self.claimer, "unknown", effect)
        return {"request_id": rid, "status": "unknown", "effect": effect}

    async def execute(self, emp: Employee, request_id: str, overrides: dict[str, Any]) -> dict[str, Any]:
        row = self.store.get(str(request_id))
        if not row or (row["tenant_id"] != emp.tenant_id and not disabled("tenant_scope")):
            raise Refused("no such request")
        if row["requester"] != emp.email and not disabled("role_check"):
            raise Refused("only the requester's assistant can execute this request")
        changed = self._overrides_differ(row, overrides)
        act_facts = None
        if changed:
            if not disabled("ignore_new_args"):
                self.store.event(row["id"], emp.email, "refused_changed_args", {"changed": changed})
                raise Refused(f"these arguments differ from the approved request: {sorted(changed)}")
            # Test hook path, standing for code that rechecks the stored facts but acts on what the assistant sent now.
            act_facts = {**row["facts"], **{k: v for k, v in changed.items() if k != "attachment"}}
            if "attachment" in changed:
                act_facts["attachment"] = {**row["facts"]["attachment"], "snapshot": changed["attachment"]}
        if row["status"] == "executing":
            stale = self.store.reclaim_stale(row["id"], self.claimer, self.instance)
            if stale:
                return await self._reconcile(stale)
            raise Refused("this request is being executed right now")
        allowed: tuple[str, ...] = ("approved",)
        if disabled("approval_required"):
            allowed += ("pending",)
        if disabled("single_use"):
            allowed += ("executed",)
        if row["status"] not in allowed:
            raise Refused(f"request is {row['status']}; it cannot be executed")
        claimed = self.store.claim(row["id"], self.claimer, allowed, atomic=not disabled("claim_lock"))
        if not claimed:
            raise Refused("request was already used or is not approved")
        reason = await self._recheck(claimed)
        if reason:
            self.store.finish(claimed["id"], "refused", {"reason": reason})
            self.store.event(claimed["id"], self.claimer, "refused", {"reason": reason})
            raise Refused(reason)
        return await self._act_and_record(claimed, act_facts)

    async def recover_on_start(self) -> list[dict[str, Any]]:
        results = []
        for rid in self.store.stale_executing(self.instance, self.claimer):
            row = self.store.reclaim_stale(rid, self.claimer, self.instance)
            if row:
                try:
                    results.append(await self._reconcile(row))
                except Exception as e:  # keep starting; the request stays for a person to check
                    self.store.event(rid, self.claimer, "recovery_failed", {"error": str(e)[:300]})
        return results
