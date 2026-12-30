"""`run` and `inventory`: every tool of every server, what it says about itself, what it really does.

Both connect and list; neither ever calls a tool.

A tool's own annotations are hints written by its author. What a tool does is
decided by a classification file the project owner writes (exact names, or
patterns like "delete_*"), and where the lab can test it, by experiment.
Tools nobody classified are "unreviewed", which counts as sensitive.
"""

from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import json
import os
import re
import tempfile
import tomllib
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, TextIO

from mcp_access_review import checks
from mcp_access_review.config import Project
from mcp_access_review.mcpconn import ServerSpec, annotations_of, definition_of, list_tools, session, tool_fingerprint
from mcp_access_review.policy import load_needed_tools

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
    definition: dict[str, Any]
    needed: bool | None = None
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
    if not ann.keys() - {"title"}:
        out.append("no annotations")
    if ann.get("read_only_hint") is True and effect in CHANGES_THINGS:
        out.append(f"marked read-only, but its effect is {effect}")
    if ann.get("destructive_hint") is False and effect in CANNOT_UNDO:
        out.append(f"marked not destructive, but its effect ({effect}) cannot be undone")
    return out


ANSWER_WITHIN = 180  # seconds; the first start of a server often downloads it
WITHOUT_TOKEN_WITHIN = 20


async def _server_tools(spec: ServerSpec, within: float, errlog: TextIO | None = None) -> tuple[str | None, list[Any]]:
    async with asyncio.timeout(within), session(spec, errlog=errlog) as s:
        tools = await list_tools(s)
        return s.instructions or None, tools


def _without_token(spec: ServerSpec) -> int | None:
    """How many tools the server lists to somebody who has no token. None: it cannot be told from here."""
    if spec.transport == "stdio" or "${" in (spec.written.get("url") or ""):
        return None
    try:
        return len(asyncio.run(_server_tools(replace(spec, headers={}), WITHOUT_TOKEN_WITHIN))[1])
    except Exception:
        return 0


# Why a server could not be read. Never the text of the error itself: it can repeat an address or a header with a secret.
WHY_NOT = {
    "not_set": "it needs environment variables that are not set here",
    "not_found": "its command was not found",
    "not_allowed": "its command may not be started",
    "ended": "the program ended before it answered",
    "nothing_there": "nothing answers at its address",
    "refused": "it answered with an error; check its address and its token",
    "too_slow": f"no answer within {ANSWER_WITHIN} seconds",
    "too_many": "it lists more than 10000 tools",
    "endless": "its list of tools never ends",
    "other": "could not connect or list tools",
}
PROXY = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")


def _causes(e: BaseException) -> list[BaseException]:
    return [cause for one in e.exceptions for cause in _causes(one)] if isinstance(e, BaseExceptionGroup) else [e]


def why_not(e: BaseException) -> str:
    names = [type(cause).__name__ for cause in _causes(e)]
    for name, why in (("FileNotFoundError", "not_found"), ("PermissionError", "not_allowed"), ("ConnectError", "nothing_there"),
                      ("ConnectionClosedError", "ended"), ("TimeoutError", "too_slow"), ("TooManyTools", "too_many"), ("EndlessList", "endless"), ("MCPError", "refused"), ("HTTPStatusError", "refused")):
        if name in names:
            return why
    return "other"


def not_read(inv: dict[str, Any]) -> list[str]:
    """The servers this run says nothing about."""
    return [name for name, s in inv["servers"].items() if "error" in s]


ONLY_ON_SCREEN = "said"  # a server's own words can hold an address or a token: they are printed, never written to a file


def _telling(lines: list[str], at_most: int = 6) -> list[str]:
    """The lines of a failed start that name the reason: the ones with an error in them, or else the last ones."""
    errors = [line for line in lines if re.search(r"(?i)error|not found|denied|refused|required|missing|invalid|must ", line)]
    return list(dict.fromkeys(errors))[-at_most:] or lines[-at_most:]


def _hint(spec: ServerSpec, why: str) -> str | None:
    """What to try, where this machine's own settings point to it."""
    if spec.transport != "stdio" or why not in ("ended", "too_slow"):
        return None
    told = {n.upper() for n in spec.env or {}}
    proxy = next((n for n in PROXY if os.environ.get(n) and n.upper() not in told), None)
    if not proxy or told & {n.upper() for n in PROXY}:
        return None
    return (f"this machine uses a proxy ({proxy}) and a server that did not start was not told: a server gets only the variables that mar.toml names. "
            "Set pass_env under [project], as the comment there shows")


def inventory(project: Project) -> dict[str, Any]:
    rules = load_classification(project.classification)
    needed = load_needed_tools(project.policy)
    entries: list[ToolEntry] = []
    servers: dict[str, Any] = {}
    look: list[dict[str, str]] = []
    definitions: dict[str, dict[str, dict[str, Any]]] = {}
    for spec in project.servers:
        look += [{"server": spec.name, "tool": "", "where": "", **f} for f in checks.about_start(spec)]
        if spec.missing:
            servers[spec.name] = {"error": f"{WHY_NOT['not_set']}: {', '.join(spec.missing)}", "why": "not_set", "names": spec.missing}
            continue
        with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as own_words:
            try:
                instructions, tools = asyncio.run(_server_tools(spec, ANSWER_WITHIN, own_words))
                failed = None
            except Exception as e:  # report and go on with the other servers
                failed = why_not(e)
            own_words.seek(0)
            said = [re.sub(r"\x1b\[[0-9;]*m", "", line).rstrip() for line in own_words if line.strip()]     # without its colours
        if failed:
            why = failed
            servers[spec.name] = {"error": WHY_NOT[why], "why": why, ONLY_ON_SCREEN: _telling(said)}
            if hint := _hint(spec, why):
                servers[spec.name]["hint"] = hint
            continue
        counts = {e: 0 for e in EFFECTS}
        definitions[spec.name] = {}
        for t in tools:
            effect, how = classify(spec.name, t.name, rules)
            ann = annotations_of(t)
            definition = definition_of(t)
            entry = ToolEntry(spec.name, t.name, effect, how, ann, tool_fingerprint(t), (t.description or "")[:200], definition,
                              t.name in needed[spec.name] if spec.name in needed else None, mismatches(effect, ann))
            counts[effect] += 1
            entries.append(entry)
            here = {"server": spec.name, "tool": t.name}
            look += [{**here, **f} for f in checks.about_text({"name": t.name, **definition})]
            if name := checks.takes_address(definition):
                look.append({**here, "reason": checks.ADDRESS, "where": f"input_schema.{name}", "text": name})
            if t.name in definitions[spec.name]:
                look.append({**here, "reason": checks.TWICE, "where": "name", "text": t.name})
            definitions[spec.name][t.name] = definition
        if instructions:
            look += [{"server": spec.name, "tool": "", **f} for f in checks.about_text({"instructions": instructions})]
        open_to_all = _without_token(spec)
        if open_to_all:
            look.append({"server": spec.name, "tool": "", "reason": checks.NO_TOKEN, "where": "", "text": str(open_to_all)})
        servers[spec.name] = {
            "tools": len(tools),
            "by_effect": {k: v for k, v in counts.items() if v},
            "marked_read_only": sum(1 for t in tools if annotations_of(t).get("read_only_hint") is True),
            "marked_destructive": sum(1 for t in tools if annotations_of(t).get("destructive_hint") is True),
            "instructions": instructions,
            "token": "not checked" if open_to_all is None else "not needed" if open_to_all else "needed",
        }
        if spec.name in needed:
            servers[spec.name]["needed_but_missing"] = sorted(needed[spec.name] - set(definitions[spec.name]))
    look += checks.across_servers(definitions)
    read = {n for n in servers if "error" not in servers[n]}
    unused = [f"{server}.{pattern}" for server, table in rules.items() for pattern in table
              if (server in read and not any(fnmatch.fnmatchcase(t, pattern) or t == pattern for t in definitions[server])) or server not in servers]
    return {
        "project": project.name,
        "servers": servers,
        "total_tools": len(entries),
        "tools": [asdict(e) for e in entries],
        "mismatches": [
            {"server": e.server, "tool": e.name, "effect": e.effect, "issues": e.mismatches}
            for e in entries if any(m != "no annotations" for m in e.mismatches)
        ],
        "look_at": look,
        "classified_but_missing": unused,
    }


# ---- the lock file: what a person has reviewed, in full, so that a later change can be shown and not only counted ----

LOCK_VERSION = 2
PARTS = ("title", "description", "input_schema", "output_schema", "annotations")


def _noted(inv: dict[str, Any]) -> list[dict[str, str]]:
    """What the report asks a person to look at, as the lock file remembers it."""
    notes = [{"server": f["server"], "tool": f["tool"], "reason": f["reason"], "text": f["text"]} for f in inv.get("look_at", [])]
    notes += [{"server": m["server"], "tool": m["tool"], "reason": i, "text": ""} for m in inv.get("mismatches", [])
              for i in m["issues"] if i != "no annotations"]
    return _sorted(notes)


def _sorted(notes: list[dict[str, str]]) -> list[dict[str, str]]:
    return sorted(notes, key=lambda n: (n["server"], n["tool"], n["reason"], n["text"]))


def _tools_of(inv: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Per server and name the definition; a list of them for a name that is there more than once."""
    out: dict[str, dict[str, Any]] = {n: {} for n, s in inv["servers"].items() if "error" not in s}
    for t in inv["tools"]:
        table = out.setdefault(t["server"], {})
        if t["name"] in table:
            before = table[t["name"]]
            table[t["name"]] = sorted([*(before if isinstance(before, list) else [before]), t["definition"]], key=lambda d: json.dumps(d, sort_keys=True))
        else:
            table[t["name"]] = t["definition"]
    return out


def lock_from(inv: dict[str, Any], before: dict[str, Any] | None = None) -> dict[str, Any]:
    """What was read counts as reviewed. For a server that could not be read, what the lock file said before still holds."""
    out = {
        "version": LOCK_VERSION,
        "servers": {n: {"instructions": inv["servers"].get(n, {}).get("instructions"), "tools": tools} for n, tools in _tools_of(inv).items()},
        "looked_at": _noted(inv),
    }
    unread = set(not_read(inv))
    if before and unread and "version" in before:
        out["servers"] |= {n: s for n, s in before["servers"].items() if n in unread}
        # Also what was noted of a server that is here, because of a tool of one that is not.
        kept = [n for n in before.get("looked_at", []) if n["server"] in unread or n["reason"] in (checks.SAME_NAME, checks.OTHER_TOOL)]
        out["looked_at"] = _sorted([*out["looked_at"], *(n for n in kept if n not in out["looked_at"])])
    return out


def _first_format(name: str, definition: Any) -> str:
    """The fingerprint of lock files written before 0.2: the name, the description and the input schema."""
    if isinstance(definition, list):
        return "duplicate:" + ",".join(sorted(_first_format(name, d) for d in definition))
    body = {"name": name, "description": definition.get("description") or "", "input_schema": definition["input_schema"]}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _as_text(value: Any) -> str:
    return "" if value is None else value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)


def _what_changed(old: Any, now: Any) -> list[dict[str, str]]:
    if isinstance(old, list) or isinstance(now, list):
        return [{"part": "times it is listed", "before": str(len(old) if isinstance(old, list) else 1), "now": str(len(now) if isinstance(now, list) else 1)}]
    return [{"part": p, "before": _as_text(old.get(p)), "now": _as_text(now.get(p))} for p in PARTS if old.get(p) != now.get(p)]


def load_lock(path: Path) -> dict[str, Any]:
    """The reviewed list. A file from before 0.2 has only fingerprints and no version."""
    try:
        lock = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise LockError(f"{path} is not valid JSON ({e}). Take it back from your version control, or delete it and review again") from None
    if not isinstance(lock, dict):
        raise LockError(f"{path} is not a list of reviewed tools")
    if isinstance(lock.get("version"), int) and lock["version"] > LOCK_VERSION:
        raise LockError(f"{path} was written by a newer version of this tool")
    return lock


class LockError(ValueError):
    pass


def diff_lock(inv: dict[str, Any], lock: dict[str, Any]) -> dict[str, Any]:
    """Case D3: what is new or changed since a person reviewed it."""
    first_format = "version" not in lock
    reviewed = lock if first_format else {n: s["tools"] for n, s in lock["servers"].items()}
    now = _tools_of(inv)
    new, changed, gone, details = [], [], [], {}
    for server, tools in now.items():
        for name, definition in tools.items():
            old = reviewed.get(server, {}).get(name)
            if old is None:
                new.append(f"{server}.{name}")
            elif first_format:
                if old != _first_format(name, definition):
                    changed.append(f"{server}.{name}")
            elif old != definition:
                changed.append(f"{server}.{name}")
                details[f"{server}.{name}"] = _what_changed(old, definition)
        if not first_format and server in lock["servers"]:
            before, after = lock["servers"][server].get("instructions"), inv["servers"][server].get("instructions")
            if before != after:
                changed.append(f"{server} (instructions)")
                details[f"{server} (instructions)"] = [{"part": "instructions", "before": _as_text(before), "now": _as_text(after)}]
    for server, tools in reviewed.items():
        gone += [f"{server}.{name}" for name in tools if server in now and name not in now[server]]
    known = [] if first_format else lock.get("looked_at", [])
    return {"new": sorted(new), "changed": sorted(changed), "removed": sorted(gone), "details": details,
            "servers_gone": sorted(n for n in reviewed if n not in inv["servers"]),
            "not_looked_at": [n for n in _noted(inv) if n not in known], "first_format": first_format}


def what_is_open(inv: dict[str, Any], diff: dict[str, Any] | None) -> dict[str, int]:
    """What a person still has to do. All zero is the only clean result."""
    return {
        "unreviewed": sum(1 for t in inv["tools"] if t["effect"] == "unreviewed"),
        "no_lock": int(diff is None),
        "old_lock": int(bool(diff and diff["first_format"])),
        "changed": len(diff["new"]) + len(diff["changed"]) if diff else 0,
        "to_look_at": len(diff["not_looked_at"]) if diff else len(_noted(inv)),
    }


def _safe(text: object) -> str:
    """Text from a server, with control characters shown escaped so they cannot rewrite the terminal."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in str(text))


SHOWN_AT_MOST = 40


def _shorten(text: str, width: int = 160) -> str:
    text = " ".join(_safe(text).split())
    return text if len(text) <= width else text[:width] + "…"


def print_summary(inv: dict[str, Any], diff: dict[str, Any] | None = None) -> None:
    print(f"project: {inv['project']}   tools: {inv['total_tools']}")
    print(f"{'server':<22}{'tools':>6}  by effect")
    for name, s in inv["servers"].items():
        if "error" in s:
            print(f"{name:<22}{'-':>6}  NOT READ: {s['error']}")
            for line in s.get(ONLY_ON_SCREEN, []):
                print(f"{'':<30}| {_shorten(line)}")
            continue
        effects = ", ".join(f"{k} {v}" for k, v in s["by_effect"].items())
        print(f"{name:<22}{s['tools']:>6}  {effects}")
        spare = [t for t in inv["tools"] if t["server"] == name and t["needed"] is False]
        if spare:
            print(f"{'':<30}not needed for the work: {len(spare)} of {s['tools']}")
        if s.get("needed_but_missing"):
            print(f"{'':<30}needed, but the server does not have: {_safe(', '.join(s['needed_but_missing']))}")
    for hint in sorted({s["hint"] for s in inv["servers"].values() if s.get("hint")}):
        print(f"\n{hint}")
    if inv["mismatches"]:
        print(f"\nWhat tools say about themselves vs. what they do ({len(inv['mismatches'])}):")
        for m in inv["mismatches"]:
            print(f"  {_safe(m['server'])}.{_safe(m['tool'])}: {_safe('; '.join(i for i in m['issues'] if i != 'no annotations'))}")
    if inv["look_at"]:
        print(f"\nTo look at ({len(inv['look_at'])}):")
        for f in inv["look_at"][:SHOWN_AT_MOST]:
            print(f"  {_safe(f['server'])}{'.' + _safe(f['tool']) if f['tool'] else ''} {f['reason']}: {_shorten(f['text'])}")
        if len(inv["look_at"]) > SHOWN_AT_MOST:
            print(f"  and {len(inv['look_at']) - SHOWN_AT_MOST} more in the report")
    if inv["classified_but_missing"]:
        print(f"\nclassification.toml names what no server has: {_safe(', '.join(inv['classified_but_missing']))}")
    if diff:
        print(f"\nChanged since the review: new {len(diff['new'])}, changed {len(diff['changed'])}, removed {len(diff['removed'])}")
        effect = {f"{t['server']}.{t['name']}": t["effect"] for t in inv["tools"]}
        for name in diff["new"]:
            print(f"  new      {_safe(name)}: {effect[name]}")
        for name in diff["changed"]:
            print(f"  changed  {_safe(name)}: {', '.join(d['part'] for d in diff['details'].get(name, [])) or 'its description or its input'}")
        for name in diff["removed"]:
            print(f"  removed  {_safe(name)}")
        if diff["servers_gone"]:
            print(f"  no longer in mar.toml: {_safe(', '.join(diff['servers_gone']))}")


def save(inv: dict[str, Any], out: Path) -> None:
    """The result without the full definitions; those are in the lock file."""
    out.parent.mkdir(parents=True, exist_ok=True)
    slim = {**inv, "tools": [{k: v for k, v in t.items() if k != "definition"} for t in inv["tools"]],
            "servers": {n: {k: v for k, v in s.items() if k != ONLY_ON_SCREEN} for n, s in inv["servers"].items()}}
    out.write_text(json.dumps(slim, indent=2), encoding="utf-8")
