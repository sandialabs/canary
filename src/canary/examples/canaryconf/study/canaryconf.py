# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import canary


@canary.hookimpl
def canary_runtest_finish(case: canary.Job) -> None:
    # The working directory is the job's execution directory.
    with open("result.txt") as fh:
        case.add_measurement("max_stress", float(fh.read()), replace=True)
