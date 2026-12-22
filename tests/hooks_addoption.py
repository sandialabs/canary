# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Tests for the canary_addoption hook.

Verifies that a plugin implementing canary_addoption can register CLI arguments
that are then available on the parsed namespace.
"""

import pluggy
import pytest

import canary

hookspec = pluggy.HookspecMarker("canary")
hookimpl = pluggy.HookimplMarker("canary")


class Spec:
    @hookspec
    def canary_addoption(self, parser) -> None:
        """Allow plugins to add CLI options."""


class Plugin:
    @hookimpl
    def canary_addoption(self, parser: canary.Parser) -> None:
        parser.add_plugin_argument(
            "--tolerance",
            help="Tolerance when analyzing results against a baseline",
            type=float,
            default=1e-8,
        )


def test_plugin_registered_argument_default_value() -> None:
    """A plugin-registered argument is present with its default after parsing []."""
    pm = pluggy.PluginManager("canary")
    pm.add_hookspecs(Spec)
    pm.register(Plugin())

    parser = canary.Parser()
    pm.hook.canary_addoption(parser=parser)

    ns = parser.parse_args([])
    assert ns.tolerance == pytest.approx(1e-8)


def test_plugin_registered_argument_accepts_override() -> None:
    """A plugin-registered argument accepts a value passed on the command line."""
    pm = pluggy.PluginManager("canary")
    pm.add_hookspecs(Spec)
    pm.register(Plugin())

    parser = canary.Parser()
    pm.hook.canary_addoption(parser=parser)

    ns = parser.parse_args(["--tolerance", "1e-6"])
    assert ns.tolerance == pytest.approx(1e-6)


PLUGIN = """\
import canary


@canary.hookimpl
def canary_addoption(parser):
    parser.add_argument("--tolerance", command="run", type=float, default=1e-8)


@canary.hookimpl
def canary_runtest_start(case):
    with open(case.workspace.dir / "tolerance.txt", "w") as fh:
        fh.write(repr(canary.config.getoption("tolerance")))
"""


def test_a_plugin_reads_its_option_where_the_jobs_run(tmp_path) -> None:
    """``getoption`` answers a plugin's own option in the processes that run the jobs."""
    import os

    from _canary.testing import CanaryCommand

    (tmp_path / "tolplugin.py").write_text(PLUGIN)
    (tmp_path / "t.pyt").write_text("if __name__ == '__main__':\n    pass\n")
    env = {**os.environ, "PYTHONPATH": f"{tmp_path}{os.pathsep}{os.environ.get('PYTHONPATH', '')}"}
    run = CanaryCommand("run")
    run.add_default_args("-p", "tolplugin")
    cp = run(
        "-w", "--tolerance", "1e-6", ".", cwd=tmp_path, env=env, capture_output=True, text=True
    )
    assert cp.returncode == 0, cp.stderr
    (session,) = (tmp_path / ".canary" / "sessions").iterdir()
    assert (session / "t" / "tolerance.txt").read_text() == "1e-06"
