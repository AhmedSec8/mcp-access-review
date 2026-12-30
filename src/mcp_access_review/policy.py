"""The policy file: roles, operations and the tools the business needs."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path


class PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class Operation:
    name: str
    description: str
    system: str
    approval_ttl_minutes: int
    waiting_ttl_minutes: int = 24 * 60


@dataclass(frozen=True)
class Role:
    name: str
    read: frozenset[str]
    request: frozenset[str]
    approve: frozenset[str]


@dataclass(frozen=True)
class Policy:
    operations: dict[str, Operation]
    roles: dict[str, Role]
    needed_tools: dict[str, frozenset[str]]
    waiting_per_employee: int = 20
    calls_per_minute: int = 120

    def can_read(self, role: str, what: str) -> bool:
        r = self.roles.get(role)
        return bool(r and what in r.read)

    def can_request(self, role: str, operation: str) -> bool:
        r = self.roles.get(role)
        return bool(r and operation in r.request)

    def can_approve(self, role: str, operation: str) -> bool:
        r = self.roles.get(role)
        return bool(r and operation in r.approve)


def load_needed_tools(path: str | Path | None) -> dict[str, frozenset[str]]:
    """The [needed_tools] table alone, for `run`: a project of one's own needs no roles and no operations."""
    if not path or not Path(path).exists():
        return {}
    table = tomllib.loads(Path(path).read_text(encoding="utf-8")).get("needed_tools", {})
    for server, tools in table.items():
        if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
            raise PolicyError(f"{path}: needed_tools.{server} must be a list of tool names")
    return {server: frozenset(tools) for server, tools in table.items()}


def load_policy(path: str | Path) -> Policy:
    data = tomllib.loads(Path(path).read_text())
    ops = {}
    for name, o in data.get("operations", {}).items():
        ops[name] = Operation(name, o.get("description", ""), o["system"], int(o.get("approval_ttl_minutes", 30)),
                              int(o.get("waiting_ttl_minutes", 24 * 60)))
    roles = {}
    for name, r in data.get("roles", {}).items():
        for key in ("request", "approve"):
            unknown = set(r.get(key, [])) - set(ops)
            if unknown:
                raise PolicyError(f"role {name}: unknown operations in {key}: {sorted(unknown)}")
        roles[name] = Role(name, frozenset(r.get("read", [])), frozenset(r.get("request", [])), frozenset(r.get("approve", [])))
    needed = {k: frozenset(v) for k, v in data.get("needed_tools", {}).items()}
    limits = data.get("limits", {})
    unknown = set(limits) - {"waiting_per_employee", "calls_per_minute"}
    if unknown:
        raise PolicyError(f"unknown limits: {sorted(unknown)}")
    return Policy(ops, roles, needed, **{k: int(v) for k, v in limits.items()})
