# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""A job's own writes to its lock file (``TestInstance.open``) survive canary's saves."""

import getpass
import hashlib
import json
import shutil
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
        f.add_record("software", {{"name": "solver", "version": "2026.2"}})
        f.add_record("note", {{"text": "from an agent"}}, author="Claude")
    {after}

if __name__ == "__main__":
    sys.exit(test())
"""

AFTER = {
    "pass": "pass",
    "fail": "raise canary.TestFailed('on purpose')",
    "timeout": "raise canary.TestTimedOut('on purpose')",
}


def git(cwd: Path, *args: str) -> None:
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run([*cmd, *args], cwd=cwd, check=True, capture_output=True)


def select(cwd: Path, sql: str) -> list[dict]:
    """The rows of the SQL SELECT *sql* on the workspace of *cwd*."""
    from _canary.workspace.workspace import Workspace

    return Workspace.load(cwd).db.select(sql)


def canary(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    argv = [sys.executable, "-m", "canary", *args]
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=120)


@pytest.mark.skipif(shutil.which("git") is None, reason="git not on PATH")
@pytest.mark.parametrize(
    "ending,outcome", [("pass", "SUCCESS"), ("fail", "FAILED"), ("timeout", "TIMEOUT")]
)
def test_writes_from_inside_a_job_survive_the_parents_saves(tmp_path, ending, outcome):
    text = BODY.format(after=AFTER[ending])
    (tmp_path / "case.pyt").write_text(text)
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "case.pyt")
    git(tmp_path, "commit", "-q", "-m", "init")

    canary(tmp_path, "-p", "canary_git", "run", ".")
    cp = canary(tmp_path, "status", "--json", "--outcome", "all", "--full-ids")
    assert cp.returncode == 0, cp.stderr
    (job,) = json.loads(cp.stdout)
    cp = canary(tmp_path, "query", "-j", job["id"], "--clean")
    assert cp.returncode == 0, cp.stderr
    doc = json.loads(cp.stdout)

    assert job["status"]["outcome"] == outcome
    assert doc["measurements"]["job.answer"] == 42
    by_kind = {r["kind"]: r for r in doc["records"]}
    assert set(by_kind) == {"file", "software", "note"}
    assert by_kind["file"]["author"] == "canary_git"
    assert by_kind["file"]["record"]["sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert by_kind["software"]["author"] == getpass.getuser()
    assert by_kind["software"]["record"] == {"name": "solver", "version": "2026.2"}
    assert by_kind["note"]["author"] == "Claude"
    assert len({r["id"] for r in doc["records"]}) == 3

    sql = "SELECT kind, author FROM records ORDER BY kind"
    assert select(tmp_path, sql) == [
        {"kind": "file", "author": "canary_git"},
        {"kind": "note", "author": "Claude"},
        {"kind": "software", "author": getpass.getuser()},
    ]

    Path(job["exec_dir"], "testcase.lock").unlink()
    assert job_document(job["id"], start=tmp_path)["records"] == doc["records"]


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
