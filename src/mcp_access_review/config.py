"""The project file (mar.toml): which MCP servers to review, and the safety switch for non-local targets.

Values may reference environment variables as ${NAME}, so secrets stay out of the file.
"""

from __future__ import annotations

import ipaddress
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from mcp_access_review.mcpconn import ServerSpec

LOCAL_NAMES = {"localhost", "host.docker.internal"}
ENV_REF = re.compile(r"\$\{([A-Z0-9_]+)\}")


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
    owns_test_instance: bool = False
    raw: dict = field(default_factory=dict)


def _expand(value: str) -> str:
    def sub(m: re.Match) -> str:
        name = m.group(1)
        if name not in os.environ:
            raise ConfigError(f"environment variable {name} is not set (used in mar.toml)")
        return os.environ[name]

    return ENV_REF.sub(sub, value)


def is_local_host(host: str | None) -> bool:
    if not host:
        return False
    if host in LOCAL_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def load_project(path: str | Path) -> Project:
    path = Path(path).resolve()
    if not path.exists():
        raise ConfigError(f"{path} not found. Run `mcp-access-review init` to write one.")
    data = tomllib.loads(path.read_text())
    proj = data.get("project", {})
    owns = bool(proj.get("i_own_this_test_instance", False))
    servers = []
    for s in data.get("servers", []):
        transport = s.get("transport", "http" if "url" in s else "stdio")
        spec = ServerSpec(
            name=s["name"],
            transport=transport,
            url=_expand(s["url"]) if "url" in s else None,
            headers={k: _expand(v) for k, v in s.get("headers", {}).items()},
            command=s.get("command"),
            args=[_expand(a) for a in s.get("args", [])],
            env={k: _expand(v) for k, v in s["env"].items()} if "env" in s else None,
        )
        if transport == "http":
            host = urlparse(spec.url or "").hostname
            if not is_local_host(host) and not owns:
                raise ConfigError(
                    f"server {spec.name} is at {host}, which is not this machine. The review calls tools and can change "
                    "data, so it only runs against a test copy you own. If that is what this is, set "
                    "`i_own_this_test_instance = true` under [project]."
                )
        servers.append(spec)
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
        owns_test_instance=owns,
        raw=data,
    )
