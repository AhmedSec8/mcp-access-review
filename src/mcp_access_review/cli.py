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
    lab_sub.add_parser("seed", help="create the two fake companies and their data")
    lab_sub.add_parser("check", help="check every lab system and print what was found")

    args = parser.parse_args(argv)

    if args.command == "lab" and args.lab_command == "seed":
        from mcp_access_review.lab.seed import seed

        seed()
        return 0
    if args.command == "lab" and args.lab_command == "check":
        from mcp_access_review.lab.check import check

        report = check()
        print(json.dumps(report, indent=2))
        return 0 if report["ok"] else 1
    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    sys.exit(main())
