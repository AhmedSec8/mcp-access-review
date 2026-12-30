"""`run` on a project of one's own: a server that cannot be read is an error, never a clean result."""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

import pytest

from mcp_access_review import cli, inventory
from mcp_access_review.inventory import WHY_NOT, diff_lock
from mcp_access_review.review_page import WHY_NOT_AR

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
    assert list(json.loads((project / "tools.lock.json").read_text())["servers"]["notes"]["tools"]) == ["read_note"]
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
    assert "the servers that were read count as reviewed" in told.out
    assert (project / "tools.lock.json").read_text() == reviewed  # nothing about the server nobody has seen
    assert "Not read: mail. This report says nothing about them." in (project / "results" / "review.en.html").read_text()
    arabic = (project / "results" / "review.ar.html").read_text()
    assert WHY_NOT_AR[why] in arabic
    assert WHY_NOT[why] not in arabic
    assert cli.main(["inventory", "--out", str(project / "inventory.json")]) == 2


def test_what_was_reviewed_of_a_server_is_kept_while_it_cannot_be_read(project: Path):
    with (project / "classification.toml").open("a") as f:
        f.write('\n[mail]\nread_note = "read"\n')
    another(project, sys.executable, [str(project / "server.py")])
    assert cli.main(["run", "--write-lock"]) == 0
    reviewed = json.loads((project / "tools.lock.json").read_text())
    assert set(reviewed["servers"]) == {"notes", "mail"}
    settings = (project / "mar.toml").read_text()
    (project / "mar.toml").write_text(settings.replace(f'name = "mail"\ntransport = "stdio"\ncommand = "{sys.executable}"',
                                                       'name = "mail"\ntransport = "stdio"\ncommand = "no-such-command-here"'))
    assert cli.main(["run", "--write-lock"]) == 2
    assert json.loads((project / "tools.lock.json").read_text()) == reviewed
    (project / "mar.toml").write_text(settings)
    assert cli.main(["run"]) == 0


def test_a_variable_that_is_not_set_stops_one_server_and_not_the_review(project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("MAIL_TOKEN", raising=False)
    another(project, sys.executable, [str(project / "server.py"), "${MAIL_TOKEN}"])
    assert cli.main(["run"]) == 2
    out = capsys.readouterr().out
    assert "NOT READ: it needs environment variables that are not set here: MAIL_TOKEN" in out
    assert "read 1" in out
    assert "متغيرات بيئة غير مضبوطة هنا: MAIL_TOKEN" in (project / "results" / "review.ar.html").read_text()
    monkeypatch.setenv("MAIL_TOKEN", "made-up")
    assert cli.main(["run"]) == 1  # read now, and to be reviewed


def test_a_server_that_never_answers_does_not_hold_up_the_review(project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(inventory, "ANSWER_WITHIN", 3)
    another(project, sys.executable, ["-c", "import time; time.sleep(600)"])
    assert cli.main(["run"]) == 2
    out = capsys.readouterr().out
    assert "no answer within" in out
    assert "read 1" in out  # the other one was read all the same


def test_a_server_that_lists_nothing_any_more_is_noticed():
    inv = {"tools": [], "servers": {"notes": {"tools": 0}, "mail": {"error": "gone"}}}
    diff = diff_lock(inv, {"notes": {"read_note": "1"}, "mail": {"send": "2"}})
    assert (diff["new"], diff["changed"], diff["removed"]) == ([], [], ["notes.read_note"])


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


@pytest.mark.parametrize(("answer", "why"), [
    ("SELF_SIGNED_CERT_IN_CHAIN", "certificate"),
    ("UNABLE_TO_GET_ISSUER_CERT_LOCALLY", "certificate"),
    ("UNABLE_TO_VERIFY_LEAF_SIGNATURE", "certificate"),
    ("CERT_HAS_EXPIRED", "certificate"),
    ("ENOTFOUND", "no_network"),
    ("ECONNREFUSED", "no_network"),
    ("TIMEOUT", "no_network"),
    ("", "no_network"),
    ("HTTP 200", "other"),
])
def test_why_the_automation_of_f1_could_not_download(answer: str, why: str):
    from mcp_access_review.reconcile.cases import AUTOMATION_FAILED, why_no_package
    from mcp_access_review.report import NOTE_AR

    assert why_no_package(answer) == why
    assert set(NOTE_AR) == set(AUTOMATION_FAILED.values())


def test_twenty_trusts_the_certificate_of_a_proxy_only_if_one_is_named(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from mcp_access_review.lab.paths import DEPLOY_DIR
    from mcp_access_review.lab.stack import compose_args

    monkeypatch.setenv("MAR_HOME", str(tmp_path))
    monkeypatch.delenv("EXTRA_CA_FILE", raising=False)
    assert "compose.proxy.yaml" not in " ".join(compose_args())
    assert "NODE_EXTRA_CA_CERTS" not in (DEPLOY_DIR / "compose.yaml").read_text()
    monkeypatch.setenv("EXTRA_CA_FILE", "/ca.crt")
    assert "compose.proxy.yaml" in " ".join(compose_args())
    assert "NODE_TLS_REJECT_UNAUTHORIZED" not in (DEPLOY_DIR / "compose.proxy.yaml").read_text()  # trust one more, never everybody


def test_an_old_lock_file_is_left_alone_while_a_server_is_not_read(project: Path, capsys: pytest.CaptureFixture[str]):
    """It holds only hashes, so there is nothing to carry over for the server that is missing."""
    old = json.dumps({"mail.read_note": "0" * 64})
    (project / "tools.lock.json").write_text(old)
    another(project, "no-such-command-here", [])
    assert cli.main(["run", "--write-lock"]) == 2
    assert "The lock file was not written: it is from before 0.2" in capsys.readouterr().err
    assert (project / "tools.lock.json").read_text() == old


def test_without_a_lock_file_the_missing_server_is_not_called_reviewed(project: Path, capsys: pytest.CaptureFixture[str]):
    another(project, "no-such-command-here", [])
    assert cli.main(["run", "--write-lock"]) == 2
    assert "The others are not in it." in capsys.readouterr().out
    assert list(json.loads((project / "tools.lock.json").read_text())["servers"]) == ["notes"]
