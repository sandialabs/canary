# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``MeasuredProcess.wait_for_exit`` wakes when the process exits, not at a polling tick."""

import subprocess
import sys
import time

from _canary.execution.launcher import MeasuredProcess


def measured(*args: str) -> MeasuredProcess:
    mp = MeasuredProcess(lambda: subprocess.Popen([sys.executable, "-c", *args]), name="t")
    mp.start()
    return mp


def test_wait_for_exit_returns_as_the_process_exits():
    mp = measured("import time; time.sleep(0.2)")
    start = time.monotonic()
    while mp.poll() is None:
        mp.wait_for_exit(timeout=5.0)
    # Popen.wait(timeout=...) slept up to 50 ms at a time; here the exit wakes the wait.
    assert time.monotonic() - start < 2.0
    assert mp.returncode == 0


def test_wait_for_exit_gives_up_after_its_timeout():
    mp = measured("import time; time.sleep(30)")
    try:
        start = time.monotonic()
        mp.wait_for_exit(timeout=0.1)
        assert mp.poll() is None
        assert 0.05 < time.monotonic() - start < 5.0
    finally:
        mp.kill_tree()
    assert mp.poll() is not None
