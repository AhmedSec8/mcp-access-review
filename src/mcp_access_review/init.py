"""`init`: read the MCP servers a project already uses and write a first mar.toml,
classification.toml and policy.toml next to it.

It reads the usual client file: .mcp.json, those of VS Code, Cursor, Codex and Zed, or any
other file with "mcpServers".
A secret is replaced by a ${NAME} reference wherever client files hold one: the
environment, the headers, the arguments and the address. A value counts as a
secret unless its name and its shape both say otherwise.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

CANDIDATES = (".mcp.json", "mcp.json", ".cursor/mcp.json", ".vscode/mcp.json", ".codex/config.toml", ".zed/settings.json")

SECRET_NAME = re.compile(r"pass(word|wd|phrase)?|pwd|secret|token(?!s\b|iz)|api[-_]?key|access[-_]?key|private[-_]?key|[-_]key$|^key$|auth(?!ors?\b)|"
                         r"credential|cookie|session|signature|^sig$|bearer|^-*pw$|[-_]pw$|^pat$|[-_]pat$|dsn|jwt", re.I)
# Names that only speak about a secret, such as --token-file or AUTH_TYPE.
ABOUT_IT = re.compile(r"[-_](file|path|dir|env|type|url|uri|name|method|mode|provider|ttl|timeout|enabled|disabled|endpoint|host|port|scopes?)$", re.I)
# Values that say nothing about anybody: switches, numbers, time zones, log levels, paths, versions.
PLAIN_VALUE = re.compile(r"(?i:true|false|yes|no|on|off|none|null|debug|info|warn|warning|error|critical|production|development|staging|test|local|"
                         r"stdio|http|sse|utc|gmt)|\d{1,6}|\d+(\.\d+){1,3}|[A-Z][A-Za-z]+(/[A-Z][A-Za-z_]+){1,2}|[a-z]{2}([-_][A-Z]{2})?(\.UTF-8)?|"
                         r"(~|\.{1,2}|/[A-Za-z]|[A-Z]:\\)[A-Za-z0-9_./\\ -]*|(localhost|127\.0\.0\.1|0\.0\.0\.0)(:\d{1,5})?")
KNOWN_TOKEN = re.compile(r"(gh[opsur]_|github_pat_|glpat-|xox[abeoprs]-|sk[-_]|rk_|pk_live|AKIA|ASIA|AIza|ya29\.|eyJ|npm_|pypi-|hf_|lin_api_|ntn_|secret_|sbp_|"
                         r"dop_v1_|shp[a-z]{2}_|SG\.)[^\s\"';&,]{8,}")
IMAGE_TAG = re.compile(r"v?\d[\w.-]*|latest|stable|main|master|edge|alpine|slim|nightly")
# Where a secret can stand inside a longer text. `secret` is what has to go, and `name` says what it is.
LOGIN = re.compile(r"://(?P<user>[^\s/?#@:\"']*)(?::(?P<secret>[^\s/?#\"']+))?@")
LOGIN_WITH_SIGNS = re.compile(r"://[^\s/@:\"']*:(?!\d{1,5}(?:[/?#]|$))(?P<secret>[^\s\"']+)@")
IN_ADDRESS = re.compile(r"[?&#](?P<name>[^=&#\s%]+)(?:=|%3[Dd])(?P<secret>[^&#\s\"']+)")
PAIR = re.compile(r"""(?<![\w.?&#%-])(?P<name>-{0,2}[A-Za-z][\w.-]*)\s?=\s?(?:"(?P<a>[^"]+)"|'(?P<b>[^']+)'|(?P<c>[^\s;&"']+))""")
QUOTED_PAIR = re.compile(r"""["'](?P<name>[A-Za-z][\w .-]*)\\?["']\s*:\s*\\?["'](?P<secret>[^"'\\]+)""")
HEADER = re.compile(r"""(?<![\w.-])(?P<name>[A-Za-z][\w-]*):\s+(?:(?:Bearer|Basic|Token)\s+)?(?P<secret>[^\s"'][^"']*)""", re.I)
TIGHT_HEADER = re.compile(r"(?P<name>-{0,2}[A-Za-z][\w-]*):(?P<secret>\S.*)", re.S)
WHOLE = re.compile(r"(?s)(?P<name>-{0,2}[A-Za-z][\w.-]*)=(?P<secret>.+)")
LOGIN_FLAG = re.compile(r"-u|--(proxy-)?user(pwd|name)?|--basic-auth|--login")
PORTS = re.compile(r"(?:[\d.]+:)?\d{1,5}(?:-\d+)?(?::\d{1,5}(?:-\d+)?)?(?:/(?:tcp|udp))?")
TAKES_P = re.compile(r"mysql|mariadb|sshpass|smbclient|mongo|redis|clickhouse", re.I)   # where -p is a password
PLAIN_HEADERS = {"accept", "accept-language", "content-type", "user-agent", "mcp-protocol-version"}
REFERENCE = re.compile(r"\$\{(?:env:)?([A-Za-z_][A-Za-z0-9_]*)(:-[^}]*)?\}")
ASKED = re.compile(r"\$\{input:([^}]+)\}")


def _name(text: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_]", "_", text).upper()
    return name if re.match(r"[A-Z_]", name) else "_" + name


def _toml_str(v: str) -> str:
    return json.dumps(v, ensure_ascii=False)


def says_secret(name: str) -> bool:
    return bool(SECRET_NAME.search(name)) and not ABOUT_IT.search(name)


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
    return says_secret(name) or not PLAIN_VALUE.fullmatch(value)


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


def _secrets(text: str, before: str = "", command: str = "") -> list[tuple[int, int, str]]:
    """Where the secrets stand in one argument or address: start, end, and what each of them is.

    `before` is the argument in front of it, which often says what this one is.
    """
    found: list[tuple[int, int, str]] = []

    def add(m: re.Match, group: str, name: str) -> None:
        value = m.group(group)
        if value and not is_reference(value) and not value.startswith("$"):
            found.append((*m.span(group), name.strip("- ")))

    def named(name: str, value: str) -> bool:
        return bool(says_secret(name) or KNOWN_TOKEN.search(value) or looks_random(value))

    flag = before if before.startswith("-") and "=" not in before else ""
    # The whole argument, because of what stands in front of it.
    whole = re.fullmatch(r"(?s)(?P<secret>.+)", text)
    if whole and flag and says_secret(flag) and not flag.startswith("--no-") and not re.fullmatch(r"--?[A-Za-z][A-Za-z-]*", text):
        add(whole, "secret", flag)
        return found
    if flag == "-p" and whole and not PORTS.fullmatch(text) and (TAKES_P.search(command) or (re.search(r"\d", text) and re.fullmatch(r"[^\s/\\:=]+", text))):
        add(whole, "secret", "PASSWORD")
        return found
    if TAKES_P.search(command) and (m := re.fullmatch(r"-p(?P<secret>[^\s=].*)", text)):
        add(m, "secret", "PASSWORD")
    if LOGIN_FLAG.fullmatch(flag) and (m := re.fullmatch(r"[^\s:/]+:(?P<secret>.+)", text)) and not PLAIN_VALUE.fullmatch(m["secret"]):
        add(m, "secret", "PASSWORD")
    # NAME=value to the very end: an option, or a variable for docker. A value with spaces is one value there.
    if (m := WHOLE.fullmatch(text)) and "://" not in text and (text.startswith("-") or flag in ("-e", "--env") or not re.search(r"\s", text)):
        inner = WHOLE.fullmatch(m["secret"])                                                      # --env=NAME=value
        if says_secret(m["name"]) or (not inner and named(m["name"], m["secret"])):
            add(m, "secret", m["name"])
        elif inner and named(inner["name"], inner["secret"]):
            start = m.start("secret")
            if not is_reference(inner["secret"]):
                found.append((start + inner.start("secret"), start + inner.end("secret"), inner["name"].strip("-")))
    if (m := TIGHT_HEADER.fullmatch(text)) and says_secret(m["name"]) and not re.match(r"\s|//", m["secret"]) \
            and (text.startswith("-") or flag in ("-H", "--header") or not (PLAIN_VALUE.fullmatch(m["secret"]) or IMAGE_TAG.fullmatch(m["secret"]))):
        add(m, "secret", m["name"])
    # Anywhere in the text.
    logins = list(LOGIN.finditer(text)) or list(LOGIN_WITH_SIGNS.finditer(text))
    for m in logins:
        user = m.groupdict().get("user") or ""
        if m["secret"]:
            add(m, "secret", "PASSWORD")
        elif KNOWN_TOKEN.search(user) or (len(user) >= 12 and re.search(r"\d", user) and re.search(r"[A-Za-z]", user)):
            add(m, "user", "TOKEN")
    for m in IN_ADDRESS.finditer(text):
        if named(m["name"], m["secret"]) or (m["name"] in ("p", "k", "code") and not PLAIN_VALUE.fullmatch(m["secret"])):
            add(m, "secret", m["name"])
    for m in PAIR.finditer(text):
        group = m.lastgroup or "c"
        if says_secret(m["name"]) and "://" not in m.group(group):
            add(m, group, m["name"])
    for pattern in (QUOTED_PAIR, HEADER):
        for m in pattern.finditer(text):
            if says_secret(m["name"]):
                add(m, "secret", m["name"])
    for m in KNOWN_TOKEN.finditer(text):
        found.append((*m.span(), "TOKEN"))
    if whole and looks_random(text) and not re.search(r"[/@:.\s=]", text):
        found.append((0, len(text), "ARGUMENT"))
    if (at := text.find("://")) >= 0 and (path := text.find("/", at + 3)) >= 0:
        for m in re.finditer(r"[^/?#\s\"']+", re.split(r"[?#\s]", text[path:], maxsplit=1)[0]):
            if KNOWN_TOKEN.search(m[0]) or looks_random(m[0]):
                found.append((path + m.start(), path + m.end(), "PATH"))
    return found


def _hide(text: str, server: str, ref: Callable[[str, str], str], before: str = "", command: str = "") -> str:
    """The same text with ${NAME} for each secret. Everything else stays letter for letter, so the server starts as before."""
    spans: list[tuple[int, int, str]] = []
    for start, end, name in sorted(_secrets(text, before, command), key=lambda f: (f[0], -f[1])):
        if spans and start < spans[-1][1]:                 # found in two ways: one secret, from the first sign of either to the last
            spans[-1] = (spans[-1][0], max(end, spans[-1][1]), spans[-1][2])
        else:
            spans.append((start, end, name))
    out, done = [], 0
    for start, end, name in spans:
        own_name = bool(re.fullmatch(r"[A-Z][A-Z0-9_]*", name)) and name not in ("PASSWORD", "TOKEN", "ARGUMENT", "PATH")
        out += [text[done:start], ref(name if own_name else f"{server}_{name}", text[start:end])]
        done = end
    return "".join(out) + text[done:]


def _without_comments(text: str) -> str:
    """JSON as editors write it by hand: comments and a comma after the last entry are allowed there."""
    text = re.sub(r'("(?:[^"\\\n]|\\.)*")|//[^\n]*|/\*.*?\*/', lambda m: m[1] or " ", text, flags=re.S)
    return re.sub(r'("(?:[^"\\\n]|\\.)*")|,(?=\s*[}\]])', lambda m: m[1] or "", text)


def client_servers(source: Path) -> dict[str, dict[str, Any]]:
    """The servers of a client file: JSON with mcpServers, servers or context_servers, or the TOML of Codex."""
    text = source.read_text(encoding="utf-8-sig")
    if source.suffix == ".toml":
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            raise ValueError(f"{source} is not valid TOML: {e}") from None
        servers = {n: {**s, "headers": {**s.get("http_headers", {}), **{h: "${" + v + "}" for h, v in s.get("env_http_headers", {}).items()},
                                       **({"Authorization": "Bearer ${" + s["bearer_token_env_var"] + "}"} if s.get("bearer_token_env_var") else {})}}
                   for n, s in data.get("mcp_servers", {}).items()}
    else:
        try:
            data = json.loads(_without_comments(text))
        except json.JSONDecodeError as e:
            raise ValueError(f"{source} is not valid JSON (line {e.lineno}): {e.msg}") from None
        servers = data.get("mcpServers") or data.get("servers") or data.get("context_servers") or {} if isinstance(data, dict) else {}
    if not servers:
        raise ValueError(f"{source} names no MCP servers")
    return servers


def init(base: Path, source: Path | None = None, force: bool = False) -> dict[str, Any]:
    source = source or find_client_file(base)
    if not source or not source.exists():
        raise FileNotFoundError(
            f"no MCP client file found in {base} (looked for {', '.join(CANDIDATES)}). "
            "Pass the file with --from, or write mar.toml by hand (see examples/published-servers/mar.toml).")
    servers = client_servers(source)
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
            lines += [f'transport = "{transport}"', f"url = {_toml_str(variables.existing(_hide(s.get('url') or s['serverUrl'], name, ref)))}"]
            if s.get("headers"):
                lines.append("[servers.headers]")
                for k, v in s["headers"].items():
                    v = str(v)
                    plain = is_reference(v) or (k.lower() in PLAIN_HEADERS and not KNOWN_TOKEN.search(v) and not looks_random(v))
                    lines.append(f"{_toml_str(k)} = {_toml_str(variables.existing(v) if plain else ref(f'{name}_{k}', v))}")
        else:
            given = [str(a) for a in s.get("args", [])]
            command = str(s.get("command", ""))
            args = [variables.existing(_hide(a, name, ref, before, command)) for before, a in zip(["", *given], given, strict=False)]
            lines += ['transport = "stdio"', f"command = {_toml_str(variables.existing(_hide(command, name, ref)))}",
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
