# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""A plugin's ``canary_session_jobs``: a job that runs the session's jobs in a session it
launches, as an HPC batch does, shown as the jobs it ran."""

import json
import os
import subprocess
from pathlib import Path

from _canary.testing import CanaryCommand
from _canary.util.filesystem import working_dir

PLUGIN = """\
from pathlib import Path

import canary
from _canary.core.execspace import ExecutionSpace
from _canary.core.job import Job
from _canary.core.jobspec import JobSpec
from _canary.execution.launcher import Launcher


class RunsThem(Launcher):
    def run(self, job):
        from _canary.app.run import run_batch

        workspace = canary.Workspace.load(start=job.workspace.root)
        parent = {"session": job.workspace.session, "job": job.id}
        run_batch(job.spec.attributes["all"], workspace, parent=parent)
        return 0


@canary.hookimpl
def canary_session_jobs(jobs, session_dir):
    path = Path("all")
    spec = JobSpec(
        file_root=session_dir,
        file_path=path / "run",
        id="all",
        family="all",
        meta=True,
        attributes={"all": [job.id for job in jobs]},
        exec_path=path,
        view_path=path,
    )
    space = ExecutionSpace(root=session_dir, path=path, session=session_dir.name)
    return [Job(spec, workspace=space, rparameters={"cpus": 1, "gpus": 0})]


@canary.hookimpl
def canary_runtest_launcher(case):
    if case.spec.meta:
        return RunsThem()
"""

PASSES = """\
if __name__ == "__main__":
    pass
"""

FAILS = """\
import sys
if __name__ == "__main__":
    sys.exit(1)
"""


def run_with_plugin(*args):
    run = CanaryCommand("run", in_process=True)
    run.add_default_args("-p", os.path.abspath("runs_them.py"))
    return run(*args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def test_a_job_that_runs_others_is_shown_as_their_runs(tmpdir):
    with working_dir(tmpdir.strpath, create=True):
        Path("runs_them.py").write_text(PLUGIN)
        Path("good.pyt").write_text(PASSES)
        Path("bad.pyt").write_text(FAILS)
        cp = run_with_plugin("-w", ".")
        assert cp.returncode != 0
        sessions = Path(".canary/sessions")
        locks = {p.parent.name: json.loads(p.read_text()) for p in sessions.glob("*/session.lock")}
        (root,) = [name for name, lock in locks.items() if lock["parent"] is None]
        (child,) = [name for name, lock in locks.items() if lock["parent"]]
        assert locks[child]["parent"] == {"session": root, "job": "all"}
        # The root session ran the job "all"; it is listed, and summed up, as the jobs it ran.
        assert sorted(j["name"] for j in locks[root]["jobs"]) == ["bad", "good"]
        assert locks[root]["summary"]["outcomes"] == {"FAILED": 1, "SUCCESS": 1}
        assert (sessions / root / "all" / "testcase.lock").exists()
        assert sorted(p.name for p in Path("TestResults").iterdir() if p.name[0] != ".") == [
            "bad",
            "good",
        ]

        status = CanaryCommand("status", in_process=True)
        for session in (root, child):
            cp = status("--json", "--outcome", "all", "-s", session, stdout=subprocess.PIPE)
            assert sorted(row["name"] for row in json.loads(cp.stdout)) == ["bad", "good"]

        info = CanaryCommand("info", in_process=True)
        cp = info("-j", "good", "--json", stdout=subprocess.PIPE)
        (run,) = json.loads(cp.stdout)["runs"]
        assert run["session"] == child and run["launched_by"] == {"id": "all", "session": root}
        assert run["outcome"] == "SUCCESS"
        # The root session's tree: the job "all", with the jobs it ran under it.
        cp = info("-s", root, "--json", stdout=subprocess.PIPE)
        (all_,) = json.loads(cp.stdout)["jobs"]
        assert all_["id"] == "all"
        assert sorted((j["name"], j["session"]) for j in all_["jobs"]) == [
            ("bad", child),
            ("good", child),
        ]
        cp = info("-s", root, stdout=subprocess.PIPE)
        lines = cp.stdout.decode().splitlines()
        (row,) = [i for i, line in enumerate(lines) if line.startswith("all ")]
        assert [line.split()[1] for line in lines[row + 1 :]] == ["bad", "good"]
        assert all(line.startswith("  ") for line in lines[row + 1 :])

        log = CanaryCommand("log", in_process=True)

        cp = log("--json", stdout=subprocess.PIPE)
        (run,) = [entry for entry in json.loads(cp.stdout) if entry["sessions"]]
        (session,) = run["sessions"]  # the session the job launched is not listed
        assert session["name"] == root and session["outcomes"] == {"FAILED": 1, "SUCCESS": 1}
