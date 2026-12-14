# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary flux run`` in a real Flux test instance of two nodes.

Needs ``flux`` on ``PATH``, its Python bindings importable, and a way for Flux to reach
the instance's nodes (``FLUX_SSH``, or ``rsh``); skipped otherwise.
"""

import json
import os
import shutil
import subprocess
import sys

import pytest


def bindings_import() -> bool:
    cmd = [sys.executable, "-c", "import flux.job, flux.resource"]
    return subprocess.run(cmd, capture_output=True).returncode == 0


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("flux") is None, reason="flux not found"),
    pytest.mark.skipif(not bindings_import(), reason="flux Python bindings not importable"),
    pytest.mark.skipif(
        not (os.getenv("FLUX_SSH") or shutil.which("rsh")), reason="no FLUX_SSH or rsh"
    ),
]

SUITE = {
    "a.pyt": "import sys\n\nif __name__ == '__main__':\n    sys.exit(0)\n",
    "b.pyt": """\
import sys

import canary
import canary_pyt

canary_pyt.directives.depends_on("a")

if __name__ == "__main__":
    assert canary.get_instance().dependencies[0].name == "a"
""",
    "fail.pyt": "import sys\n\nif __name__ == '__main__':\n    sys.exit(1)\n",
    "wide.pyt": """\
import subprocess
import sys

import canary_pyt

canary_pyt.directives.parameterize("nodes,cpus", [(2, 2)])

if __name__ == "__main__":
    out = subprocess.check_output(["flux", "resource", "list", "-no", "{nnodes}"], text=True)
    sys.exit(0 if out.strip() == "2" else 1)
""",
}


def test_flux_run_runs_each_jobs_command_in_the_allocation(tmp_path):
    suite = tmp_path / "suite"
    suite.mkdir()
    for name, text in SUITE.items():
        (suite / name).write_text(text)
    work = tmp_path / "work"
    work.mkdir()

    def run(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(args, cwd=work, capture_output=True, text=True, timeout=600)

    canary = [sys.executable, "-m", "canary"]
    p = run("flux", "start", "--test-size=2", *canary, "flux", "run", str(suite))
    assert p.returncode != 0, p.stdout + p.stderr

    p = run(*canary, "status", "--json")
    statuses = {job["name"]: job["status"]["category"] for job in json.loads(p.stdout)}
    assert statuses == {"a": "PASS", "b": "PASS", "fail": "FAIL", "wide.cpus=2.nodes=2": "PASS"}, (
        p.stdout
    )
    p = run(*canary, "query", "job", "a", "measurements.command_line")
    assert "flux run --nodes=1" in p.stdout, p.stdout + p.stderr
    assert run(*canary, "verify").returncode == 0
