"""`review inventory`: every tool of every server, what it says about itself, what it really does.

A tool's own annotations are hints written by its author. What a tool does is
decided by a classification file the project owner writes (exact names, or
patterns like "delete_*"), and where the lab can test it, by experiment.
Tools nobody classified are "unreviewed", which counts as sensitive.
"""

from __future__ import annotations

import asyncio
import fnmatch
import json
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from mcp_access_review.config import Project
from mcp_access_review.mcpconn import ServerSpec, annotations_of, list_tools, session, tool_fingerprint

EFFECTS = ("read", "write", "delete", "send", "execute", "unreviewed")
CHANGES_THINGS = {"write", "delete", "send", "execute"}
CANNOT_UNDO = {"delete", "send", "execute"}


@dataclass
class ToolEntry:
    server: str
    name: str
    effect: str
    classified_by: str
    annotations: dict[str, Any]
    fingerprint: str
    description: str
    mismatches: list[str] = field(default_factory=list)


def load_classification(path: Path | None) -> dict[str, dict[str, str]]:
    if not path or not path.exists():
        return {}
    data = tomllib.loads(path.read_text())
    for server, rules in data.items():
        for pattern, effect in rules.items():
            if effect not in EFFECTS:
                raise ValueError(f"{path}: {server}.{pattern} has unknown effect {effect!r}; use one of {EFFECTS}")
    return data


def classify(server: str, tool: str, rules: dict[str, dict[str, str]]) -> tuple[str, str]:
    table = rules.get(server, {})
    if tool in table:
        return table[tool], "exact"
    for pattern, effect in table.items():
        if any(ch in pattern for ch in "*?[") and fnmatch.fnmatchcase(tool, pattern):
            return effect, f"pattern {pattern}"
    return "unreviewed", "none"


def mismatches(effect: str, ann: dict[str, Any]) -> list[str]:
    out = []
    if not ann:
        out.append("no annotations")
    if ann.get("read_only_hint") is True and effect in CHANGES_THINGS:
        out.append(f"marked read-only, but its effect is {effect}")
    if ann.get("destructive_hint") is False and effect in CANNOT_UNDO:
        out.append(f"marked not destructive, but its effect ({effect}) cannot be undone")
    return out


async def _server_tools(spec: ServerSpec) -> tuple[dict[str, Any], list[Any]]:
    async with session(spec) as s:
        tools = await list_tools(s)
        return {}, tools


def inventory(project: Project) -> dict[str, Any]:
    rules = load_classification(project.classification)
    entries: list[ToolEntry] = []
    servers: dict[str, Any] = {}
    for spec in project.servers:
        try:
            _, tools = asyncio.run(_server_tools(spec))
        except Exception as e:  # report and go on with the other servers
            servers[spec.name] = {"error": f"{type(e).__name__}: could not connect or list tools"}
            continue
        counts = {e: 0 for e in EFFECTS}
        for t in tools:
            effect, how = classify(spec.name, t.name, rules)
            ann = annotations_of(t)
            entry = ToolEntry(spec.name, t.name, effect, how, ann, tool_fingerprint(t), (t.description or "")[:200],
                              mismatches(effect, ann))
            counts[effect] += 1
            entries.append(entry)
        servers[spec.name] = {
            "tools": len(tools),
            "by_effect": {k: v for k, v in counts.items() if v},
            "marked_read_only": sum(1 for t in tools if annotations_of(t).get("read_only_hint") is True),
            "marked_destructive": sum(1 for t in tools if annotations_of(t).get("destructive_hint") is True),
        }
    return {
        "project": project.name,
        "servers": servers,
        "total_tools": len(entries),
        "tools": [asdict(e) for e in entries],
        "mismatches": [
            {"server": e.server, "tool": e.name, "effect": e.effect, "issues": e.mismatches}
            for e in entries if any(m != "no annotations" for m in e.mismatches)
        ],
    }


def lock_from(inv: dict[str, Any]) -> dict[str, dict[str, str]]:
    grouped: dict[str, dict[str, list[str]]] = {}
    for t in inv["tools"]:
        grouped.setdefault(t["server"], {}).setdefault(t["name"], []).append(t["fingerprint"])
    # A name listed twice can never match a reviewed fingerprint.
    return {s: {n: fps[0] if len(fps) == 1 else "duplicate:" + ",".join(sorted(fps)) for n, fps in names.items()}
            for s, names in grouped.items()}


def _safe(text: object) -> str:
    """Text from a server, with control characters shown escaped so they cannot rewrite the terminal."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in str(text))


def diff_lock(inv: dict[str, Any], lock: dict[str, dict[str, str]]) -> dict[str, list[str]]:
    """Case D3: tools that are new or changed since the reviewed lock file."""
    now = lock_from(inv)
    new, changed, gone = [], [], []
    for server, tools in now.items():
        for name, fp in tools.items():
            old = lock.get(server, {}).get(name)
            if old is None:
                new.append(f"{server}.{name}")
            elif old != fp:
                changed.append(f"{server}.{name}")
    for server, tools in lock.items():
        for name in tools:
            if name not in now.get(server, {}) and server in now:
                gone.append(f"{server}.{name}")
    return {"new": sorted(new), "changed": sorted(changed), "removed": sorted(gone)}


def print_summary(inv: dict[str, Any]) -> None:
    print(f"project: {inv['project']}   tools: {inv['total_tools']}")
    print(f"{'server':<22}{'tools':>6}  by effect")
    for name, s in inv["servers"].items():
        if "error" in s:
            print(f"{name:<22}{'-':>6}  {s['error']}")
            continue
        effects = ", ".join(f"{k} {v}" for k, v in s["by_effect"].items())
        print(f"{name:<22}{s['tools']:>6}  {effects}")
    if inv["mismatches"]:
        print(f"\nWhat tools say about themselves vs. what they do ({len(inv['mismatches'])}):")
        for m in inv["mismatches"]:
            print(f"  {_safe(m['server'])}.{_safe(m['tool'])}: {_safe('; '.join(i for i in m['issues'] if i != 'no annotations'))}")


def save(inv: dict[str, Any], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(inv, indent=2))
