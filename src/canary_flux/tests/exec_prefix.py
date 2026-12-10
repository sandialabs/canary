# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``--exec-prefix`` with ``canary flux run``: set aside in the parent, put back in each job.

Flux is faked: the allocation is a no-op and the backend runs each submitted
``python3 -m canary_flux.exec`` command line in a subprocess.
"""

import contextlib
import json
import os
import shlex
import subprocess
import sys
import types
from pathlib import Path

import hpc_connect
import pytest

from _canary.testing import CanaryCommand
from _canary.util.filesystem import working_dir

BODY = """\
import os
import sys

def test():
    with open("out.txt", "w") as fh:
        fh.write(os.getcwd())
    return 0

if __name__ == "__main__":
    sys.exit(test())
"""


class FakeFuture:
    def __init__(self, returncode: int) -> None:
        self.returncode = returncode

    def done(self) -> bool:
        return True

    def result(self) -> int:
        return self.returncode

    def proc_info(self, timeout: float = 0) -> dict:
        return {}

    def cancel(self) -> bool:
        return False


class FakeSubmitter:
    def submit(self, spec, exclusive=False):
        env = dict(os.environ)
        env.update({k: v for k, v in spec.env.items() if v is not None})
        with open(spec.output, "w") as out:
            cp = subprocess.run(
                shlex.split(spec.commands[0]), env=env, cwd=spec.workspace, stdout=out, stderr=out
            )
        return FakeFuture(cp.returncode)


class FakeBackend:
    name = "flux"
    node_count = 1

    def resource_types(self):
        return ["cpus"]

    def count_per_node(self, rtype):
        return 4 if rtype in ("cpu", "cpus") else 0

    def submission_manager(self):
        return FakeSubmitter()


class FakeAllocation:
    def __init__(self, nodes: int) -> None:
        self.nodes = nodes

    @contextlib.contextmanager
    def open(self, args, timeout=None):
        yield types.SimpleNamespace(jobid="f1", uri="local://fake")


@pytest.mark.parametrize("source", ["option", "environment"])
def test_flux_run_forwards_exec_prefix(source, tmp_path, monkeypatch):
    monkeypatch.setattr(hpc_connect, "get_backend", lambda name, **kwargs: FakeBackend())
    allocation = types.ModuleType("hpcc_flux.allocation")
    setattr(allocation, "FluxAllocation", FakeAllocation)
    monkeypatch.setitem(sys.modules, "hpcc_flux", types.ModuleType("hpcc_flux"))
    monkeypatch.setitem(sys.modules, "hpcc_flux.allocation", allocation)
    monkeypatch.setenv("FAST_ROOT", str(tmp_path))
    prefix = tmp_path / "fast"
    src = tmp_path / "src"
    with working_dir(str(src), create=True):
        for i in range(2):
            Path(f"test_{i}.pyt").write_text(BODY)
        flux = CanaryCommand("flux", in_process=True)
        # Quoted env var: expanded where the job runs, not in the parent.
        if source == "option":
            cp = flux("run", "-w", "--exec-prefix=$FAST_ROOT/fast", ".")
        else:
            env = {**os.environ, "CANARY_EXEC_PREFIX": "$FAST_ROOT/fast"}
            cp = flux("run", "-w", ".", env=env)
        assert cp.returncode == 0, cp.stdout

        session = sorted(Path(".canary/sessions").iterdir())[-1]
        data = json.loads((session / "config.json").read_text())["data"]
        assert data["flux"]["exec_prefix"] == "$FAST_ROOT/fast"
        assert "exec_prefix" not in data  # the parent does not redirect
        for i in range(2):
            job_dir = session / f"test_{i}"
            ran_in = Path((job_dir / "out.txt").read_text())
            assert ran_in.is_relative_to(prefix / "canary"), ran_in
            assert ran_in.name == f"test_{i}"
            assert str(prefix) not in (job_dir / "testcase.lock").read_text()
            assert Path(os.readlink(Path("TestResults") / f"test_{i}")) == job_dir.absolute()


OPTION_PLUGIN = """\
import os
import canary


@canary.hookimpl
def canary_addoption(parser):
    parser.add_argument(
        "--probe-count", dest="probe_count", type=int, command="flux::run", group="probe",
        help="N",
    )


@canary.hookimpl
def canary_runteststart(case):
    with open(os.path.join(os.environ["PROBE_DIR"], case.name + ".probe"), "w") as fh:
        fh.write(str(canary.config.getoption("probe_count")))
"""


def test_a_flux_job_reads_the_options_of_the_run(tmp_path, monkeypatch):
    """A plugin's ``canary flux run`` option reaches the jobs, which run in their own
    processes (``canary_flux.exec``) from the configuration the run wrote."""
    monkeypatch.setattr(hpc_connect, "get_backend", lambda name, **kwargs: FakeBackend())
    allocation = types.ModuleType("hpcc_flux.allocation")
    setattr(allocation, "FluxAllocation", FakeAllocation)
    monkeypatch.setitem(sys.modules, "hpcc_flux", types.ModuleType("hpcc_flux"))
    monkeypatch.setitem(sys.modules, "hpcc_flux.allocation", allocation)
    monkeypatch.setenv("PROBE_DIR", str(tmp_path))
    # Tests share sys.modules in-process; setitem first so the undo also removes
    # the module this test imports.
    monkeypatch.setitem(sys.modules, "probe_plugin_flux", None)
    monkeypatch.delitem(sys.modules, "probe_plugin_flux")
    plugin = tmp_path / "probe_plugin_flux.py"
    plugin.write_text(OPTION_PLUGIN)
    with working_dir(str(tmp_path / "src"), create=True):
        for i in range(2):
            Path(f"test_{i}.pyt").write_text(BODY)
        flux = CanaryCommand("flux", in_process=True)
        flux.add_default_args("-p", str(plugin))
        cp = flux("run", "-w", "--probe-count", "5", ".")
        assert cp.returncode == 0, cp.stdout
    probes = sorted(tmp_path.glob("*.probe"))
    assert len(probes) == 2
    assert {probe.read_text() for probe in probes} == {"5"}
