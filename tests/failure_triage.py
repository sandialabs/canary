# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Failure triage over a real session: every job that did not pass lands in one group."""

import json
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

NOISY = """\
import traceback
if __name__ == "__main__":
    try:
        raise ValueError("handled but noisy 42")
    except ValueError:
        traceback.print_exc()
"""
QUIET = 'if __name__ == "__main__":\n    pass\n'
TESTS = {
    "ok.pyt": QUIET,
    "noisy.pyt": NOISY,
    "bad.pyt": QUIET,
    "slow.pyt": 'import canary\nif __name__ == "__main__":\n    raise canary.TestTimedOut()\n',
    "fail.pyt": 'if __name__ == "__main__":\n    raise RuntimeError("real failure")\n',
    "skip.pyt": 'import canary\nif __name__ == "__main__":\n    raise canary.TestSkipped("no")\n',
    "after_skip.pyt": f'import canary_pyt\ncanary_pyt.directives.depends_on("skip")\n{QUIET}',
    "after_fail.pyt": f'import canary_pyt\ncanary_pyt.directives.depends_on("fail")\n{QUIET}',
}
# INVALID has no producer in canary itself; plugins set it.
HOOKS = """\
import canary


@canary.hookimpl
def canary_runtest_finish(case):
    if case.name == "bad":
        case.set_status(outcome="INVALID", reason="")
"""


def canary(cwd, *args, check=True):
    cmd = [sys.executable, "-m", "canary", *args]
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=check)


def query(cwd, *args):
    return json.loads(canary(cwd, "query", *args).stdout)


def groups(cwd, *args):
    """The failure groups: ``canary status --group --json``."""
    return json.loads(canary(cwd, "status", "--group", "--json", *args).stdout)


@pytest.fixture(scope="module")
def triage(tmp_path_factory):
    """A session with FAILED, TIMEOUT, INVALID, BLOCKED and PASS-with-traceback jobs, then a
    second session in which the noisy job runs quietly."""
    d = tmp_path_factory.mktemp("failure-triage")
    for name, text in TESTS.items():
        (d / name).write_text(text)
    (d / "canaryhooks.py").write_text(HOOKS)
    canary(d, "run", "-w", ".", check=False)
    (d / "noisy.pyt").write_text(QUIET)
    canary(d, "run", "--only", "all", "noisy.pyt", "ok.pyt")
    first, second = sorted(p.name for p in (d / ".canary" / "sessions").iterdir())
    return SimpleNamespace(root=d, first=first, second=second)


def groups_by_job(groups):
    return {job["name"]: group for group in groups for job in group["jobs"]}


def test_every_job_that_did_not_pass_is_in_one_group(triage):
    found = groups(triage.root, "-s", triage.first)
    by_job = groups_by_job(found)
    jobs = [job["name"] for group in found for job in group["jobs"]]
    assert sorted(jobs) == ["after_fail", "after_skip", "bad", "fail", "slow"]
    assert sum(group["count"] for group in found) == len(jobs)
    assert by_job["after_fail"] is by_job["fail"]
    assert by_job["after_fail"]["signature"] == "RuntimeError: real failure"
    assert by_job["after_skip"]["signature"] == "blocked: no failing upstream"
    assert by_job["bad"]["signature"] == "unattributed"
    assert by_job["bad"]["outcomes"] == {"INVALID": 1}
    assert by_job["slow"]["outcomes"] == {"TIMEOUT": 1}
    assert by_job["slow"]["exception_type"].endswith(".TestTimedOut")


def test_a_pass_that_logged_errors_is_not_a_failure_group(triage):
    """It has a warning record (below), but did not fail: only a PASS_WITH_ERRORS outcome,
    set when a finish hook fails, puts a pass in a group."""
    by_job = groups_by_job(groups(triage.root, "-s", triage.first))
    assert "noisy" not in by_job and "ok" not in by_job


def test_status_group_counts_the_jobs_it_lists(triage):
    out = canary(triage.root, "status", "--group", "--outcome", "all").stdout
    assert "Failure summary (5 jobs)" in out
    assert "blocked: no failing upstream" in out
    assert "unattributed" in out


def failure_summary(out):
    return out[out.index("Failure summary") :]


def test_status_summary_reads_no_job_lock_or_log(triage, tmp_path):
    """The reason a job failed was found when it finished: status groups by it from the
    database, so it is the same with every job's lock and log files gone."""
    copy = tmp_path / "copy"
    shutil.copytree(triage.root, copy, symlinks=True)
    removed = 0
    for pattern in ("testcase.lock", "canary-out.txt", "execute.log"):
        for path in (copy / ".canary" / "sessions").rglob(pattern):
            path.unlink()
            removed += 1
    assert removed
    expected = failure_summary(canary(triage.root, "status", "--group", "--outcome", "all").stdout)
    assert failure_summary(canary(copy, "status", "--group", "--outcome", "all").stdout) == expected
    assert "real failure" in expected


def test_a_failed_job_records_what_its_log_held_when_it_finished(triage):
    entry = query(triage.root, "-j", "fail")
    failure = entry["measurements"]["failure"]
    assert failure["signature"] == "RuntimeError: real failure"
    assert failure["exception_type"] == "RuntimeError"
    assert failure["log"] == "canary-out.txt"
    assert failure["frames"]
    assert "failure" not in query(triage.root, "-j", "ok").get("measurements", {})


def test_pass_that_logged_a_traceback_gets_a_warning_record(triage):
    def warnings(name):
        records = query(triage.root, "-j", name, "-s", triage.first, "records")
        return [r["record"] for r in records if r["kind"] == "warning"]

    (warning,) = warnings("noisy")
    assert warning["signature"] == "ValueError: handled but noisy 42"
    assert warning["log"] == "canary-out.txt"
    assert warnings("ok") == []


def test_info_names_the_failures_upstream_that_blocked_a_job(triage):
    def blockers(name):
        info = json.loads(
            canary(triage.root, "info", "-j", name, "-s", triage.first, "--json").stdout
        )
        return [(job["name"], job["outcome"]) for job in info["blocked_by"]]

    assert blockers("after_skip") == [("skip", "SKIPPED")]
    assert blockers("after_fail") == [("fail", "FAILED")]
    assert blockers("fail") == []  # not blocked: it failed
    info = json.loads(canary(triage.root, "info", "-j", "after_fail", "--json").stdout)
    assert [(dep["name"], dep["outcome"]) for dep in info["dependencies"]] == [("fail", "FAILED")]
    text = canary(triage.root, "info", "-j", "after_fail", "-s", triage.first).stdout
    (line,) = [line for line in text.splitlines() if line.startswith("Blocked by")]
    assert "fail (" in line and "FAILED: " in line, line


@pytest.mark.parametrize("flag", ["--blockers", "--recursive", "--signatures", "--cache"])
def test_query_has_only_records(triage, flag):
    run = canary(triage.root, "query", "-j", "after_skip", flag, check=False)
    assert run.returncode == 5 and flag in run.stderr
