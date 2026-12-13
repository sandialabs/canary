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
    groups = query(triage.root, "failures", "--session", triage.first)
    by_job = groups_by_job(groups)
    jobs = [job["name"] for group in groups for job in group["jobs"]]
    assert sorted(jobs) == ["after_fail", "after_skip", "bad", "fail", "slow"]
    assert sum(group["count"] for group in groups) == len(jobs)
    assert by_job["after_fail"] is by_job["fail"]
    assert by_job["after_fail"]["signature"] == "RuntimeError: real failure"
    assert by_job["after_skip"]["signature"] == "blocked: no failing upstream"
    assert by_job["bad"]["signature"] == "unattributed"
    assert by_job["bad"]["outcomes"] == {"INVALID": 1}
    assert by_job["slow"]["outcomes"] == {"TIMEOUT": 1}
    assert by_job["slow"]["exception_type"].endswith(".TestTimedOut")


def test_include_pass_with_errors_adds_only_passes_that_logged_errors(triage):
    args = ("failures", "--session", triage.first, "--include-pass-with-errors")
    by_job = groups_by_job(query(triage.root, *args))
    assert "ok" not in by_job
    assert by_job["noisy"]["signature_normalized"] == "ValueError: handled but noisy <int>"
    assert by_job["noisy"]["outcomes"] == {"SUCCESS": 1}


def test_blocked_jobs_follow_group_by(triage):
    args = ("failures", "--session", triage.first, "--group-by", "reason")
    by_job = groups_by_job(query(triage.root, *args))
    assert by_job["after_fail"] is not by_job["fail"]
    assert by_job["after_fail"]["reason"].startswith("Dependency fail finished with 'FAILED'")
    assert by_job["fail"]["reason"] == "RuntimeError: real failure"


def test_status_group_counts_the_jobs_it_lists(triage):
    out = canary(triage.root, "status", "--group", "-a").stdout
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
    expected = failure_summary(canary(triage.root, "status", "--group", "-a").stdout)
    assert failure_summary(canary(copy, "status", "--group", "-a").stdout) == expected
    assert "real failure" in expected


def test_a_failed_job_records_what_its_log_held_when_it_finished(triage):
    entry = query(triage.root, "job", "fail", "--session", triage.first)
    failure = entry["measurements"]["failure"]
    assert failure["signature"] == "RuntimeError: real failure"
    assert failure["exception_type"] == "RuntimeError"
    assert failure["log"] == "canary-out.txt"
    assert failure["frames"]
    assert "failure" not in query(triage.root, "job", "ok", "--session", triage.first).get(
        "measurements", {}
    )


def test_pass_that_logged_a_traceback_gets_a_warning_record(triage):
    def warnings(name):
        entry = query(triage.root, "job", name, "--session", triage.first)
        return [r["record"] for r in entry["records"] if r["kind"] == "warning"]

    (warning,) = warnings("noisy")
    assert warning["signature"] == "ValueError: handled but noisy 42"
    assert warning["log"] == "canary-out.txt"
    assert warnings("ok") == []


def test_compare_reports_a_warning_that_went_away(triage):
    data = query(triage.root, "compare", triage.first, triage.second, "--by", "name")
    assert data["summary"]["warnings_changed"] == 1
    (row,) = data["warnings_changed"]
    assert row["name"] == "noisy"
    assert row["base_warning"] == "ValueError: handled but noisy <int>"
    assert row["new_warning"] is None


def test_query_job_blockers_counts_skipped_upstreams(triage):
    data = query(triage.root, "job", "after_skip", "--session", triage.first, "--blockers")
    blocked_by = data["blocked_by"]
    assert (blocked_by["failed"], blocked_by["blocked"], blocked_by["skipped"]) == (0, 0, 1)


@pytest.mark.parametrize("flag", ["--recursive", "--signatures"])
def test_query_job_blocker_flags_need_blockers(triage, flag):
    run = canary(triage.root, "query", "job", "after_skip", flag, check=False)
    assert run.returncode == 2
    assert f"{flag} requires --blockers" in run.stderr
