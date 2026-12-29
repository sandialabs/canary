# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import sys

import canary

canary.directives.keywords("fast", "expected_status", "status")
canary.directives.xdiff()


def test():
    # Passes on purpose: an xdiff test that passes is reported FAILED.
    return 0


if __name__ == "__main__":
    sys.exit(test())
