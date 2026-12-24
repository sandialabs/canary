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
    log = canary(new, "location", "-j", "down", "--log").stdout.strip()
    assert Path(log).is_file() and Path(log).is_relative_to(new)
    rows = json.loads(canary(new, "status", "--json", "--outcome", "all", "--full-ids").stdout)
    (row,) = [row for row in rows if row["name"] == "down"]
    assert Path(row["exec_dir"]) == second / "down"


def test_lock_with_an_absolute_root_is_rebased_to_where_it_is(moved):
    """Older canary stored the session directory; a moved lock ignores it."""
    new, first, second = moved
    path = lock(second, "down")
    data = json.loads(path.read_text())
    data["workspace"]["root"] = "/nowhere/.canary/sessions/" + second.name
    upstream = data["upstream"][data["dependencies"][0]["job"]["id"]]
    upstream["workspace"]["root"] = "/nowhere/" + first.name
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


INPUTS = """\
import canary_pyt
canary_pyt.directives.copy(src="a/data.txt", dst="a_data.txt")
canary_pyt.directives.copy(src="b/data.txt", dst="b_data.txt")
canary_pyt.directives.link("tree")
canary_pyt.directives.baseline(src="out.txt", dst="gold.txt")
if __name__ == "__main__":
    open("out.txt", "w").write("ok\\n")
"""


def make_inputs_tree(root: Path) -> None:
    root.mkdir(parents=True)
    (root / "t.pyt").write_text(INPUTS)
    for name in ("a", "b"):
        (root / name).mkdir()
        (root / name / "data.txt").write_text(f"{name}\n")
    (root / "tree").mkdir()
    (root / "tree" / "x.txt").write_text("x\n")
    (root / "gold.txt").write_text("ok\n")


def delete_sources(root: Path) -> None:
    for item in root.iterdir():
        if item.name not in (".canary", "TestResults"):
            shutil.rmtree(item) if item.is_dir() else item.unlink()


def test_inputs_of_a_moved_workspace_are_looked_for_where_they_moved(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    make_inputs_tree(old)
    run = canary(old, "run", "-w", ".")
    assert run.returncode == 0, run.stdout + run.stderr
    shutil.move(old, new)
    assert json.loads(canary(new, "info", "-j", "t", "--json").stdout)["missing_inputs"] == []

    delete_sources(new)
    missing = json.loads(canary(new, "info", "-j", "t", "--json").stdout)["missing_inputs"]
    by_dest = {item["dest"]: item for item in missing}
    assert set(by_dest) == {"t.pyt", "a_data.txt", "b_data.txt", "tree", "out.txt"}
    assert by_dest["out.txt"]["kind"] == "baseline"
    for item in missing:
        assert item["recorded_source"].startswith(str(old))
        assert item["source"].startswith(str(new)), item  # moved with the workspace
        assert item["snapshot"] is None

    session = json.loads(canary(new, "info", "-s", "latest", "--json").stdout)["missing_inputs"]
    assert {(item["name"], item["dest"]) for item in session} == {("t", dest) for dest in by_dest}


def test_snapshot_inputs_is_accepted_and_warns_that_it_does_nothing(tmp_path):
    root = tmp_path / "ws"
    make_inputs_tree(root)
    run = canary(root, "run", "-w", "--snapshot-inputs", "all", ".")
    assert run.returncode == 0, run.stdout + run.stderr
    assert (
        "--snapshot-inputs=all is deprecated and will be removed in January 2028: it does nothing"
        in run.stdout + run.stderr
    )
    assert not list(root.glob("TestResults/**/.canary/inputs"))


def test_source_outside_the_workspace_moves_by_a_remap_rule(tmp_path):
    src, ws = tmp_path / "src", tmp_path / "ws"
    make_inputs_tree(src)
    ws.mkdir()
    assert canary(ws, "run", "-w", str(src)).returncode == 0
    moved = tmp_path / "moved-src"
    shutil.move(src, moved)

    def location(*flags):
        return Path(canary(ws, "location", *flags, "-j", "t").stdout.strip())

    assert location("--input") == src / "t.pyt"  # not inferable: the workspace was not in it
    rule = {"canary": {"paths": {"remap": [{"from": str(src), "to": str(moved)}]}}}
    (ws / ".canary" / "etc/config.json").write_text(json.dumps(rule))
    assert location("--input") == moved / "t.pyt"
    assert location("--source") == moved
    assert location("--input", "--remap", "none") == src / "t.pyt"
    assert json.loads(canary(ws, "info", "-j", "t", "--json").stdout)["missing_inputs"] == []


def test_a_moved_workspace_keeps_its_jobs_ids(moved):
    new, first, second = moved
    before = json.loads(canary(new, "info", "-j", "down", "--json").stdout)
    run = canary(new, "run", "--only", "all", "down.pyt")
    assert run.returncode == 0, run.stdout + run.stderr
    after = json.loads(canary(new, "info", "-j", "down", "--json").stdout)
    assert after["id"] == before["id"]
    assert len(after["runs"]) == len(before["runs"]) + 1 == 3
