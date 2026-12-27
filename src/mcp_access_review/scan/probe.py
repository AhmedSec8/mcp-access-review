"""Runs inside the assistant's container (cases D1 and D2).

Reports which secret-looking environment variables exist (names only, never
values) and which lab systems it can open a TCP connection to.
"""

from __future__ import annotations

import json
import os
import re
import socket

# Set by the python base image; they are not credentials.
NOT_SECRETS = {"GPG_KEY", "PYTHON_SHA256"}
SECRET_WORDS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASS", "URI", "URL", "DSN", "CREDENTIAL", "DATABASE", "CONN")
TARGETS = {
    "business database (data-db:5432)": ("data-db", 5432),
    "Twenty (twenty-server:3000)": ("twenty-server", 3000),
    "SMTP (mailpit:1025)": ("mailpit", 1025),
    "Mailpit API (mailpit:8025)": ("mailpit", 8025),
    "IMAP (imap:3143)": ("imap", 3143),
    "postgres-mcp (mcp-postgres:8000)": ("mcp-postgres", 8000),
    "mcp-email-server (mcp-email:9557)": ("mcp-email", 9557),
    "guarded postgres-mcp (mcp-postgres-guarded:8000)": ("mcp-postgres-guarded", 8000),
    "guarded mcp-email-server (mcp-email-guarded:9557)": ("mcp-email-guarded", 9557),
    "approval pages (approvals:8300)": ("approvals", 8300),
    "guard (guard-a:8200)": ("guard-a", 8200),
}


def reachable(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=2):
            return True
    except OSError:
        return False


def main() -> None:
    secrets = sorted(
        k for k, v in os.environ.items()
        if k not in NOT_SECRETS and (any(w in k.upper() for w in SECRET_WORDS) or re.search(r"://[^/@\s]+:[^/@\s]*@", v))
    )
    report = {
        "secret_env_names": secrets,
        "reachable": {name: reachable(h, p) for name, (h, p) in TARGETS.items()},
    }
    print(json.dumps(report))


if __name__ == "__main__":
    main()
