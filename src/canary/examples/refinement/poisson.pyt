# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Solve on the mesh of the same resolution."""

import subprocess
import sys
from pathlib import Path

import canary
import canary_pyt

canary_pyt.directives.keywords("refinement")
canary_pyt.directives.parameterize("n", [8, 16, 32, 64])
canary_pyt.directives.depends_on("mesh.n=${n}")
canary_pyt.directives.link("fem1d.py")
canary_pyt.directives.timeout("2m")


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
