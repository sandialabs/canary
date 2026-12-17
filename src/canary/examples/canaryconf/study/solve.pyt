# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import sys

import canary_pyt

canary_pyt.directives.keywords("solver", "canaryconf", "hooks", "measurements")


def test():
    with open("result.txt", "w") as fh:
        fh.write("412.5\n")
    return 0


if __name__ == "__main__":
    sys.exit(test())
