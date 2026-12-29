"""`run` on a project of one's own: a server that cannot be read is an error, never a clean result."""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

import pytest

from mcp_access_review import cli, inventory
from mcp_access_review.inventory import WHY_NOT, diff_lock
from mcp_access_review.report import WHY_NOT_AR

SERVER = """
import sys
from mcp.server.mcpserver import MCPServer
server = MCPServer("notes")
@server.tool()
def read_note(name: str) -> str:
    "Reads a note"
    return name
server.run("stdio")
"""


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "server.py").write_text(SERVER)
    (tmp_path / "classification.toml").write_text('[notes]\n"read_*" = "read"\n')
    (tmp_path / "policy.toml").write_text("")
    (tmp_path / "mar.toml").write_text(textwrap.dedent(f"""
        [project]
        name = "mine"
        classification = "classification.toml"
        lock = "tools.lock.json"
        [[servers]]
        name = "notes"
        transport = "stdio"
        command = {json.dumps(sys.executable)}
        args = [{json.dumps(str(tmp_path / "server.py"))}]
    """))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def another(project: Path, command: str, args: list[str] | None = None) -> None:
    with (project / "mar.toml").open("a") as f:
        f.write(f'\n[[servers]]\nname = "mail"\ntransport = "stdio"\ncommand = "{command}"\nargs = {json.dumps(args or [])}\n')


def test_everything_read_and_reviewed(project: Path, capsys: pytest.CaptureFixture[str]):
    assert cli.main(["run", "--write-lock"]) == 0
    assert list(json.loads((project / "tools.lock.json").read_text())["notes"]) == ["read_note"]
    assert cli.main(["run"]) == 0
    assert "NOT READ" not in capsys.readouterr().out
    assert "Not read" not in (project / "results" / "review.en.html").read_text()


@pytest.mark.parametrize(("command", "args", "why"), [
    ("no-such-command-here", [], "not_found"),
    (sys.executable, ["-c", "pass"], "ended"),
])
def test_a_server_that_cannot_be_read_is_no_clean_result(project: Path, capsys: pytest.CaptureFixture[str], command: str, args: list[str], why: str):
    assert cli.main(["run", "--write-lock"]) == 0
    reviewed = (project / "tools.lock.json").read_text()
    another(project, command, args)
    assert cli.main(["run", "--write-lock"]) == 2
    told = capsys.readouterr()
    assert WHY_NOT[why] in told.out
    assert "not read: mail" in told.err
    assert "the lock file was not written" in told.err
    assert (project / "tools.lock.json").read_text() == reviewed  # what was approved before is not lost
    assert "Not read: mail. This report says nothing about them." in (project / "results" / "review.en.html").read_text()
    arabic = (project / "results" / "review.ar.html").read_text()
    assert WHY_NOT_AR[why] in arabic
    assert WHY_NOT[why] not in arabic
    assert cli.main(["inventory", "--out", str(project / "inventory.json")]) == 2


def test_a_server_that_never_answers_does_not_hold_up_the_review(project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(inventory, "ANSWER_WITHIN", 3)
    another(project, sys.executable, ["-c", "import time; time.sleep(600)"])
    assert cli.main(["run"]) == 2
    out = capsys.readouterr().out
    assert "no answer within" in out
    assert "read 1" in out  # the other one was read all the same


def test_a_server_that_lists_nothing_any_more_is_noticed():
    inv = {"tools": [], "servers": {"notes": {"tools": 0}, "mail": {"error": "gone"}}}
    assert diff_lock(inv, {"notes": {"read_note": "1"}, "mail": {"send": "2"}}) == {"new": [], "changed": [], "removed": ["notes.read_note"]}


def test_every_reason_has_its_arabic():
    assert set(WHY_NOT) == set(WHY_NOT_AR)


def test_a_lab_that_does_not_start_is_told_in_words(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]):
    docker = tmp_path / "docker"
    docker.write_text('#!/bin/sh\n[ "$1" = info ] && exit 0\necho "port is already allocated" >&2\nexit 1\n')
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.setenv("MAR_HOME", str(tmp_path / "home"))
    assert cli.main(["demo", "--out", str(tmp_path / "out")]) == 2
    told = capfd.readouterr().err
    assert "port is already allocated" in told
    assert "error: Docker could not build or start the lab" in told
    assert "Traceback" not in told
