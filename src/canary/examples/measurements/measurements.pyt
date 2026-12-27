#!/usr/bin/env python3
# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import sys

import canary
import canary_pyt

canary_pyt.directives.keywords("fast", "measurements")


def test():
    instance = canary.get_instance()
    max_stress, iterations = 412.5, 17  # what a solver run produced

    # Measurements are what the job produced; records are how the run came to be.
    with instance.open() as f:
        f.add_measurement("max_stress", max_stress)
        f.add_measurement("solver.iterations", iterations)
        f.add_note("solved with my_fe_solver 2026.2; refined mesh at the fillet")


if __name__ == "__main__":
    sys.exit(test())
