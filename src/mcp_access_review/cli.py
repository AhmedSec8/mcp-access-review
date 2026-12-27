"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from mcp_access_review.inventory import _safe


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mcp-access-review")
    sub = parser.add_subparsers(dest="command", required=True)

    lab = sub.add_parser("lab", help="manage the local lab with fake data")
    lab_sub = lab.add_subparsers(dest="lab_command", required=True)
    lab_sub.add_parser("up", help="start the lab, seed fake data, check every system")
    lab_sub.add_parser("down", help="remove the lab completely")
    lab_sub.add_parser("seed", help="create the two fake companies and their data")
    lab_sub.add_parser("check", help="check every lab system and print what was found")

    inv = sub.add_parser("inventory", help="list every tool of every server and what it really does")
    inv.add_argument("--config", default="mar.toml")
    inv.add_argument("--out", default="results/inventory.json")
    inv.add_argument("--write-lock", action="store_true", help="record the current tools as reviewed")

    sc = sub.add_parser("scan", help="run cases A to E against the lab")
    sc.add_argument("--mode", choices=["before", "after", "both"], default="both")
    sc.add_argument("--out", default="results/scan.json")
    mu = sub.add_parser("mutate", help="switch off each guard protection in turn and check its case turns red")
    mu.add_argument("--out", default="results/mutation.json")

    rc = sub.add_parser("reconcile", help="on the running lab: every change in the three systems against every approval")
    rc.add_argument("--repeat", type=int, default=1)
    rc.add_argument("--out", default="results/reconcile.json")

    demo = sub.add_parser("demo", help="the full run on the fake lab: lab, inventory, cases, protections, report")
    demo.add_argument("--out", default="mar-results")
    demo.add_argument("--lang", choices=["en", "ar", "both"], default="both")
    demo.add_argument("--repeat", type=int, default=1, help="run the cases this many times and compare")
    demo.add_argument("--no-mutation", action="store_true", help="skip switching off protections (faster)")
    demo.add_argument("--keep-lab", action="store_true", help="leave the lab running afterwards")

    args = parser.parse_args(argv)

    if args.command == "reconcile":
        from pathlib import Path

        from mcp_access_review.reconcile.cases import run as run_reconcile

        rec = run_reconcile(args.repeat)
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(rec, indent=2, default=str))
        for c in rec["runs"][0]["cases"]:
            res = c["reconcile"]
            print(f"{c['id']:<4}{c['mode']:<9}{c['verdict']:<9}{res['verdict']:<17}{_safe(c.get('variant') or '')} {_safe(c['note'][:60])}")
        f6 = rec["f6"]
        print(f"F6: {f6['with_marker_and_count_rules']['as_approved']} of {f6['with_marker_and_count_rules']['removals']} removals AS_APPROVED;"
              f" without the two rules {f6['without_them']['as_approved']} of {f6['without_them']['removals']}")
        print(f"same in all runs: {rec['same_in_all_runs']}; slots left: {rec['slots_left_after_each_case']}; full result: {out}")
        failed = [c for x in rec["runs"] for c in x["cases"] if c["verdict"] == "fail"]
        return 0 if not failed and rec["same_in_all_runs"] and rec["f6"]["met"] and rec["slots_left_after_each_case"] == 0 else 1

    if args.command == "demo":
        from pathlib import Path

        from mcp_access_review.demo import run_demo
        from mcp_access_review.lab.stack import LabError

        try:
            return run_demo(Path(args.out), args.lang, args.repeat, not args.no_mutation, args.keep_lab)
        except LabError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2

    if args.command == "mutate":
        from pathlib import Path

        from mcp_access_review.scan.mutation import run_mutations

        rows = run_mutations()
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"mutations": rows}, indent=2, default=str))
        for r in rows:
            print(f"{r['protection']:<22}{r['case']:<5}{'caught' if r['scan_caught_it'] else 'NOT CAUGHT':<12}{_safe(r['evidence'][:80])}")
        return 0 if all(r["scan_caught_it"] for r in rows) else 1

    if args.command == "scan":
        from pathlib import Path

        from mcp_access_review.scan.cases import as_dicts, run

        modes = ["before", "after"] if args.mode == "both" else [args.mode]
        results = []
        for m in modes:
            results += as_dicts(run(m))
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"results": results}, indent=2, default=str))
        for r in results:
            print(f"{r['mode']:<7}{r['id']:<5}{r['verdict']:<16}{_safe(r['response'][:90])}")
        print(f"\nfull result: {out}")
        return 0

    if args.command == "inventory":
        from pathlib import Path

        from mcp_access_review.config import ConfigError, load_project
        from mcp_access_review.inventory import diff_lock, inventory, lock_from, print_summary, save

        try:
            project = load_project(args.config)
        except ConfigError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        result = inventory(project)
        if project.lock.exists():
            result["lock_diff"] = diff_lock(result, json.loads(project.lock.read_text()))
        if args.write_lock:
            project.lock.write_text(json.dumps(lock_from(result), indent=2, sort_keys=True))
            print(f"wrote {project.lock}")
        save(result, Path(args.out))
        print_summary(result)
        if result.get("lock_diff") and any(result["lock_diff"].values()):
            d = result["lock_diff"]
            print(f"\nChanged since review: new {len(d['new'])}, changed {len(d['changed'])}, removed {len(d['removed'])}")
        print(f"\nfull result: {args.out}")
        return 0

    if args.command == "lab":
        from mcp_access_review.lab import stack

        try:
            if args.lab_command == "up":
                from mcp_access_review.lab.check import check
                from mcp_access_review.lab.paths import state_dir
                from mcp_access_review.lab.seed import seed

                stack.up()
                if not (state_dir() / "lab.json").exists():
                    seed()
                report = check()
                print(json.dumps(report, indent=2))
                return 0 if report["ok"] else 1
            if args.lab_command == "down":
                stack.down()
                return 0
            if args.lab_command == "seed":
                from mcp_access_review.lab.seed import seed

                seed()
                return 0
            if args.lab_command == "check":
                from mcp_access_review.lab.check import check

                report = check()
                print(json.dumps(report, indent=2))
                return 0 if report["ok"] else 1
        except stack.LabError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    sys.exit(main())
