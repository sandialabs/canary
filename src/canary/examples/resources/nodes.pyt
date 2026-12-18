# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import os
import sys

import canary
import canary_pyt

canary_pyt.directives.keywords("resources")
# Off unless the run turns it on with -o nodes; the pool needs two nodes (-r nodes=2).
canary_pyt.directives.enable(when="options=nodes")
canary_pyt.directives.nodes(2)


def test():
    self = canary.get_instance()
    # A job that asks for whole nodes is given every CPU on them.  CANARY_CPU_IDS lists
    # them node by node, in the order of CANARY_NODE_IDS: "0,1:0,1" is two CPUs on each
    # of two nodes.
    assert len(self.node_ids) == 2
    assert os.environ["CANARY_NODE_IDS"] == ",".join(self.node_ids)
    per_node = [self.resources_by_node[node]["cpus"] for node in self.node_ids]
    assert os.environ["CANARY_CPU_IDS"] == ":".join(",".join(ids) for ids in per_node)
    with self.open() as f:
        f.add_measurement("cpus", self.cpus)
        f.add_measurement("cpus_per_node", [len(ids) for ids in per_node])
    return 0


if __name__ == "__main__":
    sys.exit(test())
