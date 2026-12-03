# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The first collection of a job fixes its file_root, file_path and default exec path."""

from pathlib import Path

import pytest

import canary
from _canary.core.jobspec import JobSpec
from _canary.engine.engine import Engine
from _canary.generation.generate import keep_stored_files
from _canary.util.filesystem import working_dir
from _canary.workspace.workspace import Workspace

JOB = """\
def test():
    pass
if __name__ == '__main__':
    test()
"""


def write(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(JOB)
    return path


def files(specs) -> dict[str, tuple[str, str, str]]:
    return {s.name: (str(s.file_root), str(s.file_path), str(s.exec_path)) for s in specs}


def stored(workspace: Workspace) -> dict[str, tuple[str, str, str]]:
    return files(workspace.db.load_specs())


def test_a_narrower_collection_keeps_the_first_root(tmp_path):
    a = tmp_path / "A"
    write(a / "B" / "C" / "spam.pyt")
    first = (str(a), "B/C/spam.pyt", "B/C/spam")
    with working_dir(tmp_path), canary.config.override():
        workspace = Workspace.create(tmp_path)
        specs = Engine(workspace).collect({str(a): []})
        Engine(workspace).run(specs, only="all")
        for scanpaths in ({str(a / "B" / "C"): []}, {str(a / "B" / "C"): ["spam.pyt"]}):
            specs = Engine(workspace).collect(scanpaths)
            assert files(specs) == {"spam": first}
            session = Engine(workspace).run(specs, only="all")
            assert stored(workspace) == {"spam": first}
            [job] = session.jobs
            assert job.workspace.path == Path("B/C/spam")


def test_a_wider_collection_adds_jobs_and_keeps_the_stored_ones(tmp_path):
    a = tmp_path / "A"
    c = a / "B" / "C"
    write(c / "spam.pyt")
    with working_dir(tmp_path), canary.config.override():
        workspace = Workspace.create(tmp_path)
        Engine(workspace).collect({str(c): []})
        write(c / "eggs.pyt")
        specs = Engine(workspace).collect({str(a): []})
    assert files(specs) == {
        "spam": (str(c), "spam.pyt", "spam"),
        "eggs": (str(a), "B/C/eggs.pyt", "B/C/eggs"),
    }


@pytest.mark.parametrize("scan", ["file", "tree"])
def test_a_new_job_may_not_take_a_stored_jobs_directory(tmp_path, scan):
    a = tmp_path / "A"
    c = a / "B" / "C"
    write(c / "spam.pyt")
    with working_dir(tmp_path), canary.config.override():
        workspace = Workspace.create(tmp_path)
        Engine(workspace).collect({str(c): []})
        write(a / "spam.pyt")
        scanpaths = {str(a): ["spam.pyt"]} if scan == "file" else {str(a): []}
        with pytest.raises(ValueError, match="Duplicate test exec paths"):
            Engine(workspace).collect(scanpaths)


def test_a_stored_job_whose_file_is_gone_frees_its_directory(tmp_path):
    a = tmp_path / "A"
    c = a / "B" / "C"
    write(c / "spam.pyt")
    with working_dir(tmp_path), canary.config.override():
        workspace = Workspace.create(tmp_path)
        Engine(workspace).collect({str(c): []})
        (c / "spam.pyt").unlink()
        write(a / "spam.pyt")
        specs = Engine(workspace).collect({str(a): ["spam.pyt"]})
    assert files(specs) == {"spam": (str(a), "spam.pyt", "spam")}


def test_a_stored_root_that_no_longer_leads_to_the_file_is_dropped(tmp_path):
    spec = JobSpec(file_root=tmp_path, file_path=write(tmp_path / "spam.pyt").relative_to(tmp_path))
    [kept] = keep_stored_files([spec], {spec.id: (tmp_path / "gone", Path("spam.pyt"))})
    assert kept is spec


def test_a_finalized_spec_keeps_its_explicit_paths(tmp_path):
    write(tmp_path / "B" / "spam.pyt")
    default = JobSpec(file_root=tmp_path, file_path=Path("B/spam.pyt"))
    explicit = JobSpec(
        file_root=tmp_path, file_path=Path("B/spam.pyt"), exec_path=Path("x"), view_path=Path("y")
    )
    root = tmp_path / "B"
    moved = default.with_file(root, Path("spam.pyt"))
    assert (moved.id, moved.exec_path, moved.view_path) == (default.id, Path("spam"), Path("spam"))
    moved = explicit.with_file(root, Path("spam.pyt"))
    assert (moved.exec_path, moved.view_path) == (Path("x"), Path("y"))
