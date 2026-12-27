# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Post-process: the observed orders of convergence, from every solve."""

import json
import math
import sys
from pathlib import Path

import canary
import canary_pyt

canary_pyt.directives.keywords("refinement")
canary_pyt.directives.depends_on("poisson.n=*")

# Linear elements converge at second order in L2 and at first order in the H1 seminorm.
EXPECTED = {"error_l2": 2.0, "error_h1": 1.0}


def test() -> int:
    solves = sorted(canary.get_instance().dependencies, key=lambda job: job.parameters.n)
    coarse, fine = solves[-2:]
    ratio = math.log(fine.parameters.n / coarse.parameters.n)
    errors = [
        json.loads(Path(job.working_directory, "result.json").read_text()) for job in (coarse, fine)
    ]
    orders = {name: math.log(errors[0][name] / errors[1][name]) / ratio for name in EXPECTED}
    with open("result.json", "w") as fh:
        json.dump({name.replace("error", "order"): order for name, order in orders.items()}, fh)
    for name, expected in EXPECTED.items():
        if abs(orders[name] - expected) > 0.1:
            raise canary.TestFailed(f"{name} has order {orders[name]:.2f}, expected {expected}")
    return 0


if __name__ == "__main__":
    sys.exit(test())
