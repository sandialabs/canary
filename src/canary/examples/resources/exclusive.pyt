# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import sys

import canary_pyt

canary_pyt.directives.keywords("resources")
canary_pyt.directives.exclusive()


def test():
    return 0


if __name__ == "__main__":
    sys.exit(test())
