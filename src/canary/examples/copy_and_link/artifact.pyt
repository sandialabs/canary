# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import sys

import canary_pyt

canary_pyt.directives.keywords("files", "artifacts")
canary_pyt.directives.artifact("summary.txt", save_on="always")


def test():
    with open("summary.txt", "w") as fh:
        fh.write("artifact example\n")
    return 0


if __name__ == "__main__":
    sys.exit(test())
