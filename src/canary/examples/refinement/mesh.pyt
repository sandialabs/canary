# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Setup: one mesh for each resolution."""

import subprocess
import sys

import canary
import canary_pyt

canary_pyt.directives.keywords("refinement")
canary_pyt.directives.parameterize("n", [8, 16, 32, 64])
canary_pyt.directives.link("fem1d.py")


def test() -> int:
    n = canary.get_instance().parameters.n
    subprocess.run(
        [sys.executable, "fem1d.py", "mesh", "-n", str(n), "-o", "mesh.json"], check=True
    )
    return 0


if __name__ == "__main__":
    sys.exit(test())
