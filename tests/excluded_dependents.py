# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""A job whose upstream is excluded from a run is excluded too, and says which and why."""

import subprocess
import sys
from pathlib import Path

BIG = "import canary_pyt\ncanary_pyt.directives.nodes(2)\n"


def job(*upstreams: str) -> str:
    deps = "".join(f"canary_pyt.directives.depends_on({u!r})\n" for u in upstreams)
    return "import sys, canary_pyt\n" + deps + 'if __name__ == "__main__":\n    sys.exit(0)\n'


def test_dependents_of_an_excluded_job_are_listed_with_its_reason(tmp_path: Path):
    (tmp_path / "big.pyt").write_text(BIG + job())
    (tmp_path / "story.pyt").write_text(job("big"))
    (tmp_path / "figures.pyt").write_text(job("story"))
    (tmp_path / "plain.pyt").write_text(job())
    run = subprocess.run(
        [sys.executable, "-m", "canary", "-r", "nodes=1", "run", "-w", "."],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stderr
    assert "Excluded 3 test jobs" in run.stderr, run.stderr
    # figures is excluded for big, the job its exclusion began from, not for story
    row = next(line for line in run.stderr.splitlines() if "dependency big excluded" in line)
    assert "Cannot accommodate request requiring 2" in row and row.rstrip().endswith("2"), row
    assert "dependency story" not in run.stderr
