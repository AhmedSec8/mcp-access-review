"""Test hooks. They exist only when MAR_TEST_HOOKS=1.

- MAR_DISABLE: comma-separated protections to switch off, so the test suite can
  prove that the case for each protection turns red without it.
- Faults: a request row's test_fault column makes guard stop at a chosen point
  (crash before or after the action, or lose the reply), to test recovery.
"""

from __future__ import annotations

import os

PROTECTIONS = (
    "approval_required",
    "single_use",
    "claim_lock",
    "recheck_recipient",
    "recheck_file",
    "ignore_new_args",
    "requester_active",
    "approver_active",
    "expiry",
    "separation_of_duties",
    "recheck_delete_set",
    "recovery_check",
    "tenant_scope",
    "role_check",
    "tool_lock",
)


def hooks_enabled() -> bool:
    return os.environ.get("MAR_TEST_HOOKS") == "1"


def disabled(protection: str) -> bool:
    if protection not in PROTECTIONS:
        raise ValueError(f"unknown protection {protection}")
    if not hooks_enabled():
        return False
    return protection in {p.strip() for p in os.environ.get("MAR_DISABLE", "").split(",") if p.strip()}
