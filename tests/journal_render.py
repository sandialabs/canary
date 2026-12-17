# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""A job's lock file is a view: the journal alone renders it."""

import json
import shutil
import subprocess

import pytest

from _canary.core import jobjournal
from _canary.core import jobrecords as J
from _canary.persistence.journal_index import JournalIndex
from _canary.testing import run_in_process
from _canary.util import json_helper

UPSTREAM = """\
import sys
import canary
canary.directives.parameterize("n", (1, 2))
def test():
    with canary.get_instance().open() as f:
        f.add_measurement("up", 1)
if __name__ == "__main__":
    sys.exit(test())
"""

DOWNSTREAM = """\
import sys
import canary
canary.directives.depends_on("up.n=1")
def test():
    with canary.get_instance().open() as f:
        f.add_measurement("down", [1, 2.5, "x"])
        f.add_record("software", {"name": "solver", "version": "1.0"})
    with canary.get_instance().open() as f:
        f.add_measurement("down", 3)
        f.add_measurement("later", {"k": None}, replace=True)
if __name__ == "__main__":
    sys.exit(test())
"""


def test_a_finished_jobs_lock_is_rendered_from_the_journal_alone(tmp_path):
    (tmp_path / "up.pyt").write_text(UPSTREAM)
    (tmp_path / "down.pyt").write_text(DOWNSTREAM)
    cp = run_in_process(tmp_path, "run", "-w", ".")
    assert cp.returncode == 0, cp.stderr
    root = tmp_path / ".canary"
    assert not list((root / "var/lib/journal" / "inflight").glob("*/*"))
    locks = list((root / "sessions").glob("*/*/testcase.lock"))
    assert len(locks) == 3
    (down,) = [json.loads(p.read_text()) for p in locks if p.parent.name == "down"]
    # The first value of a name is kept; a replace replaces it.
    assert down["measurements"]["down"] == [1, 2.5, "x"]
    assert down["measurements"]["later"] == {"k": None}
    assert [r["record"]["name"] for r in down["records"] if r["kind"] == "software"] == ["solver"]
    for lock in locks:
        stored = json.loads(lock.read_text())
        lock.unlink()
        session, job_id = stored["workspace"]["session"], stored["spec"]["id"]
        job = jobjournal.job_from_journal(
            root / "var/lib/journal", root / "sessions", session, job_id
        )
        assert job is not None
        rendered = json.loads(json_helper.dumps(job))
        for key in stored:
            if key == "upstream":
                for uid, up in stored[key].items():
                    for k in up:
                        assert rendered[key][uid][k] == up[k], (lock.parent.name, k)
            assert rendered[key] == stored[key], (lock.parent.name, key)
        assert rendered == stored


CLOBBERS_THE_LOCK = """\
import sys
import canary
canary.directives.copy(src="data.json", dst="{dst}")
def test():
    pass
if __name__ == "__main__":
    sys.exit(test())
"""


@pytest.mark.parametrize("dst", ["testcase.lock", "x/../testcase.lock", "./.canary/a"])
def test_an_asset_put_where_canary_keeps_the_lock_breaks_the_job(tmp_path, dst):
    (tmp_path / "data.json").write_text("{}")
    (tmp_path / "clobber.pyt").write_text(CLOBBERS_THE_LOCK.replace("{dst}", dst))
    cp = run_in_process(tmp_path, "run", "-w", ".")
    assert cp.returncode != 0
    (lock,) = (tmp_path / ".canary" / "sessions").glob("*/clobber/testcase.lock")
    stored = json.loads(lock.read_text())
    assert stored["status"]["outcome"] == "BROKEN"
    assert "which canary keeps in the job's directory" in stored["status"]["reason"]


RANK = """\
import os
import canary
rank = int(os.environ["OMPI_COMM_WORLD_RANK"])
with canary.get_instance().open() as f:
    f.add_record("rank", {"rank": rank})
    f.add_measurement(f"rank{rank}", rank)
    f.add_measurement("shared", rank)
"""

MPI_JOB = """\
import subprocess
import sys
import canary
canary.directives.copy("rank.py")
def test():
    cmd = ["mpirun", "--oversubscribe", "-n", "64", sys.executable, "rank.py"]
    subprocess.run(cmd, check=True)
if __name__ == "__main__":
    sys.exit(test())
"""


def _open_mpi() -> bool:
    if shutil.which("mpirun") is None:
        return False
    cp = subprocess.run(["mpirun", "--version"], capture_output=True, text=True)
    return "Open MPI" in cp.stdout + cp.stderr


@pytest.mark.skipif(
    not _open_mpi(), reason="needs Open MPI (--oversubscribe, OMPI_COMM_WORLD_RANK)"
)
def test_every_rank_of_an_mpi_job_adding_records_is_kept(tmp_path):
    (tmp_path / "rank.py").write_text(RANK)
    (tmp_path / "mpi.pyt").write_text(MPI_JOB)
    cp = run_in_process(tmp_path, "run", "-w", ".")
    assert cp.returncode == 0, cp.stderr
    root = tmp_path / ".canary"
    (lock,) = (root / "sessions").glob("*/mpi/testcase.lock")
    stored = json.loads(lock.read_text())
    ranks = sorted(r["record"]["rank"] for r in stored["records"] if r["kind"] == "rank")
    assert ranks == list(range(64))
    assert all(stored["measurements"][f"rank{i}"] == i for i in range(64))
    assert stored["measurements"]["shared"] in range(64)  # one rank's: which is undefined
    assert not list(
        (root / "var/lib/journal" / "inflight").iterdir()
    )  # the runner moved the ranks'
    ix = JournalIndex(root / "var/lib/workspace.sqlite3", root / "var/lib/journal")
    assert not ix.catch_up().invalid
    rows = [r for r in ix.rows(J.RECORDS) if r[J.RECORDS.columns.index("kind")] == "rank"]
    assert len(rows) == 64
