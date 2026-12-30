"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from mcp_access_review import __version__
from mcp_access_review.inventory import _safe


OPEN = (
    ("unreviewed", "{n} tool(s) nobody has reviewed: write what each one does in classification.toml"),
    ("changed", "{n} tool(s) new or changed since the review"),
    ("to_look_at", "{n} thing(s) to look at, listed above and in the report"),
    ("old_lock", "the lock file is from before 0.2 and does not hold what a tool says about itself"),
    ("no_lock", "no reviewed list yet"),
)


def _write_lock(path: Path, lock: dict) -> None:
    path.write_text(json.dumps(lock, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def review(args: argparse.Namespace) -> tuple[int, dict | None, dict | None]:
    """The common part of `run` and `inventory`: read, compare with the lock file, say what is open.

    0: nothing is open. 1: a person has something to review. 2: a server or a file could not be read."""
    import tomllib

    from mcp_access_review.config import ConfigError, load_project
    from mcp_access_review.inventory import LockError, diff_lock, inventory, load_lock, lock_from, not_read, print_summary, what_is_open
    from mcp_access_review.policy import PolicyError

    try:
        project = load_project(args.config)
        lock = load_lock(project.lock) if project.lock.exists() else None
        inv = inventory(project)
    except (ConfigError, LockError, PolicyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2, None, None
    except tomllib.TOMLDecodeError as e:
        print(f"error: a project file is not valid TOML: {e}. Fix that line and run again.", file=sys.stderr)
        return 2, None, None
    except ValueError as e:                # an effect that does not exist in classification.toml
        print(f"error: {e}", file=sys.stderr)
        return 2, None, None
    diff = diff_lock(inv, lock) if lock is not None else None
    print_summary(inv, diff)
    if missing := not_read(inv):
        print(f"\nerror: not read: {', '.join(missing)}. This run says nothing about " + ("it." if len(missing) == 1 else "them."), file=sys.stderr)
        if args.write_lock and lock is not None and "version" not in lock:
            print("The lock file was not written: it is from before 0.2, and what it holds of a server that is not read cannot be kept.", file=sys.stderr)
        elif args.write_lock:
            _write_lock(project.lock, lock_from(inv, lock))
            print(f"wrote {project.lock}: the servers that were read count as reviewed from now on. "
                  + ("Of the others it says what it said before." if lock is not None else "The others are not in it."))
        return 2, inv, diff
    still_open = what_is_open(inv, diff)
    if args.write_lock:
        _write_lock(project.lock, lock_from(inv))
        print(f"\nwrote {project.lock}: everything above counts as reviewed from now on")
        still_open = {k: v if k == "unreviewed" else 0 for k, v in still_open.items()}
    if any(still_open.values()):
        print("\nopen:")
        for key, text in OPEN:
            if still_open[key]:
                print("  " + text.format(n=still_open[key]))
        if not args.write_lock:
            print("  Once you have looked at everything, `--write-lock` records it as reviewed.")
        return 1, inv, diff
    print("\nnothing is open")
    return 0, inv, diff


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mcp-access-review")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    lab = sub.add_parser("lab", help="manage the local lab with fake data")
    lab_sub = lab.add_subparsers(dest="lab_command", required=True)
    lab_sub.add_parser("up", help="start the lab, seed fake data, check every system")
    lab_down = lab_sub.add_parser("down", help="remove the lab's containers, data and built images")
    lab_down.add_argument("--images", action="store_true", help="remove the downloaded images too (about 3 GB), so that nothing is left")
    lab_sub.add_parser("seed", help="create the two fake companies and their data")
    lab_sub.add_parser("check", help="check every lab system and print what was found")

    inv = sub.add_parser("inventory", help="the same review as `run`, as JSON only")
    inv.add_argument("--config", default="mar.toml")
    inv.add_argument("--out", default="results/inventory.json")
    inv.add_argument("--write-lock", action="store_true", help="record everything the review shows as reviewed")

    sc = sub.add_parser("scan", help="run cases A to E against the lab")
    sc.add_argument("--mode", choices=["before", "after", "both"], default="both")
    sc.add_argument("--out", default="results/scan.json")
    mu = sub.add_parser("mutate", help="switch off each guard protection in turn and check its case turns red")
    mu.add_argument("--out", default="results/mutation.json")

    it = sub.add_parser("init", help="read your MCP client file and write a first mar.toml, classification and policy")
    it.add_argument("--dir", default=".")
    it.add_argument("--from", dest="source", default=None, help="the client file, if it is not .mcp.json")
    it.add_argument("--force", action="store_true")

    rn = sub.add_parser("run", help="review your project: every tool, what it does, and what changed since the review")
    rn.add_argument("--config", default="mar.toml")
    rn.add_argument("--out", default="results")
    rn.add_argument("--lang", choices=["en", "ar", "both"], default="both")
    rn.add_argument("--write-lock", action="store_true", help="record everything the review shows as reviewed")

    gd = sub.add_parser("guard", help="start guard (the MCP server and the approval page) for the lab's three operations")
    gd.add_argument("--port", type=int, default=8200)
    gd.add_argument("--approvals-port", type=int, default=8300)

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

    if args.command == "init":
        from mcp_access_review.init import init

        try:
            done = init(Path(args.dir), Path(args.source) if args.source else None, args.force)
        except (FileNotFoundError, FileExistsError, ValueError) as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        print(f"read {done['source']}: {len(done['servers'])} server(s): {', '.join(done['servers'])}")
        for w in done["wrote"]:
            print(f"wrote {w}")
        if done["copied_as_they_are"]:
            print("copied as they are, because they do not look secret: " + "; ".join(done["copied_as_they_are"]))
        if done["set_these_variables"]:
            print("set these environment variables before `run`: " + ", ".join(done["set_these_variables"]))
        print("next: write what each tool really does in classification.toml, then `mcp-access-review run`")
        return 0

    if args.command == "run":
        from mcp_access_review.inventory import save
        from mcp_access_review.review_page import write_review

        code, inv, diff = review(args)
        if inv is not None:
            out = Path(args.out)
            save(inv, out / "inventory.json")
            for p in write_review(out, inv, diff, args.lang):
                print(f"wrote {p}")
        return code

    if args.command == "guard":
        import threading

        import uvicorn

        from mcp_access_review.guard import server as guard_server
        from mcp_access_review.guard.web import build_app

        try:
            app = build_app()
        except KeyError as e:
            print(f"error: guard needs the setting {e} in its environment. In the lab guard runs in Docker with every "
                  "setting filled in (`mcp-access-review lab up`); the settings are listed under guard-a in "
                  "lab/deploy/compose.yaml.", file=sys.stderr)
            return 2
        page = threading.Thread(target=uvicorn.run, args=(app,),
                                kwargs={"host": "127.0.0.1", "port": args.approvals_port, "log_level": "warning"}, daemon=True)
        page.start()
        print(f"approval page on http://127.0.0.1:{args.approvals_port}; guard's MCP endpoint on http://127.0.0.1:{args.port}/mcp")
        return guard_server.main(["--port", str(args.port)]) or 0

    if args.command == "reconcile":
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
        from mcp_access_review.demo import run_demo
        from mcp_access_review.lab.stack import LabError

        try:
            return run_demo(Path(args.out), args.lang, args.repeat, not args.no_mutation, args.keep_lab)
        except LabError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2

    if args.command == "mutate":
        from mcp_access_review.scan.mutation import run_mutations

        rows = run_mutations()
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"mutations": rows}, indent=2, default=str))
        for r in rows:
            print(f"{r['protection']:<22}{r['case']:<5}{'caught' if r['scan_caught_it'] else 'NOT CAUGHT':<12}{_safe(r['evidence'][:80])}")
        return 0 if all(r["scan_caught_it"] for r in rows) else 1

    if args.command == "scan":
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
        from mcp_access_review.inventory import save

        code, inv, diff = review(args)
        if inv is not None:
            save({**inv, "since_the_review": diff}, Path(args.out))
            print(f"full result: {args.out}")
        return code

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
                print(f"approval page: http://127.0.0.1:8300. The names and passwords for it are in {state_dir() / 'lab.json'}, under approver_passwords.")
                return 0 if report["ok"] else 1
            if args.lab_command == "down":
                stack.down(images=args.images)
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
