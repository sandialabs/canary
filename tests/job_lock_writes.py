# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""A job's own writes to its lock file (``TestInstance.open``) survive canary's saves."""

import getpass
import json
import subprocess
import sys
from pathlib import Path

import pytest

from _canary.app.queries import job_document

BODY = """\
import sys
import canary

def test():
    instance = canary.get_instance()
    with instance.open() as f:
        f.add_measurement("job.answer", 42)
        f.add_note("solved with solver 2026.2")
        f.add_note("from an agent", author="Claude")
        f.add_record("software", {{"name": "solver"}})  # deprecated: a note
    {after}

if __name__ == "__main__":
    sys.exit(test())
"""

AFTER = {
    "pass": "pass",
    "fail": "raise canary.TestFailed('on purpose')",
    "timeout": "raise canary.TestTimedOut('on purpose')",
}


def canary(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    argv = [sys.executable, "-m", "canary", *args]
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=120)


@pytest.mark.parametrize(
    "ending,outcome", [("pass", "SUCCESS"), ("fail", "FAILED"), ("timeout", "TIMEOUT")]
)
def test_writes_from_inside_a_job_survive_the_parents_saves(tmp_path, ending, outcome):
    (tmp_path / "case.pyt").write_text(BODY.format(after=AFTER[ending]))
    canary(tmp_path, "run", ".")
    cp = canary(tmp_path, "status", "--json", "--outcome", "all")
    assert cp.returncode == 0, cp.stderr
    (job,) = json.loads(cp.stdout)
    cp = canary(tmp_path, "query", "-j", job["id"])
    assert cp.returncode == 0, cp.stderr
    doc = json.loads(cp.stdout)

    assert job["status"]["outcome"] == outcome
    assert doc["measurements"]["job.answer"] == 42
    notes = [(n["text"], n["author"], n["session"]) for n in notes_on(tmp_path, job["id"])]
    assert notes == [
        ("solved with solver 2026.2", getpass.getuser(), job["session"]),
        ("from an agent", "Claude", job["session"]),
        ('software: {"name": "solver"}', getpass.getuser(), job["session"]),
    ]
    Path(job["exec_dir"], "testcase.lock").unlink()
    assert job_document(job["id"], start=tmp_path)["measurements"]["job.answer"] == 42


def notes_on(cwd: Path, job_id: str) -> list[dict]:
    from _canary.workspace.workspace import Workspace

    return Workspace.load(cwd).db.notes("job", job_id)


UPSTREAM = """\
import sys

if __name__ == "__main__":
    sys.exit(0)
"""

DOWNSTREAM = """\
import sys
import canary
import canary_pyt

canary_pyt.directives.depends_on("up")

if __name__ == "__main__":
    with canary.get_instance().open() as f:
        f.add_measurement("combined", 7)
    sys.exit(0)
"""


def test_a_job_with_dependencies_writes_its_lock(tmp_path):
    (tmp_path / "up.pyt").write_text(UPSTREAM)
    (tmp_path / "down.pyt").write_text(DOWNSTREAM)
    cp = canary(tmp_path, "run", ".")
    assert cp.returncode == 0, cp.stdout + cp.stderr
    cp = canary(tmp_path, "status", "--json", "--outcome", "all")
    (down,) = [j for j in json.loads(cp.stdout) if j["name"] == "down"]
    cp = canary(tmp_path, "query", "-j", down["id"])
    assert json.loads(cp.stdout)["measurements"]["combined"] == 7


FINISH_HOOKS = """\
import json
import os
import subprocess
import sys
from pathlib import Path

import canary


@canary.hookimpl
def canary_runtest_finish(case):
    lock = json.loads(Path(case.lockfile).read_text())
    case.add_measurement("seen.outcome", lock["status"]["outcome"])
    env = dict(os.environ)
    case.set_runtime_env(env)
    argv = [sys.executable, "-m", "canary", "measurement", '{"late": 5}']
    subprocess.run(argv, env=env, check=True, capture_output=True)
"""


def test_finish_hooks_see_the_final_status_and_what_they_add_reaches_the_lock(tmp_path):
    (tmp_path / "case.pyt").write_text(BODY.format(after="pass"))
    (tmp_path / "canaryconf.py").write_text(FINISH_HOOKS)
    cp = canary(tmp_path, "run", ".")
    assert cp.returncode == 0, cp.stdout + cp.stderr
    cp = canary(tmp_path, "status", "--json", "--outcome", "all")
    (job,) = json.loads(cp.stdout)
    lock = json.loads(Path(job["exec_dir"], "testcase.lock").read_text())
    measurements = lock["measurements"]
    assert measurements["seen.outcome"] == "SUCCESS"
    assert measurements["late"] == 5
    assert measurements["job.answer"] == 42
    assert lock["timekeeper"].get("finished") or lock["timekeeper"].get("_finished")


READ_LOCK = """\
import json
from pathlib import Path

import canary


@canary.hookimpl
def canary_runtest_finish(case):
    lock = json.loads(Path(case.lockfile).read_text())
    case.add_measurement("seen.outcome", lock["status"]["outcome"])
"""


def test_a_finish_hook_finds_the_lock_of_a_job_whose_setup_failed(tmp_path):
    asset = tmp_path / "data.txt"
    asset.write_text("")
    (tmp_path / "remove.pyt").write_text(
        f"import os\nif __name__ == '__main__':\n    os.remove({str(asset)!r})\n"
    )
    (tmp_path / "case.pyt").write_text(
        "import canary_pyt\n"
        "canary_pyt.directives.copy('data.txt')\n"
        "canary_pyt.directives.depends_on('remove')\n"
    )
    (tmp_path / "canaryconf.py").write_text(READ_LOCK)
    canary(tmp_path, "run", ".")
    cp = canary(tmp_path, "status", "--json", "--outcome", "all")
    (job,) = [j for j in json.loads(cp.stdout) if j["name"] == "case"]
    assert job["status"]["outcome"] == "BROKEN"
    assert "canary_runtest_finish" not in job["status"]["reason"]
    cp = canary(tmp_path, "query", "-j", job["id"])
    assert json.loads(cp.stdout)["measurements"]["seen.outcome"] == "BROKEN"


def test_a_repeated_job_keeps_in_its_lock_what_an_earlier_try_measured(tmp_path):
    tried = tmp_path / "tried"
    (tmp_path / "case.pyt").write_text(
        f"""\
import pathlib
import canary

if __name__ == "__main__":
    tried = pathlib.Path({str(tried)!r})
    if tried.exists():
        raise canary.TestFailed("before it measured")
    tried.touch()
    with canary.get_instance().open() as f:
        f.add_measurement("first.try", 1)
"""
    )
    canary(tmp_path, "run", "--repeat-until-fail=2", ".")
    cp = canary(tmp_path, "status", "--json", "--outcome", "all")
    (job,) = json.loads(cp.stdout)
    assert job["status"]["outcome"] == "FAILED"
    lock = json.loads(Path(job["exec_dir"], "testcase.lock").read_text())
    assert lock["measurements"]["first.try"] == 1
