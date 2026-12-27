# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""A workspace made by any 2027 canary opens in a later one, with all it held.

The tests make a workspace with this canary, and take each one saved by an earlier release
as ``data/workspace-VERSION.tar.gz``: ``.canary`` and ``suite`` of what :func:`make` makes.
"""

import json
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from _canary.core import jobrecords
from _canary.persistence import database
from _canary.util import journal
from _canary.util import layout
from _canary.workspace import inuse
from _canary.workspace import migration
from _canary.workspace.workspace import Workspace

SAVED = sorted((Path(__file__).parent / "data").glob("workspace-*.tar.gz"))

PASSES = """\
import canary
import canary_pyt

canary_pyt.directives.parameterize("n", [1, 2])
canary_pyt.directives.keywords("fast")

if __name__ == "__main__":
    with canary.get_instance().open() as f:
        f.add_measurement("flux", 1.5)
"""
FAILS = """\
import canary
import canary_pyt

canary_pyt.directives.depends_on("passes.n=1")

if __name__ == "__main__":
    raise canary.TestDiffed("too far")
"""


def canary(cwd, *args):
    cmd = [sys.executable, "-m", "canary", *args]
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


def make(where: Path) -> None:
    suite = where / "suite"
    suite.mkdir()
    (suite / "passes.pyt").write_text(PASSES)
    (suite / "fails.pyt").write_text(FAILS)
    canary(where, "run", "suite")
    canary(where, "tag", "-k", "fast", "quick")
    canary(where, "run", "-k", "fast", "--only", "all", "suite")


@pytest.fixture(params=[None, *SAVED], ids=lambda path: path.name if path else "this-canary")
def saved(request, tmp_path):
    if request.param is None:
        make(tmp_path)
    else:
        with tarfile.open(request.param) as archive:
            archive.extractall(tmp_path, filter="data")
    return tmp_path


def database_file(where: Path) -> Path:
    return where / ".canary" / layout.DATABASE


def contents(where: Path) -> dict:
    """What the saved workspace holds, as commands show it."""
    status = json.loads(canary(where, "status", "--json", "--outcome", "all").stdout)
    history = json.loads(canary(where, "info", "-j", "passes.n=1", "--json").stdout)
    return {
        "outcomes": {job["name"]: job["status"]["outcome"] for job in status},
        "flux": {job["name"]: job["measurements"].get("flux") for job in status},
        "runs": len(history["runs"]),
        "tag": len(json.loads(canary(where, "info", "-t", "quick", "--json").stdout)["specs"]),
    }


EXPECTED = {
    "outcomes": {"fails": "DIFFED", "passes.n=1": "SUCCESS", "passes.n=2": "SUCCESS"},
    "flux": {"fails": None, "passes.n=1": 1.5, "passes.n=2": 1.5},
    "runs": 2,
    "tag": 2,
}


def test_a_saved_workspace_opens_and_runs(saved):
    assert contents(saved) == EXPECTED
    assert json.loads(canary(saved, "verify", "--json").stdout)["problems"] == []
    run = canary(saved, "run", "--only", "all", "suite")
    assert "3 total: 2 pass, 1 diffed" in run.stdout + run.stderr
    assert contents(saved)["runs"] == 3  # the same jobs, by ID


def test_a_database_with_other_tables_is_rebuilt_from_the_journal(saved):
    conn = sqlite3.connect(database_file(saved))
    conn.execute("DROP VIEW results")
    conn.execute("ALTER TABLE specs RENAME TO old_specs")
    conn.execute("CREATE VIEW old_view AS SELECT * FROM old_specs")
    conn.execute(f"PRAGMA user_version = {database.SCHEMA_VERSION - 1}")
    conn.commit()
    conn.close()

    db = Workspace.load(saved).db
    assert db.count_specs() == 3  # read without folding the journal first
    db.close()
    assert contents(saved) == EXPECTED
    conn = sqlite3.connect(database_file(saved))
    names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
    assert not {"old_specs", "old_view"} & names and {"specs", "results"} <= names
    assert conn.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION
    conn.close()


def test_a_rebuild_that_fails_leaves_the_database_as_it_was(saved, monkeypatch):
    before = database_file(saved).read_bytes()
    monkeypatch.setattr(database, "SCHEMA_VERSION", database.SCHEMA_VERSION + 1)
    monkeypatch.setattr(database, "RECORDS_VIEW_DDL", "not SQL")
    with pytest.raises(sqlite3.OperationalError):
        Workspace.load(saved).db.connect()
    assert database_file(saved).read_bytes() == before
    monkeypatch.undo()
    assert contents(saved) == EXPECTED


@pytest.fixture
def two_steps(monkeypatch):
    """A canary two layouts ahead, whose second step fails the first time it runs."""
    major = layout.VERSION[0]
    ran = []

    def step(number):
        def run(root):
            ran.append(number)
            (root / f"step-{number}").touch()
            if ran == [1, 2]:
                raise OSError("disk full")

        return run

    monkeypatch.setattr(layout, "VERSION", (major + 2, 1, 0))
    monkeypatch.setattr(migration, "STEPS", {major: step(1), major + 1: step(2)})
    return ran


def test_steps_run_in_order_and_resume_where_they_stopped(tmp_path, two_steps, monkeypatch):
    major = layout.VERSION[0] - 2
    with monkeypatch.context() as m:
        m.setattr(layout, "VERSION", (major, 0, 0))
        m.setattr(Workspace, "version_info", (major, 0, 0))
        root = Workspace.create(tmp_path).root
    with pytest.raises(OSError, match="disk full"):
        Workspace.load(tmp_path)
    assert (root / "VERSION").read_text() == f"{major + 1}.0.0"
    Workspace.load(tmp_path)
    assert two_steps == [1, 2, 2]
    assert (root / "VERSION").read_text() == f"{major + 2}.1.0"
    Workspace.load(tmp_path)
    assert two_steps == [1, 2, 2]  # done


def test_a_workspace_in_use_is_not_changed(tmp_path, two_steps, monkeypatch):
    major = layout.VERSION[0] - 2
    with monkeypatch.context() as m:
        m.setattr(Workspace, "version_info", (major, 0, 0))
        root = Workspace.create(tmp_path).root
    with inuse.using(root), pytest.raises(inuse.WorkspaceInUseError, match="cannot update"):
        Workspace.load(tmp_path)
    assert two_steps == []


def test_a_layout_with_no_step_from_it_is_refused(tmp_path, two_steps):
    root = Workspace.create(tmp_path).root
    (root / "VERSION").write_text("1.0.0")
    with pytest.raises(layout.IncompatibleWorkspaceError, match="use an earlier canary"):
        Workspace.load(tmp_path)
    assert two_steps == []


def test_records_of_earlier_versions_are_upgraded_as_they_are_read(monkeypatch):
    monkeypatch.setattr(
        journal,
        "RECORD_UPGRADES",
        {
            1: lambda r: {**r, "v": 2, "kind": r["kind"].upper()},
            2: lambda r: {**r, "v": 3, "id": r["id"] * 2},
        },
    )
    lines = [{"v": 1, "id": "a", "kind": "x"}, {"v": 3, "id": "b", "kind": "y"}, {"id": "c"}]
    data = "".join(json.dumps(line) + "\n" for line in lines).encode()
    assert journal.parse_segment(data).records == [
        {"v": 3, "id": "aa", "kind": "X"},
        lines[1],
        lines[2],
    ]


def test_an_older_database_that_cannot_be_written_is_read_from_a_copy(saved, monkeypatch):
    before = database_file(saved).read_bytes()
    monkeypatch.setattr(database, "SCHEMA_VERSION", database.SCHEMA_VERSION + 1)
    monkeypatch.setattr(database, "_writable", lambda path: False)
    db = Workspace.load(saved).db
    assert db.count_specs() == 3 and len(db.get_results()) == 3
    db.close()
    assert database_file(saved).read_bytes() == before


def test_a_workspace_that_had_meta_jobs_works_without_them(tmp_path):
    """The journal has one meta job, and another that was renamed."""
    make(tmp_path)
    kept, old, new = ("a" * 64, "b" * 64, "c" * 64)
    db = Workspace.load(tmp_path).db
    jobs = {spec.id for spec in db.load_specs()}
    data = json.dumps({"id": kept, "__type__": "_canary.core.meta_job::MetaJob"})
    fields = dict.fromkeys(jobrecords.SPEC_FIELDS) | {"file_path": "memory"}
    db._journal(
        lambda op: [
            jobrecords.spec_record(op, kept, data, sorted(jobs), **fields),
            jobrecords.spec_record(op, old, data, [], **fields),
            jobrecords.make_record("spec.drop", {"id": old}, op=op),
            jobrecords.spec_alias(old, new, op=op),
        ]
    )
    for command in (["reindex"], ["reindex", "--ids"], ["run", "-k", "fast", "--only", "all"]):
        done = canary(tmp_path, *command)
        assert done.returncode == 0, done.stderr
    assert {spec.id for spec in Workspace.load(tmp_path).db.load_specs()} == jobs
