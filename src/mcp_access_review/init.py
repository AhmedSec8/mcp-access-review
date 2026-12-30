"""`init`: read the MCP servers a project already uses and write a first mar.toml,
classification.toml and policy.toml next to it.

It reads the usual client file (.mcp.json, or any file with "mcpServers").
A secret is replaced by a ${NAME} reference wherever client files hold one: the
environment, the headers, the arguments and the address. A value counts as a
secret unless its name and its shape both say otherwise.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

CANDIDATES = (".mcp.json", "mcp.json", ".cursor/mcp.json", ".vscode/mcp.json")

SECRET_NAME = re.compile(r"pass(word|wd|phrase)?|pwd|secret|token|api[-_]?key|access[-_]?key|private[-_]?key|[-_]key$|^key$|auth|"
                         r"credential|cookie|session|signature|^sig$|bearer|^-*pw$|[-_]pw$|^pat$|[-_]pat$|dsn|jwt", re.I)
# Values that say nothing about anybody: switches, numbers, time zones, log levels, paths, versions.
PLAIN_VALUE = re.compile(r"(?i:true|false|yes|no|on|off|none|null|debug|info|warn|warning|error|critical|production|development|staging|test|local|"
                         r"stdio|http|sse|utc|gmt)|\d{1,6}|\d+(\.\d+){1,3}|[A-Z][A-Za-z]+(/[A-Z][A-Za-z_]+){1,2}|[a-z]{2}([-_][A-Z]{2})?(\.UTF-8)?|"
                         r"(~|\.{1,2}|/[A-Za-z]|[A-Z]:\\)[A-Za-z0-9_./\\ -]*|(localhost|127\.0\.0\.1|0\.0\.0\.0)(:\d{1,5})?")
KNOWN_TOKEN = re.compile(r"(gh[opsur]_|github_pat_|glpat-|xox[abeoprs]-|sk[-_]|rk_|pk_live|AKIA|ASIA|AIza|ya29\.|eyJ|npm_|pypi-|hf_|lin_api_|ntn_|secret_|sbp_|dop_v1_|shp[a-z]{2}_|SG\.)\S{8,}")
URL_LOGIN = re.compile(r"(?P<head>[A-Za-z][A-Za-z0-9+.-]*://[^\s/@:]*:)(?P<secret>[^\s@/]+)(?=@)")
URL_VALUE = re.compile(r"(?P<head>[?&#](?P<name>[^=&#\s]+)=)(?P<secret>[^&#\s]+)")
NAMED_VALUE = re.compile(r"(?s)(?P<head>-{0,2}(?P<name>[A-Za-z][A-Za-z0-9_.-]*)=)(?P<secret>.+)")
HEADER = re.compile(r"(?s)(?P<head>(?P<name>[A-Za-z][A-Za-z0-9-]*):\s*(?:(?:Bearer|Basic|Token)\s+)?)(?P<secret>\S.*)")
REFERENCE = re.compile(r"\$\{(?:env:)?([A-Za-z_][A-Za-z0-9_]*)(:-[^}]*)?\}")
ASKED = re.compile(r"\$\{input:([^}]+)\}")


def _name(text: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_]", "_", text).upper()
    return name if re.match(r"[A-Z_]", name) else "_" + name


def _toml_str(v: str) -> str:
    return json.dumps(v, ensure_ascii=False)


def looks_random(text: str) -> bool:
    """A long run of letters mixed with digits, as keys are. Words joined by dashes, versions and dates are not."""
    for run in re.findall(r"[A-Za-z0-9+_-]{20,}", text):
        pieces = [p for p in re.split(r"[-_]", run) if p]
        if any(len(p) >= 12 and re.search(r"\d", p) and re.search(r"[A-Za-z]", p) for p in pieces):
            return True
        if re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", run):
            return True
    return False


def is_reference(value: str) -> bool:
    return bool(REFERENCE.search(value) or ASKED.search(value))


def is_secret(name: str, value: str) -> bool:
    """For a value that has a name of its own: secret unless the name and the shape are both harmless."""
    return bool(SECRET_NAME.search(name)) or not PLAIN_VALUE.fullmatch(value)


def find_client_file(base: Path) -> Path | None:
    for c in CANDIDATES:
        if (base / c).exists():
            return base / c
    return None


class Variables:
    """The names that stand for the secrets. The same name never stands for two different values."""

    def __init__(self) -> None:
        self.values: dict[str, str | None] = {}

    def reference(self, name: str, value: str | None, server: str) -> str:
        for candidate in (name, _name(f"{server}_{name}"), *(_name(f"{server}_{name}_{i}") for i in range(2, 1000))):
            if candidate not in self.values or self.values[candidate] == value:
                self.values[candidate] = value
                return "${" + candidate + "}"
        raise ValueError(f"{server}: too many values named {name}")

    def existing(self, text: str) -> str:
        """${NAME}, ${env:NAME} and ${input:name}, as other clients write them, become ${NAME}."""
        def known(m: re.Match) -> str:
            if not m.group(2):
                self.values.setdefault(m.group(1), None)
            return "${" + m.group(1) + (m.group(2) or "") + "}"

        def asked(m: re.Match) -> str:
            self.values.setdefault(_name(m.group(1)), None)
            return "${" + _name(m.group(1)) + "}"
        return ASKED.sub(asked, REFERENCE.sub(known, text))


def _address(text: str, server: str, ref: Callable[[str, str], str]) -> str:
    """An address: the password in it, the values after ? that are not plain, and a long random piece of its path."""
    text = URL_LOGIN.sub(lambda m: m["head"] + (m["secret"] if is_reference(m["secret"]) else ref(f"{server}_PASSWORD", m["secret"])), text)

    def value(m: re.Match) -> str:
        secret = m["secret"]
        hide = not is_reference(secret) and (SECRET_NAME.search(m["name"]) or KNOWN_TOKEN.search(secret) or looks_random(secret))
        return m["head"] + (ref(f"{server}_{m['name']}", secret) if hide else secret)
    text = URL_VALUE.sub(value, text)
    start = text.find("://")
    if start < 0:
        return text
    path = text.find("/", start + 3)
    if path < 0:
        return text
    end = min((i for i in (text.find("?", path), text.find("#", path)) if i >= 0), default=len(text))
    pieces = [ref(f"{server}_PATH", p) if not is_reference(p) and (KNOWN_TOKEN.search(p) or looks_random(p)) else p for p in text[path:end].split("/")]
    return text[:path] + "/".join(pieces) + text[end:]


def _arguments(args: list[str], server: str, ref: Callable[[str, str], str]) -> list[str]:
    out: list[str] = []
    before = ""
    for arg in args:
        flag, before = before, arg
        if is_reference(arg):
            out.append(arg)
        elif "://" in arg:
            named = NAMED_VALUE.fullmatch(arg)
            head = named["head"] if named and "://" not in named["head"] else ""
            out.append(head + _address(arg[len(head):], server, ref))
        elif (m := NAMED_VALUE.fullmatch(arg)) and (SECRET_NAME.search(m["name"]) or KNOWN_TOKEN.search(m["secret"]) or looks_random(m["secret"])):
            name = m["name"].strip("-")                       # -e NAME=… has a name of its own; --token=… does not
            out.append(m["head"] + ref(f"{server}_{name}" if arg.startswith("-") else name, m["secret"]))
        elif (m := HEADER.fullmatch(arg)) and (SECRET_NAME.search(m["name"]) or KNOWN_TOKEN.search(m["secret"]) or looks_random(m["secret"])):
            out.append(m["head"] + ref(f"{server}_{m['name']}", m["secret"]))
        elif flag.startswith("-") and "=" not in flag and SECRET_NAME.search(flag) and not arg.startswith("-"):
            out.append(ref(f"{server}_{flag.strip('-')}", arg))
        elif KNOWN_TOKEN.search(arg) or (looks_random(arg) and not re.search(r"[/@:.]", arg)):
            out.append(ref(f"{server}_ARGUMENT", arg))
        else:
            out.append(arg)
    return out


def init(base: Path, source: Path | None = None, force: bool = False) -> dict[str, Any]:
    source = source or find_client_file(base)
    if not source or not source.exists():
        raise FileNotFoundError(
            f"no MCP client file found in {base} (looked for {', '.join(CANDIDATES)}). "
            "Pass the file with --from, or write mar.toml by hand (see examples/published-servers/mar.toml).")
    try:
        data = json.loads(source.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as e:
        raise ValueError(f"{source} is not plain JSON (line {e.lineno}); remove comments and trailing commas") from None
    servers = data.get("mcpServers") or data.get("servers") or {}
    if not servers:
        raise ValueError(f"{source} has no mcpServers")
    out = {"mar.toml": base / "mar.toml", "classification.toml": base / "classification.toml",
           "policy.toml": base / "policy.toml"}
    existing = [str(p) for p in out.values() if p.exists()]
    if existing and not force:
        raise FileExistsError(f"these files exist already: {', '.join(existing)}. Use --force to write over them.")
    variables = Variables()
    copied: list[str] = []
    lines = ["# Written by `mcp-access-review init` from " + source.name + ".",
             "# Each ${NAME} is read from the environment. Secrets are recognised by their name and their shape:",
             "# look through the arguments and addresses once before you commit this file.",
             "[project]", f"name = {_toml_str(base.resolve().name)}", 'classification = "classification.toml"',
             'policy = "policy.toml"', 'lock = "tools.lock.json"',
             "# A server started here gets only the variables named under it. To give every one of them the proxy",
             "# and certificate settings of this machine:",
             '# pass_env = ["HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS"]', ""]
    cls = ["# What each tool really does: read, write, delete, send, execute (runs arbitrary SQL, code or commands).",
           "# Exact tool names win over patterns such as \"get_*\". A tool not listed here counts as unreviewed.",
           "# Do not copy the servers' own read-only or destructive hints: they are written by the server's author.", ""]
    for name, s in servers.items():
        def ref(var: str, value: str, server: str = name) -> str:
            return variables.reference(_name(var), value, server)

        def env_value(k: str, v: str, server: str = name) -> str:
            if is_reference(v):
                return variables.existing(v)
            if is_secret(k, v):
                return variables.reference(k if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k) else _name(k), v, server)
            copied.append(f"{server}: {k}={v}")
            return v
        lines.append("[[servers]]")
        lines.append(f"name = {_toml_str(name)}")
        if s.get("url") or s.get("serverUrl"):
            transport = "sse" if s.get("type") == "sse" else "http"
            lines += [f'transport = "{transport}"', f"url = {_toml_str(variables.existing(_address(s.get('url') or s['serverUrl'], name, ref)))}"]
            if s.get("headers"):
                lines.append("[servers.headers]")
                for k, v in s["headers"].items():
                    v = str(v)
                    lines.append(f"{_toml_str(k)} = {_toml_str(variables.existing(v) if is_reference(v) else ref(f'{name}_{k}', v))}")
        else:
            args = [variables.existing(a) for a in _arguments([str(a) for a in s.get("args", [])], name, ref)]
            lines += ['transport = "stdio"', f"command = {_toml_str(s.get('command', ''))}",
                      "args = [" + ", ".join(_toml_str(a) for a in args) + "]"]
            if s.get("env"):
                lines.append("[servers.env]")
                lines += [f"{_toml_str(k)} = {_toml_str(env_value(k, str(v)))}" for k, v in s["env"].items()]
        lines.append("")
        cls += [f"[{_toml_str(name)}]", "# get_customer = \"read\"", "# \"delete_*\" = \"delete\"", ""]
    policy = ["# [needed_tools] lists, per server, the tools the work needs. `run` marks every other tool as not needed:",
              "# it can be switched off in the client. A server that is not listed here is not judged.",
              "", "[needed_tools]"] + [f"# {_toml_str(n)} = [\"get_customer\"]" for n in servers] + [""]
    out["mar.toml"].write_text("\n".join(lines), encoding="utf-8")
    out["classification.toml"].write_text("\n".join(cls), encoding="utf-8")
    out["policy.toml"].write_text("\n".join(policy), encoding="utf-8")
    return {"source": str(source), "servers": list(servers), "wrote": [str(p) for p in out.values()],
            "set_these_variables": sorted(variables.values), "copied_as_they_are": copied}
