# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary measurement``: from inside a job (CANARY_LOCKFILE), and on a finished run (job:ID)."""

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

def measurement(*args, **kwargs):
    return subprocess.run([sys.executable, "-m", "canary", "measurement", *args],
                          capture_output=True, text=True, **kwargs)

def test():
    os.makedirs("scratch")
    os.chdir("scratch")  # away from testcase.lock, as solver scripts do
    cp = measurement('{"max_stress": 412.5, "solver.iterations": 17, "tried": 1}')
    assert cp.returncode == 0, cp.stderr
    cp = measurement("-", input='{"mesh": {"h": [1, 2]}}')
    assert cp.returncode == 0, cp.stderr
    cp = measurement('{"max_stress": 1}')
    assert cp.returncode == 0 and "already recorded" in cp.stderr, cp.stderr
    cp = measurement('{"tried": 2}', "--replace")
    assert cp.returncode == 0, cp.stderr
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
    cp = canary(cwd, "status", "--json", "--outcome", "all", *args)
    assert cp.returncode == 0, cp.stderr
    return json.loads(cp.stdout)


def results(cwd: Path) -> list[dict]:
    sql = "SELECT session, measurements FROM results ORDER BY session"
    return [{**r, "measurements": json.loads(r["measurements"])} for r in select(cwd, sql)]


def test_measurements_from_inside_a_job(tmp_path):
    (tmp_path / "case.pyt").write_text(JOB)
    canary(tmp_path, "run", ".")
    (job,) = query_jobs(tmp_path)
    assert job["status"]["outcome"] == "SUCCESS", canary(tmp_path, "log", job["id"]).stdout
    measured = {"max_stress": 412.5, "solver.iterations": 17, "mesh": {"h": [1, 2]}, "tried": 2}
    assert job["measurements"].items() >= measured.items()
    # A measurement of the job's own gets no note
    assert not any(t.startswith("added measurements") for t, _, _ in notes_on(tmp_path, job["id"]))


def test_measurements_on_the_latest_finished_run(tmp_path):
    (tmp_path / "case.pyt").write_text(PASS)
    canary(tmp_path, "run", ".")
    canary(tmp_path, "run", "--only", "all", ".")
    (job,) = query_jobs(tmp_path)
    name = f"job:{job['id'][:8]}"
    first = results(tmp_path)[0]

    assert canary(tmp_path, "measurement", name, '{"verdict": "accepted"}').returncode == 0
    earlier, latest = results(tmp_path)
    assert earlier == first
    assert latest["measurements"]["verdict"] == "accepted"
    lock = json.loads((Path(job["exec_dir"]) / "testcase.lock").read_text())
    assert lock["measurements"]["verdict"] == "accepted"
    assert notes_on(tmp_path, job["id"])[-1][:2] == (
        'added measurements: verdict = "accepted"',
        getpass.getuser(),
    )

    cp = canary(tmp_path, "measurement", name, '{"verdict": "rejected", "n": 1}')
    assert cp.returncode == 0 and "already recorded" in cp.stderr
    latest = results(tmp_path)[1]
    assert (latest["measurements"]["verdict"], latest["measurements"]["n"]) == ("accepted", 1)
    cp = canary(tmp_path, "measurement", name, '{"verdict": "rejected"}', "--replace")
    assert cp.returncode == 0, cp.stderr
    latest = results(tmp_path)[1]
    assert latest["measurements"]["verdict"] == "rejected"
    texts = [text for text, _, _ in notes_on(tmp_path, job["id"])]
    assert texts[-2:] == [
        "added measurements: n = 1",
        'added measurements: verdict = "rejected" (was "accepted")',
    ]


@pytest.mark.skipif(os.getenv("CI") is not None, reason="Skip in CI")
def test_measurements_on_a_run_whose_lock_is_gone(tmp_path):
    (tmp_path / "case.pyt").write_text(PASS)
    canary(tmp_path, "run", ".")
    (job,) = query_jobs(tmp_path)
    (Path(job["exec_dir"]) / "testcase.lock").unlink()
    cp = canary(tmp_path, "measurement", f"job:{job['id']}", '{"lost": true}')
    assert cp.returncode == 0, cp.stderr
    assert "writing to the journal only" in cp.stderr
    (row,) = results(tmp_path)
    assert row["measurements"]["lost"] is True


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


def test_measurements_on_a_run_whose_lock_is_gone_submitted_on_a_half_microsecond(tmp_path):
    """The run's attempt is read from the index, not recomputed: this submission time rounds up
    when printed to the microsecond, but its attempt (Python's round, half to even) does not."""
    (tmp_path / "case.pyt").write_text(PASS)
    canary(tmp_path, "run", ".")
    (job,) = query_jobs(tmp_path)
    resubmit(tmp_path, job["id"], 1797721401.3417885)
    (Path(job["exec_dir"]) / "testcase.lock").unlink()
    cp = canary(tmp_path, "measurement", f"job:{job['id']}", '{"lost": true}')
    assert cp.returncode == 0, cp.stderr
    (row,) = results(tmp_path)
    assert row["measurements"]["lost"] is True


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


def test_measurements_outside_a_job_need_a_job(tmp_path, monkeypatch):
    monkeypatch.delenv("CANARY_LOCKFILE", raising=False)
    cp = canary(tmp_path, "measurement", '{"n": 1}')
    assert cp.returncode == 5
    assert "must run inside a canary job" in cp.stderr


@pytest.mark.parametrize(
    "args,returncode,error",
    [
        (("[1]",), 5, "must be a JSON object"),
        (("5",), 3, "no such job"),
        (("{}",), 5, "no measurements"),
        (('{"": 1}',), 5, "needs a name"),
        (("{n=1}",), 5, "not JSON"),
        (("e-5ec2e08", '{"n": 1}'), 5, "is on a job"),
        (("2026-12-26", '{"n": 1}'), 5, "is on a job"),
        (("case", '{"n": 1}'), 3, "no such job"),
        (("job:0", '{"n": 1}'), 3, "no such job"),
    ],
)
def test_measurement_rejects_bad_arguments(tmp_path, args, returncode, error):
    canary(tmp_path, "init", ".")
    cp = canary(tmp_path, "measurement", *args)
    assert cp.returncode == returncode and error in cp.stderr, cp.stderr


def test_a_job_that_has_not_run_has_no_run_to_measure(tmp_path):
    (tmp_path / "case.pyt").write_text(PASS)
    canary(tmp_path, "add", ".")
    spec = json.loads(canary(tmp_path, "info", "case", "--json").stdout)
    cp = canary(tmp_path, "measurement", f"job:{spec['id']}", '{"n": 1}')
    assert cp.returncode == 3 and "has no result" in cp.stderr, cp.stderr


def test_a_measurement_goes_on_the_run_in_a_session(tmp_path):
    (tmp_path / "case.pyt").write_text(PASS)
    canary(tmp_path, "run", ".")
    canary(tmp_path, "run", "--only", "all", ".")
    first, last = sorted(
        p.name for p in (tmp_path / ".canary" / "sessions").iterdir() if p.is_dir()
    )
    job = "case"
    cp = canary(tmp_path, "measurement", f"{job}@{first}", '{"v": "rejected"}', "--author", "ann")
    assert cp.returncode == 0, cp.stderr
    assert canary(tmp_path, "measurement", job, '{"v": "accepted"}').returncode == 0
    listed = {
        s: json.loads(canary(tmp_path, "measurement", f"{job}@{s}").stdout) for s in (first, last)
    }
    assert (listed[first]["v"], listed[last]["v"]) == ("rejected", "accepted")
    authors = [(session, author) for _, author, session in notes_on(tmp_path, job_id(tmp_path))]
    assert authors == [(first, "ann"), (last, getpass.getuser())]
    for args, returncode, error in [
        (("--author", "me"), 5, "--author needs JSON"),
        (("--replace",), 5, "--replace needs JSON"),
    ]:
        cp = canary(tmp_path, "measurement", job, *args)
        assert cp.returncode == returncode and error in cp.stderr, (args, cp.stderr)
    cp = canary(tmp_path, "measurement", f"{job}@1999")
    assert cp.returncode == 3 and "no matching session" in cp.stderr, cp.stderr
    cp = canary(tmp_path, "measurement", first, '{"v": 1}')
    assert cp.returncode == 5 and "a measurement is on a job, not session" in cp.stderr, cp.stderr


def job_id(cwd: Path, name: str = "case") -> str:
    return json.loads(canary(cwd, "info", name, "--json").stdout)["id"]


def notes_on(cwd: Path, job_id: str) -> list[tuple[str, str, str | None]]:
    """The text, author and session of each note on the job, oldest first."""
    from _canary.workspace.workspace import Workspace

    notes = Workspace.load(cwd).db.notes("job", job_id)
    return [(n["text"], n["author"], n["session"]) for n in notes]


def test_a_value_under_a_name_canary_records_is_ignored(tmp_path):
    """Whatever adds it, the console says so, and nothing fails."""
    (tmp_path / "case.pyt").write_text(
        "import canary\n"
        "if __name__ == '__main__':\n"
        "    print('Traceback (most recent call last):\\nValueError: handled')\n"
        "    with canary.get_instance().open() as f:\n"
        "        f.add_measurement('duration', list(range(9999)), replace=True)\n"
        "        f.add_measurement('warning', 98)\n"
        "        f.add_measurement('mine', 1)\n"
    )
    (tmp_path / "canaryconf.py").write_text(
        "import canary\n"
        "@canary.hookimpl\n"
        "def canary_runtest_finish(case):\n"
        "    case.add_measurement('samples', 97, replace=True)\n"
        "    case.add_measurement('failure', object())\n"
    )
    cp = canary(tmp_path, "run", ".")
    assert cp.returncode == 0, cp.stderr
    for name in ("duration", "samples", "warning"):
        assert cp.stderr.count(f"IGNORED a value for the measurement {name!r}") == 1, cp.stderr
    notes = [text for text, author, _ in notes_on(tmp_path, job_id(tmp_path)) if author == "canary"]
    assert len(notes) == 4 and all(len(text) < 200 for text in notes), notes
    assert any("samples = 97: canary records samples itself" in text for text in notes), notes
    cp = canary(tmp_path, "measurement", "case", '{"inputs": 96, "late": 2}', "--replace")
    assert cp.returncode == 0 and "IGNORED a value for the measurement 'inputs'" in cp.stderr
    assert canary(tmp_path, "measurement", "case", '{"inputs": 96}').returncode == 0
    listed = json.loads(canary(tmp_path, "measurement", "case").stdout)
    assert (listed["mine"], listed["late"]) == (1, 2)
    assert isinstance(listed["duration"], float)
    assert not {96, 97, 98} & {v for v in listed.values() if isinstance(v, int | float)}
    assert listed["warning"]["signature"] == "ValueError: handled"


def test_the_published_names_are_those_canary_records(tmp_path):
    from _canary.core.job import CANARY_MEASUREMENTS
    from _canary.util.query_data import load_query_data

    published = json.dumps(load_query_data("canary.data", "capabilities.json"))
    assert f'"reserved_names": {json.dumps(sorted(CANARY_MEASUREMENTS))}' in published
    root = Path(__file__).parents[1]
    manual = root / "docs/source/results/measurements.rst"
    if manual.exists():
        assert all(f"``{name}``" in manual.read_text() for name in CANARY_MEASUREMENTS)
