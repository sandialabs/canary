# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import os
import sys

import canary

canary.directives.keywords("environment")
# Relative to this file's directory.  The script runs before the test body starts.
canary.directives.source("setup-env.sh")
canary.directives.link("setup-env.sh")


def test():
    assert os.environ["SOLVER_HOME"] == "/opt/solver/2.1"
    os.environ.pop("SOLVER_HOME")
    # canary.shell.source reads a relative path from the job's directory, hence the link.
    with canary.shell.source("setup-env.sh"):
        assert os.environ["SOLVER_HOME"] == "/opt/solver/2.1"
    assert "SOLVER_HOME" not in os.environ
    return 0


if __name__ == "__main__":
    sys.exit(test())
