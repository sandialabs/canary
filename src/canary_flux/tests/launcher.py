# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import time
import types
from typing import Any
from typing import cast

import pytest

import canary
from _canary.core import error
from _canary.util.filesystem import working_dir
from _canary.workspace.workspace import Workspace
from canary_flux import FluxLauncher


def fake_job(*, nodes: int = 1, cpus: int = 1, gpus: int = 0) -> Any:
    spec = types.SimpleNamespace(command=["python3", "t.pyt"])
    return types.SimpleNamespace(
        nodes=nodes,
        cpus=cpus,
        gpus=gpus,
        timeout=100.0,
        spec=spec,
        script_args=["--x"],
        get_attribute=lambda name: None,
    )


@pytest.fixture(autouse=True)
def options(monkeypatch):
    opts: dict[str, Any] = {}
    monkeypatch.setattr(canary.config, "getoption", lambda name, default=None: opts.get(name))
    monkeypatch.setattr(canary.config, "timeout_multiplier", lambda: 1.5)
    return opts


def command(job: Any) -> list[str]:
    return FluxLauncher().command(cast(canary.Job, job))


def test_a_one_node_job_runs_its_command_with_flux_run():
    assert command(fake_job(cpus=4, gpus=1)) == [
        "flux",
        "run",
        "--nodes=1",
        "--ntasks=1",
        "--cores-per-task=4",
        "--gpus-per-task=1",
        "--time-limit=210s",
        "--",
        "python3",
        "t.pyt",
        "--x",
    ]


def test_a_multi_node_job_runs_its_command_once_in_an_instance_of_its_nodes(options):
    options["flux_submit_args"] = ["--exclusive"]
    assert command(fake_job(nodes=2, cpus=6, gpus=2)) == [
        "flux",
        "alloc",
        "--nodes=2",
        "--nslots=2",
        "--cores-per-slot=3",
        "--gpus-per-slot=1",
        "--time-limit=210s",
        "--exclusive",
        "--",
        "python3",
        "t.pyt",
        "--x",
    ]


def test_a_job_is_given_no_more_time_than_the_allocation_has_left():
    launcher = FluxLauncher()
    launcher.deadline = time.time() + 60.5
    args = launcher.command(cast(canary.Job, fake_job()))
    assert "--time-limit=60s" in args


def test_no_job_is_started_once_the_allocation_has_ended():
    launcher = FluxLauncher()
    launcher.deadline = time.time() - 1
    with pytest.raises(error.TestCancelled, match="Flux allocation expired"):
        launcher.command(cast(canary.Job, fake_job()))


def test_a_job_not_started_before_the_allocation_ended_is_cancelled_and_reruns(tmp_path):
    (tmp_path / "a.pyt").write_text("if __name__ == '__main__':\n    pass\n")
    expired = tmp_path / "canaryconf.py"
    expired.write_text("""\
import canary
import canary_flux

@canary.hookimpl
def canary_runtest_launcher(case):
    launcher = canary_flux.FluxLauncher()
    launcher.deadline = 1.0
    return launcher
""")
    with working_dir(tmp_path):
        assert canary.CanaryCommand("run", in_process=True)("a.pyt").returncode == 16
        (job,) = Workspace.load(tmp_path).load_jobs()
        assert job.status.outcome.name == "CANCELLED"
        assert job.status.reason == "Flux allocation expired"
        expired.unlink()
        assert canary.CanaryCommand("run", in_process=True)("a").returncode == 0
