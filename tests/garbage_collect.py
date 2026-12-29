# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _canary.app.gc import removable_files

SOLVE = """\
import os
if __name__ == "__main__":
    os.makedirs("out/deep", exist_ok=True)
    for name in ("out/deep/field.dat", "result.txt"):
        with open(name, "w") as file:
            file.write("0" * 1000)
"""
INTERRUPTED = """\
import os, signal
if __name__ == "__main__":
    os.kill(os.getppid(), signal.SIGTERM)
"""
PLOT = """\
import canary_pyt
canary_pyt.directives.depends_on("solve")
canary_pyt.directives.link("mesh.g")
if __name__ == "__main__":
    open("plot.png", "w").close()
"""
RECORD = {"testcase.lock", "env.json", "canary-out.txt"}


def canary(cwd: Path, *args: str) -> str:
    argv = [sys.executable, "-m", "canary", *args]
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=120).stdout


@pytest.fixture
def study(tmp_path: Path) -> Path:
    (tmp_path / "solve.pyt").write_text(SOLVE)
    (tmp_path / "plot.pyt").write_text(PLOT)
    (tmp_path / "mesh.g").write_text("mesh")
    canary(tmp_path, "run", ".")
    return tmp_path


def files(root: Path, job: str) -> list[set[str]]:
    """The files of each run of *job*, oldest first."""
    runs = sorted((root / ".canary/sessions").glob(f"*/{job}/testcase.lock"))
    return [
        {str(p.relative_to(lock.parent)) for p in lock.parent.rglob("*") if not p.is_dir()}
        for lock in runs
    ]


def test_an_earlier_run_keeps_its_inputs_lock_and_logs(study):
    canary(study, "run", "--only", "all", ".")
    before = files(study, "solve") + files(study, "plot")
    out = canary(study, "gc", "--dry-run")
    assert "Would remove 2 files (2.0 kB) of solve " in out
    assert files(study, "solve") + files(study, "plot") == before

    assert canary(study, "gc") == out.replace("Would remove", "Removed")
    solve, plot = files(study, "solve"), files(study, "plot")
    assert solve == [RECORD | {"solve.pyt"}, before[1]]
    assert plot == [RECORD | {"plot.pyt", "mesh.g"}, before[3]]
    assert not list((study / ".canary/sessions").glob("*/solve/out"))[1:]

    assert "canary gc removed 2 files (2.0 kB)" in canary(study, "annotate", "solve")
    assert canary(study, "gc") == "Removed 0 bytes from 0 runs\n"


def test_an_interrupted_rerun_does_not_supersede(study):
    before = files(study, "solve")
    (study / "solve.pyt").write_text(INTERRUPTED)
    canary(study, "run", "--only", "all", "solve.pyt")
    status = json.loads(canary(study, "status", "--json", "--outcome", "all"))
    assert {j["name"]: j["status"]["category"] for j in status}["solve"] == "ABORTED"
    canary(study, "gc")
    assert files(study, "solve")[:1] == before


def test_a_run_that_another_jobs_latest_run_used_is_kept(study):
    before = files(study, "solve")
    canary(study, "run", "--only", "all", "solve.pyt")
    assert canary(study, "gc") == "Removed 0 bytes from 0 runs\n"
    assert files(study, "solve")[:1] == before


def test_only_outputs_that_are_not_artifacts_are_removable(tmp_path):
    inputs = [("copy", "x/../data"), ("copy", "a.pyt"), ("baseline", "written.exo")]
    lock = {
        "status": {"category": "PASS", "outcome": "SUCCESS", "reason": None, "exit_code": 0},
        "spec": {
            "stdout": "out.txt",
            "stderr": None,
            "artifacts": [
                {"pattern": "*.csv", "when": "on_success"},
                {"pattern": "plots", "when": "always"},
                {"pattern": "latest.exo", "when": "always"},
                {"pattern": "core*", "when": "on_failure"},
            ],
        },
        "measurements": {"inputs": [{"kind": kind, "dest": dest} for kind, dest in inputs]},
    }
    own = ("a.pyt", "out.txt", "out.txt.1", "data/in.dat", "inner/testcase.lock")
    names = (*own, "deep/table.csv", "plots/a.png", "step2.exo", "written.exo", "core.1")
    for name in names:
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).touch()
    (tmp_path / "latest.exo").symlink_to("step2.exo")
    (tmp_path / "elsewhere").symlink_to(tmp_path / "inner")
    assert removable_files(tmp_path) == {}  # no lock
    (tmp_path / "testcase.lock").write_text(json.dumps(lock))
    assert set(removable_files(tmp_path)) == {
        tmp_path / name for name in ("elsewhere", "written.exo", "core.1")
    }


def test_a_rerun_that_could_not_run_does_not_supersede(study):
    before = files(study, "plot")
    (study / "mesh.g").unlink()
    canary(study, "run", "--only", "all", "plot.pyt")
    canary(study, "gc")
    assert files(study, "plot")[:1] == before


def test_the_upstream_beside_a_job_run_in_place_is_kept(study):
    before = files(study, "solve")
    canary(study, "run", "--only", "all", "solve.pyt")
    canary(study, "run", "TestResults/plot")
    canary(study, "gc")
    assert files(study, "solve")[:1] == before


def test_nothing_is_removed_while_the_latest_runs_files_are_missing(study):
    before = files(study, "solve")
    canary(study, "run", "--only", "all", ".")
    latest = max((study / ".canary/sessions").iterdir())
    shutil.rmtree(latest / "solve")
    canary(study, "gc")
    assert files(study, "solve") == before
