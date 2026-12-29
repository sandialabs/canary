# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import sys

import canary

canary.directives.keywords("resources")
canary.directives.cpus(4)


def test():
    pass


if __name__ == "__main__":
    sys.exit(test())
