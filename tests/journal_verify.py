# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import subprocess
import sys

import pytest

from _canary.util import journal

JOB = """\
import sys
import canary

if __name__ == "__main__":
    with canary.get_instance().open() as f:
        f.add_measurement("answer", 42)
    sys.exit(1)
"""


def canary(cwd, *args):
    cmd = [sys.executable, "-m", "canary", *args]
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


def verify(cwd):
    run = canary(cwd, "verify", "--json")
    report = json.loads(run.stdout)
    assert run.returncode == (1 if report["problems"] else 0), run.stderr
    return report


@pytest.fixture
def ran(tmp_path):
    (tmp_path / "job.pyt").write_text(JOB)
    canary(tmp_path, "run", "-w", ".")
    (session,) = [p.name for p in (tmp_path / ".canary" / "sessions").iterdir()]
    return tmp_path, session


def pack_of(root, session):
    directory = root / ".canary" / "var/lib/journal"
    (path,) = journal.files(directory, journal.COMPLETED, session)
    return path


def test_a_journal_as_canary_wrote_it_verifies(ran):
    root, session = ran
    report = verify(root)
    assert report["problems"] == [] and report["notes"] == []
    assert report["records"] > 0 and report["files"] == 2  # the run's operation and session


def test_annotations_after_the_run_leave_its_seal_whole(ran):
    root, session = ran
    job = json.loads(canary(root, "query", "-j", "job", "spec.id").stdout)
    assert canary(root, "measurement", f"job:{job}", '{"verdict": "ok"}').returncode == 0
    assert canary(root, "annotate", f"job:{job}", "accepted").returncode == 0
    report = verify(root)
    assert report["problems"] == []
    assert report["notes"] == [f"session {session}: 1 annotation(s) made after its seal"]


def test_a_lost_record_breaks_the_seal_and_the_pack(ran):
    root, session = ran
    path = pack_of(root, session)
    lines = path.read_text().splitlines(keepends=True)
    lost = next(i for i, line in enumerate(lines) if '"job.measurement"' in line)
    path.write_text("".join(lines[:lost] + lines[lost + 1 :]))
    assert canary(root, "reindex").returncode == 0  # the index agrees: only the seal can tell
    problems = verify(root)["problems"]
    assert problems == [
        f"{path.relative_to(path.parents[2])}: does not match the hash in its name",
        f"session {session}: its jobs changed after it was sealed",
    ]


def test_a_torn_line_in_a_completed_file_is_a_problem(ran):
    root, session = ran
    path = pack_of(root, session)
    with open(path, "a") as fh:
        fh.write('{"v": 1, "id": "x"')
    problems = verify(root)["problems"]
    assert f"{path.relative_to(path.parents[2])}: its last line is torn" in problems


def test_an_index_that_lost_rows_differs_from_the_journal(ran):
    import sqlite3

    root, _ = ran
    conn = sqlite3.connect(root / ".canary" / "var/lib/workspace.sqlite3")
    with conn:
        conn.execute("DELETE FROM job_latest")
    conn.close()
    assert verify(root)["problems"] == ["the index's job_latest differs from the journal"]
    assert canary(root, "reindex").returncode == 0
    assert verify(root)["problems"] == []


def test_a_rerun_in_place_seals_the_session_again(ran):
    root, session = ran
    rerun = canary(root / "TestResults", "run", ".")
    assert "1 total: 1 failed" in rerun.stdout + rerun.stderr  # it ran, and fails again
    dirs = [p.parent.name for p in (root / ".canary" / "sessions").glob("*/job")]
    assert dirs == [session]  # where it ran before, not in the rerun's session
    assert verify(root)["problems"] == []


def test_runhook_seals_and_packs_what_its_hooks_changed(ran):
    root, session = ran
    assert canary(root, "runhook", "canary_runtest_finish").returncode == 0
    assert verify(root)["problems"] == []
    pack_of(root, session)  # one file
