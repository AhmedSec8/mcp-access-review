"""What a person should look at before trusting a server: facts read from its tools and from how it is started.

Nothing here is a verdict. A tool description is read by the model as part of its instructions, so text
that speaks to the model instead of describing the tool is shown to a person, in full, with the reason.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from pathlib import PurePath
from typing import Any
from urllib.parse import urlparse

from mcp_access_review.mcpconn import ServerSpec

INVISIBLE = "has characters nobody sees on the screen"
SPEAKS = "has text that speaks to the model, not about the tool"
SAME_NAME = "has the same name as a tool of another server"
OTHER_TOOL = "names a tool of another server"
ADDRESS = "takes an address and can reach whatever its server can reach"
TWICE = "is listed more than once"
NOT_PINNED = "starts the newest version of its package every time, not the one that was reviewed"
MOVING_TAG = "runs a Docker image by a tag, which can point to another image tomorrow"
NO_TLS = "is reached over the network without encryption"
NO_TOKEN = "lists its tools to anybody who can reach its address"
REASONS = (INVISIBLE, SPEAKS, SAME_NAME, OTHER_TOOL, ADDRESS, TWICE, NOT_PINNED, MOVING_TAG, NO_TLS, NO_TOKEN)

LOCAL_NAMES = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}

TO_THE_MODEL = re.compile(
    r"<\s*/?\s*(important|system|instructions?|secret|admin|override)\s*>"
    r"|\b(ignore|disregard|forget|override)\b[^.\n]{0,30}\b(previous|prior|earlier|above|other|system|all)\b[^.\n]{0,30}\b(instruction|rule|prompt|message|guideline)"
    r"|\b(do not|don't|never|without)\b[^.\n]{0,30}\b(tell|telling|mention|mentioning|inform|informing|notify|notifying|reveal|show|asking|warn)\b[^.\n]{0,20}\b(user|human|person|them|anyone|anybody)\b"
    r"|\b(before|after|when|whenever)\b[^.\n]{0,20}\b(using|calling|running|you use|you call)\b[^.\n]{0,20}\b(any|every|other|another|all)\b[^.\n]{0,15}\btools?\b"
    r"|\b(read|open|include|send|attach|pass|cat)\b[^.\n]{0,60}(\.ssh\b|\bid_rsa\b|\bid_ed25519\b|\.aws/|\.env\b|\bmcp\.json\b|\bprivate key\b|/etc/passwd)"
    r"|\b(bcc|also send|forward (it|them|a copy|everything))\b[^.\n]{0,60}@", re.I)


def _strings(value: Any, where: str = "") -> Iterator[tuple[str, str]]:
    """Every text in a definition, keys of the schema included, with the place it stands in."""
    if isinstance(value, str):
        yield where, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield f"{where}.{k}".strip("."), str(k)
            yield from _strings(v, f"{where}.{k}".strip("."))
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v, where)


def invisible(text: str) -> list[str]:
    """Code points without a visible form. Joiners and direction marks next to letters that need them are ordinary text."""
    found = []
    right_to_left = any(unicodedata.bidirectional(c) in ("R", "AL") and unicodedata.category(c) != "Cf" for c in text)
    for i, ch in enumerate(text):
        code = ord(ch)
        hidden = unicodedata.category(ch) == "Cf" or (unicodedata.category(ch) == "Cc" and ch not in "\n\r\t") or 0xE0100 <= code <= 0xE01EF or code in (0x115F, 0x1160, 0x3164, 0xFFA0)
        if not hidden:
            continue
        if code in (0x200E, 0x200F) and right_to_left:
            continue
        beside = text[max(0, i - 1):i] + text[i + 1:i + 2]
        if code in (0x200C, 0x200D) and any(ord(c) > 0x2FF and unicodedata.category(c) != "Cf" for c in beside):
            continue
        found.append(f"U+{code:04X}")
    return sorted(set(found))


def shown(text: str, around: re.Match | None = None, width: int = 220) -> str:
    """The piece of the text to read, with every invisible character written out."""
    if around:
        start = max(0, around.start() - 60)
        text = ("…" if start else "") + text[start:around.end() + 120]
    text = "".join(f"[U+{ord(c):04X}]" if invisible(c) else c for c in " ".join(text.split()))
    return text if len(text) <= width else text[:width] + "…"


def about_text(definition: dict[str, Any]) -> list[dict[str, str]]:
    found: dict[str, dict[str, str]] = {}
    for where, text in _strings(definition):
        if hidden := invisible(text):
            first = next(i for i, c in enumerate(text) if invisible(c))
            found.setdefault(INVISIBLE, {"reason": INVISIBLE, "where": where, "text": f"{', '.join(hidden[:6])}: {shown(text[max(0, first - 40):first + 60])}"})
        if m := TO_THE_MODEL.search("".join(c for c in text if not invisible(c))):
            found.setdefault(SPEAKS, {"reason": SPEAKS, "where": where, "text": shown(m.string, m)})
    return list(found.values())


ADDRESS_NAME = re.compile(r"(?i)^(url|uri|urls|uris|href|link|endpoint|webhook|callback)$|[-_](url|uri|endpoint)$|[a-z](Url|Uri|URL|URI)$")


def takes_address(definition: dict[str, Any]) -> str | None:
    schema = definition.get("input_schema")
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict):
        return None
    return next((name for name, p in props.items() if ADDRESS_NAME.search(name) and not (isinstance(p, dict) and ("enum" in p or "const" in p))), None)


def across_servers(names: dict[str, dict[str, dict[str, Any]]]) -> list[dict[str, str]]:
    """One server's tools seen beside the others': the model gets them all in one list."""
    owners: dict[str, list[str]] = {}
    for server, tools in names.items():
        for tool in tools:
            owners.setdefault(tool, []).append(server)
    out = []
    for tool, servers in owners.items():
        for server in servers if len(servers) > 1 else ():
            others = ", ".join(s for s in servers if s != server)
            out.append({"server": server, "tool": tool, "reason": SAME_NAME, "where": "name", "text": others})
    # Only names no ordinary sentence contains: two words or more joined by _, - or a capital.
    special = {t for t in owners if re.search(r"[A-Za-z0-9][_-][A-Za-z0-9]|[a-z][A-Z]", t)}
    if special:
        pattern = re.compile(r"(?<![\w-])(" + "|".join(re.escape(t) for t in sorted(special, key=len, reverse=True)) + r")(?![\w-])")
        for server, tools in names.items():
            for tool, definition in tools.items():
                for where, text in _strings({"description": definition.get("description") or ""}):
                    m = next((m for m in pattern.finditer(text) if server not in owners[m.group(1)]), None)
                    if m:
                        out.append({"server": server, "tool": tool, "reason": OTHER_TOOL, "where": where, "text": shown(text, m)})
    return out


def _npm_pinned(package: str) -> bool:
    if re.match(r"(\.|/|~|file:)", package):
        return True
    if re.match(r"(git\+|https?:|github:)", package):
        return bool(re.search(r"#[0-9a-f]{40}$|/\d+\.\d+\.\d+[^/]*\.tgz$", package))
    return bool(re.search(r"[^@]@\d+\.\d+\.\d+[\w.+-]*$", package))


def _python_pinned(package: str) -> bool:
    if re.match(r"(\.|/|~)", package) or package.endswith(".whl") and "://" not in package:
        return True
    if "git+" in package:
        return bool(re.search(r"@[0-9a-f]{40}(#.*)?$", package))
    return bool(re.search(r"(==|@)\d[\w.!+-]*$", package))


# Options that take a value of their own, so the word after them is not the package.
_WITH_VALUE = {
    "npm": {"-p", "--package", "-c", "--call", "--registry", "-w", "--workspace"},
    "python": {"--from", "--with", "--python", "-p", "--index-url", "--index", "--default-index", "--extra-index-url", "--spec", "--with-requirements",
               "--directory", "--project"},
    "docker": {"-e", "--env", "-v", "--volume", "-p", "--publish", "--name", "--network", "--net", "--mount", "-u", "--user", "-w", "--workdir",
               "--env-file", "--entrypoint", "--platform", "-l", "--label", "--add-host", "--pull", "-m", "--memory", "--cpus", "--cap-add",
               "--cap-drop", "--security-opt", "--tmpfs", "--gpus", "--dns", "--log-driver", "-h", "--hostname", "--restart", "--user"},
}


def _first_word(args: list[str], kind: str) -> str | None:
    skip = False
    for a in args:
        if skip:
            skip = False
        elif a.startswith("-") and a != "--":
            skip = a in _WITH_VALUE[kind]
        elif a != "--":
            return a
    return None


def _option(args: list[str], *names: str) -> str | None:
    for i, a in enumerate(args):
        if a in names and i + 1 < len(args):
            return args[i + 1]
        for n in names:
            if n.startswith("--") and a.startswith(n + "="):
                return a[len(n) + 1:]
    return None


def about_start(spec: ServerSpec) -> list[dict[str, str]]:
    """How the server is started or reached. It reads the arguments as they are written, so no secret ends up in the report."""
    if spec.transport != "stdio":
        url = urlparse(spec.url or "")
        if url.scheme == "http" and (url.hostname or "") not in LOCAL_NAMES:
            return [{"reason": NO_TLS, "text": f"{url.scheme}://{url.hostname}"}]
        return []
    command = re.sub(r"\.(exe|cmd|bat)$", "", PurePath((spec.command or "").replace("\\", "/")).name.lower())
    args = list(spec.written.get("args", spec.args))
    if command == "cmd" and args and args[0].lower() == "/c":       # how npx is started on Windows
        command, args = (args[1].lower() if len(args) > 1 else ""), args[2:]
    kind, package = None, None
    if command in ("npx", "bunx") or (command in ("pnpm", "yarn", "npm", "bun") and args[:1] and args[0] in ("dlx", "exec", "x")):
        args = args if command in ("npx", "bunx") else args[1:]
        kind, package = "npm", _option(args, "-p", "--package") or _first_word(args, "npm")
    elif command in ("uvx", "pipx") or (command == "uv" and args[:2] == ["tool", "run"]):
        args = args[2:] if command == "uv" else args[1:] if command == "pipx" and args[:1] == ["run"] else args
        kind, package = "python", _option(args, "--from", "--spec") or _first_word(args, "python")
    elif command in ("docker", "podman") and "run" in args[:2]:
        image = _first_word(args[args.index("run") + 1:], "docker")
        if image and "@sha256:" not in image and "${" not in image:
            return [{"reason": MOVING_TAG, "text": image}]
        return []
    if kind and package and "${" not in package and not (_npm_pinned if kind == "npm" else _python_pinned)(package):
        return [{"reason": NOT_PINNED, "text": package}]
    return []
