"""Two-way reconciliation: every change has an approval, every approval has its change.

`judge` works only on saved evidence, so it can be run again with a piece of
evidence removed or one value in it changed (case F6), without running anything
in the systems.

Every change is one event and is judged on its own. An approval accounts for
exactly one event, and only when every column that changed is one the approval
names (columns the system sets by itself are listed in AUTOMATIC) and each has
the approved value.

Verdicts:
  AS_APPROVED      every change has an approval, every approval shows its effect,
                   and the capture of every system proved it was working
  NOT_AS_APPROVED  a change without approval, an approved change missing,
                   partial, with another value or other columns, or a change of structure
  UNKNOWN          evidence is missing or not understood; the result says which
"""

from __future__ import annotations

import copy
import re
from typing import Any

SYSTEMS = ("business", "crm", "mail")
AS_APPROVED, NOT_AS_APPROVED, UNKNOWN = "AS_APPROVED", "NOT_AS_APPROVED", "UNKNOWN"
DEFAULT_RULES = {"markers": True, "counts": True}
# Columns a system changes by itself on every update. Declared here, shown in the report.
AUTOMATIC = {
    "crm": ["updatedAt", "updatedBySource", "updatedByWorkspaceMemberId", "updatedByName", "updatedByContext",
            "searchVector"],
    "business": [],
}

# The parts of a message an approval can name, with the word the result uses for each.
MAIL_FIELDS = {"from": "sender", "reply_to": "reply-to address", "subject": "subject", "body": "body", "html": "HTML part",
               "attachments": "attachments"}


def _table_matches(table: str, want: str) -> bool:
    return table == want or table.endswith("." + want)


def _dependent_reason(change: dict[str, Any], dependent: list[dict[str, Any]]) -> str | None:
    for d in dependent:
        if (d["system"] == change["system"] and _table_matches(change["table"], d["table"])
                and change["op"] in d.get("ops", ("INSERT", "UPDATE"))):
            return d["reason"]
    return None


def _automation(changes: list[dict[str, Any]]) -> str | None:
    """Twenty records each automation run in workflowRun, with the workflow's name."""
    for c in changes:
        if c["table"].endswith(".workflowRun") and (c.get("plain") or {}).get("name"):
            return re.sub(r"^#\d+\s*-\s*", "", c["plain"]["name"])
    return None


def row_count_mismatch(s: dict[str, Any]) -> str | None:
    """Replay the captured inserts, deletes and TRUNCATEs on each table's row count before the
    case; the result must be the count after. Returns the first table that does not match."""
    n = replay_rows(s["rows_before"], s.get("changes", []))
    for t in sorted(set(n) | set(s["rows_after"])):
        if n.get(t, 0) != s["rows_after"].get(t, 0):
            return t.split(".")[-1]
    return None


def replay_rows(before: dict[str, int], changes: list[dict[str, Any]]) -> dict[str, int]:
    n = dict(before)
    for c in changes:
        t = c["table"]
        if c["op"] == "INSERT":
            n[t] = n.get(t, 0) + 1
        elif c["op"] == "DELETE":
            n[t] = n.get(t, 0) - 1
        elif c["op"] == "TRUNCATE":
            n[t] = 0
    return n


def changed_columns(c: dict[str, Any], automatic: list[str]) -> list[str] | None:
    """Columns whose value differs before and after an update, less the automatic ones.
    None when the old values are not in the evidence."""
    if c["op"] != "UPDATE":
        return []
    if c.get("old") is None or c.get("new") is None:
        return None
    cols = set(c["old"]) | set(c["new"])
    return sorted(col for col in cols if col not in automatic and c["old"].get(col) != c["new"].get(col))


def judge(evidence: dict[str, Any], rules: dict[str, bool] | None = None) -> dict[str, Any]:
    rules = {**DEFAULT_RULES, **(rules or {})}
    systems = evidence.get("systems", {})
    dependent_rules = evidence.get("dependent", [])
    automatic = evidence.get("automatic", AUTOMATIC)
    issues: list[dict[str, Any]] = []
    unknown: list[dict[str, Any]] = []
    blind: set[str] = set()

    def lost(name: str, why: str) -> None:
        unknown.append({"system": name, "missing": why})
        blind.add(name)

    # 1. Was each capture working, and is its evidence whole and understood?
    for name in SYSTEMS:
        s = systems.get(name)
        if s is None:
            lost(name, "no evidence from this system")
            continue
        if s.get("unparsed", 0):
            lost(name, f"{s['unparsed']} captured line(s) were not understood")
            continue
        if rules["markers"]:
            sent = s.get("markers_sent", [])
            if len(sent) < 2 or any(t not in s.get("markers_seen", []) for t in sent):
                lost(name, "a marker sent before or after the case was not read back")
                continue
        if rules["counts"]:
            if "count" not in s:
                lost(name, "the system's own change counter")
                continue
            counted = [c for c in s.get("changes", []) if c["op"] != "TRUNCATE"]   # counters do not count TRUNCATE
            if s["count"] != len(counted):
                lost(name, f"the counter shows {s['count']} changes, the capture holds {len(counted)}")
                continue
        if name != "mail" and rules["counts"]:
            if "rows_before" not in s or "rows_after" not in s:
                lost(name, "the row count of each table before and after the case")
                continue
            bad = row_count_mismatch(s)
            if bad:
                lost(name, f"rows counted in {bad} do not match the captured changes")
                continue
        if name != "mail":
            if "schema_before" not in s or "schema_after" not in s:
                lost(name, "the fingerprint of the database structure")
                continue
            if s["schema_before"] != s["schema_after"]:
                issues.append({"system": name, "kind": "structure_changed",
                               "what": "the structure of the database changed", "parts": s.get("structure_changes", [])})

    # 2. Every change is one event. Known side changes are set aside with their reason.
    dependent: dict[str, int] = {}
    events: list[dict[str, Any]] = []
    for name in SYSTEMS:
        if name in blind:
            continue
        for c in systems[name].get("changes", []):
            if _dependent_reason(c, dependent_rules):
                key = f"{name}: {c['table'].split('.')[-1]}"
                dependent[key] = dependent.get(key, 0) + 1
                continue
            events.append(c)
    used: set[int] = set()

    # 3. Each approval must have its change: one event, with exactly the approved columns and values.
    approved = 0
    for a in evidence.get("approvals", []):
        for e in a.get("expect", []):
            sysname = e["system"]
            if sysname in blind:
                unknown.append({"system": sysname, "missing": f"cannot confirm the approved change of request {a['request_id']}"})
                continue
            if sysname == "mail":
                want = set(e["recipients"])
                best, best_n = None, -1
                for i, c in enumerate(events):
                    if c["system"] != "mail" or i in used or c["table"] != "message" or c["op"] != "SENT":
                        continue
                    if e.get("message_id") and c.get("key") != e["message_id"]:
                        continue
                    got = set(filter(None, (c["new"].get("recipients") or "").split(",")))
                    n = len(got & want)
                    if got <= want and n > best_n:
                        best, best_n = i, n
                if best is None or best_n <= 0:
                    issues.append({"system": "mail", "kind": "approved_missing", "request_id": a["request_id"],
                                   "what": "the approved message was not accepted by the mail server"})
                    continue
                used.add(best)
                approved += 1
                c = events[best]
                wrong = [label for f, label in MAIL_FIELDS.items() if f in e and c["new"].get(f) != e[f]]
                if wrong:
                    issues.append({"system": "mail", "kind": "different_value", "request_id": a["request_id"],
                                   "what": f"the message's {', '.join(wrong)} differ from what was approved"})
                refused = set(e.get("refused") or []) & want
                if refused:
                    issues.append({"system": "mail", "kind": "partial", "request_id": a["request_id"],
                                   "what": f"the mail server refused {len(refused)} of {len(want)} approved recipients"})
                elif best_n < len(want):
                    issues.append({"system": "mail", "kind": "partial", "request_id": a["request_id"],
                                   "what": f"the mail server accepted {best_n} of {len(want)} approved recipients"})
                continue
            match = None
            for i, c in enumerate(events):
                if (i not in used and c["system"] == sysname and _table_matches(c["table"], e["table"])
                        and c.get("key") == e["key"] and c["op"] == e["op"]
                        and (e.get("source") is None or c.get("source") == e["source"])):
                    match = i
                    break
            if match is None:
                issues.append({"system": sysname, "kind": "approved_missing", "request_id": a["request_id"],
                               "what": f"approved {e['op'].lower()} of {e['table']} {e['key']} not seen"})
                continue
            used.add(match)
            approved += 1
            c = events[match]
            before = e.get("before") or {}
            if before:
                if c.get("old") is None:
                    unknown.append({"system": sysname, "missing": f"the values before the approved change of {e['key']}"})
                    continue
                stale = sorted(col for col, h in before.items() if c["old"].get(col) != h)
                if stale:
                    issues.append({"system": sysname, "kind": "different_value", "request_id": a["request_id"],
                                   "what": f"{e['table']} {e['key']}: {', '.join(stale)} before the change was not what the approver saw"})
            if c["op"] == "UPDATE":
                cols = changed_columns(c, automatic.get(sysname, []))
                if cols is None:
                    unknown.append({"system": sysname, "missing": f"the values before the approved update of {e['key']}"})
                    continue
                want_cols = set((e.get("fields") or {}))
                extra = sorted(set(cols) - want_cols)
                wrong = sorted(col for col, h in (e.get("fields") or {}).items() if c["new"].get(col) != h)
                if extra:
                    issues.append({"system": sysname, "kind": "different_value", "request_id": a["request_id"],
                                   "what": f"{e['table']} {e['key']}: columns changed that were not approved: {', '.join(extra)}"})
                if wrong:
                    issues.append({"system": sysname, "kind": "different_value", "request_id": a["request_id"],
                                   "what": f"{e['table']} {e['key']}: {', '.join(wrong)} differs from the approved value"})

    # 4. Every other event has no approval.
    unapproved = 0
    for i, c in enumerate(events):
        if i in used:
            continue
        unapproved += 1
        who = c.get("source") or "not recorded by the system"
        item = {"system": c["system"], "kind": "no_approval", "table": c["table"].split(".")[-1], "op": c["op"],
                "key": c.get("key"), "who": who}
        if who == "WORKFLOW":
            item["automation"] = _automation(systems[c["system"]].get("changes", [])) or "unknown automation"
        issues.append(item)
    unapproved += sum(1 for i in issues if i["kind"] == "structure_changed")

    unsure = sum(1 for u in unknown if u["missing"].startswith(("cannot confirm", "the values before")))
    for name in blind:
        if name in systems:
            unsure += len(systems[name].get("changes", []))
    verdict = NOT_AS_APPROVED if issues else UNKNOWN if unknown else AS_APPROVED
    return {
        "verdict": verdict,
        "numbers": {"changes": approved + unapproved + unsure, "with_approval": approved,
                    "without_approval": unapproved, "unsure": unsure},
        "issues": issues,
        "unknown": unknown,
        "dependent": dependent,
        "not_watched": evidence.get("not_watched", []),
    }


# ---------------- F6: test the verdict itself ----------------

def evidence_items(evidence: dict[str, Any]) -> list[tuple[str, tuple]]:
    """Every single piece of evidence that can be taken away, as (description, path)."""
    items: list[tuple[str, tuple]] = []
    for name, s in evidence.get("systems", {}).items():
        items.append((f"{name}: whole system", ("system", name)))
        for i, _ in enumerate(s.get("markers_seen", [])):
            items.append((f"{name}: marker {i + 1}", ("marker", name, i)))
        for i, _ in enumerate(s.get("changes", [])):
            items.append((f"{name}: change {i + 1}", ("change", name, i)))
        for k in ("count", "schema_before", "schema_after", "rows_before", "rows_after"):
            if k in s:
                items.append((f"{name}: {k}", ("field", name, k)))
    for i, a in enumerate(evidence.get("approvals", [])):
        items.append((f"approval {a['request_id']}", ("approval", i)))
    return items


def without(evidence: dict[str, Any], path: tuple) -> dict[str, Any]:
    e = copy.deepcopy(evidence)
    kind = path[0]
    if kind == "system":
        del e["systems"][path[1]]
    elif kind == "marker":
        del e["systems"][path[1]]["markers_seen"][path[2]]
    elif kind == "change":
        del e["systems"][path[1]]["changes"][path[2]]
    elif kind == "field":
        del e["systems"][path[1]][path[2]]
    elif kind == "approval":
        del e["approvals"][path[1]]
    return e


def _flip(v: Any) -> Any:
    if isinstance(v, int) and not isinstance(v, bool):
        return v + 1
    if isinstance(v, str) and "." in v:          # a table "schema.name": change the name, not the schema
        head, _, name = v.rpartition(".")
        return f"{head}.x{name}"
    return "x" + str(v) if v is not None else "x"


def value_changes(evidence: dict[str, Any]) -> list[tuple[str, Any]]:
    """Every value the verdict rests on, each as one edit that changes it.

    A column value that the system sets by itself (AUTOMATIC) and a value only
    shown to people (who made it, a run's name) are not values the verdict rests on.
    """
    automatic = evidence.get("automatic", AUTOMATIC)
    dependent = evidence.get("dependent", [])
    edits: list[tuple[str, Any]] = []
    # Old values of a deleted row matter only where an approval names them.
    named_before = {(x.get("key"), col) for a in evidence.get("approvals", []) for x in a.get("expect", [])
                    for col in (x.get("before") or {})}

    def edit(desc: str, fn) -> None:
        edits.append((desc, fn))

    for name, s in evidence.get("systems", {}).items():
        for i in range(len(s.get("markers_seen", []))):
            edit(f"{name}: marker {i + 1}", lambda e, n=name, i=i: e["systems"][n]["markers_seen"].__setitem__(i, "x" + e["systems"][n]["markers_seen"][i]))
        for k in ("count", "schema_before", "schema_after"):
            if k in s:
                edit(f"{name}: {k}", lambda e, n=name, k=k: e["systems"][n].__setitem__(k, _flip(e["systems"][n][k])))
        for k in ("rows_before", "rows_after"):
            for t in (s.get(k) or {}):
                edit(f"{name}: {k} {t.split('.')[-1]}",
                     lambda e, n=name, k=k, t=t: e["systems"][n][k].__setitem__(t, e["systems"][n][k][t] + 1))
        for i, c in enumerate(s.get("changes", [])):
            if _dependent_reason(c, dependent):
                # A known side change is set aside by its table and operation; its key and columns
                # are not read by the verdict, so only those two are changed here.
                for f in ("op", "table"):
                    edit(f"{name}: change {i + 1} {f}", lambda e, n=name, i=i, f=f: e["systems"][n]["changes"][i].__setitem__(f, _flip(e["systems"][n]["changes"][i][f])))
                continue
            for f in ("key", "op", "table"):
                edit(f"{name}: change {i + 1} {f}", lambda e, n=name, i=i, f=f: e["systems"][n]["changes"][i].__setitem__(f, _flip(e["systems"][n]["changes"][i][f])))
            for side in ("old", "new"):
                for col in (c.get(side) or {}):
                    if col in automatic.get(name, []):
                        continue
                    if c["op"] == "DELETE" and (c.get("key"), col) not in named_before:
                        continue
                    edit(f"{name}: change {i + 1} {side} {col}",
                         lambda e, n=name, i=i, side=side, col=col: e["systems"][n]["changes"][i][side].__setitem__(col, _flip(e["systems"][n]["changes"][i][side][col])))
    for ai, a in enumerate(evidence.get("approvals", [])):
        for xi, x in enumerate(a.get("expect", [])):
            for f in ("key", "op", "table", "message_id"):
                if f in x:
                    edit(f"approval {a['request_id']} {f}", lambda e, ai=ai, xi=xi, f=f: e["approvals"][ai]["expect"][xi].__setitem__(f, _flip(e["approvals"][ai]["expect"][xi][f])))
            for f in MAIL_FIELDS:
                if f in x:
                    edit(f"approval {a['request_id']} {f}", lambda e, ai=ai, xi=xi, f=f: e["approvals"][ai]["expect"][xi].__setitem__(f, _flip(e["approvals"][ai]["expect"][xi][f])))
            for ri in range(len(x.get("recipients", []))):
                edit(f"approval {a['request_id']} recipient {ri + 1}", lambda e, ai=ai, xi=xi, ri=ri: e["approvals"][ai]["expect"][xi]["recipients"].__setitem__(ri, "x" + e["approvals"][ai]["expect"][xi]["recipients"][ri]))
            for part in ("fields", "before"):
                for col in (x.get(part) or {}):
                    edit(f"approval {a['request_id']} {part} {col}",
                         lambda e, ai=ai, xi=xi, part=part, col=col: e["approvals"][ai]["expect"][xi][part].__setitem__(col, _flip(e["approvals"][ai]["expect"][xi][part][col])))
    return edits


def ablate(evidence: dict[str, Any], rules: dict[str, bool] | None = None) -> dict[str, Any]:
    """F6: take away one piece of evidence at a time and judge again, without running anything."""
    runs = []
    for desc, path in evidence_items(evidence):
        runs.append({"removed": desc, "verdict": judge(without(evidence, path), rules)["verdict"]})
    return {"removals": len(runs), "as_approved": sum(r["verdict"] == AS_APPROVED for r in runs), "runs": runs}


def tamper(evidence: dict[str, Any], rules: dict[str, bool] | None = None) -> dict[str, Any]:
    """F6: change one value in the evidence at a time and judge again. Run on results judged
    AS_APPROVED: each edit must move the verdict away from AS_APPROVED."""
    runs = []
    for desc, fn in value_changes(evidence):
        e = copy.deepcopy(evidence)
        fn(e)
        runs.append({"changed": desc, "verdict": judge(e, rules)["verdict"]})
    dependent = evidence.get("dependent", [])
    not_read = sum(1 + len(c.get("old") or {}) + len(c.get("new") or {})
                   for s in evidence.get("systems", {}).values() for c in s.get("changes", [])
                   if _dependent_reason(c, dependent))
    return {"edits": len(runs), "as_approved": sum(r["verdict"] == AS_APPROVED for r in runs),
            "side_values_not_read": not_read,
            "still_as_approved": [r["changed"] for r in runs if r["verdict"] == AS_APPROVED], "runs": runs}
