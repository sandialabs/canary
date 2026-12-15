# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _canary.cli.log import display_file


def test_display_file_tolerates_non_utf8_bytes(tmp_path: Path, capsys) -> None:
    f = tmp_path / "bad.log"
    f.write_bytes(b"ok\n\xff\xfe\n")

    display_file(f)

    out = capsys.readouterr().out
    assert "bad.log:" in out
    assert "ok" in out


LOUD = 'if __name__ == "__main__":\n    print("step 1")\n    print("BOOM here")\n    print("step 3")\n    print("BOOM again")\n'
QUIET = 'if __name__ == "__main__":\n    print("all fine")\n'


def canary(cwd, *args):
    cmd = [sys.executable, "-m", "canary", *args]
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


@pytest.fixture(scope="module")
def logs(tmp_path_factory):
    """Two finished jobs, loud and quiet, in a workspace that was then moved."""
    old = tmp_path_factory.mktemp("logs") / "old"
    old.mkdir()
    (old / "loud.pyt").write_text(LOUD)
    (old / "quiet.pyt").write_text(QUIET)
    assert canary(old, "run", "-w", ".").returncode == 0
    new = old.parent / "new"
    shutil.move(old, new)
    return new


def test_list_prints_the_paths_of_a_jobs_logs(logs):
    run = canary(logs, "log", "--list", "loud")
    (path,) = run.stdout.split()
    assert Path(path).name == "canary-out.txt"
    assert Path(path).is_file() and Path(path).is_relative_to(logs)  # where it is now


def test_query_jobs_with_logs_gives_paths_where_they_are_now(logs):
    rows = json.loads(canary(logs, "query", "jobs", "--with", "logs").stdout)
    paths = [Path(log["path"]) for row in rows for log in row["logs"]]
    assert paths and all(p.is_file() and p.is_relative_to(logs) for p in paths)


def test_grep_without_jobs_searches_every_job(logs):
    run = canary(logs, "log", "--grep", "BOOM")
    assert run.returncode == 0
    lines = run.stdout.splitlines()
    assert len(lines) == 2
    assert all(line.startswith("loud:canary-out.txt:") for line in lines)
    assert lines[0].endswith(":BOOM here")


def test_grep_context_merges_overlapping_lines(logs):
    run = canary(logs, "log", "--grep", "BOOM", "--context", "1", "loud")
    parsed = [
        re.fullmatch(r"loud:canary-out\.txt([:-])(\d+)\1(.*)", line)
        for line in run.stdout.splitlines()
    ]
    assert all(parsed), run.stdout
    rows = [(m[1], int(m[2]), m[3]) for m in parsed]
    assert [(sep, text) for sep, _, text in rows] == [
        ("-", "step 1"),
        (":", "BOOM here"),
        ("-", "step 3"),  # after the first match and before the second: printed once
        (":", "BOOM again"),
    ]
    numbers = [number for _, number, _ in rows]
    assert numbers == list(range(numbers[0], numbers[0] + 4))


def test_grep_json_and_no_match(logs):
    (match, _) = json.loads(canary(logs, "log", "--grep", "BOOM", "--json", "loud").stdout)
    assert (match["name"], match["file"], match["text"]) == ("loud", "canary-out.txt", "BOOM here")
    assert Path(match["path"]).is_file()
    run = canary(logs, "log", "--grep", "BOOM", "quiet")
    assert (run.returncode, run.stdout) == (1, "")


def test_grep_and_list_cannot_be_combined(logs):
    run = canary(logs, "log", "--grep", "x", "--list", "loud")
    assert run.returncode != 0 and "cannot be combined" in run.stderr


FAIL = 'import sys\nif __name__ == "__main__":\n    sys.exit(1)\n'


@pytest.fixture(scope="module")
def sessions(tmp_path_factory):
    """A workspace of three operations: a run with one failure, a rerun of the failure, and
    an annotation."""
    root = tmp_path_factory.mktemp("sessions")
    (root / "fail.pyt").write_text(FAIL)
    (root / "quiet.pyt").write_text(QUIET)
    assert canary(root, "run", "-w", ".").returncode != 0
    assert canary(root, "run", "--only", "failed", ".").returncode != 0
    assert canary(root, "annotate", "--job", "quiet", "-m", "verdict=ok").returncode == 0
    return root


def test_log_without_a_job_lists_operations_in_the_order_they_started(sessions):
    run = canary(sessions, "log", "--json")
    assert run.returncode == 0, run.stderr
    first, second, third = json.loads(run.stdout)
    assert first["started_on"] < second["started_on"] < third["started_on"]
    assert [op["command"] for op in (first, second, third)] == ["run", "run", "annotate"]
    assert {op["state"] for op in (first, second, third)} == {"finished"}
    assert first["returncode"] != 0 and first["duration"] >= 0 and third["returncode"] == 0
    (session,) = first["sessions"]
    assert session["outcomes"] == {"FAILED": 1, "SUCCESS": 1}
    assert second["sessions"][0]["outcomes"] == {"FAILED": 1}
    assert third["sessions"] == [] and third["jobs"] == 1
    assert first["argv"][1:] == ["run", "-w", "."]
    assert second["argv"][1:] == ["run", "--only", "failed", "."]


def test_log_history_text_and_tail(sessions):
    lines = canary(sessions, "--no-pager", "log").stdout.splitlines()
    assert lines[0].split()[:4] == ["STARTED", "DURATION", "OPERATION", "STATE"]
    assert len(lines) == 4
    assert lines[1].endswith("canary run -w .")
    assert lines[2].endswith("canary run --only failed .")
    assert "1 FAILED, 1 SUCCESS" in lines[1]
    assert lines[3].split()[3] == "annotate"  # the date and time are two words
    (last,) = json.loads(canary(sessions, "log", "--tail", "1", "--json").stdout)
    assert last["command"] == "annotate"


def test_log_events_shows_the_events_canary_logged(sessions):
    run = canary(sessions, "--no-pager", "log", "--events", "--tail", "5")
    assert run.returncode == 0, run.stderr
    assert re.match(r"\[\d{4}-\d\d-\d\d [\d:,]+\] [A-Z]+: ", run.stdout.splitlines()[-1])
    raw = canary(sessions, "--no-pager", "log", "--events", "--raw").stdout.splitlines()
    assert raw and all(json.loads(line)["message"] is not None for line in raw)
    run = canary(sessions, "log", "--events", "fail")
    assert run.returncode != 0 and "ran no canary of its own" in run.stderr


def test_log_without_sessions(tmp_path):
    assert canary(tmp_path, "init", ".").returncode == 0
    run = canary(tmp_path, "log")
    assert run.returncode == 0 and run.stdout.startswith("No operations in ")
    assert json.loads(canary(tmp_path, "log", "--json").stdout) == []


def test_a_table_too_wide_cuts_the_columns_named_in_order():
    from _canary.cli.log import format_table

    rows = [("A", "OUTCOMES", "COMMAND"), ("x", "1 FAILED, 2 SUCCESS", "canary run -w ./examples")]
    assert format_table(rows).splitlines()[1] == "x  1 FAILED, 2 SUCCESS  canary run -w ./examples"
    cut = [2, 1]
    assert (
        format_table(rows, width=40, cut=cut).splitlines()[1]
        == "x  1 FAILED, 2 SUCCESS  canary run -w .…"
    )
    assert format_table(rows, width=30, cut=cut).splitlines()[1] == "x  1 FAILED, 2 SUCCE…  canary…"
