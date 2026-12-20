# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary find -g``: the dependency tree of the jobs found."""

import subprocess
import sys
from pathlib import Path

PASS = """\
import sys
def test():
    return 0
if __name__ == "__main__":
    sys.exit(test())
"""


def needs(upstream: str) -> str:
    return f"import canary_pyt\ncanary_pyt.directives.depends_on({upstream!r})\n" + PASS


def test_the_last_entry_hangs_its_dependencies_from_spaces(tmp_path: Path) -> None:
    (tmp_path / "build.pyt").write_text(PASS)
    (tmp_path / "configure.pyt").write_text(PASS)
    (tmp_path / "smoke.pyt").write_text(needs("build"))
    (tmp_path / "unit.pyt").write_text(needs("configure"))
    run = subprocess.run(
        [sys.executable, "-m", "canary", "find", "-g", "."],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout.splitlines() == [
        "├── smoke",
        "│   └── build",
        "└── unit",
        "    └── configure",
    ]
