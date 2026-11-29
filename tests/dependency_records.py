# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""A job records which run of each upstream job it used."""

import json
import subprocess
import sys
from pathlib import Path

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
    argv = [sys.executable, "-m", "canary", *args]
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=120)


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
    cp = canary(tmp_path, "query", "db", "--terse", sql)
    assert cp.returncode == 0, cp.stderr
    first, second = json.loads(cp.stdout)  # one per session: none carried over
    assert first["session"] != second["session"]
    assert first["a_session"] == second["a_session"] == first["session"]
    for row in (first, second):
        record = json.loads(row["record"])
        assert row["author"] == "canary"
        assert record["name"] == "a"
        assert record["session"] == first["session"]
        assert record["outcome"] == "SUCCESS"
        assert record["exec_path"] == "a"
