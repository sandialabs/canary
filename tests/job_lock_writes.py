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
    cp = canary(tmp_path, "status", "--json", "--outcome", "all", "--full-ids")
    assert cp.returncode == 0, cp.stderr
    (job,) = json.loads(cp.stdout)
    cp = canary(tmp_path, "query", "-j", job["id"], "--clean")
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
    cp = canary(tmp_path, "status", "--json", "--outcome", "all", "--full-ids")
    (down,) = [j for j in json.loads(cp.stdout) if j["name"] == "down"]
    cp = canary(tmp_path, "query", "-j", down["id"], "--clean")
    assert json.loads(cp.stdout)["measurements"]["combined"] == 7
