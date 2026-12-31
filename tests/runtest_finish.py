# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``canary_runtest_finish`` runs for every job whose setup was attempted."""

import json

from _canary.testing import CanaryCommand
from _canary.util.filesystem import working_dir

CONF = """\
from pathlib import Path

import canary

FINISHED = Path({finished!r})


@canary.hookimpl
def canary_runtest_start(case):
    if case.name == "broken":
        raise RuntimeError("no scratch space")


@canary.hookimpl(tryfirst=True)
def canary_runtest(case):
    if case.name == "erred":
        raise RuntimeError("launcher crashed")


@canary.hookimpl
def canary_runtest_finish(case):
    with open(FINISHED, "a") as fh:
        fh.write(case.name + "\\n")
    if case.name == "erred":
        raise RuntimeError("cleanup failed too")
    if case.name == "exits":
        raise SystemExit(0)
"""


def test_finish_hooks_run_after_a_failed_setup_or_run_and_keep_the_failure(tmp_path):
    finished = tmp_path / "finished.txt"
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "canaryconf.py").write_text(CONF.format(finished=str(finished)))
    for name in ("broken", "erred", "exits", "ok"):
        (tmp_path / "t" / f"{name}.pyt").write_text("")
    with working_dir(str(tmp_path)):
        CanaryCommand("run")("-w", "t", check=False)
    locks = (tmp_path / ".canary" / "sessions").glob("*/*/testcase.lock")
    rows = {lock.parent.name: json.loads(lock.read_text())["status"] for lock in locks}
    assert sorted(finished.read_text().split()) == ["broken", "erred", "exits", "ok"]
    assert rows["broken"]["outcome"] == "BROKEN"
    assert rows["broken"]["reason"].startswith("Test setup failed: RuntimeError: no scratch space")
    assert rows["erred"]["outcome"] == "ERROR"
    assert rows["erred"]["reason"].startswith(
        "Test execution failed: RuntimeError: launcher crashed"
    )
    assert "cleanup failed too" in rows["erred"]["reason"]
    assert rows["exits"]["outcome"] == "PASS_WITH_ERRORS"
    assert rows["exits"]["reason"] == "canary_runtest_finish hook failed: SystemExit: 0"
    assert rows["ok"]["outcome"] == "SUCCESS"
