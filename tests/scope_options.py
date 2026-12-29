# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``JOB``, ``JOB@SESSION`` and ``SESSION`` (_canary.cli.scope): parsing to a typed scope."""

import io
import json
import os
import subprocess
import sys

import pytest

from _canary.app.scope import JobScope
from _canary.app.scope import SessionScope
from _canary.cli.scope import scope_from_objects
from _canary.stop import StopExecution


def scope(*objects: str):
    return scope_from_objects(list(objects), "demo")


def test_no_scope_is_none():
    assert scope() is None


def test_jobs_keep_their_order():
    assert scope("b", "a") == JobScope(("b", "a"))


def test_session_and_latest():
    assert scope("latest") == SessionScope("latest")
    assert scope("2026-12") == SessionScope("2026-12")


def test_forms_that_say_what_they_name():
    assert scope("job:2026-12", "job:e-1") == JobScope(("2026-12", "e-1"))
    assert scope("session:2026") == SessionScope("2026")
    assert scope("2026") == JobScope(("2026",))  # the start of an ID


@pytest.mark.parametrize(
    "objects, message",
    [
        (("a", "LATEST"), "name jobs or one session"),
        (("LATEST", "2026-12"), "name jobs or one session"),
        (("a@LATEST", "a@2026-12"), "in one session at a time"),
        (("a", "b@LATEST"), "in one session at a time"),
        (("e-5ec",), "canary epic jobs e-5ec"),
        (("LATEST@2026-12",), "LATEST is not a job"),
    ],
)
def test_objects_that_do_not_go_together(workspace, monkeypatch, objects, message):
    monkeypatch.chdir(workspace)
    with pytest.raises(StopExecution, match=message) as e:
        scope(*objects)
    assert e.value.exit_code == 5


def test_a_job_at_a_session_is_its_run_there(workspace, monkeypatch):
    monkeypatch.chdir(workspace)
    assert scope("a@latest") == JobScope(("a",), "latest")
    assert scope("a@2026-12", "job:b@2026-12") == JobScope(("a", "b"), "2026-12")
    assert scope("a@b") == JobScope(("a@b",))


def test_a_name_with_an_at_sign_is_a_name(tmp_path):
    """x=p@2026-1 has the form of JOB@SESSION, but a job has that name."""
    (tmp_path / "at.pyt").write_text(
        'import canary_pyt\ncanary_pyt.directives.parameterize("x", ["p@2026-1"])\n' + PASS
    )
    assert canary(tmp_path, "run", "-w", ".").returncode == 0
    for name in ("at.x=p@2026-1", "job:at.x=p@2026-1", "at.x=p@2026-1@LATEST"):
        run = canary(tmp_path, "query", name, "status.outcome")
        assert run.returncode == 0 and json.loads(run.stdout) == "SUCCESS", run.stderr


def test_dash_reads_job_ids_from_stdin_one_per_line(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("abc\n\n  def  \n"))
    assert scope("first", "-") == JobScope(("first", "abc", "def"))


def test_dash_with_nothing_on_stdin_is_an_error(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n"))
    with pytest.raises(StopExecution, match="no job IDs on stdin"):
        scope("-")


def canary(cwd, *args, input=None):
    cmd = [sys.executable, "-m", "canary", *args]
    env = {**os.environ, "COLUMNS": "400"}  # tables keep a session's name on one line
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env, input=input)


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


def session_names(cwd) -> list[str]:
    """The sessions the operations of ``canary log --json`` ran, oldest first."""
    operations = json.loads(canary(cwd, "log", "--json").stdout)
    names = [session["name"] for op in operations for session in op["sessions"]]
    return list(dict.fromkeys(names))


def test_location_selectors(workspace):
    (job,) = json.loads(canary(workspace, "location", "good", "--json").stdout)
    workdir = job["path"]
    assert canary(workspace, "location", "good", "--workdir").stdout.strip() == workdir
    log = canary(workspace, "location", "good", "--log").stdout.strip()
    assert log.endswith("canary-out.txt") and log.startswith(str(workspace))
    assert canary(workspace, "location", "good", "--input").stdout.strip() == str(
        workspace / "good.pyt"
    )
    assert canary(workspace, "location", "good", "--source").stdout.strip() == str(workspace)
    both = canary(workspace, "location", "good", "bad").stdout.split()
    assert len(both) == 2 and both[0] == workdir


def test_location_selectors_are_exclusive(workspace):
    run = canary(workspace, "location", "good", "--log", "--input")
    assert run.returncode == 5 and "not allowed with argument" in run.stderr


def test_location_session_prints_its_directory(workspace):
    sessions = session_names(workspace)
    path = canary(workspace, "location", "latest").stdout.strip()
    assert path.endswith(sessions[-1])
    (item,) = json.loads(canary(workspace, "location", sessions[0], "--json").stdout)
    assert item["session"] == sessions[0] and item["path"].endswith(sessions[0])
    run = canary(workspace, "location", "latest", "--log")
    assert run.returncode == 5 and "not applicable" in run.stderr


@pytest.mark.parametrize(
    "flag, replacement",
    [("-i", "--input"), ("-l", "--log"), ("-s", "--source"), ("-x", "--workdir")],
)
def test_location_removed_short_selectors(workspace, flag, replacement):
    run = canary(workspace, "location", flag, "good")
    assert run.returncode == 5
    assert f"{flag} was removed: use canary location JOB {replacement}" in run.stderr


def test_location_needs_an_object(workspace):
    run = canary(workspace, "location")
    assert run.returncode == 5 and "name a job or a session" in run.stderr


def test_status_session_and_jobs(workspace):
    first = session_names(workspace)[0]
    rows = json.loads(canary(workspace, "status", first, "--json", "--outcome", "all").stdout)
    assert sorted(row["name"] for row in rows) == ["bad", "good"]
    rows = json.loads(canary(workspace, "status", "latest", "--json", "--outcome", "all").stdout)
    assert [row["name"] for row in rows] == ["bad"]  # the rerun ran only the failure
    second = session_names(workspace)[1]
    rows = json.loads(canary(workspace, "status", "bad", "--json").stdout)
    assert [(row["name"], row["session"]) for row in rows] == [("bad", second)]  # the latest


# canary query


def query(cwd, *args, **kwargs):
    return canary(cwd, "query", *args, **kwargs)


def test_query_a_job_prints_its_value(workspace):
    run = query(workspace, "good", "status.outcome")
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == "SUCCESS"


def test_query_several_jobs_is_keyed_by_each_as_named(workspace):
    run = query(workspace, "-", "status.outcome", "--terse", input="good\nbad\n")
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {"good": "SUCCESS", "bad": "FAILED"}


def test_run_job_ids_from_stdin(workspace):
    run = canary(workspace, "run", "--dry-run", "-", input="good\nbad\n")
    assert sorted(line.split()[1] for line in run.stdout.splitlines()) == ["bad", "good"]
    empty = canary(workspace, "run", "-", input="")
    assert empty.returncode == 5 and "no job IDs on stdin" in empty.stderr


def test_query_job_ids_from_stdin(workspace):
    rows = json.loads(canary(workspace, "status", "--json", "--outcome", "all").stdout)
    ids = {row["name"]: row["id"] for row in rows}
    run = query(workspace, "-", "status.outcome", input=f"{ids['good']}\n{ids['bad']}\n")
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {ids["good"]: "SUCCESS", ids["bad"]: "FAILED"}


def test_query_a_missing_job_is_named_and_the_others_are_printed(workspace):
    run = query(workspace, "-", "status.outcome", input="good\nnonesuch\n")
    assert run.returncode == 3
    assert "nonesuch" in run.stderr
    # keyed by job whenever more than one was named, so the value says whose it is
    assert json.loads(run.stdout) == {"good": "SUCCESS"}
    run = query(workspace, "nonesuch")
    assert run.returncode == 3 and "nonesuch" in run.stderr and run.stdout == ""


def test_query_a_session(workspace):
    first, second = session_names(workspace)
    run = query(workspace, "latest", "name")
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == second
    assert json.loads(query(workspace, first, "name").stdout) == first


def test_query_needs_a_scope(workspace):
    run = query(workspace)
    assert run.returncode == 5 and "name a job or a session" in run.stderr


@pytest.mark.parametrize(
    "argv, message",
    [
        (["good", "--history"], "--history"),
        (["good", "--blockers"], "--blockers"),
        (["latest", "--missing-inputs"], "--missing-inputs"),
        (["good", "--cache"], "--cache"),
    ],
)
def test_query_misused_options_are_usage_errors(workspace, argv, message):
    run = query(workspace, *argv)
    assert run.returncode == 5 and message in run.stderr, run.stderr


def test_info_lists_every_run_of_a_job(workspace):
    first, second = session_names(workspace)
    info = json.loads(canary(workspace, "info", "bad", "--json").stdout)
    assert [run["session"] for run in info["runs"]] == [first, second]  # bad ran in both
    info = json.loads(canary(workspace, "info", "good", "--json").stdout)
    assert [run["session"] for run in info["runs"]] == [first]
    both = json.loads(canary(workspace, "info", "good", "bad", "--json").stdout)
    assert sorted(both) == ["bad", "good"]
    info = json.loads(canary(workspace, "info", first, "--json").stdout)
    assert sorted(job["name"] for job in info["jobs"]) == ["bad", "good"]
    assert info["outcomes"] == {"FAILED": 1, "SUCCESS": 1}


def test_query_has_no_job_subcommand_any_more(workspace):
    for old in (["job", "good"], ["session", "latest"], ["jobs"], ["failures"], ["db", "schema"]):
        run = query(workspace, *old)
        assert run.returncode == 3, old  # no job has that name
        assert run.stdout == ""
    run = query(workspace, "-c", "overview")
    assert run.returncode == 5


def test_status_group_json_has_the_failed_job(workspace):
    run = canary(workspace, "status", "--group", "--json")
    assert run.returncode == 0, run.stderr
    groups = json.loads(run.stdout)
    assert "bad" in [job["name"] for group in groups for job in group["jobs"]]
    assert "good" not in [job["name"] for group in groups for job in group["jobs"]]


# JOB@SESSION: the job's run in that session


def test_job_and_session_name_the_jobs_run_there(workspace):
    first, second = session_names(workspace)
    # bad ran in both sessions, good only in the first
    for args in (("location",), ("location", "--log")):
        path = canary(workspace, *args, f"bad@{first}").stdout.strip()
        assert f"/{first}/" in path, path
    stamps = {
        s: json.loads(canary(workspace, "query", f"bad@{s}", "timekeeper.submitted").stdout)
        for s in (first, second)
    }
    assert stamps[first] != stamps[second]
    latest = json.loads(canary(workspace, "query", "bad", "timekeeper.submitted").stdout)
    assert latest == stamps[second]
    run = canary(workspace, "log", f"bad@{first}")
    assert run.returncode == 0, run.stderr
    status = canary(workspace, "status", f"bad@{first}", "--json")
    assert [row["session"] for row in json.loads(status.stdout)] == [first]
    info = canary(workspace, "info", f"bad@{first}", "--json")
    assert [run["session"] for run in json.loads(info.stdout)["runs"]] == [first]


@pytest.mark.parametrize(
    "objects, n",
    [(("g??d",), 1), (("bad", "good"), 2), (("-",), 1), (("LATEST",), 1), (("bad@LATEST",), 1)],
)
def test_runhook_takes_jobs_patterns_and_sessions(workspace, objects, n):
    run = canary(workspace, "runhook", "canary_runtest_finish", *objects, input="good\n")
    assert run.returncode == 0 and f"for {n} job(s)" in run.stderr, run.stderr


def test_runhook_session_finish_takes_a_session(workspace):
    run = canary(workspace, "runhook", "canary_session_finish", "session:LATEST")
    assert run.returncode == 0, run.stderr


def test_a_job_that_did_not_run_in_the_session_is_an_error(workspace):
    for command in ("query", "location", "log", "info"):
        run = canary(workspace, command, "good@latest")
        assert run.returncode == 3, (command, run.stderr)
        assert "in session" in run.stderr, (command, run.stderr)


def test_info_with_a_tag_and_a_scope_is_a_usage_error(workspace):
    run = canary(workspace, "info", "-t", "x", "latest")
    assert run.returncode == 5 and "-t TAG" in run.stderr


# a name names one job; a pattern names many


def test_a_pattern_names_every_job_it_matches(workspace):
    rows = json.loads(canary(workspace, "status", "--json", "--outcome", "all").stdout)
    ids = {row["name"]: row["id"] for row in rows}
    run = canary(workspace, "query", "*", "status.outcome", "--terse")
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {ids["bad"]: "FAILED", ids["good"]: "SUCCESS"}
    # "b?d", not "b*": a pattern matches IDs too, and "b*" the ID of "good" one time in 16
    run = canary(workspace, "status", "b?d", "--json")
    assert [row["name"] for row in json.loads(run.stdout)] == ["bad"]
    run = canary(workspace, "status", ids["good"][:3] + "*", "--json")
    assert "good" in [row["name"] for row in json.loads(run.stdout)]


@pytest.mark.parametrize("command", ["status", "log", "query", "info", "location"])
def test_a_pattern_that_matches_nothing_is_an_error(workspace, command):
    run = canary(workspace, command, "nonesuch*")
    assert run.returncode == 3 and "no job matches 'nonesuch*'" in run.stderr, run.stderr


def test_a_name_two_jobs_share_names_neither(tmp_path):
    for d in ("one", "two"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "same.pyt").write_text(PASS)
    assert canary(tmp_path, "run", "-w", ".").returncode == 0
    for command in ("status", "log", "query", "info", "location"):
        run = canary(tmp_path, command, "same")
        assert run.returncode == 3, (command, run.stderr)
        assert "ambiguous, names 2 jobs" in run.stderr, (command, run.stderr)
    run = canary(tmp_path, "query", "same*", "status.outcome")
    assert run.returncode == 0 and sorted(json.loads(run.stdout).values()) == ["SUCCESS"] * 2


def test_a_name_comes_before_an_id_prefix(tmp_path):
    """NAME is the job of that name even when another job's ID begins with NAME."""
    (tmp_path / "other.pyt").write_text(PASS)
    assert canary(tmp_path, "run", "-w", ".").returncode == 0
    rows = json.loads(canary(tmp_path, "status", "--json", "--outcome", "all").stdout)
    (other,) = [row["id"] for row in rows]
    name = other[:2]  # a name that is also the start of other's ID
    (tmp_path / f"{name}.pyt").write_text(PASS)
    assert canary(tmp_path, "run", ".").returncode == 0
    for command in ("query", "info"):
        run = canary(tmp_path, command, name, "--json" if command == "info" else "spec.family")
        assert run.returncode == 0, run.stderr
        value = json.loads(run.stdout)
        assert (value["name"] if command == "info" else value) == name


def test_a_name_comes_before_an_id_prefix_before_the_job_has_run(tmp_path):
    """A job that was added but has not run is still found by its name, not by an ID
    prefix that another job's ID starts with; ``canary run NAME`` likewise."""
    (tmp_path / "other.pyt").write_text(PASS)
    assert canary(tmp_path, "run", "-w", ".").returncode == 0
    rows = json.loads(canary(tmp_path, "status", "--json", "--outcome", "all").stdout)
    (other,) = [row["id"] for row in rows]
    name = other[:2]
    (tmp_path / f"{name}.pyt").write_text(PASS)
    assert canary(tmp_path, "add", f"{name}.pyt").returncode == 0
    run = canary(tmp_path, "info", name, "--json")
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout)["name"] == name
    for _ in range(2):  # before and after the named job runs
        run = canary(tmp_path, "run", "--dry-run", name)
        assert run.returncode == 0, run.stderr
        assert [line.split()[1] for line in run.stdout.splitlines()] == [name], run.stdout
        assert canary(tmp_path, "run", name).returncode == 0


def test_a_name_of_a_job_that_ran_and_one_that_did_not_names_neither(tmp_path):
    for d in ("one", "two"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "same.pyt").write_text(PASS)
    assert canary(tmp_path, "init", ".").returncode == 0
    assert canary(tmp_path, "add", ".").returncode == 0
    assert canary(tmp_path, "run", "one/same.pyt").returncode == 0
    run = canary(tmp_path, "info", "same")
    assert run.returncode == 3 and "ambiguous, names 2 jobs" in run.stderr, run.stderr


def test_a_name_left_behind_by_a_moved_file_names_the_moved_job(tmp_path):
    for d in ("a", "b"):
        (tmp_path / d).mkdir()
    (tmp_path / "a/foo.pyt").write_text(PASS)
    assert canary(tmp_path, "run", "-w", ".").returncode == 0
    (tmp_path / "a/foo.pyt").rename(tmp_path / "b/foo.pyt")
    assert canary(tmp_path, "add", ".").returncode == 0
    run = canary(tmp_path, "info", "foo", "--json")
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout)["file"].endswith("b/foo.pyt")
    run = canary(tmp_path, "run", "--dry-run", "foo")
    assert run.returncode == 0, run.stderr


def test_canary_run_refuses_an_ambiguous_id_prefix(tmp_path):
    (tmp_path / "grid.pyt").write_text(
        'import canary_pyt\ncanary_pyt.directives.parameterize("x", list(range(40)))\n' + PASS
    )
    assert canary(tmp_path, "run", "-w", ".").returncode == 0
    rows = json.loads(canary(tmp_path, "status", "--json", "--outcome", "all").stdout)
    firsts = [row["id"][0] for row in rows]
    prefix = next(c for c in firsts if firsts.count(c) > 1)
    run = canary(tmp_path, "run", "--dry-run", prefix)
    assert run.returncode != 0 and "ambiguous ID prefix; give more of it" in run.stderr


def test_info_lists_the_sessions(workspace):
    first, second = session_names(workspace)
    info = json.loads(canary(workspace, "info", "--json").stdout)
    assert [s["name"] for s in info["sessions"]] == [first, second]
    assert info["sessions"][0]["outcomes"] == {"FAILED": 1, "SUCCESS": 1}
    text = canary(workspace, "info").stdout
    assert first in text and second in text


def test_there_is_no_canary_tree(workspace):
    assert canary(workspace, "tree", ".").returncode == 5


def test_a_name_with_brackets_is_a_name_not_a_pattern(tmp_path):
    (tmp_path / "grid.pyt").write_text(
        'import canary_pyt\ncanary_pyt.directives.parameterize("x", ["[1]", "[2]"])\n' + PASS
    )
    assert canary(tmp_path, "run", "-w", ".").returncode == 0
    run = canary(tmp_path, "status", "grid.x=[1]", "--json")
    assert run.returncode == 0, run.stderr
    assert [row["name"] for row in json.loads(run.stdout)] == ["grid.x=[1]"]
    # still a pattern where no job has the name as written
    run = canary(tmp_path, "status", "grid.x=?2?", "--json")
    assert [row["name"] for row in json.loads(run.stdout)] == ["grid.x=[2]"]


@pytest.mark.parametrize("command", ["status", "log", "query", "info", "location"])
def test_an_unknown_session_is_an_error(workspace, command):
    run = canary(workspace, command, "1999-01")
    assert run.returncode == 3 and "no matching session" in run.stderr, run.stderr


@pytest.mark.parametrize("command", ["log", "location", "query", "status"])
def test_latest_without_a_finished_session_is_an_error(tmp_path, command):
    assert canary(tmp_path, "init", ".").returncode == 0
    run = canary(tmp_path, command, "latest")
    assert run.returncode == 3 and "no finished session" in run.stderr, run.stderr
