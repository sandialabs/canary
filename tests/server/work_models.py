# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Work requests against canary's parser: the API builds the options the CLI would.

``/canary/run`` takes :class:`~_canary.app.run.RunOptions` and ``/canary/hpc/run``
:class:`~canary_hpc.app.HPCRunOptions`: each body must be what the equivalent command
line parses to.  A request parses no command line, so ``config.getoption`` answers only
the options its operation installs.
"""

import pytest

import canary
from _canary.api.dispatch import build_registry
from _canary.api.options import from_request
from _canary.api.work import start_run
from _canary.app.options import install
from _canary.app.run import RunOptions
from _canary.cli.options import from_namespace
from _canary.testing import cli_parser as parser
from _canary.workspace.workspace import Workspace
from canary_hpc.app import HPCRunOptions

#: A /canary/run body, and the command line that says the same.
RUN = [
    ({}, []),
    ({"pathspec": ["tests"]}, ["tests"]),
    (
        {
            "pathspec": ["tests"],
            "keywords": ["fast", "not slow"],
            "owners": ["alice"],
            "parameter": "cpus<8",
            "regex": "foo",
            "only": "failed",
            "on_options": ["dbg", "opt"],
            "parsing_policy": "permissive",
            "workers": 2,
            "timeout": {"session": 600, "fast": 2},
            "fail_fast": True,
            "empty_ok": True,
            "copy_all_resources": True,
            "view": {"mode": "copy", "when": "never"},
        },
        [
            "-k", "fast", "-k", "not slow", "--owner", "alice", "-p", "cpus<8",
            "--regex", "foo", "--only", "failed", "-o", "dbg", "-o", "opt",
            "-P", "permissive", "--workers", "2",
            "--timeout", "session=10m", "--timeout", "fast=2", "--fail-fast",
            "--empty-ok", "--copy-all-resources", "--view", "mode=copy,when=never", "tests",
        ],
    ),
]  # fmt: skip


HPC_RUN = [
    ({"hpc_backend": "local"}, ["--backend", "local"]),
    (
        {
            "pathspec": ["tests"],
            "keywords": ["fast"],
            "only": "all",
            "workers": 2,
            "timeout": {"queue": 1200},
            "hpc_backend": "slurm",
            "hpc_submit_args": ["--partition=debug", "--account=me"],
            "hpc_batchspec": {"nodes": "any", "layout": None, "count": 2, "duration": None},
            "hpc_batch_workers": 2,
            "hpc_allow_hyperthreading": True,
            "hpc_batch_exact_estimate": True,
        },
        [
            "-k", "fast", "--only", "all", "--workers", "2", "--timeout", "queue=20m",
            "--backend", "slurm", "--submit-arg=--partition=debug,--account=me",
            "--batch-spec", "nodes=any,count=2", "--batch-workers", "2",
            "--allow-hyperthreading", "--batch-exact-estimate", "tests",
        ],
    ),
]  # fmt: skip

CASES = [
    *[("/canary/run", RunOptions, ["run"], body, argv) for body, argv in RUN],
    *[("/canary/hpc/run", HPCRunOptions, ["hpc", "run"], body, argv) for body, argv in HPC_RUN],
]


@pytest.mark.parametrize("path, cls, command, body, argv", CASES)
def test_a_request_is_what_the_command_line_parses_to(
    path, cls, command, body, argv, tmp_path, monkeypatch
):
    """The API's options object equals what `canary ...` parses to, key for key."""
    Workspace.create(tmp_path)
    (tmp_path / "tests").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CANARY_HPC_BACKEND", raising=False)
    endpoint = build_registry().get(path)
    assert endpoint is not None and endpoint.options is cls
    options = from_request(cls, endpoint.model.model_validate(body))
    cli = parser().parse_args([*command, *argv])
    assert from_namespace(cls, cli) == options


def test_a_run_request_answers_getoption_with_no_command_line(tmp_path, monkeypatch):
    """The server's command line does not reach a request; a plugin command's options do."""
    monkeypatch.chdir(tmp_path)
    with canary.config.override():
        canary.config.set_options(parser().parse_args(["run", "--show-capture", "o"]))
        start_run()
        assert canary.config.getoption("show_capture") is None
        assert canary.config.getoption("show_capture", "no") == "no"
        install(HPCRunOptions(hpc_backend="shell"))
        assert canary.config.getoption("hpc_backend") == "shell"
        assert canary.config.snapshot()["operation"]["hpc_backend"] == "shell"
