# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary annotate``: notes on a job, a session, an epic and the run of a job."""

import getpass

import pytest

import canary
from _canary.core.note import parse_object
from _canary.testing import CanaryCommand
from _canary.workspace.workspace import Workspace

JOB = """\
import os
import subprocess
import sys

def annotate(*args, **kwargs):
    return subprocess.run([sys.executable, "-m", "canary", "annotate", *args],
                          capture_output=True, text=True, check=True, **kwargs).stdout

if __name__ == "__main__":
    os.makedirs("scratch")
    os.chdir("scratch")
    annotate("refined the mesh, see e-1 and job:2")
    annotate("-", input="two\\nlines")
    annotate("job:" + os.environ["CANARY_JOB_ID"], "on the job")
    listed = annotate()
    assert "refined the mesh" in listed and "two\\nlines" in listed, listed
    assert "on the job" not in listed, listed
    blank = subprocess.run([sys.executable, "-m", "canary", "annotate", ""],
                           capture_output=True, text=True)
    assert blank.returncode == 1 and "needs text" in blank.stderr, blank.stderr
"""


def canary_cmd(*args, returns=0, **kwargs):
    cp = CanaryCommand(args[0])(*args[1:], check=False, capture_output=True, text=True, **kwargs)
    assert cp.returncode == returns, cp.stdout + cp.stderr
    return cp


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    for name in ("CANARY_JOURNAL", "CANARY_JOB_ID"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "case.pyt").write_text(JOB)
    monkeypatch.chdir(tmp_path)
    canary_cmd("run", ".")
    with canary.config.override():
        yield Workspace.load(tmp_path)


@pytest.fixture
def names(workspace):
    """The full ID of the workspace's job, its session and an epic."""
    (session,) = (p.name for p in workspace.sessions_dir.iterdir() if p.is_dir())
    epic = canary_cmd("epic", "create", "study").stdout.strip()
    return workspace.find_jobspec("case").id, session, epic


def test_notes_from_inside_a_job_are_on_its_run(workspace, names):
    job, session, _ = names
    first, second, third = workspace.db.notes("job", job)
    attempt = workspace.db.run_attempt(job, session)
    for note in (first, second):
        assert (note["on_id"], note["session"], note["attempt"]) == (job, session, attempt)
        assert note["author"] == getpass.getuser()
    assert first["text"] == "refined the mesh, see e-1 and job:2"
    assert second["text"] == "two\nlines"
    assert (third["text"], third["session"], third["attempt"]) == ("on the job", None, None)
    assert "no problem" in canary_cmd("verify").stdout


def test_a_note_on_each_object_by_a_prefix_of_its_id(workspace, names):
    job, session, epic = names
    objects = [f"job:{job[:9]}", session[:-3], f"session:{session[:7]}", epic[:7], f"epic:{epic}"]
    for i, object in enumerate(objects):
        canary_cmd("annotate", object, f"note {i}", "--author", "me")
        last = canary_cmd("annotate", object).stdout.splitlines()[-1]
        assert last.endswith(f"  me  note {i}")
    assert [note["text"] for note in workspace.db.notes("session", session)] == ["note 1", "note 2"]
    workspace.db.reindex()
    assert [note["text"] for note in workspace.db.notes("epic", epic)] == ["note 3", "note 4"]


def test_the_text_on_stdin_is_stored_as_written(workspace, names):
    epic = names[-1]
    canary_cmd("annotate", epic, "-", input="  a [bold]b[/bold]\n\nc\n")
    (note,) = workspace.db.notes("epic", epic)
    assert note["text"] == "  a [bold]b[/bold]\n\nc\n"
    assert "  a [bold]b[/bold]\n\nc\n" in canary_cmd("annotate", epic).stdout


def test_what_annotate_refuses(workspace, names):
    job, _, epic = names
    for args, error in [
        ((), "must run inside a canary job"),
        ((job,), "job:ID"),
        (("hello", "--author", "me"), "names no job"),
        (("case", "text"), "names no job (job:ID), session (YYYY-MM-DDTHH-MM-SS.ffffff) or epic"),
        (("tag:x", "text"), "names no job"),
        (("job:case", "text"), "no such job"),
        (("e-00000000", "text"), "no such epic"),  # longer than an ID
        (("2020-01", "text"), "no matching session"),
        ((epic, " "), "needs text"),
        ((epic, "text", "--author", "canary"), "'canary'"),
        ((epic, "--author", "me"), "needs a TEXT"),
    ]:
        assert error in canary_cmd("annotate", *args, returns=1).stderr, args
    assert workspace.db.notes("epic", epic) == []


def test_the_user_canary_must_name_an_author(workspace, names, monkeypatch):
    monkeypatch.setenv("LOGNAME", "canary")
    assert "name another" in canary_cmd("annotate", names[-1], "text", returns=1).stderr
    canary_cmd("annotate", names[-1], "text", "--author", "me")


def test_the_options_that_went_are_errors():
    for option in ("-r", "-m", "-j", "-s", "-e"):
        canary_cmd("annotate", option, "x", returns=5)
    canary_cmd("epic", "annotate", "e-1", "x", returns=5)


@pytest.mark.parametrize(
    "token,parsed",
    [
        ("e-5ec", ("epic", "e-5ec")),
        ("epic:e-5ec", ("epic", "e-5ec")),
        ("job:5ec", ("job", "5ec")),
        ("2026-12-26T08-55-02.123456", ("session", "2026-12-26T08-55-02.123456")),
        ("session:2026-12-26T08-55", ("session", "2026-12-26T08-55")),
        ("session:20", ("session", "20")),
        ("2026-", ("session", "2026-")),
        ("2026", None),
        ("2026-12-26 was a good day", None),
        ("2026-12-26T08-55-02.1234567", None),
        ("session:", None),
        ("session:LATEST", None),
        ("e-", None),
        ("e-xyz", None),
        ("epic:5ec", None),
        ("job:", None),
        ("job:5ec diverged", None),
        ("tag:x", None),
        ("5ec2e08", None),
        ("", None),
    ],
)
def test_the_forms_of_an_object(token, parsed):
    assert parse_object(token) == parsed
