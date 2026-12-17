# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import sys

import canary_pyt

canary_pyt.directives.keywords("directives", "conditional")
canary_pyt.directives.skipif(True, reason="intentional skipif example")


def test():
    raise RuntimeError("should not run")


if __name__ == "__main__":
    sys.exit(test())
