"""`init`: read the MCP servers a project already uses and write a first mar.toml,
classification.toml and policy.toml next to it.

It reads the usual client file (.mcp.json, or any file with "mcpServers").
Values of environment variables and headers are never copied: each becomes a
${NAME} reference, and the command prints which variables to set.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

CANDIDATES = (".mcp.json", "mcp.json", ".cursor/mcp.json", ".vscode/mcp.json")


def _name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", text).upper()


def _toml_str(v: str) -> str:
    return json.dumps(v, ensure_ascii=False)


def find_client_file(base: Path) -> Path | None:
    for c in CANDIDATES:
        if (base / c).exists():
            return base / c
    return None


def init(base: Path, source: Path | None = None, force: bool = False) -> dict[str, Any]:
    source = source or find_client_file(base)
    if not source or not source.exists():
        raise FileNotFoundError(
            f"no MCP client file found in {base} (looked for {', '.join(CANDIDATES)}). "
            "Pass the file with --from, or write mar.toml by hand (see examples/other/mar.toml).")
    data = json.loads(source.read_text())
    servers = data.get("mcpServers") or data.get("servers") or {}
    if not servers:
        raise ValueError(f"{source} has no mcpServers")
    out = {"mar.toml": base / "mar.toml", "classification.toml": base / "classification.toml",
           "policy.toml": base / "policy.toml"}
    existing = [str(p) for p in out.values() if p.exists()]
    if existing and not force:
        raise FileExistsError(f"these files exist already: {', '.join(existing)}. Use --force to write over them.")
    env_needed: list[str] = []
    lines = ["# Written by `mcp-access-review init` from " + source.name + ".",
             "# Secrets are not copied: each value is a ${NAME} reference to an environment variable.",
             "[project]", f"name = {_toml_str(base.resolve().name)}", 'classification = "classification.toml"',
             'policy = "policy.toml"', 'lock = "tools.lock.json"',
             "# The review calls tools. It runs only against this machine, unless this is a test copy you own:",
             "# i_own_this_test_instance = true", ""]
    cls = ["# What each tool really does: read, write, delete, send, execute (runs arbitrary SQL, code or commands).",
           "# Exact tool names win over patterns such as \"get_*\". A tool not listed here counts as unreviewed.",
           "# Do not copy the servers' own read-only or destructive hints: they are written by the server's author.", ""]
    for name, s in servers.items():
        lines.append("[[servers]]")
        lines.append(f"name = {_toml_str(name)}")
        if s.get("url"):
            lines += ['transport = "http"', f"url = {_toml_str(s['url'])}"]
            if s.get("headers"):
                lines.append("[servers.headers]")
                for k in s["headers"]:
                    var = _name(f"{name}_{k}")
                    env_needed.append(var)
                    lines.append(f"{_toml_str(k)} = {_toml_str('${' + var + '}')}")
        else:
            lines += ['transport = "stdio"', f"command = {_toml_str(s.get('command', ''))}",
                      "args = [" + ", ".join(_toml_str(str(a)) for a in s.get("args", [])) + "]"]
            if s.get("env"):
                lines.append("[servers.env]")
                for k in s["env"]:
                    env_needed.append(k)
                    lines.append(f"{k} = {_toml_str('${' + k + '}')}")
        lines.append("")
        cls += [f"[{_toml_str(name)}]", "# get_customer = \"read\"", "# \"delete_*\" = \"delete\"", ""]
    policy = ["# Who may do what. guard and the scan read this file. Fill in your own roles.",
              "# [operations.<name>] describes one sensitive action that needs an approval.",
              "# [roles.<name>] lists read = [...], request = [...] and approve = [...].",
              "# [needed_tools] lists, per server, the tools the work needs; the review counts every other tool as not needed.",
              "", "[needed_tools]"] + [f"{_toml_str(n)} = []" for n in servers] + [""]
    out["mar.toml"].write_text("\n".join(lines))
    out["classification.toml"].write_text("\n".join(cls))
    out["policy.toml"].write_text("\n".join(policy))
    return {"source": str(source), "servers": list(servers), "wrote": [str(p) for p in out.values()],
            "set_these_variables": sorted(set(env_needed))}
