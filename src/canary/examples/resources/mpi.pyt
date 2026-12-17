# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import shutil
import subprocess
import sys

import canary
import canary_pyt

MPIEXEC = shutil.which("mpiexec") or shutil.which("mpirun")

canary_pyt.directives.keywords("resources")
# Off unless the run turns it on with -o mpi, and skipped where MPI is not installed.
canary_pyt.directives.enable(when="options=mpi")
canary_pyt.directives.skipif(MPIEXEC is None, reason="mpiexec or mpirun not found on PATH")
canary_pyt.directives.parameterize("cpus", [1, 2])

# Each rank prints its rank, from Open MPI's or MPICH's environment.
RANK = "import os; print(os.environ.get('OMPI_COMM_WORLD_RANK', os.environ.get('PMI_RANK')))"


def test():
    self = canary.get_instance()
    # Start one rank per CPU the job was given.
    args = [MPIEXEC, "-n", str(self.cpus), sys.executable, "-c", RANK]
    out = subprocess.run(args, check=True, capture_output=True, text=True).stdout
    ranks = sorted(int(line) for line in out.split())
    assert ranks == list(range(self.cpus)), out
    return 0


if __name__ == "__main__":
    sys.exit(test())
