# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import os
from pathlib import Path

import pytest

import _canary.util.multiprocessing as mp
from _canary.testing import reset_config

mp.initialize()


@pytest.fixture(scope="function", autouse=True)
def config(request):
    env_copy = os.environ.copy()
    try:
        os.environ.pop("CONFIG_ENV_FILENAME", None)
        os.environ.pop("CANARYCFG64", None)
        os.environ["CANARY_DISABLE_KB"] = "1"
        reset_config()
        yield
    finally:
        os.environ.clear()
        os.environ.update(env_copy)


def _workspaces(top: Path):
    for dirpath, dirnames, filenames in os.walk(top):
        if "workspace.sqlite3" in filenames and "journal" in dirnames:
            yield Path(dirpath)
        dirnames[:] = [d for d in dirnames if d not in ("sessions", "journal", "cache")]


@pytest.fixture(scope="function", autouse=True)
def journal_matches_results(request):
    """After a test that made a workspace, its journal's index agrees with ``results``."""
    yield
    if request.node.get_closest_marker("journal_ahead_of_results"):
        return
    from _canary.testing import journal_differences

    tops = [request.node.funcargs.get(name) for name in ("tmp_path", "tmpdir")]
    differences: list[str] = []
    for top in {Path(str(t)) for t in tops if t is not None}:
        for root in _workspaces(top):
            differences.extend(f"{root}: {d}" for d in journal_differences(root))
    if report := os.getenv("CANARY_JOURNAL_REPORT"):
        if differences:
            with open(report, "a") as fh:
                fh.write(f"## {request.node.nodeid}\n" + "".join(f"{d}\n" for d in differences))
        return
    assert not differences, "\n".join(differences[:20])
