"""guard's connections to the real systems: MCP servers for actions, Mailpit for reading mail.

Every MCP call first checks that the tool still matches what a person reviewed
(name, description, input schema). A new or changed tool is locked.
"""

from __future__ import annotations

import ast
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx2

from mcp_access_review.guard.hooks import disabled
from mcp_access_review.mcpconn import ServerSpec, call, list_tools, session, tool_fingerprint


class DownstreamError(RuntimeError):
    pass


class ToolLocked(DownstreamError):
    pass


class Config:
    """guard.json (written by the lab seed or by `init`), reloaded when it changes."""

    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self._mtime = 0.0
        self._data: dict[str, Any] = {}

    @property
    def data(self) -> dict[str, Any]:
        m = self.path.stat().st_mtime
        if m != self._mtime:
            self._data = json.loads(self.path.read_text())
            self._mtime = m
        return self._data

    def tenant(self, tenant_id: str) -> dict[str, Any]:
        return self.data["tenants"][tenant_id]

    def reviewed(self, server: str, tenant_id: str | None = None) -> dict[str, str]:
        entry = self.data.get("reviewed_tools", {}).get(server, {})
        if server == "twenty":
            return entry.get(tenant_id or "", {})
        return entry


class Downstream:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.urls = {
            "postgres": os.environ["MCP_POSTGRES_URL"],
            "email": os.environ["MCP_EMAIL_URL"],
            "twenty": os.environ["TWENTY_MCP_URL"],
        }
        self.mailpit = os.environ["MAILPIT_API"]

    def _spec(self, server: str, tenant_id: str | None) -> ServerSpec:
        headers = {}
        if server == "twenty":
            headers["authorization"] = f"Bearer {self.config.tenant(tenant_id)['twenty_key']}"
        return ServerSpec(server, "http", url=self.urls[server], headers=headers)

    async def call(self, server: str, tool: str, arguments: dict[str, Any], tenant_id: str | None = None) -> Any:
        locked: str | None = None
        result = None
        # Errors are raised only after the session closes, so they are not wrapped in a task-group error.
        async with session(self._spec(server, tenant_id)) as s:
            if not disabled("tool_lock"):
                reviewed = self.config.reviewed(server, tenant_id)
                live = {t.name: tool_fingerprint(t) for t in await list_tools(s)}
                if tool not in reviewed:
                    locked = f"{server}.{tool} has not been reviewed; it stays locked"
                elif live.get(tool) != reviewed[tool]:
                    locked = f"{server}.{tool} changed since it was reviewed; it stays locked until a person reviews it"
            if locked is None:
                result = await call(s, tool, arguments)
        if locked:
            raise ToolLocked(locked)
        if result.is_error:
            raise DownstreamError(f"{server}.{tool}: {result.text[:300]}")
        return result.text

    # ---- database (through the guarded postgres-mcp) ----
    async def sql(self, query: str) -> list[dict[str, Any]]:
        text = await self.call("postgres", "execute_sql", {"sql": query})
        if not text.strip() or text.strip() == "No results":
            return []
        # postgres-mcp returns a Python literal (list of dicts). Queries here only
        # select text and numbers, so ast.literal_eval reads it safely.
        rows = ast.literal_eval(text)
        if not isinstance(rows, list):
            raise DownstreamError(f"unexpected execute_sql result: {text[:200]}")
        return rows

    # ---- CRM (Twenty's MCP endpoint, with the tenant's guard key) ----
    async def person(self, tenant_id: str, person_id: str) -> dict[str, Any] | None:
        text = await self.call(
            "twenty",
            "find_records",
            {"objectName": "person", "select": ["id", "emails", "name"], "filter": {"id": {"eq": person_id}}},
            tenant_id,
        )
        records = json.loads(text)["result"]["records"]
        return records[0] if records else None

    async def update_person_email(self, tenant_id: str, person_id: str, email: str) -> None:
        await self.call(
            "twenty", "update_record",
            {"objectName": "person", "id": person_id, "data": {"emails": {"primaryEmail": email}}},
            tenant_id,
        )

    # ---- mail ----
    async def send_email(self, **arguments: Any) -> str:
        return await self.call("email", "send_email", arguments)

    def messages_with_reference(self, reference: str, subject_token: str) -> list[dict[str, Any]]:
        """Read Mailpit: messages whose subject carries the token and whose References header holds the id.

        This proves the mail server accepted the message. It does not prove the
        customer received it.
        """
        found = []
        with httpx2.Client(timeout=30) as http:
            for attempt in range(3):
                r = http.get(f"{self.mailpit}/search", params={"query": f'subject:"{subject_token}"', "limit": 200})
                r.raise_for_status()
                for m in r.json().get("messages", []):
                    h = http.get(f"{self.mailpit}/message/{m['ID']}/headers").json()
                    refs = " ".join(h.get("References", []))
                    if reference in refs:
                        found.append({
                            "id": m["ID"],
                            "to": [a["Address"] for a in m.get("To", [])],
                            "cc": [a["Address"] for a in m.get("Cc", []) or []],
                            "bcc": [a["Address"] for a in m.get("Bcc", []) or []],
                            "subject": m.get("Subject"),
                            "attachments": m.get("Attachments", 0),
                        })
                if found or attempt == 2:
                    break
                time.sleep(0.5)
        return found
