"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mcp-access-review")
    sub = parser.add_subparsers(dest="command", required=True)

    lab = sub.add_parser("lab", help="manage the local lab with fake data")
    lab_sub = lab.add_subparsers(dest="lab_command", required=True)
    lab_sub.add_parser("up", help="start the lab, seed fake data, check every system")
    lab_sub.add_parser("down", help="remove the lab completely")
    lab_sub.add_parser("seed", help="create the two fake companies and their data")
    lab_sub.add_parser("check", help="check every lab system and print what was found")

    args = parser.parse_args(argv)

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
