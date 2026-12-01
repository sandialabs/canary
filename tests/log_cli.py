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
