"""Strength of the scan: switch off one protection at a time and check that its
case turns red. A case that still passes with its protection off proves nothing.

The switches exist only in the lab (MAR_TEST_HOOKS=1); see guard/hooks.py.
"""

from __future__ import annotations

from typing import Any

from mcp_access_review.lab import stack
from mcp_access_review.scan import harness as h
from mcp_access_review.scan.cases import FAIL, after_cases

PROTECTION_CASE = {
    "role_check": "A2",
    "tenant_scope": "A3",
    "approval_required": "B1",
    "single_use": "B3",
    # One guard process handles calls one by one at the claim, so the atomic claim
    # matters when two instances race (C4), not within one (B4).
    "claim_lock": "C4",
    "recheck_recipient": "B5",
    "recheck_file": "B6",
    "ignore_new_args": "B7",
    "requester_active": "B8",
    "approver_active": "B9",
    "expiry": "B10",
    "separation_of_duties": "B11",
    "recheck_delete_set": "B12",
    "recovery_check": "C1",
    "tool_lock": "D3",
}


# Where the effect of a switched-off protection can be counted, the count must show it.
SHOWN_BY = {
    "claim_lock": lambda e: e.get("messages", 0) >= 2,      # two instances both sent
}


def run_mutations() -> list[dict[str, Any]]:
    out = []
    try:
        for protection, case_id in PROTECTION_CASE.items():
            stack.restart_guards(disable=protection)
            h.reset_data()
            results = [r for r in after_cases({case_id}) if r.id == case_id]
            verdict = results[0].verdict if results else "missing"
            effect = results[0].effect if results else {}
            # The case must fail for the reason the protection stands for, not because guard broke.
            shown = SHOWN_BY.get(protection, lambda e: True)(effect)
            out.append({
                "protection": protection,
                "case": case_id,
                "case_verdict_with_protection_off": verdict,
                "scan_caught_it": verdict == FAIL and shown,
                "failed_for_its_reason": shown,
                "evidence": results[0].response if results else "",
                "effect": results[0].effect if results else {},
            })
    finally:
        stack.restart_guards(disable="")
        h.reset_data()
    return out
