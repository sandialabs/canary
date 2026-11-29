# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary record`` from inside a job, found through CANARY_LOCKFILE."""

import getpass
import json
import subprocess
import sys
from pathlib import Path

JOB = """\
import os
import subprocess
import sys
import canary

def record(*args):
    return subprocess.run([sys.executable, "-m", "canary", "record", *args],
                          capture_output=True, text=True)

def test():
    os.makedirs("scratch")
    os.chdir("scratch")  # away from testcase.lock, as solver scripts do
    cp = record("software", "name=my_fe_solver", "version=2026.10")
    assert cp.returncode == 0, cp.stderr
    cp = record("note", "text=refined mesh", "--author", "Claude")
    assert cp.returncode == 0, cp.stderr
    cp = record("file", "--json", '{"path": "out.exo", "bytes": 1024}')
    assert cp.returncode == 0, cp.stderr
    cp = record("--measurement", "max_stress=412.5", "--measurement", "solver=fast")
    assert cp.returncode == 0, cp.stderr
    cp = record("--measurement", "max_stress=1")
    assert cp.returncode == 1 and "already recorded" in cp.stderr, cp.stderr
    assert canary.get_instance().id == os.environ["CANARY_JOB_ID"]

if __name__ == "__main__":
    sys.exit(test())
"""


def canary(cwd: Path, *args: str, **kwargs) -> subprocess.CompletedProcess:
    argv = [sys.executable, "-m", "canary", *args]
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=120, **kwargs)


def test_canary_record_writes_to_the_job_it_runs_inside(tmp_path):
    (tmp_path / "case.pyt").write_text(JOB)
    cp = canary(tmp_path, "run", ".")
    cp = canary(tmp_path, "query", "jobs", "--terse")
    (job,) = json.loads(cp.stdout)
    assert job["status"]["outcome"] == "SUCCESS", canary(tmp_path, "log", job["id"]).stdout
    assert job["measurements"]["max_stress"] == 412.5
    assert job["measurements"]["solver"] == "fast"

    lock = json.loads((Path(job["exec_dir"]) / "testcase.lock").read_text())
    by_kind = {r["kind"]: r for r in lock["records"]}
    assert by_kind["software"]["record"] == {"name": "my_fe_solver", "version": "2026.10"}
    assert by_kind["software"]["author"] == getpass.getuser()
    assert by_kind["note"]["author"] == "Claude"
    assert by_kind["file"]["record"] == {"path": "out.exo", "bytes": 1024}


def test_canary_record_outside_a_job_fails(tmp_path, monkeypatch):
    monkeypatch.delenv("CANARY_LOCKFILE", raising=False)
    cp = canary(tmp_path, "record", "note", "text=hi")
    assert cp.returncode == 1
    assert "must run inside a canary job" in cp.stderr


def test_canary_record_needs_something_to_record(tmp_path, monkeypatch):
    monkeypatch.setenv("CANARY_LOCKFILE", str(tmp_path / "testcase.lock"))
    cp = canary(tmp_path, "record")
    assert cp.returncode == 1
    assert "give a record kind" in cp.stderr
    cp = canary(tmp_path, "record", "note", "oops")
    assert cp.returncode == 1
    assert "expected NAME=VALUE" in cp.stderr
