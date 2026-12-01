# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary rm --session``: remove one session and fall back to the previous results."""

import subprocess
import sys

from _canary.workspace.workspace import Workspace

PASSING = (
    'import sys\ndef test():\n    return 0\nif __name__ == "__main__":\n    sys.exit(test())\n'
)


def canary(cwd, *args) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-m", "canary", "--no-banner", *args]
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


def test_rm_session_latest_falls_back_to_the_previous_session(tmp_path):
    (tmp_path / "a.pyt").write_text(PASSING)
    assert canary(tmp_path, "run", ".").returncode == 0
    assert canary(tmp_path, "run", "--only", "all", ".").returncode == 0
    workspace = Workspace.load(start=tmp_path)
    first, second = sorted(p.name for p in workspace.sessions_dir.iterdir())
    assert workspace.latest_session() == second

    cp = canary(tmp_path, "rm", "--session", "latest")
    assert cp.returncode == 0, cp.stderr

    workspace = Workspace.load(start=tmp_path)
    assert [p.name for p in workspace.sessions_dir.iterdir()] == [first]
    assert workspace.latest_session() == first
    [row] = workspace.db.get_results().values()
    assert row["session"] == first
    assert (tmp_path / "TestResults" / "a").resolve().is_relative_to(workspace.sessions_dir / first)


def test_rm_unknown_session_fails(tmp_path):
    (tmp_path / "a.pyt").write_text(PASSING)
    assert canary(tmp_path, "run", ".").returncode == 0
    cp = canary(tmp_path, "rm", "--session", "nope")
    assert cp.returncode != 0
    assert "no matching session" in cp.stderr
