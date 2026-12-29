# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import os
import sys

import canary

canary.directives.keywords("resources")
# Off unless the run turns it on with -o gpus; the pool also needs GPUs (-r gpus=N).
canary.directives.enable(when="options=gpus")
canary.directives.parameterize("gpus", [1, 2])


def test():
    self = canary.get_instance()
    ids = os.environ["CANARY_GPU_IDS"].split(",")
    assert ids == self.gpu_ids and len(ids) == self.gpus, ids
    with self.open() as f:
        f.add_measurement("gpu_ids", ids)
    return 0


if __name__ == "__main__":
    sys.exit(test())
