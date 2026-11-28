# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary run --fail-fast`` stops the session at the first job that does not pass."""

import subprocess
import sys
import time

FAILS = """\
import sys
if __name__ == "__main__":
    sys.exit(1)
"""

SLOW = """\
import time
if __name__ == "__main__":
    time.sleep(60)
"""


def test_fail_fast_stops_the_session_at_the_first_failure(tmp_path):
    (tmp_path / "fails.pyt").write_text(FAILS)
    (tmp_path / "slow.pyt").write_text(SLOW)
    argv = [sys.executable, "-m", "canary", "run", "--fail-fast", "--workers", "2", "."]
    start = time.time()
    out = subprocess.run(argv, cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert time.time() - start < 45, out.stderr
    assert out.returncode != 0
    assert "fail_fast: " in out.stdout + out.stderr
