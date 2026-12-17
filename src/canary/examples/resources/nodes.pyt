# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import sys

import canary
import canary_pyt

canary_pyt.directives.keywords("resources")
# Off unless the run turns it on with -o nodes; the pool needs two nodes (-r nodes=2).
canary_pyt.directives.enable(when="options=nodes")
canary_pyt.directives.nodes(2)


def test():
    self = canary.get_instance()
    # A job that asks for whole nodes is given every CPU on them.
    with self.open() as f:
        f.add_measurement("cpus", self.cpus)
    return 0


if __name__ == "__main__":
    sys.exit(test())
