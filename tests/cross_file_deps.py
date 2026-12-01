# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Scanning one file resolves its dependencies against specs stored from other files."""

from pathlib import Path

import pytest

import canary
from _canary.core.resolve_dependency import UnresolvedDependenciesErrors
from _canary.engine.engine import Engine
from _canary.util.filesystem import working_dir
from _canary.workspace.workspace import Workspace

UPSTREAM = """\
import sys
def test():
    return 0
if __name__ == "__main__":
    sys.exit(test())
"""

DOWNSTREAM = """\
import sys
import canary
import canary_pyt
canary_pyt.directives.depends_on("a")
def test():
    assert [dep.name for dep in canary.get_instance().dependencies] == ["a"]
if __name__ == "__main__":
    sys.exit(test())
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "a.pyt").write_text(UPSTREAM)
    (tmp_path / "b.pyt").write_text(DOWNSTREAM)
    return tmp_path


def collect(workspace: Workspace, root: Path, *files: str) -> list[canary.JobSpec]:
    with working_dir(root), canary.config.override():
        return Engine(workspace).collect({str(root): list(files)})


def run(workspace: Workspace, specs: list[canary.JobSpec]):
    with working_dir(workspace.root.parent), canary.config.override():
        return Engine(workspace).run(specs, only="all")


def test_single_file_without_a_workspace_copy_still_fails(root):
    with working_dir(root), canary.config.override():
        workspace = Workspace.create(root)
    with pytest.raises(UnresolvedDependenciesErrors):
        collect(workspace, root, "b.pyt")


def test_single_file_borrows_a_stored_upstream_with_results(root):
    with working_dir(root), canary.config.override():
        workspace = Workspace.create(root)
    assert run(workspace, collect(workspace, root)).returncode == 0

    specs = {spec.name: spec for spec in collect(workspace, root, "b.pyt")}
    assert sorted(specs) == ["a", "b"]
    assert specs["a"].mask.is_upstream
    assert not specs["b"].mask
    assert run(workspace, list(specs.values())).returncode == 0
    jobs = {job.name: job for job in workspace.load_jobs()}
    assert jobs["b"].status.is_success()


def test_single_file_runs_a_borrowed_upstream_that_never_ran(root):
    with working_dir(root), canary.config.override():
        workspace = Workspace.create(root)
    collect(workspace, root, "a.pyt")

    specs = {spec.name: spec for spec in collect(workspace, root, "b.pyt")}
    assert not specs["a"].mask
    assert run(workspace, list(specs.values())).returncode == 0
    jobs = {job.name: job for job in workspace.load_jobs()}
    assert jobs["a"].status.is_success() and jobs["b"].status.is_success()
