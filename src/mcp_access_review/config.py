"""The project file (mar.toml): which MCP servers to review.

Values may reference environment variables as ${NAME}, so secrets stay out of the file;
${NAME:-text} uses the text when the variable is not set.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from mcp_access_review.mcpconn import ServerSpec

ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
TRANSPORTS = ("http", "sse", "stdio")


class ConfigError(ValueError):
    pass


@dataclass
class Project:
    name: str
    path: Path
    servers: list[ServerSpec]
    classification: Path | None
    policy: Path | None
    lock: Path
    raw: dict = field(default_factory=dict)


def _expand(value: str, missing: list[str]) -> str:
    """The value with its variables filled in. One that is not set goes into `missing` instead of ending the whole review."""
    def sub(m: re.Match) -> str:
        name = m.group(1)
        if m.group(2) is not None:
            return os.environ.get(name) or m.group(2)
        if name not in os.environ:
            missing.append(name)
        return os.environ.get(name, "")

    return ENV_REF.sub(sub, value)


def load_project(path: str | Path) -> Project:
    path = Path(path).resolve()
    if not path.exists():
        raise ConfigError(f"{path} not found. Run `mcp-access-review init` to write one.")
    data = tomllib.loads(path.read_text())
    proj = data.get("project", {})
    passed = {n: os.environ[n] for n in proj.get("pass_env", []) if n in os.environ}
    servers = []
    for s in data.get("servers", []):
        if "name" not in s:
            raise ConfigError(f"{path}: a [[servers]] entry has no name")
        transport = s.get("transport", "http" if "url" in s else "stdio")
        if transport not in TRANSPORTS:
            raise ConfigError(f"server {s['name']}: unknown transport {transport!r}; use one of {', '.join(TRANSPORTS)}")
        needed = "command" if transport == "stdio" else "url"
        if not s.get(needed):
            raise ConfigError(f"server {s['name']}: transport {transport} needs a {needed}")
        missing: list[str] = []
        env = {**passed, **{k: _expand(v, missing) for k, v in s.get("env", {}).items()}}
        spec = ServerSpec(
            name=s["name"],
            transport=transport,
            url=_expand(s["url"], missing) if "url" in s else None,
            headers={k: _expand(v, missing) for k, v in s.get("headers", {}).items()},
            command=_expand(s["command"], missing) if "command" in s else None,
            args=[_expand(a, missing) for a in s.get("args", [])],
            env=env or None,
            written={"url": s.get("url"), "args": s.get("args", [])},
        )
        spec.missing = sorted(set(missing))
        servers.append(spec)
    if len({s.name for s in servers}) < len(servers):
        raise ConfigError(f"{path}: two servers have the same name")
    base = path.parent

    def rel(key: str) -> Path | None:
        return (base / proj[key]).resolve() if proj.get(key) else None

    return Project(
        name=proj.get("name", base.name),
        path=path,
        servers=servers,
        classification=rel("classification"),
        policy=rel("policy"),
        lock=rel("lock") or (base / "tools.lock.json"),
        raw=data,
    )
