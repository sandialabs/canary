# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import os
import sys

import canary

canary.directives.keywords("directives")
canary.directives.name("setup_teardown_example")


@canary.directives.setup
def make_input(job: canary.Job) -> None:
    with open("input.txt", "w") as fh:
        fh.write("21\n")


def test() -> int:
    assert os.path.exists("input.txt"), "setup did not write input.txt"
    with open("input.txt") as fh:
        value = int(fh.read())
    with open("output.txt", "w") as fh:
        fh.write(f"{2 * value}\n")
    return 0


@canary.directives.teardown
def clean_up(job: canary.Job) -> None:
    # Teardown runs even when the body failed, so output.txt may be missing.
    if os.path.exists("output.txt"):
        with open("output.txt") as fh:
            job.add_measurement("answer", int(fh.read()))


if __name__ == "__main__":
    sys.exit(test())
