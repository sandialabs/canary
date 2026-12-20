# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""A job records which run of each upstream job it used."""

import json
import subprocess
from pathlib import Path

from _canary.testing import run_in_process

A = """\
import sys
def test():
    pass
if __name__ == "__main__":
    sys.exit(test())
"""

B = """\
import sys
import canary_pyt
canary_pyt.directives.depends_on("a")
def test():
    {body}
if __name__ == "__main__":
    sys.exit(test())
"""


def canary(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return run_in_process(cwd, *args)


def select(cwd: Path, sql: str) -> list[dict]:
    """The rows of the SQL SELECT *sql* on the workspace of *cwd*."""
    from _canary.workspace.workspace import Workspace

    return Workspace.load(cwd).db.select(sql)


def test_a_rerun_records_the_earlier_session_its_upstream_ran_in(tmp_path):
    (tmp_path / "a.pyt").write_text(A)
    (tmp_path / "b.pyt").write_text(B.format(body="raise SystemExit(1)"))
    canary(tmp_path, "run", ".")
    (tmp_path / "b.pyt").write_text(B.format(body="pass"))
    canary(tmp_path, "run", ".")  # reruns b only; a's result comes from the first session

    sql = (
        "SELECT r.session, r.author, r.record, a.session AS a_session FROM records AS r "
        "JOIN results AS a ON a.spec_name = 'a' "
        "WHERE r.spec_name = 'b' AND r.kind = 'dependency' ORDER BY r.session"
    )
    first, second = select(tmp_path, sql)  # one per session: none carried over
    assert first["session"] != second["session"]
    assert first["a_session"] == second["a_session"] == first["session"]
    for row in (first, second):
        record = json.loads(row["record"])
        assert row["author"] == "canary"
        assert record["name"] == "a"
        assert record["session"] == first["session"]
        assert record["outcome"] == "SUCCESS"
        assert record["exec_path"] == "a"
