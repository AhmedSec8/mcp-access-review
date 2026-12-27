"""Check every lab system and report what was actually found.

Nothing here is assumed: each value in the report is read from the running
system during this call.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import httpx2
import psycopg
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from mcp_access_review.lab import twenty
from mcp_access_review.lab.fixtures import TENANTS, expected_counts
from mcp_access_review.lab.paths import env_value, state_dir

MCP_SERVERS = {
    "postgres-mcp": "http://127.0.0.1:8101/mcp",
    "mcp-email-server": "http://127.0.0.1:8102/mcp",
    "postgres-mcp (guarded)": "http://127.0.0.1:8103/mcp",
    "mcp-email-server (guarded)": "http://127.0.0.1:8104/mcp",
}
GUARD_URLS = {"guard-a": "http://127.0.0.1:8200/mcp", "guard-b": "http://127.0.0.1:8210/mcp"}
MAILPIT_API = "http://127.0.0.1:8025/api/v1/messages"


async def _mcp_inventory(url: str, token: str | None = None) -> dict[str, Any]:
    headers = {"authorization": f"Bearer {token}"} if token else {}
    async with httpx2.AsyncClient(headers=headers, timeout=60) as http:
        async with streamable_http_client(url, http_client=http) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                init = await session.initialize()
                tools = []
                cursor = None
                while True:
                    page = await (session.list_tools(cursor=cursor) if cursor else session.list_tools())
                    tools.extend(page.tools)
                    cursor = page.next_cursor
                    if not cursor:
                        break

    def hint(tool: Any, name: str) -> bool:
        return bool(tool.annotations and getattr(tool.annotations, name, None) is True)

    return {
        "server": init.server_info.name,
        "server_version": init.server_info.version,
        "protocol": init.protocol_version,
        "tools": len(tools),
        "read_only_hint": sum(hint(t, "read_only_hint") for t in tools),
        "destructive_hint": sum(hint(t, "destructive_hint") for t in tools),
    }


async def _mcp_call(url: str, tool: str, arguments: dict[str, Any]) -> tuple[bool, str]:
    async with httpx2.AsyncClient(timeout=60) as http:
        async with streamable_http_client(url, http_client=http) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                result = await session.call_tool(tool, arguments)
    text = " ".join(getattr(c, "text", "") for c in result.content)
    return bool(result.is_error), text


async def _mcp_find_company(key: str, record_id: str) -> int:
    async with httpx2.AsyncClient(headers={"authorization": f"Bearer {key}"}, timeout=60) as http:
        async with streamable_http_client(twenty.BASE_URL + "/mcp", http_client=http) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                result = await session.call_tool("find_records", {
                    "objectName": "company", "select": ["id"], "filter": {"id": {"eq": record_id}}})
    body = json.loads("".join(getattr(c, "text", "") for c in result.content))
    return len(body["result"]["records"])


def _business_counts() -> dict[str, dict[str, int]]:
    dsn = f"postgresql://app_owner:{env_value('APP_OWNER_PASSWORD')}@127.0.0.1:5433/business"
    out: dict[str, dict[str, int]] = {}
    with psycopg.connect(dsn) as db:
        for table in ("employees", "customers", "invoices"):
            for tenant_id, n in db.execute(f"SELECT tenant_id, count(*) FROM {table} GROUP BY tenant_id"):
                out.setdefault(tenant_id, {})[table] = n
    return out


def check() -> dict[str, Any]:
    lab = json.loads((state_dir() / "lab.json").read_text())
    report: dict[str, Any] = {"checked_at": datetime.now(UTC).isoformat(timespec="seconds"), "problems": []}

    # MCP servers, inventoried with the mcp 2.4.1 client.
    servers: dict[str, Any] = {}
    for name, url in MCP_SERVERS.items():
        servers[name] = asyncio.run(_mcp_inventory(url))
    for tenant_id, ws in lab["workspaces"].items():
        servers[f"twenty:{tenant_id}"] = asyncio.run(_mcp_inventory(twenty.BASE_URL + "/mcp", ws["api_key"]))
    any_token = next(iter(lab["assistant_tokens"].values()))
    for name, url in GUARD_URLS.items():
        servers[name] = asyncio.run(_mcp_inventory(url, any_token))
    report["mcp_servers"] = servers

    # Twenty records per workspace.
    expected = expected_counts()
    crm: dict[str, Any] = {}
    record_ids: dict[str, list[str]] = {}
    for tenant in TENANTS:
        rest = twenty.Rest(lab["workspaces"][tenant.id]["api_key"])
        companies = rest.list("companies")
        people = rest.list("people")
        rest.close()
        record_ids[tenant.id] = [c["id"] for c in companies]
        names = sorted(c["name"] for c in companies)
        crm[tenant.id] = {"companies": len(companies), "people": len(people), "company_names": names}
        if names != sorted(c.company for c in tenant.customers):
            report["problems"].append(f"twenty:{tenant.id} companies differ from fixtures: {names}")
        emails = [p["emails"]["primaryEmail"] for p in people]
        if any(not e.endswith(".example") for e in emails):
            report["problems"].append(f"twenty:{tenant.id} has a non-.example contact address")
    report["twenty"] = crm

    # Workspace isolation: each workspace's key tries to read, change and delete
    # every company record of the other workspace (REST), and to find them over
    # Twenty's MCP endpoint. Afterwards the owner reads its records again.
    isolation: dict[str, Any] = {}
    tenants = [t.id for t in TENANTS]
    for me in tenants:
        key = lab["workspaces"][me]["api_key"]
        rest = twenty.Rest(key)
        for other in tenants:
            if other == me:
                continue
            ids = record_ids[other]
            result = {
                "rest_get": sorted({rest.request("GET", f"/companies/{rid}")[0] for rid in ids}),
                "rest_patch": sorted({rest.request("PATCH", f"/companies/{rid}", {"name": "changed by the other company"})[0] for rid in ids}),
                "rest_delete": sorted({rest.request("DELETE", f"/companies/{rid}")[0] for rid in ids}),
                "mcp_find_records_found": sum(
                    asyncio.run(_mcp_find_company(key, rid)) for rid in ids
                ),
            }
            owner = twenty.Rest(lab["workspaces"][other]["api_key"])
            after = {c["id"]: c["name"] for c in owner.list("companies")}
            owner.close()
            expected_names = {c.company for c in next(t for t in TENANTS if t.id == other).customers}
            result["owner_still_has_all_records_unchanged"] = (
                set(after) == set(ids) and set(after.values()) == expected_names
            )
            isolation[f"{me}_key_on_{other}_records"] = result
            if (result["rest_get"] != [404] or result["rest_patch"] != [404] or result["rest_delete"] != [404]
                    or result["mcp_find_records_found"] != 0 or not result["owner_still_has_all_records_unchanged"]):
                report["problems"].append(f"{me} key reached {other} records: {result}")
        rest.close()
    report["twenty_isolation"] = isolation

    # Business database.
    business = _business_counts()
    report["business_db"] = business
    for tenant_id, counts in expected.items():
        if business.get(tenant_id) != counts:
            report["problems"].append(f"business_db:{tenant_id} has {business.get(tenant_id)}, expected {counts}")

    # Mail capture.
    r = httpx2.get(MAILPIT_API, timeout=30)
    report["mailpit"] = {"http_status": r.status_code, "messages": r.json().get("total") if r.status_code == 200 else None}
    if r.status_code != 200:
        report["problems"].append(f"mailpit API returned {r.status_code}")

    # Each company's mail account reaches its IMAP mailbox (read-only call).
    report["imap_via_mcp_email"] = {}
    for t in TENANTS:
        is_error, text = asyncio.run(_mcp_call(MCP_SERVERS["mcp-email-server"], "list_mailboxes", {"account_name": t.id}))
        report["imap_via_mcp_email"][t.id] = {"is_error": is_error, "reply_start": text[:80]}
        if is_error:
            report["problems"].append(f"mcp-email-server could not list the {t.id} IMAP mailboxes")

    for name in ("postgres-mcp", "mcp-email-server"):
        if servers[name]["tools"] == 0:
            report["problems"].append(f"{name} lists no tools")

    report["ok"] = not report["problems"]
    return report
