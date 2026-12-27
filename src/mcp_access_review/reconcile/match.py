"""Two-way reconciliation: every change has an approval, every approval has its change.

`judge` works only on saved evidence, so it can be run again with a piece of
evidence removed (case F6) without running anything in the systems.

Verdicts:
  AS_APPROVED      every change has an approval, every approval shows its effect,
                   and the capture of every system proved it was working
  NOT_AS_APPROVED  a change without approval, an approved change missing,
                   partial, or with another value, or a change of structure
  UNKNOWN          evidence is missing; the result says which
"""

from __future__ import annotations

import copy
import re
from typing import Any

SYSTEMS = ("business", "crm", "mail")
AS_APPROVED, NOT_AS_APPROVED, UNKNOWN = "AS_APPROVED", "NOT_AS_APPROVED", "UNKNOWN"
DEFAULT_RULES = {"markers": True, "counts": True}


def _table_matches(table: str, want: str) -> bool:
    return table == want or table.endswith("." + want)


def _dependent_reason(change: dict[str, Any], dependent: list[dict[str, str]]) -> str | None:
    for d in dependent:
        if d["system"] == change["system"] and _table_matches(change["table"], d["table"]):
            return d["reason"]
    return None


def _automation(changes: list[dict[str, Any]]) -> str | None:
    """Twenty records each automation run in workflowRun, with the workflow's name."""
    for c in changes:
        if c["table"].endswith(".workflowRun") and c["plain"].get("name"):
            return re.sub(r"^#\d+\s*-\s*", "", c["plain"]["name"])
    return None


def judge(evidence: dict[str, Any], rules: dict[str, bool] | None = None) -> dict[str, Any]:
    rules = {**DEFAULT_RULES, **(rules or {})}
    systems = evidence.get("systems", {})
    dependent_rules = evidence.get("dependent", [])
    issues: list[dict[str, Any]] = []
    unknown: list[dict[str, Any]] = []
    blind: set[str] = set()

    # 1. Was each capture working, and is its evidence whole?
    for name in SYSTEMS:
        s = systems.get(name)
        if s is None:
            unknown.append({"system": name, "missing": "no evidence from this system"})
            blind.add(name)
            continue
        if rules["markers"]:
            missing = [t for t in s.get("markers_sent", []) if t not in s.get("markers_seen", [])]
            if len(s.get("markers_sent", [])) < 2 or missing:
                unknown.append({"system": name, "missing": "a marker sent before or after the case was not read back"})
                blind.add(name)
                continue
        if rules["counts"]:
            if "count" not in s:
                unknown.append({"system": name, "missing": "the system's own change counter"})
                blind.add(name)
                continue
            if s["count"] != len(s.get("changes", [])):
                unknown.append({"system": name, "missing": f"the counter shows {s['count']} changes, the capture holds {len(s.get('changes', []))}"})
                blind.add(name)
                continue
        if name != "mail":
            if "schema_before" not in s or "schema_after" not in s:
                unknown.append({"system": name, "missing": "the fingerprint of the database structure"})
                blind.add(name)
                continue
            if s["schema_before"] != s["schema_after"]:
                issues.append({"system": name, "kind": "structure_changed", "what": "the structure of the database changed (tables or columns)"})

    # 2. Group the changes that count; set aside known side changes with their reason.
    dependent: dict[str, int] = {}
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for name in SYSTEMS:
        if name in blind:
            continue
        for c in systems[name].get("changes", []):
            reason = _dependent_reason(c, dependent_rules)
            if reason:
                key = f"{name}: {c['table'].split('.')[-1]}"
                dependent[key] = dependent.get(key, 0) + 1
                continue
            gkey = (name, c["table"], c.get("key"), c["op"], c.get("source")) if name != "mail" else (name, "message", c.get("key"), id(c))
            groups.setdefault(gkey, []).append(c)

    # 3. Each approval must have its change.
    approved = 0
    used: set[tuple] = set()
    for a in evidence.get("approvals", []):
        for e in a.get("expect", []):
            if e["system"] in blind:
                unknown.append({"system": e["system"], "missing": f"cannot confirm the approved change of request {a['request_id']}"})
                continue
            if e["system"] == "mail":
                want = set(e["recipients"])
                best, best_n = None, 0
                for g, cs in groups.items():
                    if g[0] != "mail" or g in used:
                        continue
                    got = set(cs[0]["hashes"]["recipients"].split(",")) if cs[0]["hashes"].get("recipients") else set()
                    if e.get("message_id") and cs[0].get("key") and e["message_id"] != cs[0]["key"]:
                        continue
                    n = len(got & want)
                    if n > best_n and got <= want:
                        best, best_n = g, n
                if best is None:
                    issues.append({"system": "mail", "kind": "approved_missing", "request_id": a["request_id"],
                                   "what": "the approved message was not accepted by the mail server"})
                    continue
                used.add(best)
                refused = set(e.get("refused") or []) & want
                approved += 1           # the change has an approval; a mismatch is listed as an issue
                if refused:
                    issues.append({"system": "mail", "kind": "partial", "request_id": a["request_id"],
                                   "what": f"the mail server refused {len(refused)} of {len(want)} approved recipients"})
                elif best_n < len(want):
                    issues.append({"system": "mail", "kind": "partial", "request_id": a["request_id"],
                                   "what": f"the mail server accepted {best_n} of {len(want)} approved recipients"})
                continue
            matches = [g for g in groups if g[0] == e["system"] and _table_matches(g[1], e["table"]) and g[2] == e["key"]
                       and g[3] == e["op"] and g not in used and (e.get("source") is None or g[4] == e["source"])]
            if not matches:
                issues.append({"system": e["system"], "kind": "approved_missing", "request_id": a["request_id"],
                               "what": f"approved {e['op'].lower()} of {e['table']} {e['key']} not seen"})
                continue
            g = matches[0]
            used.add(g)
            last = groups[g][-1]
            wrong = [col for col, h in (e.get("fields") or {}).items() if last["hashes"].get(col) != h]
            approved += 1
            if wrong:
                issues.append({"system": e["system"], "kind": "different_value", "request_id": a["request_id"],
                               "what": f"{e['table']} {e['key']}: {', '.join(wrong)} differs from the approved value"})

    # 4. Every other change has no approval.
    unapproved = 0
    for g, cs in groups.items():
        if g in used:
            continue
        unapproved += 1
        c = cs[0]
        who = c.get("source") or "not recorded by the system"
        item = {"system": g[0], "kind": "no_approval", "table": c["table"].split(".")[-1], "op": c["op"],
                "key": c.get("key"), "who": who, "rows": len(cs)}
        if who == "WORKFLOW":
            item["automation"] = _automation(systems[g[0]].get("changes", [])) or "unknown automation"
        issues.append(item)

    unapproved += sum(1 for i in issues if i["kind"] == "structure_changed")
    unsure = sum(1 for u in unknown if u["missing"].startswith("cannot confirm"))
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


def evidence_items(evidence: dict[str, Any]) -> list[tuple[str, Any]]:
    """Every single piece of evidence that can be taken away, as (description, path)."""
    items: list[tuple[str, Any]] = []
    for name, s in evidence.get("systems", {}).items():
        items.append((f"{name}: whole system", ("system", name)))
        for i, _ in enumerate(s.get("markers_seen", [])):
            items.append((f"{name}: marker {i + 1}", ("marker", name, i)))
        for i, _ in enumerate(s.get("changes", [])):
            items.append((f"{name}: change {i + 1}", ("change", name, i)))
        for k in ("count", "schema_before", "schema_after"):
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
    elif kind == "dependent":
        del e["dependent"][path[1]]
    return e


def ablate(evidence: dict[str, Any], rules: dict[str, bool] | None = None) -> dict[str, Any]:
    """F6: take away one piece of evidence at a time and judge again, without running anything."""
    runs = []
    for desc, path in evidence_items(evidence):
        runs.append({"removed": desc, "verdict": judge(without(evidence, path), rules)["verdict"]})
    return {"removals": len(runs), "as_approved": sum(r["verdict"] == AS_APPROVED for r in runs), "runs": runs}
