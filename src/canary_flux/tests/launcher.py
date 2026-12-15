# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import time
import types
from typing import Any
from typing import cast

import pytest

import canary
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
    with pytest.raises(canary.TestSkipped, match="Flux allocation expired"):
        launcher.command(cast(canary.Job, fake_job()))
