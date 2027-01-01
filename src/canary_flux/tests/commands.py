# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
from typing import Any
from typing import cast

import pytest

import canary
import canary_flux
from _canary.cli.argparsing import Parser


def test_flux_command_dispatch_run(monkeypatch):
    called = {}

    class FakeFluxRun:
        def execute(self, args):
            called["run"] = args
            return 17

    monkeypatch.setattr(canary_flux, "FluxRun", FakeFluxRun)

    args = argparse.Namespace(flux_command="run")
    rc = canary_flux.Flux().execute(args)

    assert rc == 17
    assert called["run"] is args


def test_flux_command_dispatch_unknown():
    args = argparse.Namespace(flux_command="bogus")

    with pytest.raises(ValueError, match="unknown subcommand"):
        canary_flux.Flux().execute(args)


def test_flux_run_parser_defaults_and_time_parsing(monkeypatch):
    """
    Avoid depending on Canary's full Run parser in this unit test by monkeypatching
    the imported Run class used by FluxRun.setup_parser.
    """

    class FakeRun:
        def setup_parser(self, parser):
            parser.add_argument("--timeout", action="append", default=None)
            parser.add_argument("--workers", type=int)
            parser.add_argument("paths", nargs="*")

    import _canary.cli.run as run_mod

    monkeypatch.setattr(run_mod, "Run", FakeRun)

    parser = Parser()
    canary_flux.FluxRun.setup_parser(parser)

    args = parser.parse_args(
        [
            "--timeout=queue=20m",
            "--timeout=allocation=1h",
            "--nodes=3",
            "--workers=7",
            "--submit-arg=--foo",
            "--submit-arg=--bar",
            "some/path",
        ]
    )

    assert not hasattr(args, "flux_direct_run")
    assert set(args.timeout) == {"queue=20m", "allocation=1h"}
    assert args.flux_nodes == 3
    assert args.workers == 7
    assert args.flux_submit_args == ["--foo", "--bar"]
    assert args.paths == ["some/path"]


@pytest.mark.parametrize(
    "timeouts,alloc_args,seconds",
    [
        ({}, [], 3600),
        ({"session": 7200}, [], 7200),
        ({"session": 7200}, ["--time-limit=30"], 1800),
        ({"session": 7200}, ["--time-limit=0"], 0),
        ({"session": 7200}, ["--time-limit=inf"], float("inf")),
        ({"session": 7200, "allocation": 60}, ["--time-limit=30"], 60),
    ],
)
def test_the_allocation_time_limit_is_the_first_that_is_set(timeouts, alloc_args, seconds):
    with canary.config.override():
        for name, value in timeouts.items():
            canary.config.set(f"timeout:{name}", value)
        canary.config.options.flux_alloc_args = alloc_args
        assert canary_flux.allocation_time_limit() == seconds


@pytest.fixture
def request_allocation(monkeypatch):
    """Returns what the conductor asks for: the arguments and the queue timeout."""

    class Allocation:
        def __init__(self, nodes):
            pass

        def open(self, args, timeout):
            raise RuntimeError(args, timeout)

    def request():
        with pytest.raises(RuntimeError) as e:
            canary_flux.FluxConductor().canary_runtests(cast(Any, argparse.Namespace(jobs=[])))
        return e.value.args

    monkeypatch.setattr("hpcc_flux.allocation.FluxAllocation", Allocation)
    monkeypatch.setattr(canary_flux, "allocation_node_count", lambda jobs: 1)
    return request


def test_timeout_allocation_wins_over_a_time_limit_in_alloc_arg(request_allocation):
    with canary.config.override():
        canary.config.set("timeout:allocation", 7200)
        canary.config.options.flux_alloc_args = ["--time-limit=30", "--queue=batch"]
        args, _ = request_allocation()
    assert args == ["--time-limit=30", "--queue=batch", "--time-limit=120"]


def test_an_allocation_with_no_limit_and_no_queue_timeout(request_allocation):
    with canary.config.override():
        canary.config.set("timeout", {"allocation": "inf", "queue": "inf"})
        canary.config.options.flux_alloc_args = []
        assert request_allocation() == (["--time-limit=0"], None)
