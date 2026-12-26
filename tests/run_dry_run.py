# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary run --dry-run``: what the run would run, and why the rest is excluded; nothing
runs or is stored."""

import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

PLAIN = 'import os, sys\nif __name__ == "__main__":\n    sys.exit(1 if os.getenv("BREAK") else 0)\n'
BIG = 'import sys, canary_pyt\ncanary_pyt.directives.nodes(2)\nif __name__ == "__main__":\n    sys.exit(0)\n'
STORY = (
    'import sys, canary_pyt\ncanary_pyt.directives.depends_on("big")\n'
    'if __name__ == "__main__":\n    sys.exit(0)\n'
)


def canary(cwd: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    import os

    return subprocess.run(
        [sys.executable, "-m", "canary", "-r", "nodes=1", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=os.environ | env,
    )


def state(root: Path) -> tuple[dict, list]:
    """The journal's files and the index's rows: what a dry run must leave as they were."""
    journal = root / ".canary" / "var" / "lib" / "journal"
    files = {p.relative_to(journal): p.read_bytes() for p in journal.rglob("*") if p.is_file()}
    db = sqlite3.connect(
        f"file:{root / '.canary' / 'var' / 'lib' / 'workspace.sqlite3'}?mode=ro", uri=True
    )
    # journal_meta and journal_watermarks record how far the index has read the journal,
    # which any command that reads the index may advance.
    bookkeeping = {"journal_meta", "journal_watermarks"}
    tables = [t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    tables = [t for t in tables if t not in bookkeeping]
    rows = sorted((t, row) for t in tables for row in db.execute(f'SELECT * FROM "{t}"'))
    return files, rows


def test_a_name_is_not_matched_to_a_job_whose_name_holds_a_wildcard(tmp_path: Path):
    parameterize = "import canary_pyt\ncanary_pyt.directives.parameterize('x', ['*'])\n"
    (tmp_path / "t.pyt").write_text(parameterize)
    canary(tmp_path, "add", ".")
    assert "not a valid test identifier" in canary(tmp_path, "run", "--dry-run", "t.x=1").stderr


@pytest.mark.parametrize("name", ["down", "tagged", "META"])
def test_an_upstream_with_no_result_runs_first(tmp_path: Path, name: str):
    (tmp_path / "up.pyt").write_text(PLAIN)
    (tmp_path / "skip.pyt").write_text(PLAIN)
    skipped = "import canary_pyt\ncanary_pyt.directives.skipif(True, reason='no')\n"
    for down, up in (("down", "up"), ("unmet", "skip")):
        depends = f"import canary_pyt\ncanary_pyt.directives.depends_on('{up}')\n"
        (tmp_path / f"{down}.pyt").write_text(depends)
    canary(tmp_path, "add", ".")
    canary(tmp_path, "tag", "tagged", "down")
    canary(tmp_path, "meta", "create", "META", "down")

    def runs(*names: str) -> list[str]:
        out = canary(tmp_path, "run", "--dry-run", *names).stdout
        return sorted(line.split()[1] for line in out.splitlines())

    assert runs(name) == ["down", "up"]
    (tmp_path / "skip.pyt").write_text(skipped)
    canary(tmp_path, "add", "skip.pyt")
    unmet = canary(tmp_path, "run", "--dry-run", "unmet")
    assert unmet.stdout == "" and "dependency skip excluded: no" in unmet.stderr
    assert canary(tmp_path, "run", name).returncode == 0
    assert "up" not in runs(name)


def test_an_upstream_behind_one_with_a_result_does_not_run(tmp_path: Path):
    (tmp_path / "mid.pyt").write_text(PLAIN)
    canary(tmp_path, "run", "mid.pyt")
    (tmp_path / "up.pyt").write_text(PLAIN)
    for name, dep in (("mid", "up"), ("down", "mid")):
        depends = f"import canary_pyt\ncanary_pyt.directives.depends_on('{dep}')\n"
        (tmp_path / f"{name}.pyt").write_text(depends)
    canary(tmp_path, "add", ".")
    out = canary(tmp_path, "run", "--dry-run", "down").stdout
    assert [line.split()[1] for line in out.splitlines()] == ["down"]


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """plain ran and failed; other, big and story were never added."""
    (tmp_path / "plain.pyt").write_text(PLAIN)
    assert canary(tmp_path, "run", "-w", "plain.pyt", BREAK="1").returncode != 0
    (tmp_path / "other.pyt").write_text(PLAIN)
    (tmp_path / "big.pyt").write_text(BIG)
    (tmp_path / "story.pyt").write_text(STORY)
    return tmp_path


def test_a_dry_run_lists_the_jobs_and_the_exclusions(workspace):
    run = canary(workspace, "run", "--dry-run", ".")
    assert run.returncode == 0, run.stderr
    lines = sorted(line.split()[1:] for line in run.stdout.splitlines())
    assert lines == [["other", "-"], ["plain", "FAILED"]], run.stdout
    assert "dependency big excluded: Cannot accommodate" in run.stderr, run.stderr
    assert "Would run 2 jobs; 2 excluded" in run.stderr


def test_a_dry_run_follows_only(workspace):
    run = canary(workspace, "run", "--dry-run", "--only", "not_run", ".")
    assert [line.split()[1] for line in run.stdout.splitlines()] == ["other"], run.stdout
    assert "previous result = FAIL" in run.stderr


def test_a_dry_run_changes_nothing(workspace):
    canary(workspace, "status")  # the index catches up with the run's journal
    before = state(workspace)
    sessions = sorted((workspace / ".canary" / "sessions").iterdir())
    assert canary(workspace, "run", "--dry-run", ".").returncode == 0
    assert state(workspace) == before
    assert sorted((workspace / ".canary" / "sessions").iterdir()) == sessions
    # nothing was added: the workspace's own tests are still plain alone
    run = canary(workspace, "run", "--dry-run", "--only", "all")
    assert [line.split()[1] for line in run.stdout.splitlines()] == ["plain"], run.stdout


def test_a_dry_run_refuses_to_wipe(workspace):
    run = canary(workspace, "run", "-w", "--dry-run", ".")
    assert run.returncode != 0 and "-w would remove the workspace" in run.stderr, run.stderr
    assert (workspace / ".canary" / "sessions").is_dir()


def test_a_dry_run_needs_a_workspace(tmp_path: Path):
    (tmp_path / "plain.pyt").write_text(PLAIN)
    run = canary(tmp_path, "run", "--dry-run", ".")
    assert run.returncode != 0 and "no workspace here" in run.stderr, run.stderr
    assert not (tmp_path / ".canary").exists()


def test_a_dry_run_in_a_view_lists_the_jobs_there(workspace):
    run = canary(workspace, "run", "--dry-run", "TestResults/plain")
    assert run.returncode == 0 and "plain" in run.stdout, run.stderr


def test_dry_run_nests_and_drops_what_would_be_journaled(tmp_path: Path):
    from _canary.persistence.database import WorkspaceDatabase

    db = WorkspaceDatabase(tmp_path)
    with db.dry_run():
        with db.dry_run():
            pass
        assert db._dry_run, "the inner context left the outer one on"
    assert not db._dry_run
