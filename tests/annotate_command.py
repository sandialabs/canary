# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary annotate``: notes on a job, a session, an epic and the run of a job."""

import getpass
import subprocess
import sys
import time
from pathlib import Path

import pytest

import canary
from _canary.core.note import parse_object
from _canary.core.note import record_text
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
    assert blank.returncode == 5 and "needs text" in blank.stderr, blank.stderr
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
    objects = [
        f"job:{job[:9]}",
        job[:7],
        "case",
        "job:case",
        session[:-3],
        f"session:{session[:7]}",
        epic[:7],
        f"epic:{epic}",
    ]
    for i, object in enumerate(objects):
        canary_cmd("annotate", object, f"note {i}", "--author", "me")
        last = canary_cmd("annotate", object).stdout.splitlines()[-1]
        assert last.endswith(f"note {i}") and "  me  " in last
    texts = [f"note {i}" for i in range(len(objects))]
    assert [note["text"] for note in workspace.db.notes("job", job)][-4:] == texts[:4]
    assert [note["text"] for note in workspace.db.notes("session", session)] == texts[4:6]
    workspace.db.reindex()
    assert [note["text"] for note in workspace.db.notes("epic", epic)] == texts[6:]


def test_adding_a_note_prints_how_to_cite_it(workspace, names):
    job, session, epic = names
    for on, on_id, owner in [
        ("job", job, job[:7]),
        ("session", session, session),
        ("epic", epic, epic),
    ]:
        printed = canary_cmd("annotate", owner, "cite me").stdout.strip()
        note = workspace.db.notes(on, on_id)[-1]
        assert printed == f"{owner}#{note['id'][:7]}"
    cited = canary_cmd("annotate", job[:7], f"see {printed}").stdout.strip()
    assert f"job {cited}" in canary_cmd("annotate", epic).stdout.split("Mentioned in")[-1]


def test_the_text_on_stdin_is_stored_as_written(workspace, names):
    epic = names[-1]
    canary_cmd("annotate", epic, "-", input="  a [bold]b[/bold]\n\nc\n")
    (note,) = workspace.db.notes("epic", epic)
    assert note["text"] == "  a [bold]b[/bold]\n\nc\n"
    assert "  a [bold]b[/bold]\n\nc\n" in canary_cmd("annotate", epic).stdout


def test_what_annotate_refuses(workspace, names):
    job, _, epic = names
    for args, returns, error in [
        ((), 5, "must run inside a canary job"),
        (("hello", "--author", "me"), 3, "no such job"),
        (("tag:x", "text"), 3, "no such job"),
        (("job:nope", "text"), 3, "no such job"),
        (("e-00000000", "text"), 3, "no such epic"),  # longer than an ID
        (("2020-01", "text"), 3, "no matching session"),
        ((epic, " "), 5, "needs text"),
        ((epic, "text", "--author", "canary"), 5, "'canary'"),
        ((epic, "--author", "me"), 5, "needs a TEXT"),
    ]:
        assert error in canary_cmd("annotate", *args, returns=returns).stderr, args
    assert workspace.db.notes("epic", epic) == []


def test_the_user_canary_must_name_an_author(workspace, names, monkeypatch):
    monkeypatch.setenv("LOGNAME", "canary")
    assert "name another" in canary_cmd("annotate", names[-1], "text", returns=5).stderr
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
        ("session:LATEST", ("session", "LATEST")),
        ("LATEST", ("session", "LATEST")),
        ("job:LATEST", ("job", "LATEST")),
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


HOOK = """\
import canary


@canary.hookimpl
def canary_runtest_finish(case):
    case.add_note(f"checked in {case.workspace.session}")
    case.add_note("by the hook", author="post")
    case.add_measurement("checked", True, replace=True)
"""


def test_a_finish_hook_adds_notes_and_measurements(tmp_path, monkeypatch):
    for name in ("CANARY_JOURNAL", "CANARY_JOB_ID"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "plain.pyt").write_text("")
    (tmp_path / "canaryconf.py").write_text(HOOK)
    monkeypatch.chdir(tmp_path)
    canary_cmd("run", ".")
    with canary.config.override():
        workspace = Workspace.load(tmp_path)
        job = workspace.find_jobspec("plain").id
        (session,) = (p.name for p in workspace.sessions_dir.iterdir() if p.is_dir())
        notes = workspace.db.notes("job", job)
        assert [(n["author"], n["text"], n["session"]) for n in notes] == [
            (getpass.getuser(), f"checked in {session}", session),
            ("post", "by the hook", session),
        ]
        assert workspace.db.get_results([job])[job]["measurements"].data["checked"] is True
    canary_cmd("runhook", "canary_runtest_finish")
    with canary.config.override():
        assert len(Workspace.load(tmp_path).db.notes("job", job)) == 4
    assert "no problem" in canary_cmd("verify").stdout


def test_a_note_goes_on_the_run_in_a_session(tmp_path, monkeypatch):
    """The story of a job, told by notes on its runs: one on an earlier run, one on the latest."""
    for name in ("CANARY_JOURNAL", "CANARY_JOB_ID"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "plain.pyt").write_text("")
    monkeypatch.chdir(tmp_path)
    canary_cmd("add", ".")
    with canary.config.override():
        job = Workspace.load(tmp_path).find_jobspec("plain").id
    canary_cmd("annotate", "plain", "before any run")
    canary_cmd("run", ".")
    canary_cmd("run", "--only", "all", ".")
    with canary.config.override():
        sessions = Workspace.load(tmp_path).sessions_dir.iterdir()
        first, last = sorted(p.name for p in sessions if p.is_dir())
    canary_cmd("annotate", f"plain@{first}", "did not work", "--author", "ann")
    canary_cmd("annotate", job[:7], "works now")
    with canary.config.override():
        notes = Workspace.load(tmp_path).db.notes("job", job)
    assert [(n["text"], n["session"], n["author"]) for n in notes] == [
        ("before any run", None, getpass.getuser()),
        ("did not work", first, "ann"),
        ("works now", last, getpass.getuser()),
    ]
    listed = canary_cmd("annotate", f"plain@{first}").stdout
    assert "did not work" in listed and "works now" not in listed and "before any run" not in listed
    cp = canary_cmd("annotate", f"job:{job}@1999", "x", returns=3)
    assert "no matching session" in cp.stderr
    epic = canary_cmd("epic", "create", "q").stdout.strip()
    assert "is not a job" in canary_cmd("annotate", f"{epic}@{last}", "x", returns=5).stderr
    assert "no problem" in canary_cmd("verify").stdout


#: Runs until the file ``go`` exists, and says that it has started.
GATED = """\
import pathlib, time

if __name__ == "__main__":
    top = pathlib.Path(r"{top}")
    (top / "started").touch()
    while not (top / "go").exists():
        time.sleep(0.05)
"""


def test_a_note_from_outside_is_never_on_an_unfinished_run(tmp_path, monkeypatch):
    for name in ("CANARY_JOURNAL", "CANARY_JOB_ID"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "gated.pyt").write_text(GATED.format(top=tmp_path))
    (tmp_path / "go").touch()
    monkeypatch.chdir(tmp_path)
    canary_cmd("run", ".")
    (tmp_path / "go").unlink()
    (tmp_path / "started").unlink()
    run = subprocess.Popen(
        [sys.executable, "-m", "canary", "run", "--only", "all", "."],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 60
        while not (tmp_path / "started").exists():
            assert run.poll() is None and time.monotonic() < deadline
            time.sleep(0.05)
        first, running = sorted(p.name for p in Path(".canary/sessions").iterdir() if p.is_dir())
        cp = canary_cmd("annotate", f"gated@{running}", "too early", returns=3)
        assert f"no finished run in session {running}" in cp.stderr
        canary_cmd("annotate", "gated", "on the finished run")
    finally:
        (tmp_path / "go").touch()
        run.wait(timeout=60)
    with canary.config.override():
        workspace = Workspace.load(tmp_path)
        notes = workspace.db.notes("job", workspace.find_jobspec("gated").id)
    assert [(n["text"], n["session"]) for n in notes] == [("on the finished run", first)]


def test_latest_is_the_latest_session_not_the_jobs_latest_run(tmp_path, monkeypatch):
    for name in ("CANARY_JOURNAL", "CANARY_JOB_ID"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "one.pyt").write_text("")
    (tmp_path / "two.pyt").write_text("")
    monkeypatch.chdir(tmp_path)
    canary_cmd("add", ".")
    canary_cmd("annotate", "one@LATEST", "x", returns=3)  # no session yet
    canary_cmd("run", ".")
    canary_cmd("run", "--only", "all", "one.pyt")
    canary_cmd("annotate", "one@LATEST", "x")
    assert "no finished run" in canary_cmd("annotate", "two@LATEST", "x", returns=3).stderr
    measure = ("measurement", "two@LATEST")
    assert "no run in session" in canary_cmd(*measure, '{"x": 1}', returns=3).stderr
    assert "no run in session" in canary_cmd(*measure, returns=3).stderr


def test_add_record_is_a_note_with_the_records_json(caplog):
    text = record_text("software", {"path": Path("/opt/x"), "sizes": (1, 2)})
    assert text == 'software: {"path": "/opt/x", "sizes": [1, 2]}'
    assert "add_record is deprecated and will be removed in January 2028" in caplog.text


def test_canary_author_names_the_default_author(workspace, names, monkeypatch):
    job, _, epic = names
    monkeypatch.setenv("CANARY_AUTHOR", "scientist")
    canary_cmd("annotate", job, "set by CANARY_AUTHOR")
    canary_cmd("annotate", epic, "on the epic", "--author", "someone")
    assert workspace.db.notes("job", job)[-1]["author"] == "scientist"
    assert [n["author"] for n in workspace.db.notes("epic", epic)][-1] == "someone"
    monkeypatch.setenv("CANARY_AUTHOR", "  ")
    canary_cmd("annotate", job, "login name")
    assert workspace.db.notes("job", job)[-1]["author"] == getpass.getuser()
