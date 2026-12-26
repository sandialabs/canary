# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""A job's ``canaryconf.py`` is found where its directory is on this machine: a workspace
used from another host or moved, and ``paths:remap``; a directory not found is warned of."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

JOB = 'import sys\nif __name__ == "__main__":\n    sys.exit(0)\n'
CONF = """\
import os
import canary
@canary.hookimpl
def canary_runtest_finish(case):
    case.add_measurement(os.environ["MEASURE"], 1)
"""


def canary(cwd: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "canary", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=os.environ | {"MEASURE": "ran"} | env,
    )


def replay(root: Path, name: str, *jobs: str) -> subprocess.CompletedProcess:
    """``runhook canary_runtest_finish`` on *jobs* (``job``), recording the measurement
    *name*."""
    scope = [arg for job in jobs or ("job",) for arg in ("-j", job)]
    run = canary(root, "runhook", "canary_runtest_finish", *scope, MEASURE=name)
    assert run.returncode == 0, run.stderr
    return run


def measurements(root: Path, job: str = "job") -> dict:
    run = canary(root, "query", "-j", job, "measurements")
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


@pytest.fixture
def moved(tmp_path: Path) -> Path:
    """A workspace whose job (with a canaryconf.py) ran at host/project, now at c/projects."""
    host = tmp_path / "host" / "project"
    (host / "study").mkdir(parents=True)
    (host / "study" / "job.pyt").write_text(JOB)
    (host / "study" / "canaryconf.py").write_text(CONF)
    (host / "other").mkdir()
    (host / "other" / "sibling.pyt").write_text(JOB)
    assert canary(host, "run", "-w", ".").returncode == 0
    (tmp_path / "c").mkdir()
    root = tmp_path / "c" / "projects"
    host.rename(root)
    return root


def test_a_replay_on_another_host_runs_the_jobs_canaryconf_hooks(moved):
    replay(moved, "replayed")
    assert "replayed" in json.dumps(measurements(moved))


def test_paths_remap_says_where_a_jobs_directory_is(moved, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    shutil.move(moved / "study", elsewhere)
    run = replay(moved, "unmapped")
    assert "(1 job(s)) is not found on this machine, so any canaryconf.py hooks" in run.stderr
    assert "paths:remap" in run.stderr
    assert "unmapped" not in json.dumps(measurements(moved))
    recorded = str(tmp_path / "host" / "project" / "study")
    config = {"canary": {"paths": {"remap": [{"from": recorded, "to": str(elsewhere)}]}}}
    (moved / ".canary" / "etc" / "config.json").write_text(json.dumps(config))
    run = replay(moved, "mapped")
    assert "not found on this machine" not in run.stderr, run.stderr
    assert '"mapped"' in json.dumps(measurements(moved))


def test_a_moved_jobs_hooks_stay_in_its_own_directory(moved):
    replay(moved, "replayed", "job", "sibling")
    assert "replayed" in json.dumps(measurements(moved))
    assert "replayed" not in json.dumps(measurements(moved, "sibling"))
