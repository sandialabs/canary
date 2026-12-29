# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Every command exits 3 for a job or session that does not exist, and 5 when it is misused."""

import subprocess
import sys

import pytest


def canary(cwd, *args):
    return subprocess.run(
        [sys.executable, "-m", "canary", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )


@pytest.fixture(scope="module")
def workspace(tmp_path_factory):
    root = tmp_path_factory.mktemp("exit-codes")
    (root / "case.pyt").write_text("def test():\n    pass\n")
    assert canary(root, "run", ".").returncode == 0
    return root


@pytest.mark.parametrize("command", ["info", "location", "log", "query", "status"])
@pytest.mark.parametrize("name", ["zz", "zz*", "zz@LATEST", "case@1999", "session:1999"])
def test_a_name_that_does_not_exist(workspace, command, name):
    cp = canary(workspace, command, name)
    assert cp.returncode == 3, cp.stderr


@pytest.mark.parametrize(
    "args",
    [
        ("annotate", "zz", "text"),
        ("describe", "zz"),
        ("edit", "zz"),
        ("epic", "show", "e-0"),
        ("info", "-t", "zz"),
        ("measurement", "zz"),
        ("rebaseline", "zz"),
        ("rm", "zz"),
        ("run", "zz"),
        ("tag", "new", "zz"),
    ],
    ids=lambda args: args[0],
)
def test_an_argument_that_does_not_exist(workspace, args):
    cp = canary(workspace, *args)
    assert cp.returncode == 3, cp.stderr


@pytest.mark.parametrize(
    "command", ["cdash", "config", "dist", "fetch", "flux", "hpc", "runhook", "server", "view"]
)
def test_a_missing_subcommand(tmp_path, command):
    cp = canary(tmp_path, command)
    assert cp.returncode == 5 and "arguments are required: " in cp.stderr, cp.stderr


@pytest.mark.parametrize(
    "args",
    [
        ("config", "set", "debug"),
        ("hpc", "run", "."),
        ("run", "--bogus"),
        ("run", "-b", "nonsense=1", "."),
        ("tag", "-m", "text"),
    ],
    ids=" ".join,
)
def test_a_misuse(tmp_path, args):
    cp = canary(tmp_path, *args)
    assert cp.returncode == 5, cp.stderr
