# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import math
import sys

import canary
import canary_pyt

canary_pyt.directives.keywords("analysis")
canary_pyt.directives.parameterize("n", [10, 20, 40])


def solve(n: int) -> float:
    """Integrate sin(pi x) over [0, 1] with the midpoint rule on n elements."""
    h = 1.0 / n
    return h * sum(math.sin(math.pi * (i + 0.5) * h) for i in range(n))


def test() -> int:
    n = canary.get_instance().parameters.n
    with open("result.json", "w") as fh:
        json.dump({"n": n, "integral": solve(n)}, fh)
    return 0


if __name__ == "__main__":
    sys.exit(test())
