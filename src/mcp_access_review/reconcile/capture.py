"""Capture every change in the systems, and prove the capture was working.

PostgreSQL: a logical decoding slot (test_decoding) per database. It sees every
committed row change, including a row added and removed at once, which a
before/after comparison cannot see. pg_logical_emit_message writes a marker into
the change stream without touching any table: if the marker sent before and the
marker sent after a case are not both read back, the capture is not trusted for
that system.

Limits (docs/reconcile.md): logical decoding does not show CREATE/ALTER/DROP, so
the structure of the watched schemas is fingerprinted before and after. Only the
watched schemas count; Twenty's own `core` schema is left out and said so. The
slot is always dropped, also when a case fails, because a slot left behind keeps
WAL and fills the disk.

Values are not kept: each column becomes a short hash, except a few columns that
are needed to say what happened and who did it.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx2
import psycopg

# Columns kept as plain text: they say what kind of change it was and who made it.
PLAIN_COLUMNS = {"id", "status", "createdBySource", "updatedBySource", "createdByName", "updatedByName"}
# A record's name is kept only where it names an automation run, not a customer.
PLAIN_IF_TABLE = {"workflowRun": {"name"}}
MARKER_PREFIX = "mar-marker"
# A column: name[type]:value. A type can be an array ("text[]") or a type in a schema ("ws.\"enum\"").
_COL = re.compile(r'("(?:[^"]|"")+"|[A-Za-z_][A-Za-z0-9_]*)\[((?:[^\[\]]|\[\])+)\]:(\'(?:[^\']|\'\')*\'|\S+)')
_HEAD = re.compile(r'^table ("(?:[^"]|"")+"|[^.]+)\.("(?:[^"]|"")+"|[^:]+): (INSERT|UPDATE|DELETE|TRUNCATE):\s?(.*)$', re.S)
_MSG = re.compile(r"^message: transactional: \d prefix: (\S+), sz: \d+ content:(.*)$", re.S)


def short_hash(value: Any) -> str:
    return hashlib.sha256(str(value).encode()).hexdigest()[:16]


def _unquote(name: str) -> str:
    return name[1:-1].replace('""', '"') if name.startswith('"') else name


UNCHANGED_TOAST = object()   # test_decoding prints a large value that did not change as unchanged-toast-datum


def _value(raw: str) -> Any:
    if raw == "null":
        return None
    if raw == "unchanged-toast-datum":
        return UNCHANGED_TOAST
    if raw.startswith("'"):
        return raw[1:-1].replace("''", "'")
    return raw


def _columns(text: str) -> tuple[dict[str, Any], str]:
    """Parse "col[type]:value ..." -> {col: value}, and whatever text was left unparsed."""
    cols: dict[str, Any] = {}
    pos = 0
    rest = []
    for m in _COL.finditer(text):
        rest.append(text[pos:m.start()])
        cols[_unquote(m.group(1))] = _value(m.group(3))
        pos = m.end()
    rest.append(text[pos:])
    return cols, "".join(rest).strip()


@dataclass
class Change:
    """One row change, as one event. old/new hold a short hash of every column."""
    system: str
    table: str
    op: str
    key: str | None
    plain: dict[str, Any] = field(default_factory=dict)
    old: dict[str, str] | None = None
    new: dict[str, str] | None = None

    @property
    def source(self) -> str | None:
        """Who made the change, where the system records it (Twenty: API, WORKFLOW, MANUAL...)."""
        if self.op == "INSERT":
            return self.plain.get("createdBySource")
        return self.plain.get("updatedBySource") or self.plain.get("createdBySource")

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["source"] = self.source
        return d


def _hashes(cols: dict[str, Any]) -> dict[str, str]:
    return {c: short_hash(v) for c, v in cols.items()}


def _plain(table: str, cols: dict[str, Any]) -> dict[str, Any]:
    short = table.split(".")[-1]
    return {c: v for c, v in cols.items() if c in PLAIN_COLUMNS or c in PLAIN_IF_TABLE.get(short, ())}


def parse_line(system: str, line: str) -> tuple[str, Any] | None:
    """One line of test_decoding output.

    Returns ('marker', text), ('change', Change), ('skip', None) for transaction
    lines and other sessions' messages, or ('unparsed', line) for anything not
    understood. An unparsed line makes the capture of that system untrusted.
    """
    if line.startswith(("BEGIN", "COMMIT")):
        return ("skip", None)
    m = _MSG.match(line)
    if m:
        return ("marker", m.group(2)) if m.group(1) == MARKER_PREFIX else ("skip", None)
    m = _HEAD.match(line)
    if not m:
        return ("unparsed", line)
    schema, table, op, rest = _unquote(m.group(1)), _unquote(m.group(2)), m.group(3), m.group(4)
    full = f"{schema}.{table}"
    if op == "TRUNCATE":
        return ("change", Change(system, full, "TRUNCATE", None, {}, None, None))
    old_cols: dict[str, Any] | None = None
    if op == "UPDATE":
        if rest.startswith("old-key:") and " new-tuple: " in rest:
            old_text, new_text = rest[len("old-key:"):].split(" new-tuple: ", 1)
            old_cols, left_old = _columns(old_text)
            new_cols, left_new = _columns(new_text)
            if left_old or left_new or UNCHANGED_TOAST in old_cols.values() or any(
                    v is UNCHANGED_TOAST and col not in old_cols for col, v in new_cols.items()):
                return ("unparsed", line)
            # test_decoding leaves out the old columns that were null; the new tuple has every column.
            for col in new_cols:
                old_cols.setdefault(col, None)
            for col, v in new_cols.items():
                if v is UNCHANGED_TOAST:
                    new_cols[col] = old_cols[col]
        else:
            new_cols, left = _columns(rest)
            if left:
                return ("unparsed", line)
            if UNCHANGED_TOAST in new_cols.values():      # the new value is not in the evidence
                new_cols = {c: ("unchanged-toast-datum" if v is UNCHANGED_TOAST else v) for c, v in new_cols.items()}
            # No old values: the table is not set to REPLICA IDENTITY FULL. The change
            # is kept, without old values, and the judge cannot confirm it.
        return ("change", Change(system, full, "UPDATE", new_cols.get("id"), _plain(table, new_cols),
                                 _hashes(old_cols) if old_cols is not None else None, _hashes(new_cols)))
    cols, left = _columns(rest)
    if left or UNCHANGED_TOAST in cols.values():
        return ("unparsed", line)
    if op == "INSERT":
        return ("change", Change(system, full, "INSERT", cols.get("id"), _plain(table, cols), None, _hashes(cols)))
    return ("change", Change(system, full, "DELETE", cols.get("id"), _plain(table, cols), _hashes(cols), None))


class PgWatch:
    """Changes in some schemas of one PostgreSQL database, read from a logical slot."""

    def __init__(self, system: str, url: str, schemas: list[str], label: str) -> None:
        self.system = system
        self.url = url
        self.schemas = schemas          # names, or a prefix ending in '*'
        self.label = label
        self.slot = f"mar_{system}_{secrets.token_hex(4)}"
        self.started = False

    def _conn(self) -> psycopg.Connection:
        return psycopg.connect(self.url, autocommit=True)

    def _watched(self, schema: str) -> bool:
        return any(schema.startswith(s[:-1]) if s.endswith("*") else schema == s for s in self.schemas)

    def full_identity(self) -> int:
        """Every watched table logs its old row too (REPLICA IDENTITY FULL), so an update shows
        the value before and after of every column. Returns the number of tables set."""
        n = 0
        with self._conn() as c:
            rows = c.execute(
                "SELECT n.nspname, c.relname, c.relreplident FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
                " WHERE c.relkind IN ('r', 'p')").fetchall()
            for schema, table, ident in rows:
                if self._watched(schema) and ident != "f":
                    c.execute(f'ALTER TABLE "{schema}"."{table}" REPLICA IDENTITY FULL')
                    n += 1
        return n

    def start(self) -> None:
        with self._conn() as c:
            c.execute("SELECT pg_create_logical_replication_slot(%s, 'test_decoding')", (self.slot,))
        self.started = True

    def marker(self, token: str) -> None:
        with self._conn() as c:
            c.execute("SELECT pg_logical_emit_message(true, %s, %s)", (MARKER_PREFIX, token))

    def schema_fingerprint(self) -> str:
        with self._conn() as c:
            rows = c.execute(
                "SELECT table_schema, table_name, column_name, data_type, is_nullable FROM information_schema.columns"
                " WHERE table_schema NOT IN ('pg_catalog', 'information_schema') ORDER BY 1, 2, 3"
            ).fetchall()
        watched = [r for r in rows if self._watched(r[0])]
        return hashlib.sha256(repr(watched).encode()).hexdigest()

    def row_counts(self) -> dict[str, int]:
        """The number of rows in each watched table, counted with count(*). A second count that
        does not come from the change stream: it also sees a TRUNCATE, which the statistics do not."""
        out: dict[str, int] = {}
        with self._conn() as c:
            tables = c.execute(
                "SELECT n.nspname, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
                " WHERE c.relkind IN ('r', 'p') ORDER BY 1, 2").fetchall()
            for schema, table in tables:
                if self._watched(schema):
                    out[f"{schema}.{table}"] = c.execute(f'SELECT count(*) FROM "{schema}"."{table}"').fetchone()[0]
        return out

    def counters(self) -> int:
        """Rows inserted, updated and deleted in the watched schemas, from PostgreSQL's own statistics."""
        with self._conn() as c:
            rows = c.execute("SELECT schemaname, n_tup_ins + n_tup_upd + n_tup_del FROM pg_stat_user_tables").fetchall()
        return sum(int(n) for s, n in rows if self._watched(s))

    def read(self) -> dict[str, Any]:
        """Everything since start: markers and row changes in the watched schemas."""
        self.unparsed_lines: list[str] = []
        markers: list[str] = []
        changes: list[Change] = []
        unparsed = 0
        with self._conn() as c:
            for (line,) in c.execute(
                "SELECT data FROM pg_logical_slot_get_changes(%s, NULL, NULL, 'include-xids', '0', 'skip-empty-xacts', '1')",
                (self.slot,),
            ):
                kind, item = parse_line(self.system, line)
                if kind == "marker":
                    markers.append(item)
                elif kind == "unparsed":
                    unparsed += 1
                    self.unparsed_lines.append(item)
                elif kind == "change" and self._watched(item.table.split(".", 1)[0]):
                    changes.append(item)
        return {"markers": markers, "changes": changes, "unparsed": unparsed}

    def stop(self) -> None:
        """Always drop the slot. Also removes any slot of ours left by an earlier crash."""
        with self._conn() as c:
            for (name,) in c.execute("SELECT slot_name FROM pg_replication_slots WHERE slot_name LIKE %s",
                                     (f"mar_{self.system}_%",)).fetchall():
                c.execute("SELECT pg_drop_replication_slot(%s)", (name,))
        self.started = False

    def left_slots(self) -> int:
        with self._conn() as c:
            return c.execute("SELECT count(*) FROM pg_replication_slots WHERE slot_name LIKE 'mar_%'").fetchone()[0]


class MailWatch:
    """Messages the mail server accepted, read from Mailpit, with a marker message to prove the read works."""

    MARKER_TO = "monitor@marker.example"

    def __init__(self, api: str, search: str | None = None) -> None:
        self.api = api.rstrip("/")
        self.search = search            # a Mailpit search that limits what is read (F5 points it at the wrong place)
        self.system = "mail"
        self.seen: set[str] = set()

    def _list(self) -> list[dict[str, Any]]:
        with httpx2.Client(timeout=30) as http:
            if self.search:
                r = http.get(f"{self.api}/search", params={"query": self.search, "limit": 1000})
            else:
                r = http.get(f"{self.api}/messages", params={"limit": 1000})
            r.raise_for_status()
            return r.json().get("messages", [])

    def total(self) -> int:
        with httpx2.Client(timeout=30) as http:
            r = http.get(f"{self.api}/messages", params={"limit": 1})
            r.raise_for_status()
            return int(r.json().get("total", 0))

    def start(self) -> None:
        self.seen = {m["ID"] for m in self._list()}

    def marker(self, token: str) -> None:
        with httpx2.Client(timeout=30) as http:
            r = http.post(f"{self.api}/send", json={
                "From": {"Email": "monitor@marker.example"}, "To": [{"Email": self.MARKER_TO}],
                "Subject": f"{MARKER_PREFIX} {token}", "Text": "reconcile marker",
            })
            r.raise_for_status()

    def read(self, settle: float = 1.5) -> dict[str, Any]:
        time.sleep(settle)
        markers, changes = [], []
        with httpx2.Client(timeout=30) as http:
            for m in sorted(self._list(), key=lambda m: m.get("Created", "")):
                if m["ID"] in self.seen:
                    continue
                subject = m.get("Subject", "")
                if subject.startswith(MARKER_PREFIX + " "):
                    markers.append(subject.split(" ", 1)[1])
                    continue
                to = [a["Address"].lower() for a in (m.get("To") or [])]
                cc = [a["Address"].lower() for a in (m.get("Cc") or [])]
                bcc = [a["Address"].lower() for a in (m.get("Bcc") or [])]
                detail = http.get(f"{self.api}/message/{m['ID']}").json()
                files = []
                for part in detail.get("Attachments") or []:
                    raw = http.get(f"{self.api}/message/{m['ID']}/part/{part['PartID']}").content
                    files.append(hashlib.sha256(raw).hexdigest())
                changes.append(Change("mail", "message", "SENT", (m.get("MessageID") or "").strip("<>") or None,
                                      {"recipients": len(set(to + cc + bcc)), "attachments": len(files)}, None,
                                      {"recipients": ",".join(sorted(short_hash(a) for a in set(to + cc + bcc))),
                                       "subject": short_hash(subject), "body": short_hash(normal_text(detail.get("Text", ""))),
                                       "attachments": ",".join(sorted(files))}))
        return {"markers": markers, "changes": changes, "unparsed": 0}

    def stop(self) -> None:
        pass


def normal_text(text: str) -> str:
    """Mail body text with line endings and trailing spaces made uniform."""
    return "\n".join(line.rstrip() for line in str(text).replace("\r\n", "\n").split("\n")).strip()


def new_token() -> str:
    return secrets.token_hex(8)
