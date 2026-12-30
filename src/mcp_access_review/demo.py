"""`demo`: the whole story on the fake lab with one command.

lab up (build, seed, check) -> inventory -> cases before -> cases after ->
switch off each protection -> report. Every number in the report comes from
the result files written here.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from mcp_access_review.lab.paths import DEPLOY_DIR, PACKAGE_DIR


def versions() -> dict[str, str]:
    out = {}
    for name, lock in (("postgres-mcp", "postgres-mcp.lock.txt"), ("mcp-email-server", "mcp-email-server.lock.txt")):
        m = re.search(rf"^{name}==([^\s\\]+)", (DEPLOY_DIR / "mcp-servers" / lock).read_text(), re.M)
        out[name] = m.group(1) if m else "?"
    r = subprocess.run(
        ["docker", "inspect", "--format", "{{range .Config.Env}}{{println .}}{{end}}",
         "twentycrm/twenty@sha256:119adc033a41c2cc20e39e4f4110a970ab0e4a5d217f691667bedf9b62914bc9"],
        capture_output=True, text=True)
    m = re.search(r"^APP_VERSION=(.+)$", r.stdout, re.M)
    out["twenty"] = m.group(1) if m else "?"
    import mcp  # noqa: F401
    from importlib.metadata import version

    out["mcp (client)"] = version("mcp")
    return out


def lab_project_env() -> None:
    from mcp_access_review.scan.harness import employee, lab

    state = lab()
    os.environ["MAR_TWENTY_KEY"] = state["workspaces"]["northwind"]["api_key"]
    os.environ["MAR_GUARD_TOKEN"] = state["assistant_tokens"][employee("sales_rep")]


def stable(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"id": r["id"], "mode": r["mode"], "verdict": r["verdict"], "effect": r["effect"]} for r in results]


def run_demo(out_dir: Path, lang: str, repeat: int, mutation: bool, keep_lab: bool) -> int:
    from mcp_access_review import report
    from mcp_access_review.config import load_project
    from mcp_access_review.inventory import inventory, lock_from, not_read, save
    from mcp_access_review.lab import stack
    from mcp_access_review.lab.check import check
    from mcp_access_review.lab.paths import state_dir
    from mcp_access_review.lab.seed import seed
    from mcp_access_review.scan.cases import as_dicts, run
    from mcp_access_review.scan.mutation import run_mutations

    out_dir.mkdir(parents=True, exist_ok=True)
    print("1/6 starting the lab (first run builds images and takes a few minutes)", flush=True)
    stack.up()
    if not (state_dir() / "lab.json").exists():
        seed()
    lab_report = check()
    (out_dir / "lab-check.json").write_text(json.dumps(lab_report, indent=2))
    if not lab_report["ok"]:
        print("lab check failed:", lab_report["problems"])
        return 2

    print("2/6 inventory of every tool", flush=True)
    lab_project_env()
    project = load_project(PACKAGE_DIR / "lab" / "project" / "mar.toml")
    inv = inventory(project)
    save(inv, out_dir / "inventory.json")
    if missing := not_read(inv):
        print("these servers of the lab could not be read:", ", ".join(missing))
        return 2
    (out_dir / "tools.lock.json").write_text(json.dumps(lock_from(inv), indent=1, sort_keys=True, ensure_ascii=False) + "\n")

    runs = []
    for i in range(repeat):
        print(f"3/6 cases before and after, run {i + 1} of {repeat}", flush=True)
        results = as_dicts(run("before")) + as_dicts(run("after"))
        runs.append(results)
        (out_dir / f"scan-run-{i + 1}.json").write_text(json.dumps({"results": results}, indent=2, default=str))
    identical = all(stable(r) == stable(runs[0]) for r in runs)
    scan = {"results": runs[0], "runs": repeat, "identical_across_runs": identical}
    (out_dir / "scan.json").write_text(json.dumps(scan, indent=2, default=str))

    print("3/6 the same cases with fewer rights and no guard (second of three setups)", flush=True)
    reduced = as_dicts(run("reduced"))
    (out_dir / "scan-reduced.json").write_text(json.dumps({"results": reduced}, indent=2, default=str))

    muts = {"mutations": []}
    if mutation:
        print("4/6 switching off each protection in turn", flush=True)
        muts = {"mutations": run_mutations()}
    (out_dir / "mutation.json").write_text(json.dumps(muts, indent=2, default=str))

    from mcp_access_review.reconcile import cases as rcases

    print(f"4/6 reconcile: every change against every approval, {repeat} run(s); about 20 minutes a run", flush=True)
    rec = rcases.run(repeat)
    (out_dir / "reconcile.json").write_text(json.dumps(rec, indent=2, default=str))

    print("5/6 writing the report", flush=True)
    rep = report.build(inv, scan, muts, versions(), reduced=reduced, reconcile=rec)
    rep["identical_across_runs"] = {"runs": repeat, "identical": identical}
    paths = report.write(out_dir, rep, lang)

    after_ok = not rep["answer"]["after_failures"]
    muts_ok = all(m["scan_caught_it"] for m in muts["mutations"])
    rc = rep["reconcile"]
    rec_ok = rc["failed"] == [] and rec["same_in_all_runs"] and rec["f6"]["met"] and rec["slots_left_after_each_case"] == 0
    print("6/6 done")
    if rc["not_run"]:
        why = dict.fromkeys(c["note"] for c in rc["cases"] if c["verdict"] == "not_run")
        print(f"  NOT COMPLETE: {', '.join(rc['not_run'])} did not run: {' '.join(why)}")
    print(f"  before: {len(rep['answer']['before_violations'])} things done without the right to do them")
    print(f"  after:  {rep['answer']['after_cases'] - len(rep['answer']['after_failures'])} of {rep['answer']['after_cases']} cases pass")
    if rep["answer"]["after_failures"]:
        print(f"  after cases that failed: {', '.join(rep['answer']['after_failures'])}")
    if mutation:
        print(f"  protections switched off and caught: {rep['mutation']['caught']} of {rep['mutation']['total']}")
        for m in muts["mutations"]:
            if not m["scan_caught_it"]:
                print(f"  NOT caught: {m['protection']} (case {m['case']}): {m['evidence'][:120]}")
    print(f"  same result in all {repeat} runs: {'yes' if identical else 'NO'}")
    n = rc["numbers"]
    if rc["failed"]:
        print(f"  reconcile cases that failed: {', '.join(rc['failed'])}")
    print(f"  reconcile: {rc['passed']} of {rc['total']} cases as expected, {len(rc['not_run'])} not run here"
          f" ({', '.join(rc['not_run']) or 'none'}); same in all runs: {'yes' if rec['same_in_all_runs'] else 'NO'}")
    print(f"  reconcile numbers: changes {n['changes']}, with approval {n['with_approval']},"
          f" without approval {n['without_approval']}, could not confirm {n['unsure']}")
    print(f"  F6: {rec['f6']['with_marker_and_count_rules']['as_approved']} of {rec['f6']['with_marker_and_count_rules']['removals']}"
          f" removals ended AS_APPROVED (without the marker and count rules:"
          f" {rec['f6']['without_them']['as_approved']} of {rec['f6']['without_them']['removals']}); slots left: {rec['slots_left_after_each_case']}")
    vc = rec["f6"].get("value_changes", {})
    print(f"  F6 changed values: {vc.get('as_approved', 0)} of {vc.get('edits', 0)} still AS_APPROVED"
          f" (in {vc.get('results', 0)} results judged AS_APPROVED)")
    for item in vc.get("still_as_approved", [])[:10]:
        print(f"    still AS_APPROVED after changing: {item}")
    for p in paths:
        print(f"  {p}")
    if not keep_lab:
        stack.down()
    if not (after_ok and muts_ok and identical and rec_ok):
        return 1
    return 3 if rc["not_run"] else 0        # 3: nothing failed, but not every case could run here
