# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``-j/--job`` and ``-s/--session`` (_canary.cli.scope): parsing to a typed scope."""

import io
import json
import os
import subprocess
import sys

import pytest

from _canary.app.scope import JobScope
from _canary.app.scope import SessionScope
from _canary.cli.argparsing import Parser
from _canary.cli.scope import add_scope_arguments
from _canary.cli.scope import scope_from_namespace


def parser(positional: bool = True) -> Parser:
    p = Parser(prog="canary demo")
    add_scope_arguments(p, positional=positional)
    return p


def scope(*argv: str, positional: bool = True):
    return scope_from_namespace(parser(positional).parse_args(list(argv)), command="demo")


def test_no_scope_is_none():
    assert scope() is None


def test_jobs_are_repeatable_and_keep_their_order():
    assert scope("-j", "b", "--job", "a") == JobScope(("b", "a"))


def test_session_and_latest():
    assert scope("-s", "latest") == SessionScope("latest")
    assert scope("--session", "2026-12") == SessionScope("2026-12")


def test_job_and_session_are_mutually_exclusive(capsys):
    with pytest.raises(SystemExit) as exc:
        parser().parse_args(["-j", "a", "-s", "latest"])
    assert exc.value.code == 2
    assert "not allowed with argument" in capsys.readouterr().err


def test_dash_reads_job_ids_from_stdin_one_per_line(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("abc\n\n  def  \n"))
    assert scope("-j", "first", "-j", "-") == JobScope(("first", "abc", "def"))


def test_dash_with_nothing_on_stdin_is_an_error(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n"))
    with pytest.raises(ValueError, match="no job IDs on stdin"):
        scope("-j", "-")


def test_positional_job_is_dash_j_with_one_warning(caplog):
    caplog.set_level("WARNING")
    assert scope("a", "b", "-j", "c") == JobScope(("c", "a", "b"))
    (warning,) = [r for r in caplog.records if "deprecated" in r.getMessage()]
    assert "canary demo JOB is deprecated: use canary demo -j a -j b" in warning.getMessage()


def test_positional_job_with_a_session_is_an_error():
    with pytest.raises(ValueError, match="not with -s SESSION"):
        scope("a", "-s", "latest")


def test_without_positional_a_bare_job_is_rejected(capsys):
    with pytest.raises(SystemExit):
        parser(positional=False).parse_args(["a"])


def test_positional_is_hidden_from_the_help():
    text = parser().format_help()
    assert "-j, --job JOB" in text and "-s, --session SESSION" in text
    assert "scope_positional" not in text


def canary(cwd, *args):
    cmd = [sys.executable, "-m", "canary", *args]
    env = {**os.environ, "COLUMNS": "400"}  # tables keep a session's name on one line
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env)


PASS = 'if __name__ == "__main__":\n    print("ok")\n'
FAIL = 'import sys\nif __name__ == "__main__":\n    sys.exit(1)\n'


@pytest.fixture(scope="module")
def workspace(tmp_path_factory):
    """Two sessions: both jobs, then a rerun of the failure."""
    root = tmp_path_factory.mktemp("scope")
    (root / "good.pyt").write_text(PASS)
    (root / "bad.pyt").write_text(FAIL)
    assert canary(root, "run", "-w", ".").returncode != 0
    assert canary(root, "run", "--only", "failed", ".").returncode != 0
    return root


def test_location_selectors(workspace):
    (job,) = json.loads(canary(workspace, "location", "-j", "good", "--json").stdout)
    workdir = job["path"]
    assert canary(workspace, "location", "-j", "good", "--workdir").stdout.strip() == workdir
    log = canary(workspace, "location", "-j", "good", "--log").stdout.strip()
    assert log.endswith("canary-out.txt") and log.startswith(str(workspace))
    assert canary(workspace, "location", "-j", "good", "--input").stdout.strip() == str(
        workspace / "good.pyt"
    )
    assert canary(workspace, "location", "-j", "good", "--source").stdout.strip() == str(workspace)
    both = canary(workspace, "location", "-j", "good", "-j", "bad").stdout.split()
    assert len(both) == 2 and both[0] == workdir


def test_location_selectors_are_exclusive(workspace):
    run = canary(workspace, "location", "-j", "good", "--log", "--input")
    assert run.returncode == 2 and "not allowed with argument" in run.stderr


def test_location_session_prints_its_directory(workspace):
    sessions = [s["name"] for s in json.loads(canary(workspace, "query", "sessions").stdout)]
    path = canary(workspace, "location", "-s", "latest").stdout.strip()
    assert path.endswith(sessions[-1])
    (item,) = json.loads(canary(workspace, "location", "-s", sessions[0], "--json").stdout)
    assert item["session"] == sessions[0] and item["path"].endswith(sessions[0])
    run = canary(workspace, "location", "-s", "latest", "--log")
    assert run.returncode == 2 and "not applicable" in run.stderr


def test_location_old_dash_s_names_what_to_use_instead(workspace):
    run = canary(workspace, "location", "-s", "good")
    assert run.returncode == 1
    assert "canary location -j good --source" in run.stderr


@pytest.mark.parametrize(
    "flag, replacement", [("-i", "--input"), ("-l", "--log"), ("-x", "--workdir")]
)
def test_location_removed_short_selectors(workspace, flag, replacement):
    run = canary(workspace, "location", flag, "-j", "good")
    assert run.returncode == 2
    assert f"{flag} was removed: use canary location -j ID {replacement}" in run.stderr


def test_location_needs_a_scope_and_keeps_the_positional(workspace):
    run = canary(workspace, "location")
    assert run.returncode == 2 and "-j JOB or a session with -s SESSION" in run.stderr
    run = canary(workspace, "location", "good")
    assert run.returncode == 0 and "use canary location -j good" in run.stderr
    assert run.stdout == canary(workspace, "location", "-j", "good").stdout


def test_status_session_and_jobs(workspace):
    first = json.loads(canary(workspace, "query", "sessions").stdout)[0]["name"]
    rows = json.loads(canary(workspace, "status", "-s", first, "--json", "-rA").stdout)
    assert sorted(row["name"] for row in rows) == ["bad", "good"]
    rows = json.loads(canary(workspace, "status", "-s", "latest", "--json", "-rA").stdout)
    assert [row["name"] for row in rows] == ["bad"]  # the rerun ran only the failure
    history = canary(workspace, "status", "-j", "bad")
    assert history.returncode == 0 and history.stdout.count(first) == 1
    legacy = canary(workspace, "status", "bad")
    assert "use canary status -j bad" in legacy.stderr and legacy.stdout == history.stdout
