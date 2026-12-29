# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Tests of ``MeasuredProcess.wait_for_exit``."""

import subprocess
import sys
import time

from _canary.execution.launcher import MeasuredProcess


def measured(*args: str) -> MeasuredProcess:
    mp = MeasuredProcess(lambda: subprocess.Popen([sys.executable, "-c", *args]), name="t")
    mp.start()
    return mp


def test_wait_for_exit_does_not_poll(monkeypatch):
    mp = measured("import time; time.sleep(0.2)")
    sleeps = []
    monkeypatch.setattr(time, "sleep", sleeps.append)  # Popen.wait(timeout=...) polls with it
    mp.wait_for_exit(timeout=30.0)
    assert sleeps == []
    assert mp.poll() == 0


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
