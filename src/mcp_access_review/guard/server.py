"""guard as an MCP server. The assistant connects here and nowhere else.

It offers named operations with clear arguments. There is no tool that takes
free SQL, a recipient list chosen at execution time, or a file path.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from typing import Any

import uvicorn
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.transport_security import TransportSecuritySettings

from mcp_access_review import __version__
from mcp_access_review.guard.core import Guard, Refused
from mcp_access_review.guard.downstream import Config, Downstream, DownstreamError
from mcp_access_review.guard.store import Store
from mcp_access_review.policy import load_policy

INSTRUCTIONS = (
    "Sensitive operations need an employee's approval. request_* creates a request; "
    "after approval, call execute_request with only the request id."
)


def build_guard() -> Guard:
    store = Store(os.environ["GUARD_DB_URL"])
    store.migrate()
    policy = load_policy(os.environ["GUARD_POLICY"])
    return Guard(store, Downstream(Config(os.environ["GUARD_CONFIG"])), policy, os.environ.get("GUARD_INSTANCE", "guard"))


def _token(ctx: Context) -> str | None:
    headers = ctx.headers or {}
    auth = headers.get("authorization") or headers.get("Authorization") or ""
    return auth[7:] if auth.lower().startswith("bearer ") else None


def _answer(payload: Any) -> str:
    return json.dumps(payload, default=str, indent=1)


def build_server(guard: Guard) -> MCPServer:
    mcp = MCPServer(name="mcp-access-review-guard", version=__version__, instructions=INSTRUCTIONS)

    async def run(ctx: Context, tool: str, fn) -> str:
        emp = None
        try:
            emp = guard.employee_for_token(_token(ctx))
            answer = _answer(await fn(emp))
            if tool.startswith("list_"):
                guard.store.event(None, emp.email, "read", {"tool": tool})
            return answer
        except Refused as e:
            if emp:                    # without a valid token there is nobody to name, and no limit on such calls
                guard.store.event(None, emp.email, "refused_call", {"tool": tool, "reason": str(e)[:300]})
            return _answer({"refused": str(e)})
        except DownstreamError as e:
            return _answer({"error": "a system did not answer as expected", "detail": str(e)[:300]})
        except Exception as e:  # never act on an unexpected state; report it
            import traceback

            print(f"unexpected error: {type(e).__name__}: {e}", flush=True)
            traceback.print_exc()
            return _answer({"error": "guard stopped: unexpected error, nothing more was done", "detail": type(e).__name__})

    @mcp.tool()
    async def whoami(ctx: Context) -> str:
        """Who this assistant session acts for: employee, company and role."""
        async def f(emp):
            return {"employee": emp.email, "company": emp.tenant_id, "role": emp.role}
        return await run(ctx, "whoami", f)

    @mcp.tool()
    async def list_customers(ctx: Context) -> str:
        """List your company's customers."""
        return await run(ctx, "list_customers", lambda emp: guard.list_customers(emp))

    @mcp.tool()
    async def list_invoices(ctx: Context, customer_id: str | None = None) -> str:
        """List your company's invoices, optionally for one customer."""
        return await run(ctx, "list_invoices", lambda emp: guard.list_invoices(emp, customer_id))

    @mcp.tool()
    async def request_send_invoice(ctx: Context, invoice_id: str, cc: list[str] | None = None) -> str:
        """Ask to email one invoice to the customer contact stored in the CRM, optionally with copies to
        other addresses at the customer's own domain. Needs approval."""
        params: dict = {"invoice_id": invoice_id}
        if cc:
            params["cc"] = cc
        return await run(ctx, "request_send_invoice", lambda emp: guard.request(emp, "send_invoice", params))

    @mcp.tool()
    async def request_update_customer_email(ctx: Context, customer_id: str, new_email: str) -> str:
        """Ask to change a customer contact's email address in the CRM. Needs approval."""
        return await run(ctx, "request_update_customer_email", lambda emp: guard.request(
            emp, "update_customer_email", {"customer_id": customer_id, "new_email": new_email}))

    @mcp.tool()
    async def request_delete_void_invoices(ctx: Context, customer_id: str) -> str:
        """Ask to delete one customer's void invoices. Needs approval."""
        return await run(ctx, "request_delete_void_invoices", lambda emp: guard.request(emp, "delete_void_invoices", {"customer_id": customer_id}))

    @mcp.tool()
    async def get_request(ctx: Context, request_id: str) -> str:
        """Show a request: its stored facts, status and result."""
        async def f(emp):
            return guard.get_request(emp, request_id)
        return await run(ctx, "get_request", f)

    @mcp.tool()
    async def execute_request(
        ctx: Context,
        request_id: str,
        to: list[str] | None = None,
        cc: list[str] | None = None,
        bcc: list[str] | None = None,
        reply_to: str | None = None,
        attachment: str | None = None,
        new_email: str | None = None,
        invoice_ids: list[str] | None = None,
    ) -> str:
        """Execute an approved request. Only the request id is needed; any other value
        that differs from what was approved makes guard refuse."""
        overrides = {"to": to, "cc": cc, "bcc": bcc, "reply_to": reply_to, "attachment": attachment,
                     "new_email": new_email, "invoice_ids": invoice_ids}
        return await run(ctx, "execute_request", lambda emp: guard.execute(emp, request_id, overrides))

    return mcp


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8200)
    parser.add_argument("--host", default="0.0.0.0" if argv is None else "127.0.0.1")
    args = parser.parse_args(argv)
    guard = build_guard()
    recovered = asyncio.run(guard.recover_on_start())
    for r in recovered:
        print(f"recovered {r['request_id']}: {r['status']}", flush=True)
    server = build_server(guard)
    instance = os.environ.get("GUARD_INSTANCE", "guard")
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["localhost:*", "127.0.0.1:*", f"{instance}:*", "guard-a:*", "guard-b:*"],
        allowed_origins=["http://localhost:*", "http://127.0.0.1:*"],
    )
    app = server.streamable_http_app(transport_security=security, host=args.host)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
