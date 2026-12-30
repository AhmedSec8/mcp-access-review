"""Connect to any MCP server (Streamable HTTP, SSE or stdio) with the mcp 2.x client."""

from __future__ import annotations

import hashlib
import json
import logging
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, TextIO

import httpx2
from mcp.client.session import ClientSession
from mcp.client.sse import sse_client
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client


@dataclass
class ServerSpec:
    name: str
    transport: str  # "http", "sse" or "stdio"
    url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    command: str | None = None
    args: list[str] = field(default_factory=list)
    env: dict[str, str] | None = None
    written: dict[str, Any] = field(default_factory=dict)  # url and args as the file has them, ${NAME} not filled in
    missing: list[str] = field(default_factory=list)  # variables it needs that are not set here, so it cannot be started


# Ending a session is a courtesy: the result is already here. A server that hangs up first is not worth a warning.
logging.getLogger("mcp.client.streamable_http").addFilter(lambda r: not r.getMessage().startswith("Session termination"))


@asynccontextmanager
async def session(spec: ServerSpec, timeout: float = 60, errlog: TextIO | None = None) -> AsyncIterator[ClientSession]:
    """An open session. errlog receives what a server started here writes to stderr; without it that goes to the terminal."""
    if spec.transport == "http":
        async with httpx2.AsyncClient(headers=spec.headers, timeout=timeout) as http:
            async with streamable_http_client(spec.url, http_client=http) as streams:
                async with ClientSession(streams[0], streams[1]) as s:
                    await s.initialize()
                    yield s
    elif spec.transport == "sse":
        async with sse_client(spec.url, headers=spec.headers, timeout=timeout) as streams:
            async with ClientSession(streams[0], streams[1]) as s:
                await s.initialize()
                yield s
    elif spec.transport == "stdio":
        params = StdioServerParameters(command=spec.command, args=spec.args, env=spec.env)
        async with stdio_client(params, errlog=errlog or sys.stderr) as streams:
            async with ClientSession(streams[0], streams[1]) as s:
                await s.initialize()
                yield s
    else:
        raise ValueError(f"unknown transport {spec.transport!r} for server {spec.name}")


MAX_PAGES = 100
MAX_TOOLS = 10_000


class TooManyTools(RuntimeError):
    """More tools than MAX_TOOLS."""


class EndlessList(RuntimeError):
    """The pages of the list never end."""


async def list_tools(s: ClientSession) -> list[Any]:
    """All pages of tools/list, with limits: a server that never stops paging is an error, not a hang."""
    tools: list[Any] = []
    cursor = None
    seen: set[str] = set()
    for _ in range(MAX_PAGES):
        page = await (s.list_tools(cursor=cursor) if cursor else s.list_tools())
        tools.extend(page.tools)
        if len(tools) > MAX_TOOLS:
            raise TooManyTools(f"server listed more than {MAX_TOOLS} tools")
        cursor = page.next_cursor
        if not cursor:
            return tools
        if cursor in seen:
            raise EndlessList("server repeated a tools/list cursor")
        seen.add(cursor)
    raise EndlessList(f"server kept paging past {MAX_PAGES} pages")


def fingerprints(tools: list[Any]) -> dict[str, str]:
    """One fingerprint per name. A name listed twice gets a marker, so it can never match a reviewed fingerprint."""
    out: dict[str, list[str]] = {}
    for t in tools:
        out.setdefault(t.name, []).append(tool_fingerprint(t))
    return {n: fps[0] if len(fps) == 1 else "duplicate:" + ",".join(sorted(fps)) for n, fps in out.items()}


def definition_of(tool: Any) -> dict[str, Any]:
    """Everything a client or a model reads about a tool. A person reviews all of it, so a change in any of it is a change."""
    body = {
        "title": getattr(tool, "title", None),
        "description": tool.description or None,
        "input_schema": tool.input_schema,
        "output_schema": getattr(tool, "output_schema", None),
        "annotations": annotations_of(tool) or None,
    }
    return {k: v for k, v in body.items() if v is not None}


def tool_fingerprint(tool: Any) -> str:
    """The name and the whole definition, as one hash. guard compares it before every call."""
    body = {"name": tool.name, **definition_of(tool)}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def annotations_of(tool: Any) -> dict[str, Any]:
    a = tool.annotations
    if not a:
        return {}
    return {
        k: getattr(a, k)
        for k in ("title", "read_only_hint", "destructive_hint", "idempotent_hint", "open_world_hint")
        if getattr(a, k, None) is not None
    }


@dataclass
class CallResult:
    is_error: bool
    text: str

    def json(self) -> Any:
        return json.loads(self.text)


async def call(s: ClientSession, tool: str, arguments: dict[str, Any]) -> CallResult:
    result = await s.call_tool(tool, arguments)
    text = "".join(getattr(c, "text", "") for c in result.content)
    return CallResult(bool(result.is_error), text)
