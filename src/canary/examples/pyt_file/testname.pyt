# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import sys

import canary

canary.directives.keywords("directives")
canary.directives.testname("alpha")
canary.directives.testname("beta")


def test():
    self = canary.get_instance()
    assert self.family in ("alpha", "beta")
    return 0


if __name__ == "__main__":
    sys.exit(test())
