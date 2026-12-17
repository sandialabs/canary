# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import sys

import canary_pyt

canary_pyt.directives.keywords("dependencies")


def willfail() -> int:
    print("error: this test intentionally fails")
    sys.exit(1)


if __name__ == "__main__":
    sys.exit(willfail())
