# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import sys

import canary
import canary_pyt

canary_pyt.directives.keywords("fast", "status")


def test():
    raise canary.TestFailed("This test fails by raising canary.TestFailed")


if __name__ == "__main__":
    sys.exit(test())
