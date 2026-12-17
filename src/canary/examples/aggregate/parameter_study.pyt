# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import os
import sys

import canary
import canary_pyt

canary_pyt.directives.keywords("aggregate", "parameterize")
canary_pyt.directives.parameterize("a", [1, 2, 3])
canary_pyt.directives.aggregate()


def run_case(case: canary.TestInstance) -> None:
    f = f"{case.parameters.a}.txt"
    canary.filesystem.touchp(f)


def aggregate_results(case: canary.TestMultiInstance) -> None:
    assert len(case.dependencies) == 3
    for dep in case.dependencies:
        f = os.path.join(dep.working_directory, f"{dep.parameters.a}.txt")
        assert os.path.exists(f)


def main():
    self = canary.get_instance()
    if isinstance(self, canary.TestMultiInstance):
        aggregate_results(self)
    else:
        run_case(self)
    return 0


if __name__ == "__main__":
    sys.exit(main())
