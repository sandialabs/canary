# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import os
import subprocess
import sys

import canary_pyt

canary_pyt.directives.keywords("measurements")
canary_pyt.directives.copy("annotate.sh")


def test():
    # Find the canary command installed beside this Python.
    path = os.pathsep.join([os.path.dirname(sys.executable), os.environ["PATH"]])
    subprocess.run(["sh", "annotate.sh"], check=True, env={**os.environ, "PATH": path})
    return 0


if __name__ == "__main__":
    sys.exit(test())
