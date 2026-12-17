# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import os
import sys

import canary
import canary_pyt

canary_pyt.directives.keywords("aggregate", "parameterize")
canary_pyt.directives.aggregate()
canary_pyt.directives.parameterize("cpus", (1, 2))
canary_pyt.directives.parameterize("a,b", [(1, 2), (2, 3), (4, 5)])


def test():
    self = canary.get_instance()
    if isinstance(self, canary.TestMultiInstance):
        return aggregate_results(self)
    else:
        return run_case(self)


def run_case(case: canary.TestInstance):
    with open("output.json", "w") as fh:
        json.dump(
            {"cpus": case.parameters.cpus, "a": case.parameters.a, "b": case.parameters.b}, fh
        )


def aggregate_results(case: canary.TestMultiInstance):
    for dep in case.dependencies:
        file = os.path.join(dep.working_directory, "output.json")
        with open(file) as fh:
            parameters = json.load(fh)
            assert parameters["cpus"] == dep.parameters.cpus
            assert parameters["a"] == dep.parameters.a
            assert parameters["b"] == dep.parameters.b
    assert sorted(case.parameters.cpus) == sorted((1, 1, 1, 2, 2, 2))
    assert sorted(case.parameters.a) == sorted((1, 2, 4, 1, 2, 4))
    assert sorted(case.parameters.b) == sorted((2, 3, 5, 2, 3, 5))
    assert sorted(case.parameters[("cpus", "a", "b")]) == sorted(
        ((1, 1, 2), (1, 2, 3), (1, 4, 5), (2, 1, 2), (2, 2, 3), (2, 4, 5))
    )
    for i, dep in enumerate(case.dependencies):
        x = (dep.parameters["cpus"], dep.parameters["a"], dep.parameters["b"])
        y = case.parameters[("cpus", "a", "b")][i]
        assert x == y


if __name__ == "__main__":
    sys.exit(test())
