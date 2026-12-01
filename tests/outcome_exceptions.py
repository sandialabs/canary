# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""A test script's outcome exception sets its outcome, and its log gives the reason."""

import json
import subprocess
import sys

import pytest

import canary


@pytest.mark.parametrize(
    "exception,outcome",
    [
        ("TestFailed", "FAILED"),
        ("TestDiffed", "DIFFED"),
        ("TestSkipped", "SKIPPED"),
        ("TestTimedOut", "TIMEOUT"),
    ],
)
def test_outcome_exception_sets_outcome_and_reason(tmp_path, exception, outcome):
    cls = getattr(canary, exception)
    assert cls.exit_code == canary.status.Outcome[outcome].value
    status = run_script(tmp_path, f'import canary\nraise canary.{exception}("why 42")\n')
    assert (status["outcome"], status["reason"]) == (outcome, "why 42")


def test_bare_outcome_exception_keeps_the_exit_code_reason(tmp_path):
    status = run_script(tmp_path, "import canary\nraise canary.TestDiffed()\n")
    assert status["reason"] == "Test exited with diff exit code = 64"


@pytest.mark.parametrize(
    "body,reason",
    [
        ('raise RuntimeError("no mesh")\n', "RuntimeError: no mesh"),
        (
            'print("ok")\nprint("ERROR: no mesh")\nprint("error: more")\nraise SystemExit(3)\n',
            "ERROR: no mesh",
        ),
        ("raise SystemExit(3)\n", "Test exited with exit code = 3"),
    ],
)
def test_failure_reason_is_the_first_error_in_the_log(tmp_path, body, reason):
    status = run_script(tmp_path, body)
    assert (status["outcome"], status["reason"]) == ("FAILED", reason)


def run_script(tmp_path, body):
    """Run a .pyt whose ``__main__`` is *body*; return its status."""
    main = "".join(f"    {line}\n" for line in body.splitlines())
    (tmp_path / "t.pyt").write_text(f'if __name__ == "__main__":\n{main}')
    run = [sys.executable, "-m", "canary", "run", "-w", "."]
    subprocess.run(run, cwd=tmp_path, capture_output=True)
    query = [sys.executable, "-m", "canary", "query", "job", "t", "status"]
    out = subprocess.run(query, cwd=tmp_path, capture_output=True, text=True, check=True).stdout
    return json.loads(out)
