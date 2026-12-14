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

        query = CanaryCommand("query", in_process=True)
        for session in (root, child):
            cp = query("jobs", "--session", session, stdout=subprocess.PIPE)
            assert sorted(row["name"] for row in json.loads(cp.stdout)) == ["bad", "good"]

        log = CanaryCommand("log", in_process=True)
        cp = log("good", "--stat", "--json", stdout=subprocess.PIPE)
        ((run,),) = json.loads(cp.stdout).values()
        assert run["session"] == child and run["parent"]["job"] == "all"
        assert run["status"]["outcome"] == "SUCCESS"

        cp = log("--json", stdout=subprocess.PIPE)
        history = {entry["name"]: entry for entry in json.loads(cp.stdout)}
        assert (
            history[root]["outcomes"] == history[child]["outcomes"] == {"FAILED": 1, "SUCCESS": 1}
        )
        assert history[child]["parent"] == {"session": root, "job": "all"}
