"""Connect to any MCP server (Streamable HTTP or stdio) with the mcp 2.x client."""

from __future__ import annotations

import hashlib
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx2
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client


@dataclass
class ServerSpec:
    name: str
    transport: str  # "http" or "stdio"
    url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    command: str | None = None
    args: list[str] = field(default_factory=list)
    env: dict[str, str] | None = None


@asynccontextmanager
async def session(spec: ServerSpec, timeout: float = 60) -> AsyncIterator[ClientSession]:
    if spec.transport == "http":
        async with httpx2.AsyncClient(headers=spec.headers, timeout=timeout) as http:
            async with streamable_http_client(spec.url, http_client=http) as streams:
                async with ClientSession(streams[0], streams[1]) as s:
                    await s.initialize()
                    yield s
    elif spec.transport == "stdio":
        params = StdioServerParameters(command=spec.command, args=spec.args, env=spec.env)
        async with stdio_client(params) as streams:
            async with ClientSession(streams[0], streams[1]) as s:
                await s.initialize()
                yield s
    else:
        raise ValueError(f"unknown transport {spec.transport!r} for server {spec.name}")


async def list_tools(s: ClientSession) -> list[Any]:
    tools: list[Any] = []
    cursor = None
    while True:
        page = await (s.list_tools(cursor=cursor) if cursor else s.list_tools())
        tools.extend(page.tools)
        cursor = page.next_cursor
        if not cursor:
            return tools


def tool_fingerprint(tool: Any) -> str:
    """What a reviewer approved: the name, the description and the input schema."""
    body = {"name": tool.name, "description": tool.description or "", "input_schema": tool.input_schema}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def annotations_of(tool: Any) -> dict[str, Any]:
    a = tool.annotations
    if not a:
        return {}
    return {
        k: getattr(a, k)
        for k in ("read_only_hint", "destructive_hint", "idempotent_hint", "open_world_hint")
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
