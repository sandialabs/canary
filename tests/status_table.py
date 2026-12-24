# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The table ``canary status`` prints: which jobs it lists, in what order, and as what text."""

import json

import pytest

from _canary.cli.status import MAX_PASSED
from _canary.execution.console import MAX_PER_CATEGORY
from _canary.testing import CanaryCommand

SUITE = """\
import sys
import canary
import canary_pyt
canary_pyt.directives.parameterize("k", list(range(NJOBS)))
if __name__ == "__main__":
    k = canary.get_instance().parameters.k
    if k == 1:
        raise canary.TestFailed("cannot open [/scratch/x/out.exo] in [abc]")
    if k == 2:
        raise canary.TestSkipped("no license")
"""


def canary(cwd, command, *args):
    import os

    here = os.getcwd()
    os.chdir(cwd)
    try:
        kwds = {"check": False, "capture_output": True, "text": True}
        return CanaryCommand(command)(*args, env={**os.environ, "COLUMNS": "200"}, **kwds)
    finally:
        os.chdir(here)


def make(tmp_path_factory, njobs):
    path = tmp_path_factory.mktemp(f"suite{njobs}")
    (path / "t.pyt").write_text(SUITE.replace("NJOBS", str(njobs)))
    run = canary(path, "run", ".")
    return path, run.stdout + run.stderr


@pytest.fixture(scope="module")
def many(tmp_path_factory):
    """1 job failed, 1 was skipped and 12 passed."""
    return make(tmp_path_factory, 14)


@pytest.fixture(scope="module")
def few(tmp_path_factory):
    """1 job failed, 1 was skipped and 10 passed."""
    return make(tmp_path_factory, 12)


def rows(out):
    """The table's rows below its header, as lists of cells."""
    table = [line for line in out.splitlines() if line.startswith("│")]
    return [[cell.strip() for cell in line.strip("│").split("│")] for line in table[1:]]


def test_the_limit_is_that_of_the_run_table():
    assert MAX_PASSED == MAX_PER_CATEGORY


def test_ten_that_passed_how_to_list_the_rest_then_all_that_did_not_failures_last(many):
    status = canary(many[0], "status")
    assert status.returncode == 0, status.stderr
    table = rows(status.stdout)
    assert [row[2] for row in table[:MAX_PASSED]] == ["PASS (SUCCESS)"] * MAX_PASSED
    note = table[MAX_PASSED]
    assert [row[1] for row in table[MAX_PASSED + 1 :]] == ["t.k=2", "t.k=1"]
    assert note[0] == "..."
    assert note[-1] == ("2 more PASS jobs — run canary status --outcome all for the full list")
    assert "14 jobs: 12 passed, 1 failed, 1 skipped" in status.stdout


def test_ten_passes_are_all_listed_with_no_note(few):
    out = canary(few[0], "status").stdout
    assert len(rows(out)) == 12
    assert "more PASS" not in out


def test_outcome_all_lists_every_job(many):
    out = canary(many[0], "status", "--outcome", "all").stdout
    assert len(rows(out)) == 14
    assert "more PASS" not in out


def test_jobs_named_are_not_limited(many):
    out = canary(many[0], "status", "-j", "t.k=*").stdout
    assert len(rows(out)) == 14


def test_the_note_keeps_the_session_and_survives_o(many):
    out = canary(many[0], "status", "-s", "latest", "-o", "ID,Name").stdout
    assert "run canary status -s latest --outcome all for" in out


def test_json_still_gives_the_jobs_that_did_not_pass(many):
    out = canary(many[0], "status", "--json").stdout
    assert sorted(job["name"] for job in json.loads(out)) == ["t.k=1", "t.k=2"]


def test_a_reason_is_shown_as_text_by_status_and_run(many):
    path, run = many
    reason = "cannot open [/scratch/x/out.exo] in [abc]"
    for out in (run[run.index("┌") :], canary(path, "status").stdout):
        assert reason in out
    assert "MarkupError" not in run


def test_the_run_table_names_the_command_that_lists_the_passes(many):
    assert "2 more PASS jobs — run canary status --outcome all" in many[1]


def test_sort_by_duration_puts_the_longest_first_within_a_category(many):
    out = canary(many[0], "status", "--outcome", "pass", "--sort-by", "duration").stdout
    durations = [float(row[3]) for row in rows(out)]
    assert durations == sorted(durations, reverse=True)
    names = [row[1] for row in rows(canary(many[0], "status", "--outcome", "pass").stdout)]
    assert names == sorted(names)


def test_durations_print_without_a_table(many):
    out = canary(many[0], "status", "--outcome", "xfail", "--durations", "3").stdout
    assert "┌" not in out
    assert "Slowest 3 durations" in out


@pytest.mark.parametrize(
    "chars,outcomes,names",
    [
        ("f", "FAILED,ERROR,BROKEN,INVALID", ["t.k=1"]),
        ("s", "SKIPPED,BLOCKED", ["t.k=2"]),
        ("fs", "FAILED,ERROR,BROKEN,INVALID,SKIPPED,BLOCKED", ["t.k=1", "t.k=2"]),
        ("a", "FAIL,ABORTED,NOTRUN,RUNNING", ["t.k=1", "t.k=2"]),
        ("fA", "all", [f"t.k={k}" for k in range(14)]),
    ],
)
def test_r_is_a_deprecated_spelling_of_outcome(many, chars, outcomes, names):
    status = canary(many[0], "status", f"-r{chars}")
    assert sorted(row[1] for row in rows(status.stdout)) == sorted(names)
    assert f"use --outcome {outcomes}" in " ".join(status.stderr.split())
    assert "will be removed in January 2028" in status.stderr
    again = canary(many[0], "status", "--outcome", outcomes)
    assert again.stdout == status.stdout


def test_r_works_with_json_and_rejects_unknown_chars(many):
    status = canary(many[0], "status", "-r", "f", "--json")
    assert [job["name"] for job in json.loads(status.stdout)] == ["t.k=1"]
    assert canary(many[0], "status", "-rz").returncode == 5


def test_r_is_not_in_the_help(many):
    assert "CHARS" not in canary(many[0], "status", "--help").stdout
