# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse

import pytest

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


def test_canary_flux_exec_rejects_a_directory_that_is_not_a_job(tmp_path):
    import subprocess
    import sys

    cp = subprocess.run(
        [sys.executable, "-m", "canary_flux.exec", str(tmp_path)], capture_output=True, text=True
    )
    assert cp.returncode != 0
    assert "is not a canary flux job directory" in cp.stdout + cp.stderr
