# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary annotate``: from inside a job (CANARY_LOCKFILE), and on a finished run (--job)."""

import getpass
import json
import os
import subprocess
from pathlib import Path

import pytest

from _canary.testing import run_in_process

JOB = """\
import os
import subprocess
import sys
import canary

def annotate(*args):
    return subprocess.run([sys.executable, "-m", "canary", "annotate", *args],
                          capture_output=True, text=True)

def test():
    os.makedirs("scratch")
    os.chdir("scratch")  # away from testcase.lock, as solver scripts do
    cp = annotate(
        "-r", "software", "name=my_fe_solver", "version=2026.10",
        "-r", "note", "text=refined mesh",
        "-m", "max_stress=412.5", "-m", "solver=fast",
        "--author", "Claude",
    )
    assert cp.returncode == 0, cp.stderr
    cp = annotate("-r", "file", '{"path": "out.exo", "bytes": 1024}')
    assert cp.returncode == 0, cp.stderr
    cp = annotate("-m", "max_stress=1")
    assert cp.returncode == 0 and "already recorded" in cp.stderr, cp.stderr
    assert canary.get_instance().id == os.environ["CANARY_JOB_ID"]

if __name__ == "__main__":
    sys.exit(test())
"""

PASS = """\
import sys
def test():
    pass
if __name__ == "__main__":
    sys.exit(test())
"""


def canary(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return run_in_process(cwd, *args)


def select(cwd: Path, sql: str) -> list[dict]:
    """The rows of the SQL SELECT *sql* on the workspace of *cwd*."""
    from _canary.workspace.workspace import Workspace

    return Workspace.load(cwd).db.select(sql)


def query_jobs(cwd: Path, *args: str) -> list[dict]:
    cp = canary(cwd, "status", "--json", "--outcome", "all", "--full-ids", *args)
    assert cp.returncode == 0, cp.stderr
    return json.loads(cp.stdout)


def results(cwd: Path) -> list[dict]:
    sql = "SELECT session, measurements, records FROM results ORDER BY session"
    return [
        {**r, "measurements": json.loads(r["measurements"]), "records": json.loads(r["records"])}
        for r in select(cwd, sql)
    ]


def test_annotate_from_inside_a_job(tmp_path):
    (tmp_path / "case.pyt").write_text(JOB)
    canary(tmp_path, "run", ".")
    (job,) = query_jobs(tmp_path)
    assert job["status"]["outcome"] == "SUCCESS", canary(tmp_path, "log", "-j", job["id"]).stdout
    assert job["measurements"]["max_stress"] == 412.5
    assert job["measurements"]["solver"] == "fast"

    lock = json.loads((Path(job["exec_dir"]) / "testcase.lock").read_text())
    by_kind = {r["kind"]: r for r in lock["records"]}
    assert by_kind["software"]["record"] == {"name": "my_fe_solver", "version": "2026.10"}
    assert by_kind["software"]["author"] == "Claude"
    assert by_kind["note"]["record"] == {"text": "refined mesh"}
    assert by_kind["file"]["record"] == {"path": "out.exo", "bytes": 1024}
    assert by_kind["file"]["author"] == getpass.getuser()
    assert "measurement" not in by_kind  # the job's own measurements are not annotations


def test_annotate_a_finished_run(tmp_path):
    (tmp_path / "case.pyt").write_text(PASS)
    canary(tmp_path, "run", ".")
    canary(tmp_path, "run", "--only", "all", ".")
    first, second = results(tmp_path)

    cp = canary(
        tmp_path, "annotate", "--job", "case", "--session", first["session"],
        "-r", "note", "text=accepted for review", "-m", "verdict=accepted",
        "--author", "Tim Fuller",
    )  # fmt: skip
    assert cp.returncode == 0, cp.stderr
    old, latest = results(tmp_path)
    assert old["session"] == first["session"]
    assert latest == second  # annotating an older run leaves the latest alone
    assert old["measurements"]["verdict"] == "accepted"
    note, measured = old["records"][-2:]
    assert (note["kind"], note["author"]) == ("note", "Tim Fuller")
    assert note["record"] == {"text": "accepted for review"}
    assert (measured["kind"], measured["author"]) == ("measurement", "Tim Fuller")
    assert measured["record"] == {"name": "verdict", "value": "accepted"}

    (job,) = query_jobs(tmp_path, "-s", first["session"])
    lock = json.loads((Path(job["exec_dir"]) / "testcase.lock").read_text())
    assert lock["records"] == old["records"]

    cp = canary(tmp_path, "annotate", "--job", "case", "--session", first["session"],
                "-m", "verdict=rejected")  # fmt: skip
    assert cp.returncode == 0 and "already recorded" in cp.stderr
    kept, _ = results(tmp_path)
    assert kept["measurements"]["verdict"] == "accepted"
    cp = canary(tmp_path, "annotate", "--job", "case", "--session", first["session"],
                "-m", "verdict=rejected", "--replace")  # fmt: skip
    assert cp.returncode == 0, cp.stderr
    old, _ = results(tmp_path)
    assert old["measurements"]["verdict"] == "rejected"
    for run in (old, latest):
        cp = canary(tmp_path, "query", "-j", "case", "-s", run["session"], "records", "--terse")
        assert json.loads(cp.stdout) == run["records"]
    assert old["records"][-1]["record"] == {
        "name": "verdict", "value": "rejected", "previous": "accepted"
    }  # fmt: skip


@pytest.mark.skipif(os.getenv("CI") is not None, reason="Skip in CI")
def test_annotate_a_run_whose_lock_is_gone(tmp_path):
    (tmp_path / "case.pyt").write_text(PASS)
    canary(tmp_path, "run", ".")
    (job,) = query_jobs(tmp_path)
    (Path(job["exec_dir"]) / "testcase.lock").unlink()
    cp = canary(tmp_path, "annotate", "--job", job["id"], "-r", "note", "text=lock lost")
    assert cp.returncode == 0, cp.stderr
    assert "annotating the journal only" in cp.stderr
    (row,) = results(tmp_path)
    assert row["records"][-1]["record"] == {"text": "lock lost"}


def resubmit(root: Path, job_id: str, submitted: float) -> None:
    """Rewrite the journal as if *job_id*'s run had been submitted at *submitted*, then
    rebuild the index from it."""
    from _canary.core.job import attempt_of

    attempt = attempt_of(submitted)
    for path in (root / ".canary/var/lib/journal").rglob("*.jsonl"):
        lines = []
        for line in path.read_text().splitlines():
            record = json.loads(line)
            if record.get("job") == job_id:
                record["attempt"] = attempt
                if "submitted" in (record.get("payload") or {}):
                    record["payload"]["submitted"] = submitted
            lines.append(json.dumps(record, separators=(",", ":")))
        path.write_text("\n".join(lines) + "\n")
    (root / ".canary/var/lib/workspace.sqlite3").unlink()
    assert canary(root, "reindex").returncode == 0


def test_annotate_a_run_whose_lock_is_gone_submitted_on_a_half_microsecond(tmp_path):
    """The run's attempt is read from the index, not recomputed from its times there:
    printed to the microsecond, this submission time rounds up, and its attempt (Python's
    round, half to even) does not, so the annotation went to no run."""
    (tmp_path / "case.pyt").write_text(PASS)
    canary(tmp_path, "run", ".")
    (job,) = query_jobs(tmp_path)
    resubmit(tmp_path, job["id"], 1797721401.3417885)
    (Path(job["exec_dir"]) / "testcase.lock").unlink()
    cp = canary(tmp_path, "annotate", "--job", job["id"], "-r", "note", "text=lock lost")
    assert cp.returncode == 0, cp.stderr
    (row,) = results(tmp_path)
    assert row["records"][-1]["record"] == {"text": "lock lost"}


@pytest.mark.parametrize("submitted", [1797721401.3417885, 1797724303.9848815])
def test_a_job_read_from_the_index_names_its_run(tmp_path, submitted):
    """A job loaded from the index gives back its run's attempt.  Its submission time was
    printed from the REAL, and on a half microsecond rounded the other way: a status set on
    the loaded job then went to an older run, behind the one it replaced."""
    from _canary.core.job import attempt_of
    from _canary.util.filesystem import working_dir
    from _canary.workspace.workspace import Workspace

    (tmp_path / "case.pyt").write_text(PASS)
    canary(tmp_path, "run", ".")
    (job,) = query_jobs(tmp_path)
    resubmit(tmp_path, job["id"], submitted)
    with working_dir(tmp_path):
        workspace = Workspace.load()
        (loaded,) = workspace.load_jobs()
        indexed = workspace.db.run_attempt(job["id"], job["session"])
    assert indexed == attempt_of(submitted)
    assert attempt_of(loaded.timekeeper._submitted) == indexed


def test_annotate_outside_a_job_needs_job(tmp_path, monkeypatch):
    monkeypatch.delenv("CANARY_LOCKFILE", raising=False)
    cp = canary(tmp_path, "annotate", "-r", "note", "text=hi")
    assert cp.returncode == 1
    assert "must run inside a canary job" in cp.stderr


def test_annotate_rejects_bad_arguments(tmp_path, monkeypatch):
    monkeypatch.setenv("CANARY_LOCKFILE", str(tmp_path / "testcase.lock"))
    for args, error in [
        ((), "nothing to add"),
        (("-r", "note", "oops"), "expected NAME=VALUE"),
        (("-r", "text=hi"), "needs a record kind"),
        (("-r", "file", "[1]"), "expected NAME=VALUE"),
        (("--session", "x", "-m", "a=1"), "-s SESSION needs -j JOB"),
    ]:
        cp = canary(tmp_path, "annotate", *args)
        assert cp.returncode == 1, args
        assert error in cp.stderr, (args, cp.stderr)


def test_annotate_several_jobs_and_a_run_in_a_session(tmp_path):
    """-j is repeatable, and -s with it picks each job's run in that session."""
    (tmp_path / "a.pyt").write_text(PASS)
    (tmp_path / "b.pyt").write_text(PASS)
    canary(tmp_path, "run", ".")
    canary(tmp_path, "run", "--only", "all", ".")
    first = json.loads(canary(tmp_path, "log", "--json").stdout)[0]["sessions"][0]["name"]
    cp = canary(tmp_path, "annotate", "-j", "a", "-j", "b", "-s", first, "-m", "checked=1")
    assert cp.returncode == 0, cp.stderr
    for job in ("a", "b"):
        old = canary(tmp_path, "query", "-j", job, "-s", first, "measurements.checked")
        assert json.loads(old.stdout) == 1
        latest = canary(tmp_path, "query", "-j", job, "measurements.checked")
        assert latest.returncode == 1  # the latest run was not annotated
