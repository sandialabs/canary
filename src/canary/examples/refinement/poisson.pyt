# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Solve on the mesh of the same resolution."""

import subprocess
import sys
from pathlib import Path

import canary

canary.directives.keywords("refinement")
canary.directives.parameterize("n", [8, 16, 32, 64])
canary.directives.depends_on("mesh.n=${n}")
canary.directives.link("fem1d.py")
canary.directives.timeout("2m")


def test() -> int:
    # Read the mesh where its job wrote it: large files need no copy in each job.
    [mesh_job] = canary.get_instance().dependencies
    mesh = Path(mesh_job.working_directory, "mesh.json")
    args = [sys.executable, "fem1d.py", "solve", str(mesh), "-o", "solution.bin"]
    norms = subprocess.run(args, check=True, stdout=subprocess.PIPE, text=True).stdout
    Path("result.json").write_text(norms)
    return 0


if __name__ == "__main__":
    sys.exit(test())
