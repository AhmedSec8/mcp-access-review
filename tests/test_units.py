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
    assert sum(len(v) for v in p.needed_tools.values()) == 4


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
