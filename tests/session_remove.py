# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary rm SESSION``: remove a session from view (``--undo`` restores it), or delete
it (``--hard``)."""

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


def canary(cwd: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "canary", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=os.environ | env,
    )


def outcomes(cwd: Path) -> dict[str, str]:
    run = canary(cwd, "status", "--json", "--outcome", "all")
    assert run.returncode == 0, run.stderr
    return {row["name"]: row["status"]["outcome"] for row in json.loads(run.stdout)}


def sessions(cwd: Path) -> list[dict]:
    return json.loads(canary(cwd, "info", "--json").stdout)["sessions"]


@pytest.fixture
def broken(tmp_path: Path) -> tuple[Path, str]:
    """A workspace whose build passed, then failed in a second session (returned)."""
    (tmp_path / "build.pyt").write_text(BUILD)
    (tmp_path / "smoke.pyt").write_text(SMOKE)
    assert canary(tmp_path, "run", "-w", ".").returncode == 0
    assert canary(tmp_path, "run", "--only", "all", "build.pyt", BREAK="1").returncode != 0
    assert outcomes(tmp_path)["build"] == "FAILED"
    return tmp_path, sessions(tmp_path)[-1]["name"]


def test_a_removed_session_stops_counting_and_undo_restores_it(broken):
    root, second = broken
    run = canary(root, "rm", second)
    assert (
        run.returncode == 0
        and f"Removed session {second} (canary rm {second} --undo restores it)" in run.stderr
    ), run.stderr
    assert outcomes(root) == {"build": "SUCCESS", "smoke": "SUCCESS"}
    # what was run next would not rebuild: the build's latest result is the pass before
    run = canary(root, "run", "--only", "not_pass", ".")
    assert "Excluded 2 test jobs" in run.stderr, run.stderr
    assert canary(root, "rm", second, "--undo").returncode == 0
    assert outcomes(root)["build"] == "FAILED"


def test_a_removal_is_in_the_journal_and_survives_a_reindex(broken):
    root, second = broken
    assert canary(root, "rm", second).returncode == 0
    assert canary(root, "reindex").returncode == 0
    assert outcomes(root)["build"] == "SUCCESS"


def test_a_removed_session_stays_listed_and_marked(broken):
    root, second = broken
    assert canary(root, "rm", second).returncode == 0
    assert (root / ".canary" / "sessions" / second).is_dir()
    listed = {s["name"]: s["removed"] for s in sessions(root)}
    assert listed[second] is True and list(listed.values()).count(True) == 1
    runs = json.loads(canary(root, "info", "build", "--json").stdout)["runs"]
    assert [run["removed"] for run in runs] == [False, True]
    assert "removed" in canary(root, "info", second).stdout
    log = canary(root, "log")
    assert log.returncode == 0 and f"rm {second}" in log.stdout, log.stderr


def test_latest_skips_a_removed_session(broken):
    root, second = broken
    first = sessions(root)[0]["name"]
    assert canary(root, "rm", "LATEST").returncode == 0
    for name in ("LATEST", "latest"):
        run = canary(root, "location", name)
        assert run.stdout.strip().endswith(first), run.stdout
    assert canary(root, "location", "Latest").returncode != 0
    run = canary(root, "rm", second)
    assert run.returncode == 0 and "already removed" in run.stderr, run.stderr


def test_a_job_whose_only_run_is_removed_has_not_run(tmp_path):
    (tmp_path / "build.pyt").write_text(BUILD)
    assert canary(tmp_path, "run", "-w", ".").returncode == 0
    (only,) = sessions(tmp_path)
    assert canary(tmp_path, "rm", only["name"]).returncode == 0
    assert outcomes(tmp_path) == {}
    run = canary(tmp_path, "run", "--only", "not_run", ".")
    assert run.returncode == 0, run.stderr
    assert outcomes(tmp_path) == {"build": "SUCCESS"}


def test_hard_deletes_the_session_from_the_journal_and_the_disk(broken):
    root, second = broken
    journal = root / ".canary" / "var" / "lib" / "journal"
    assert any(second in p.name for p in journal.rglob("*.jsonl"))
    run = canary(root, "rm", second, "--hard")
    assert run.returncode == 0 and f"Deleted session {second}" in run.stderr, run.stderr
    assert not (root / ".canary" / "sessions" / second).exists()
    assert not any(p.name.startswith(second) for p in journal.rglob("*.jsonl"))
    assert second not in {s["name"] for s in sessions(root)}
    assert outcomes(root)["build"] == "SUCCESS"
    assert canary(root, "reindex").returncode == 0
    assert outcomes(root)["build"] == "SUCCESS"


@pytest.mark.parametrize(
    "args,message",
    [
        (["--hard", "."], "--hard needs a session, which . is not"),
        (["--undo", "."], "--undo needs a session, which . is not"),
        ([""], "name a session to remove, or the workspace"),
        (["--session", "LATEST", "."], "name one SESSION or PATH"),
        ([], "name a session to remove, or the workspace (canary rm PATH, e.g. canary rm .)"),
        (["LATEST", "--undo"], "name the session to restore"),
        (["latest", "--undo"], "name the session to restore"),
    ],
)
def test_rm_misuse_is_a_usage_error(broken, args, message):
    root, _ = broken
    run = canary(root, "rm", *args)
    assert run.returncode == 5 and message in run.stderr, run.stderr
    assert (root / ".canary").is_dir()


def test_rm_of_what_may_be_a_path_or_a_session_removes_neither(tmp_path):
    day = tmp_path / "2026-12-28"
    day.mkdir()
    assert canary(day, "init", ".").returncode == 0
    run = canary(tmp_path, "rm", day.name)
    assert run.returncode == 5 and f"name ./{day.name} or session:{day.name}" in run.stderr
    assert (day / ".canary").is_dir()
    assert canary(tmp_path, "rm", f"./{day.name}").returncode == 0
    assert not (day / ".canary").exists()


def test_hard_and_undo_exclude_each_other(broken):
    root, second = broken
    run = canary(root, "rm", second, "--hard", "--undo")
    assert run.returncode == 5 and "not allowed with" in run.stderr, run.stderr


def test_an_unknown_session_is_an_error(broken):
    root, _ = broken
    run = canary(root, "rm", "1999-01-01")
    assert run.returncode == 3, run.stderr
    assert (root / ".canary").is_dir()


@pytest.fixture
def reused(tmp_path: Path) -> tuple[Path, str]:
    """A workspace whose second session reran smoke alone, with build's run from the first
    (returned)."""
    (tmp_path / "build.pyt").write_text(BUILD)
    (tmp_path / "smoke.pyt").write_text(SMOKE)
    assert canary(tmp_path, "run", "-w", ".").returncode == 0
    assert canary(tmp_path, "run", "--only", "all", "smoke.pyt").returncode == 0
    return tmp_path, sessions(tmp_path)[0]["name"]


def test_hard_refuses_a_session_a_later_run_used(reused):
    root, first = reused
    second = sessions(root)[1]["name"]
    run = canary(root, "rm", first, "--hard")
    assert run.returncode == 1, run.stderr
    assert f"smoke in session {second}" in run.stderr and "--force" in run.stderr
    assert (root / ".canary" / "sessions" / first).is_dir()
    run = canary(root, "rm", first, "--hard", "--force")
    assert run.returncode == 0 and f"Deleted session {first}" in run.stderr, run.stderr
    assert not (root / ".canary" / "sessions" / first).exists()


def test_hard_deletes_a_session_whose_jobs_later_ran_again(tmp_path):
    (tmp_path / "build.pyt").write_text(BUILD)
    (tmp_path / "smoke.pyt").write_text(SMOKE)
    assert canary(tmp_path, "run", "-w", ".").returncode == 0
    assert canary(tmp_path, "run", "--only", "all", ".").returncode == 0
    first = sessions(tmp_path)[0]["name"]
    run = canary(tmp_path, "rm", first, "--hard")
    assert run.returncode == 0, run.stderr


def test_force_goes_with_hard(broken):
    root, second = broken
    run = canary(root, "rm", second, "--force")
    assert run.returncode == 5 and "-f/--force goes with --hard" in run.stderr, run.stderr


def test_query_counts_no_removed_run_as_the_latest(broken):
    root, second = broken
    run = canary(root, "query", "build", "status")
    assert f"this is the latest ({second})" in run.stderr, run.stderr
    assert canary(root, "rm", second).returncode == 0
    run = canary(root, "query", "build", "status")
    assert run.returncode == 0 and "note:" not in run.stderr, run.stderr
