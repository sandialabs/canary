# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

from pathlib import Path

import canary

canary.directives.keywords("baseline")
canary.directives.copy("test.base.out")
canary.directives.baseline(src="test.out", dst="test.base.out")


def test():
    Path("test.out").write_text("Test output\n")
    if Path("test.out").read_text() != Path("test.base.out").read_text():
        raise canary.TestDiffed("test.out differs from test.base.out")


if __name__ == "__main__":
    test()
