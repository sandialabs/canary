# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The paths of `canary query`."""

import pytest

from _canary.util.query_data import query_json


@pytest.mark.parametrize(
    "query,value",
    [
        ("m.solver.time", 1),
        ("m.fem", 2),
        ("m.fem.err", 3),
        ("m.fem.err.l2", 4),
        ('m."fem.err"', 3),
        ("m.solver.parts.jobs[1].id", "b"),
        ("m.nested.a.b", 5),
    ],
)
def test_a_key_with_dots_needs_no_quotes(query, value):
    m = {
        "solver.time": 1,
        "solver.parts": {"jobs": [{"id": "a"}, {"id": "b"}]},
        "fem": 2,
        "fem.err": 3,
        "fem.err.l2": 4,
        "nested": {"a": {"b": 5}},
    }
    assert query_json({"m": m}, query) == value


def test_a_missing_key_after_a_key_with_dots_is_named():
    with pytest.raises(KeyError, match="'solver'.*solver.time"):
        query_json({"m": {"solver.time": 1}}, "m.solver.nope")
