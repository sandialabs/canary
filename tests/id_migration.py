# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary reindex --ids``: give jobs recorded with a mount-dependent ID the ID that does
not depend on where the workspace is mounted, merging the jobs that were one file."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BUILD = """\
import os, sys
def test():
    return 1 if os.getenv("BREAK") else 0
if __name__ == "__main__":
    sys.exit(test())
"""

SMOKE = """\
import sys
import canary_pyt
canary_pyt.directives.depends_on("build")
def test():
    return 0
if __name__ == "__main__":
    sys.exit(test())
"""


#: Runs canary as one before the workspace anchor: a file outside a checkout is anchored at
#: ``/``, so its ID hashes the path the workspace is mounted at, and nothing checks that a file
#: was collected from another path.
OLD_CANARY = """\
import runpy, sys
from _canary.core.jobspec import _GlobalSpecCache
from _canary.engine import collection
_GlobalSpecCache._dir_workspace_root = classmethod(lambda cls, d: None)
collection.check_stored_exec_paths = lambda *args: None
sys.argv[0] = "canary"
runpy.run_module("canary", run_name="__main__")
"""


def canary(cwd: Path, *args: str, old: bool = False, **env: str) -> subprocess.CompletedProcess:
    prefix = ["-c", OLD_CANARY] if old else ["-m", "canary"]
    return subprocess.run(
        [sys.executable, *prefix, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=os.environ | env,
    )


def jobs(cwd: Path) -> dict[str, tuple[str, str]]:
    """Each job's name and latest outcome by full ID; one name may have two IDs."""
    run = canary(cwd, "status", "--json", "--outcome", "all", "--full-ids")
    assert run.returncode == 0, run.stderr
    return {row["id"]: (row["name"], row["status"]["outcome"]) for row in json.loads(run.stdout)}


@pytest.fixture
def two_mounts(tmp_path: Path) -> dict:
    """A workspace whose jobs ran at one path, then (the build failing) at another: two IDs
    for each file, as on two hosts mounting it at different places."""
    host = tmp_path / "host" / "ASB"
    (host / "Inputs").mkdir(parents=True)
    (host / "Inputs" / "build.pyt").write_text(BUILD)
    (host / "Inputs" / "smoke.pyt").write_text(SMOKE)
    assert canary(host, "run", "-w", "Inputs", old=True).returncode == 0
    first = jobs(host)
    smoke = next(id for id, (name, _) in first.items() if name == "smoke")
    assert (
        canary(
            host, "annotate", "-j", smoke[:7], "-r", "note", "decision=keep", old=True
        ).returncode
        == 0
    )
    (tmp_path / "container").mkdir()
    root = tmp_path / "container" / "projects"
    host.rename(root)
    run = canary(root, "run", "--only", "not_run", "Inputs", old=True, BREAK="1")
    assert run.returncode != 0, run.stderr
    every = jobs(root)
    assert len(every) == 4, every
    second = {id: job for id, job in every.items() if id not in first}
    session = json.loads(canary(root, "info", "--json").stdout)["sessions"][-1]["name"]
    return {"root": root, "first": first, "second": second, "session": session, "smoke": smoke}


def test_a_dry_run_lists_the_merges_and_changes_nothing(two_mounts):
    root = two_mounts["root"]
    journal = sorted(p.name for p in (root / ".canary").rglob("*.jsonl"))
    run = canary(root, "reindex", "--ids", "--dry-run")
    assert run.returncode == 0, run.stderr
    assert "4 job(s) get new IDs:" in run.stdout
    for id, (name, outcome) in {**two_mounts["first"], **two_mounts["second"]}.items():
        assert f"{id[:7]}  {outcome}" in run.stdout, run.stdout
    assert "build (" in run.stdout and "merges 2 jobs:" in run.stdout
    assert f"latest after: FAILED (session {two_mounts['session']}" in run.stdout
    assert f"to set that run aside first: canary rm -s {two_mounts['session']}" in run.stdout
    assert sorted(p.name for p in (root / ".canary").rglob("*.jsonl")) == journal
    assert len(jobs(root)) == 4


def test_dry_run_needs_ids(two_mounts):
    run = canary(two_mounts["root"], "reindex", "--dry-run")
    assert run.returncode == 5 and "--ids" in run.stderr, run.stderr


def test_a_removed_session_is_shown_and_not_the_latest(two_mounts):
    root, session = two_mounts["root"], two_mounts["session"]
    assert canary(root, "rm", "-s", session).returncode == 0
    run = canary(root, "reindex", "--ids", "--dry-run")
    assert "FAILED (removed)" in run.stdout, run.stdout
    assert "latest after: SUCCESS" in run.stdout and "FAILED (session" not in run.stdout
    assert "to set that run aside first" not in run.stdout


def test_migrating_merges_the_runs_of_each_file(two_mounts):
    root, session = two_mounts["root"], two_mounts["session"]
    assert canary(root, "rm", "-s", session).returncode == 0
    run = canary(root, "reindex", "--ids")
    assert run.returncode == 0, run.stderr
    assert "Gave 4 job(s) new IDs; the old journal is in" in run.stderr
    assert next((root / ".canary").rglob("journal.before-ids-*")).is_dir()
    after = jobs(root)
    assert sorted(after.values()) == [("build", "SUCCESS"), ("smoke", "SUCCESS")]
    assert not set(after) & {**two_mounts["first"], **two_mounts["second"]}.keys()
    # nothing reruns: the jobs added at the second path have the first path's results
    run = canary(root, "run", "--only", "not_run", "Inputs")
    assert "no jobs to run" in run.stderr, run.stderr
    # stable: a second migration finds nothing to do, and the journal verifies
    assert canary(root, "reindex", "--ids").stdout.strip() == "Every job has its ID."
    assert canary(root, "verify").returncode == 0


def test_runs_records_and_old_ids_follow_the_new_id(two_mounts):
    root = two_mounts["root"]
    assert canary(root, "reindex", "--ids").returncode == 0
    (build,) = [id for id, (name, _) in jobs(root).items() if name == "build"]
    for old, (name, _) in {**two_mounts["first"], **two_mounts["second"]}.items():
        info = canary(root, "info", "-j", old[:7])
        assert info.returncode == 0, info.stderr
        assert info.stdout.startswith(f"{name} ("), info.stdout
        if name == "build":
            assert f"build ({build[:7]})" in info.stdout
            assert "SUCCESS" in info.stdout and "FAILED" in info.stdout
    assert canary(root, "rm", "-s", two_mounts["session"]).returncode == 0
    records = canary(root, "query", "-j", two_mounts["smoke"][:7], "records")
    assert records.returncode == 0, records.stderr
    assert '"decision"' in records.stdout, records.stdout


def test_locks_and_the_timing_cache_carry_the_new_ids(two_mounts):
    root = two_mounts["root"]
    old = {**two_mounts["first"], **two_mounts["second"]}
    assert canary(root, "reindex", "--ids").returncode == 0
    new = jobs(root)
    for lock in (root / ".canary" / "sessions").rglob("*.lock"):
        text = lock.read_text()
        assert not any(id in text for id in old), lock
    cache = root / ".canary" / "var" / "cache" / "jobs"
    assert {p.parent.name + p.stem for p in cache.rglob("*.jsonl")} <= set(new)
    assert sorted(p.name for p in cache.iterdir()) == sorted(id[:2] for id in new)
    for path in cache.rglob("*.jsonl"):
        assert not any(id in path.read_text() for id in old), path


def test_no_jobs_to_move(tmp_path: Path):
    (tmp_path / "build.pyt").write_text(BUILD)
    assert canary(tmp_path, "run", "-w", ".").returncode == 0
    run = canary(tmp_path, "reindex", "--ids")
    assert run.returncode == 0 and run.stdout.strip() == "Every job has its ID.", run.stderr


def test_a_name_of_two_jobs_lists_each_by_id_and_file(two_mounts):
    root = two_mounts["root"]
    run = canary(root, "info", "-j", "build")
    assert run.returncode == 1, run.stderr
    builds = [id for id, (name, _) in jobs(root).items() if name == "build"]
    assert "build: ambiguous, names 2 jobs: " in run.stderr, run.stderr
    for id in builds:
        assert f"{id[:7]} build (" in run.stderr, run.stderr
    assert str(root / "Inputs" / "build.pyt") in run.stderr
    assert str(root.parent.parent / "host" / "ASB" / "Inputs" / "build.pyt") in run.stderr


def test_a_run_refuses_a_file_collected_from_another_path(two_mounts):
    root = two_mounts["root"]
    run = canary(root, "run", "--only", "all", "Inputs")
    assert run.returncode != 0
    assert "Test files already collected under other IDs, from another path" in run.stderr
    assert "canary reindex --ids" in run.stderr, run.stderr
    assert len(jobs(root)) == 4, "the refused run added no job"
    assert canary(root, "reindex", "--ids").returncode == 0
    run = canary(root, "run", "--only", "all", "Inputs")
    assert run.returncode == 0, run.stderr


def test_a_migration_that_fails_leaves_the_journal_as_it_was(two_mounts, monkeypatch):
    from _canary.app import idmigration
    from _canary.workspace.workspace import Workspace

    root = two_mounts["root"]
    journal = root / ".canary" / "var" / "lib" / "journal"
    before = {p.relative_to(journal): p.read_bytes() for p in journal.rglob("*.jsonl")}
    monkeypatch.chdir(root)
    workspace = Workspace.load()
    migration = idmigration.plan(workspace)

    def fail(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(workspace, "seal", fail)
    with pytest.raises(OSError):
        idmigration.apply(workspace, migration)
    assert {p.relative_to(journal): p.read_bytes() for p in journal.rglob("*.jsonl")} == before
    assert len(jobs(root)) == 4
    run = canary(root, "reindex", "--ids", "--dry-run")
    assert "4 job(s) get new IDs:" in run.stdout, run.stdout


def test_a_migration_that_fails_after_the_swap_puts_the_journal_back(two_mounts, monkeypatch):
    """The seal writes through this process's journal writer, which keeps a file open in
    ``inflight/``.  On NFS a removed open file stays (as ``.nfsXXXX``), so its directory
    cannot be removed: the migration must put the old journal back by renaming, never by
    deleting the live one."""
    import errno
    import shutil

    from _canary.app import idmigration
    from _canary.core import jobjournal
    from _canary.workspace.workspace import Workspace

    root = two_mounts["root"]
    journal = root / ".canary" / "var" / "lib" / "journal"
    before = {p.relative_to(journal): p.read_bytes() for p in journal.rglob("*.jsonl")}
    monkeypatch.chdir(root)
    workspace = Workspace.load()
    migration = idmigration.plan(workspace)
    rmtree = shutil.rmtree

    def nfs_rmtree(path, *args, **kwargs):
        if Path(path).resolve() == journal.resolve():
            raise OSError(errno.ENOTEMPTY, "Directory not empty", str(path))
        rmtree(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", nfs_rmtree)
    seal = workspace.seal

    def fail(sessions):
        seal(sessions)
        raise KeyError("id")

    monkeypatch.setattr(workspace, "seal", fail)
    with pytest.raises(KeyError):
        idmigration.apply(workspace, migration)
    jobjournal.close()
    assert {p.relative_to(journal): p.read_bytes() for p in journal.rglob("*.jsonl")} == before
    assert not list(journal.parent.glob("journal.before-ids-*")), "the kept copy went back"
    (failed,) = journal.parent.glob("journal.failed-ids-*")
    assert failed.is_dir()
    assert len(jobs(root)) == 4
    run = canary(root, "reindex", "--ids")
    assert run.returncode == 0, run.stderr
    assert len(jobs(root)) == 2


def test_a_swap_that_fails_leaves_the_journal_in_place(two_mounts, monkeypatch):
    from _canary.app import idmigration
    from _canary.workspace.workspace import Workspace

    root = two_mounts["root"]
    journal = root / ".canary" / "var" / "lib" / "journal"
    before = {p.relative_to(journal): p.read_bytes() for p in journal.rglob("*.jsonl")}
    monkeypatch.chdir(root)
    workspace = Workspace.load()
    migration = idmigration.plan(workspace)
    rename = os.rename

    def fail_staged(src, dst):
        if Path(src).name.startswith("journal.ids-"):
            raise OSError(13, "Permission denied", str(dst))
        rename(src, dst)

    monkeypatch.setattr(os, "rename", fail_staged)
    with pytest.raises(OSError):
        idmigration.apply(workspace, migration)
    assert {p.relative_to(journal): p.read_bytes() for p in journal.rglob("*.jsonl")} == before
    assert sorted(p.name for p in journal.parent.iterdir() if p.name.startswith("journal")) == [
        "journal"
    ]


#: Runs canary as one that let a job add a record of canary's own kind ``dependency``.
LAX_CANARY = OLD_CANARY.replace(
    "from _canary.engine import collection\n",
    "from _canary.engine import collection\n"
    "import _canary.core.job\n"
    "_canary.core.job.CANARY_KINDS = frozenset()\n",
)


def test_a_user_dependency_record_does_not_stop_the_migration(two_mounts):
    root, smoke = two_mounts["root"], two_mounts["smoke"]
    run = subprocess.run(
        [
            sys.executable,
            "-c",
            LAX_CANARY,
            "annotate",
            "-j",
            smoke[:7],
            "-r",
            "dependency",
            "how=looked up by name",
        ],
        cwd=root,
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stderr
    run = canary(root, "reindex", "--ids")
    assert run.returncode == 0, run.stderr
    assert "could not write the lock" not in run.stderr, run.stderr
    assert canary(root, "rm", "-s", two_mounts["session"]).returncode == 0
    records = canary(root, "query", "-j", smoke[:7], "records")
    assert records.returncode == 0, records.stderr
    assert "looked up by name" in records.stdout, records.stdout


def test_a_job_may_not_add_a_dependency_record(tmp_path: Path):
    (tmp_path / "build.pyt").write_text(BUILD)
    assert canary(tmp_path, "run", "-w", ".").returncode == 0
    run = canary(tmp_path, "annotate", "-j", "build", "-r", "dependency", "how=by name")
    assert run.returncode != 0
    assert "record kind 'dependency' is canary's own" in run.stderr, run.stderr


def test_ids_and_close_are_separate_runs(two_mounts):
    run = canary(two_mounts["root"], "reindex", "--ids", "--close", two_mounts["session"])
    assert run.returncode == 5 and "--ids and --close" in run.stderr, run.stderr


def test_an_epic_follows_its_jobs_to_their_new_ids(two_mounts):
    root, smoke = two_mounts["root"], two_mounts["smoke"]
    epic = canary(root, "epic", "create", "study").stdout.strip()
    assert canary(root, "epic", "add", epic, smoke).returncode == 0
    assert canary(root, "reindex", "--ids").returncode == 0
    (job,) = json.loads(canary(root, "epic", "jobs", epic, "--json").stdout)
    assert job["name"] == "smoke" and job["id"] != smoke


def test_a_meta_job_follows_its_jobs_to_their_new_ids(two_mounts):
    root, smoke = two_mounts["root"], two_mounts["smoke"]
    assert canary(root, "meta", "create", "plug", smoke).returncode == 0
    assert canary(root, "reindex", "--ids").returncode == 0
    assert "smoke (" in canary(root, "info", "-j", "plug").stdout.splitlines()[1]
