# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import os
import sys

import canary
import canary_pyt

canary_pyt.directives.aggregate()
canary_pyt.directives.keywords("centered_space", "parameterize", "aggregate")
canary_pyt.directives.parameterize(
    "a,b", [(0, 5, 2), (0, 1, 2)], type=canary.centered_parameter_space
)


def test():
    self = canary.get_instance()
    if isinstance(self, canary.TestMultiInstance):
        return aggregate()
    with open("output.json", "w") as fh:
        json.dump({"a": self.parameters.a, "b": self.parameters.b}, fh)
    return 0


def aggregate():
    self = canary.get_instance()
    parameters = {}
    for dep in sorted(self.dependencies, key=lambda x: x.name):
        with open(os.path.join(dep.working_directory, "output.json")) as fh:
            data = json.load(fh)
            parameters.setdefault("a", []).append(data["a"])
            parameters.setdefault("b", []).append(data["b"])
    assert parameters == {"a": [-10, -5, 0, 0, 0, 0, 0, 10, 5], "b": [0, 0, -1, -2, 0, 1, 2, 0, 0]}


if __name__ == "__main__":
    sys.exit(test())
