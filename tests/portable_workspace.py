# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""A workspace's own paths are relative, so it can move; old absolute locks still read."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _canary.core.testinst import load_instance

UP = 'if __name__ == "__main__":\n    open("out.txt", "w").write("from up\\n")\n'
DOWN = """\
import os, canary, canary_pyt
canary_pyt.directives.depends_on("up")
if __name__ == "__main__":
    dep = canary.get_instance().dependencies[0]
    print(open(os.path.join(dep.working_directory, "out.txt")).read())
"""


def canary(cwd, *args):
    cmd = [sys.executable, "-m", "canary", *args]
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


def lock(session_dir: Path, name: str) -> Path:
    return session_dir / name / "testcase.lock"


@pytest.fixture
def moved(tmp_path):
    """up and down in one session, down alone in a second; then the tree is moved."""
    old = tmp_path / "old"
    old.mkdir()
    (old / "up.pyt").write_text(UP)
    (old / "down.pyt").write_text(DOWN)
    assert canary(old, "run", "-w", ".").returncode == 0
    assert canary(old, "run", "--only", "all", "down.pyt").returncode == 0
    new = tmp_path / "new"
    shutil.move(old, new)
    first, second = sorted((new / ".canary" / "sessions").iterdir())
    return new, first, second


def test_session_and_job_locks_name_no_workspace_path(moved):
    new, first, second = moved
    data = json.loads((second / "session.lock").read_text())
    assert "prefix" not in data
    for session, name in ((first, "up"), (first, "down"), (second, "down")):
        space = json.loads(lock(session, name).read_text())["workspace"]
        assert set(space) - {"__type__"} == {"path", "session"}, space


def test_moved_lock_resolves_the_job_and_its_upstream_from_another_session(moved):
    new, first, second = moved
    instance = load_instance(lock(second, "down"))
    assert Path(instance.working_directory) == second / "down"
    (dep,) = instance.dependencies
    assert Path(dep.working_directory) == first / "up"
    assert (Path(dep.working_directory) / "out.txt").read_text() == "from up\n"


def test_moved_workspace_prints_paths_that_resolve(moved):
    new, first, second = moved
    log = canary(new, "location", "-l", "down").stdout.strip()
    assert Path(log).is_file() and Path(log).is_relative_to(new)
    (row,) = json.loads(canary(new, "query", "jobs", "--where", "name==down").stdout)
    assert Path(row["exec_dir"]) == second / "down"


def test_lock_with_an_absolute_root_is_rebased_to_where_it_is(moved):
    """Older canary stored the session directory; a moved lock ignores it."""
    new, first, second = moved
    path = lock(second, "down")
    data = json.loads(path.read_text())
    data["workspace"]["root"] = "/nowhere/.canary/sessions/" + second.name
    data["dependencies"][0]["job"]["workspace"]["root"] = "/nowhere/" + first.name
    path.write_text(json.dumps(data))
    instance = load_instance(path)
    assert Path(instance.working_directory) == second / "down"
    assert Path(instance.dependencies[0].working_directory) == first / "up"


def test_exec_prefix_job_reads_an_upstream_from_an_earlier_session(moved, tmp_path):
    new, first, second = moved
    prefix = tmp_path / "prefix"
    prefix.mkdir()
    run = canary(new, "run", "--only", "all", "--exec-prefix", str(prefix), "down.pyt")
    assert run.returncode == 0, run.stdout + run.stderr
