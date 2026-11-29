#!/usr/bin/env python3
# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import sys

import canary
import canary_pyt

canary_pyt.directives.keywords("fast")


def test():
    instance = canary.get_instance()
    max_stress, iterations = 412.5, 17  # what a solver run produced

    # Measurements are what the job produced; records are how the run came to be.
    with instance.open() as f:
        f.add_measurement("max_stress", max_stress)
        f.add_measurement("solver.iterations", iterations)
        f.add_record("software", {"name": "my_fe_solver", "version": "2026.2"})
        f.add_record("note", {"text": "refined mesh at the fillet"})

    # Both are in the job's lock file once the block exits.
    with open(instance.lockfile) as fh:
        lock = json.load(fh)
    assert lock["measurements"]["max_stress"] == max_stress
    assert [r["kind"] for r in lock["records"]][-2:] == ["software", "note"]


if __name__ == "__main__":
    sys.exit(test())
