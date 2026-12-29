# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Canary prints only the message of an error in a hook; the log has its traceback."""

import json

import pytest

from _canary.testing import CanaryCommand
from _canary.util.filesystem import working_dir

CONF = """\
import canary


def deep(x, i):
    raise RuntimeError("no scratch space", x[i])


@canary.hookimpl(tryfirst=True)
def {hook}({arg}):
    deep([0], 0)
"""


def run(root, hook: str, arg: str) -> str:
    """What ``canary run`` prints when *hook* raises an error."""
    (root / "a.pyt").write_text("")
    (root / "canaryconf.py").write_text(CONF.format(hook=hook, arg=arg))
    cp = CanaryCommand("run")(".", check=False, capture_output=True, text=True)
    return cp.stdout + cp.stderr


@pytest.mark.parametrize("hook", ["canary_runtest_start", "canary_runtest"])
def test_canary_log_prints_the_traceback_of_a_job_that_could_not_run(tmp_path, hook):
    with working_dir(str(tmp_path)):
        screen = run(tmp_path, hook, "case")
        log = CanaryCommand("log")("LATEST", capture_output=True, text=True).stdout
    assert "no scratch space" in screen and "Traceback" not in screen
    assert ", in deep\n" in log and 'raise RuntimeError("no scratch space", x[i])' in log


def test_the_workspace_log_has_the_traceback_of_an_error_before_the_session(tmp_path):
    with working_dir(str(tmp_path)):
        screen = run(tmp_path, "canary_sessionstart", "session")
    assert "no scratch space" in screen and "Traceback" not in screen
    lines = (tmp_path / ".canary/var/log/canary.0.log").read_text().splitlines()
    (exception,) = [r["exception"] for r in map(json.loads, lines) if "exception" in r]
    assert ", in deep\n" in exception
