# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``CANARY_EXECUTOR=forkserver``: a job is forked from a server that loaded the session's
configuration, and shares nothing else with the jobs before it."""

import contextlib
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from _canary.execution import forkserver_executor

pytestmark = pytest.mark.skipif(
    not forkserver_executor.available(), reason="needs the forkserver start method"
)

#: Records what a job finds, then changes it for any job that would share its process.
CANARYCONF = """\
import json
import os
import sys
from pathlib import Path

import canary
from _canary import config

RAN = []


@canary.hookimpl
def canary_runtest_start(case):
    found = {
        "ran": len(RAN),
        "leaked": [os.environ.get("LEAK"), hasattr(json, "leak"), "/leak" in sys.path],
        "mine": config.get("timeout:mine"),
        "session": os.environ.get("SESSION"),
        "server_loaded": "_canary.execution.forkserver_preload" in sys.modules,
    }
    with Path(__file__).with_name("found.jsonl").open("a") as file:
        file.write(json.dumps(found) + "\\n")
    RAN.append(case.name)
    os.environ["LEAK"] = "1"
    json.leak = True
    sys.path.append("/leak")
    config.set("timeout:mine", 0)
"""

#: Two sessions in one process, each with its own setting and environment.
TWO_SESSIONS = """\
import os

from _canary.main import main

for n in ("1", "2"):
    os.environ["SESSION"] = n
    assert main(["-c", f"timeout:mine:{n}", "run", "-w", "--workers=1", "."]) == 0
"""


def test_jobs_and_sessions_are_independent(tmp_path: Path) -> None:
    for name in ("a", "b", "c"):
        (tmp_path / f"{name}.pyt").write_text("")
    (tmp_path / "canaryconf.py").write_text(CANARYCONF)
    env = {**os.environ, "CANARY_EXECUTOR": "forkserver"}
    argv = [sys.executable, "-c", TWO_SESSIONS]
    cp = subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert cp.returncode == 0, cp.stdout + cp.stderr
    found = [json.loads(line) for line in (tmp_path / "found.jsonl").read_text().splitlines()]
    clean = {"ran": 0, "leaked": [None, False, False], "server_loaded": True}
    assert found == [{**clean, "mine": float(n), "session": n} for n in "111222"]


def run(root: Path, canaryconf: str, jobs: int, **env: str) -> tuple[int, str]:
    """The exit code and output of a run of *jobs* jobs."""
    for n in range(jobs):
        (root / f"t{n}.pyt").write_text("")
    (root / "canaryconf.py").write_text(canaryconf)
    argv = [sys.executable, "-m", "canary", "run", "--workers=1", "."]
    env = {**os.environ, "CANARY_EXECUTOR": "forkserver", **env}
    # Not a pipe, whose end waits for every process that holds it.
    with open(root / "out.txt", "w") as out:
        cp = subprocess.run(argv, cwd=root, env=env, stdout=out, stderr=out, timeout=60)
    return cp.returncode, (root / "out.txt").read_text()


LEAVES_A_PROCESS = """\
import os
import time
from multiprocessing import resource_tracker
from pathlib import Path

import canary


@canary.hookimpl
def canary_runtest_finish(case):
    if (pid := os.fork()) == 0:
        # Some releases of Python 3.12 to 3.14 wait at exit for whoever holds this (gh-146313).
        if (fd := resource_tracker._resource_tracker._fd) is not None:
            os.close(fd)
        time.sleep(300)
        os._exit(0)
    Path(os.environ["LEFT"]).write_text(str(pid))
"""


def test_a_session_does_not_wait_for_a_process_a_hook_left(tmp_path: Path) -> None:
    left = tmp_path / "left"
    try:
        returncode, output = run(tmp_path, LEAVES_A_PROCESS, 1, LEFT=str(left))
        assert returncode == 0, output
    finally:
        if left.exists():
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(left.read_text()), signal.SIGKILL)


KILLS_THE_SERVER = """\
import os
import signal
from pathlib import Path

import canary


@canary.hookimpl
def canary_runtest_finish(case):
    killed = Path(os.environ["KILLED"])
    if not killed.exists():
        killed.touch()
        os.kill(os.getppid(), signal.SIGKILL)
"""


def test_jobs_run_after_the_fork_server_died(tmp_path: Path) -> None:
    _, output = run(tmp_path, KILLS_THE_SERVER, 4, KILLED=str(tmp_path / "killed"))
    # The job that was running may have been stopped with the server.
    assert output.count("result=SUCCESS") >= 3, output
