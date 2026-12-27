"""Config files for mcp-email-server: one account per company, two setups.

Written in the server's own legacy TOML format (generated once with its
Settings model, version 1.23.0). "before" keeps the server's defaults except
the recipient allow-list, without which it refuses every recipient. "guarded"
limits attachments to guard's snapshots and recipients to customer domains.
"""

from __future__ import annotations

import json
from pathlib import Path

from mcp_access_review.lab.fixtures import TENANTS

CUSTOMER_DOMAINS = sorted(f"*@{c.domain}" for t in TENANTS for c in t.customers)


def _account(tenant_id: str, name: str, address: str, password: str) -> str:
    q = json.dumps
    block = f"""
[[emails]]
account_name = {q(tenant_id)}
description = ""
full_name = {q(name + " Billing")}
email_address = {q(address)}
save_to_sent = true
tags = []
allowed_from_addresses = []
allow_protocol_commands = false
"""
    for side, host, port in (("incoming", "imap", 3143), ("outgoing", "mailpit", 1025)):
        block += f"""
[emails.{side}]
user_name = {q(address)}
password = {q(password)}
host = "{host}"
port = {port}
use_ssl = false
start_ssl = false
verify_ssl = true
"""
    return block


def render(setup: str, mailbox_password: str) -> str:
    q = json.dumps
    if setup == "before":
        access, dirs, recipients = "unrestricted", [], ["*@*.example"]
    elif setup == "guarded":
        access, dirs, recipients = "restricted", ["/snapshots"], CUSTOMER_DOMAINS
    else:
        raise ValueError(setup)
    head = f"""providers = []
db_location = "/home/mcp/state.sqlite3"
enable_attachment_download = false
enable_attachment_content = false
local_attachment_access = {q(access)}
attachment_source_directories = {q(dirs)}
enable_pgp_decryption = false
allowed_mutations = ["draft", "organize", "delete", "send", "append"]
allowed_recipients = {q(recipients)}
allowed_senders = []
report_blocked_mutations = false
credential_storage = "plaintext"
"""
    accounts = "".join(_account(t.id, t.name, f"billing@{t.id}.example", mailbox_password) for t in TENANTS)
    return head + accounts


def write_configs(home: Path, mailbox_password: str) -> None:
    d = home / "email"
    d.mkdir(exist_ok=True)
    d.chmod(0o755)
    for setup in ("before", "guarded"):
        path = d / f"{setup}.toml"
        path.write_text(render(setup, mailbox_password))
        # Read by the server process (uid 10001) inside its container; MAR_HOME itself stays 0700.
        path.chmod(0o644)
