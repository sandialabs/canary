# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import os
from typing import Any

import pytest

import _canary.resource_pool.schemas as schemas
from _canary.resource_pool import ResourcePool
from _canary.resource_pool.rpool import EmptyResourcePoolError
from _canary.resource_pool.rpool import Node
from _canary.resource_pool.rpool import NodeRequest
from _canary.resource_pool.rpool import ResourceUnavailable
from _canary.util.schema import SchemaError


def node_request(
    resources: list[dict[str, Any]] | None = None, *, exclusive: bool = False
) -> NodeRequest:
    req = NodeRequest()
    req.resources.extend(resources or [])
    req.exclusive = exclusive
    return req


def counted_node_request(*, exclusive: bool = False, **counts: int) -> NodeRequest:
    req = NodeRequest()
    req.exclusive = exclusive
    for rtype, count in counts.items():
        req.add(rtype, count)
    return req


def test_node_request_add_and_count():
    req = NodeRequest()

    req.add("cpus", 4)
    req.add("gpus", 2)
    req.add("licenses", 0)

    assert req.resources == [
        {"type": "cpus", "slots": 1},
        {"type": "cpus", "slots": 1},
        {"type": "cpus", "slots": 1},
        {"type": "cpus", "slots": 1},
        {"type": "gpus", "slots": 1},
        {"type": "gpus", "slots": 1},
    ]

    assert req.count("cpus") == 4
    assert req.count("gpus") == 2
    assert req.count("licenses") == 0


def test_node_request_count_honors_slots():
    req = NodeRequest()
    req.resources.append({"type": "gpus", "slots": 2})
    req.resources.append({"type": "gpus", "slots": 3})
    req.resources.append({"type": "cpus", "slots": 4})

    assert req.count("gpus") == 5
    assert req.count("cpus") == 4


def test_schema_rejects_flat_resource_pool_shorthand():
    data = {"cpus": 2, "gpus": 1}

    with pytest.raises(SchemaError):
        schemas.validate_resource_pool(data)


def test_schema_accepts_explicit_nodes():
    data = {
        "additional_properties": {},
        "nodes": [
            {
                "id": "0",
                "resources": {"cpus": [{"id": "0", "slots": 1}], "gpus": [{"id": "0", "slots": 1}]},
            },
            {
                "id": "1",
                "resources": {"cpus": [{"id": "0", "slots": 1}], "gpus": [{"id": "0", "slots": 1}]},
            },
        ],
    }

    validated = schemas.validate_resource_pool(data)

    assert validated["additional_properties"] == {}
    assert validated["nodes"][0]["id"] == "0"
    assert validated["nodes"][0]["additional_properties"] == {}
    assert validated["nodes"][1]["id"] == "1"


def test_schema_expands_a_list_of_node_ids():
    cpus = {"cpus": [{"id": "0"}, {"id": "1"}]}
    data = {
        "nodes": [
            {"id": ["n001", "n002", "n007"], "resources": cpus},
            {"id": "bigmem01", "resources": {"cpus": [{"id": "0"}]}},
        ]
    }

    validated = schemas.validate_resource_pool(data)

    assert [n["id"] for n in validated["nodes"]] == ["n001", "n002", "n007", "bigmem01"]
    assert validated["nodes"][2]["resources"]["cpus"] == [
        {"id": "0", "slots": 1},
        {"id": "1", "slots": 1},
    ]
    validated["nodes"][0]["resources"]["cpus"][0]["slots"] = 5
    assert validated["nodes"][1]["resources"]["cpus"][0]["slots"] == 1  # not shared


def test_schema_rejects_an_empty_list_of_node_ids():
    with pytest.raises(SchemaError, match="should be non-empty"):
        schemas.validate_resource_pool({"nodes": [{"id": [], "resources": {}}]})


def test_pool_rejects_a_node_id_listed_twice():
    with pytest.raises(ValueError, match="Duplicate node ID"):
        ResourcePool({"nodes": [{"id": ["a", "a"], "resources": {}}]})


def test_getstate_groups_runs_of_identical_nodes():
    small = {"cpus": [{"id": "0", "slots": 1}]}
    big = {"cpus": [{"id": "0", "slots": 1}, {"id": "1", "slots": 1}]}
    nodes = [
        {"id": "a", "resources": small},
        {"id": "b", "resources": small},
        {"id": "big", "resources": big},
        {"id": "c", "resources": small},
    ]
    pool = ResourcePool({"nodes": nodes})

    state = pool.getstate()

    # Only consecutive nodes are grouped, so the pool keeps its node order.
    assert state["nodes"] == [
        {"id": ["a", "b"], "resources": small},
        {"id": "big", "resources": big},
        {"id": "c", "resources": small},
    ]
    assert [node.id for node in ResourcePool(state).nodes] == ["a", "b", "big", "c"]


def test_resource_populate_single_node():
    rp = ResourcePool()
    rp.populate(cpus=1, gpus=1)

    state = rp.getstate()
    assert state == {
        "allow_multinode": True,
        "additional_properties": {},
        "nodes": [
            {
                "id": os.uname().nodename,
                "resources": {"cpus": [{"id": "0", "slots": 1}], "gpus": [{"id": "0", "slots": 1}]},
            }
        ],
    }

    assert rp.count("nodes") == 1
    assert rp.count("cpus") == 1
    assert rp.count("gpus") == 1
    assert rp.count_per_node("cpus") == 1
    assert rp.count_per_node("gpus") == 1


def test_resource_populate_single_node_no_gpus():
    rp = ResourcePool()
    rp.populate(cpus=1, gpus=0)

    state = rp.getstate()
    assert state["nodes"][0]["resources"] == {"cpus": [{"id": "0", "slots": 1}], "gpus": []}

    assert rp.count("nodes") == 1
    assert rp.count("cpus") == 1
    assert rp.count("gpus") == 0
    assert rp.count_per_node("cpus") == 1
    assert rp.count_per_node("gpus") == 0


def test_single_node_accommodates():
    rp = ResourcePool(
        {
            "nodes": [
                {
                    "id": "local",
                    "resources": {
                        "cpus": [{"id": "0", "slots": 1}, {"id": "1", "slots": 1}],
                        "gpus": [{"id": "0", "slots": 1}],
                    },
                }
            ]
        }
    )

    assert rp.accommodates(
        [
            node_request(
                [
                    {"type": "cpus", "slots": 1},
                    {"type": "cpus", "slots": 1},
                    {"type": "gpus", "slots": 1},
                ]
            )
        ]
    )

    assert not rp.accommodates(
        [node_request([{"type": "cpus", "slots": 3}, {"type": "gpus", "slots": 1}])]
    )

    assert not rp.accommodates(
        [node_request([{"type": "cpus", "slots": 1}, {"type": "gpus", "slots": 2}])]
    )


def test_single_node_checkout_and_checkin():
    rp = ResourcePool(
        {
            "additional_properties": {"baz": "spam"},
            "nodes": [
                {
                    "id": "local",
                    "resources": {
                        "cpus": [
                            {"id": "0", "slots": 1},
                            {"id": "1", "slots": 1},
                            {"id": "2", "slots": 1},
                            {"id": "3", "slots": 1},
                        ],
                        "gpus": [
                            {"id": "0", "slots": 1},
                            {"id": "1", "slots": 1},
                            {"id": "2", "slots": 1},
                            {"id": "3", "slots": 1},
                        ],
                    },
                }
            ],
        }
    )

    request = [counted_node_request(cpus=2, gpus=2)]

    acquired = rp.checkout(request)

    assert acquired["resources"] == {
        "cpus": [
            {"node": "local", "id": "0", "slots": 1},
            {"node": "local", "id": "1", "slots": 1},
        ],
        "gpus": [
            {"node": "local", "id": "0", "slots": 1},
            {"node": "local", "id": "1", "slots": 1},
        ],
    }

    assert rp.getstate()["nodes"][0]["resources"] == {
        "cpus": [
            {"id": "0", "slots": 0},
            {"id": "1", "slots": 0},
            {"id": "2", "slots": 1},
            {"id": "3", "slots": 1},
        ],
        "gpus": [
            {"id": "0", "slots": 0},
            {"id": "1", "slots": 0},
            {"id": "2", "slots": 1},
            {"id": "3", "slots": 1},
        ],
    }

    rp.checkin(acquired)

    assert rp.getstate()["nodes"][0]["resources"] == {
        "cpus": [
            {"id": "0", "slots": 1},
            {"id": "1", "slots": 1},
            {"id": "2", "slots": 1},
            {"id": "3", "slots": 1},
        ],
        "gpus": [
            {"id": "0", "slots": 1},
            {"id": "1", "slots": 1},
            {"id": "2", "slots": 1},
            {"id": "3", "slots": 1},
        ],
    }


def test_single_node_checkout_uses_node_local_resource_ids():
    rp = ResourcePool(
        {
            "nodes": [
                {
                    "id": "local",
                    "resources": {
                        "cpus": [{"id": "01", "slots": 2}, {"id": "ab", "slots": 3}],
                        "gpus": [{"id": "02", "slots": 3}, {"id": "cd", "slots": 5}],
                    },
                }
            ]
        }
    )

    acquired = rp.checkout([counted_node_request(cpus=1, gpus=1)])

    assert acquired["resources"] == {
        "cpus": [{"node": "local", "id": "01", "slots": 1}],
        "gpus": [{"node": "local", "id": "02", "slots": 1}],
    }

    rp.checkin(acquired)

    acquired = rp.checkout(
        [node_request([{"type": "cpus", "slots": 3}, {"type": "gpus", "slots": 3}])]
    )

    assert acquired["resources"] == {
        "cpus": [{"node": "local", "id": "ab", "slots": 3}],
        "gpus": [{"node": "local", "id": "02", "slots": 3}],
    }


def test_single_node_checkout_requires_colocation():
    rp = ResourcePool(
        {
            "nodes": [
                {"id": "cpu-node", "resources": {"cpus": [{"id": "0", "slots": 4}], "gpus": []}},
                {"id": "gpu-node", "resources": {"cpus": [], "gpus": [{"id": "0", "slots": 1}]}},
            ]
        }
    )

    request = [counted_node_request(cpus=1, gpus=1)]

    assert not rp.accommodates(request)

    with pytest.raises(ResourceUnavailable):
        rp.checkout(request)


def test_multi_node_request_requires_allow_multinode():
    rp = ResourcePool(
        {
            "additional_properties": {},
            "nodes": [
                {"id": "0", "resources": {"cpus": [{"id": "0", "slots": 2}]}},
                {"id": "1", "resources": {"cpus": [{"id": "0", "slots": 2}]}},
            ],
        },
        allow_multinode=False,
    )

    request = [counted_node_request(cpus=1), counted_node_request(cpus=1)]

    assert not rp.accommodates(request)

    with pytest.raises(ResourceUnavailable):
        rp.checkout(request)


def test_multi_node_accommodates():
    rp = ResourcePool(
        {
            "additional_properties": {},
            "nodes": [
                {
                    "id": "0",
                    "resources": {
                        "cpus": [{"id": "0", "slots": 2}],
                        "gpus": [{"id": "0", "slots": 1}],
                    },
                },
                {
                    "id": "1",
                    "resources": {
                        "cpus": [{"id": "0", "slots": 2}],
                        "gpus": [{"id": "0", "slots": 1}],
                    },
                },
            ],
        },
        allow_multinode=True,
    )

    assert rp.accommodates(
        [counted_node_request(cpus=1, gpus=1), counted_node_request(cpus=1, gpus=1)]
    )

    assert not rp.accommodates(
        [
            counted_node_request(cpus=1, gpus=1),
            counted_node_request(cpus=1, gpus=1),
            counted_node_request(cpus=1, gpus=1),
        ]
    )

    assert not rp.accommodates(
        [counted_node_request(cpus=1, gpus=2), counted_node_request(cpus=1, gpus=2)]
    )


def test_multi_node_checkout_and_checkin():
    rp = ResourcePool(
        {
            "additional_properties": {},
            "nodes": [
                {
                    "id": "0",
                    "resources": {
                        "cpus": [{"id": "0", "slots": 2}, {"id": "1", "slots": 2}],
                        "gpus": [{"id": "0", "slots": 1}],
                    },
                },
                {
                    "id": "1",
                    "resources": {
                        "cpus": [{"id": "0", "slots": 2}, {"id": "1", "slots": 2}],
                        "gpus": [{"id": "0", "slots": 1}],
                    },
                },
            ],
        },
        allow_multinode=True,
    )

    request = [counted_node_request(cpus=1, gpus=1), counted_node_request(cpus=1, gpus=1)]

    acquired = rp.checkout(request)

    assert acquired["resources"] == {
        "cpus": [{"node": "0", "id": "0", "slots": 1}, {"node": "1", "id": "0", "slots": 1}],
        "gpus": [{"node": "0", "id": "0", "slots": 1}, {"node": "1", "id": "0", "slots": 1}],
    }

    assert rp.get_node("0").resources == {
        "cpus": [{"id": "0", "slots": 1}, {"id": "1", "slots": 2}],
        "gpus": [{"id": "0", "slots": 0}],
    }
    assert rp.get_node("1").resources == {
        "cpus": [{"id": "0", "slots": 1}, {"id": "1", "slots": 2}],
        "gpus": [{"id": "0", "slots": 0}],
    }

    rp.checkin(acquired)

    assert rp.get_node("0").resources == {
        "cpus": [{"id": "0", "slots": 2}, {"id": "1", "slots": 2}],
        "gpus": [{"id": "0", "slots": 1}],
    }
    assert rp.get_node("1").resources == {
        "cpus": [{"id": "0", "slots": 2}, {"id": "1", "slots": 2}],
        "gpus": [{"id": "0", "slots": 1}],
    }


def test_multi_node_request_is_explicit_node_layout():
    rp = ResourcePool(
        {
            "additional_properties": {},
            "nodes": [
                {"id": "0", "resources": {"gpus": [{"id": "0", "slots": 1}]}},
                {"id": "1", "resources": {"gpus": [{"id": "0", "slots": 1}]}},
            ],
        },
        allow_multinode=True,
    )

    request = [counted_node_request(gpus=1), counted_node_request(gpus=1)]

    acquired = rp.checkout(request)

    assert acquired["resources"] == {
        "gpus": [{"node": "0", "id": "0", "slots": 1}, {"node": "1", "id": "0", "slots": 1}]
    }

    assert not rp.accommodates(request)


def test_multi_node_exclusive_checkout_consumes_whole_nodes():
    rp = ResourcePool(
        {
            "additional_properties": {},
            "nodes": [
                {
                    "id": "0",
                    "resources": {
                        "cpus": [{"id": "0", "slots": 2}, {"id": "1", "slots": 2}],
                        "gpus": [{"id": "0", "slots": 1}],
                    },
                },
                {
                    "id": "1",
                    "resources": {
                        "cpus": [{"id": "0", "slots": 2}, {"id": "1", "slots": 2}],
                        "gpus": [{"id": "0", "slots": 1}],
                    },
                },
            ],
        },
        allow_multinode=True,
    )

    request = [
        counted_node_request(cpus=1, exclusive=True),
        counted_node_request(cpus=1, exclusive=True),
    ]

    acquired = rp.checkout(request)

    assert acquired["resources"] == {
        "cpus": [
            {"node": "0", "id": "0", "slots": 2},
            {"node": "0", "id": "1", "slots": 2},
            {"node": "1", "id": "0", "slots": 2},
            {"node": "1", "id": "1", "slots": 2},
        ],
        "gpus": [{"node": "0", "id": "0", "slots": 1}, {"node": "1", "id": "0", "slots": 1}],
    }

    assert rp.get_node("0").resources == {
        "cpus": [{"id": "0", "slots": 0}, {"id": "1", "slots": 0}],
        "gpus": [{"id": "0", "slots": 0}],
    }
    assert rp.get_node("1").resources == {
        "cpus": [{"id": "0", "slots": 0}, {"id": "1", "slots": 0}],
        "gpus": [{"id": "0", "slots": 0}],
    }

    rp.checkin(acquired)

    assert rp.get_node("0").resources == {
        "cpus": [{"id": "0", "slots": 2}, {"id": "1", "slots": 2}],
        "gpus": [{"id": "0", "slots": 1}],
    }
    assert rp.get_node("1").resources == {
        "cpus": [{"id": "0", "slots": 2}, {"id": "1", "slots": 2}],
        "gpus": [{"id": "0", "slots": 1}],
    }


def test_exclusive_checkout_rejects_partially_occupied_node():
    node = Node(
        id="0",
        resources={
            "cpus": [{"id": "0", "slots": 2}, {"id": "1", "slots": 2}],
            "gpus": [{"id": "0", "slots": 1}],
        },
    )

    node.checkout([{"type": "cpus", "slots": 1}])

    with pytest.raises(ResourceUnavailable, match="partially occupied"):
        node.checkout_exclusive([{"type": "cpus", "slots": 1}])


def test_count_and_slots_by_node():
    rp = ResourcePool(
        {
            "additional_properties": {},
            "nodes": [
                {
                    "id": "0",
                    "resources": {
                        "cpus": [{"id": "0", "slots": 2}, {"id": "1", "slots": 2}],
                        "gpus": [{"id": "0", "slots": 1}],
                    },
                },
                {
                    "id": "1",
                    "resources": {
                        "cpus": [{"id": "0", "slots": 2}, {"id": "1", "slots": 2}],
                        "gpus": [{"id": "0", "slots": 1}],
                    },
                },
            ],
        },
        allow_multinode=True,
    )

    assert rp.count("nodes") == 2
    assert rp.count("cpus") == 4
    assert rp.count("gpus") == 2

    assert rp.count_by_node("cpus") == {"0": 2, "1": 2}
    assert rp.count_by_node("gpus") == {"0": 1, "1": 1}

    assert rp.slots_by_node("cpus") == {"0": 4, "1": 4}
    assert rp.slots_by_node("gpus") == {"0": 1, "1": 1}

    assert rp.count_per_node("cpus") == 2
    assert rp.count_per_node("gpus") == 1


def test_count_per_node_raises_for_heterogeneous_pool():
    rp = ResourcePool(
        {
            "nodes": [
                {
                    "id": "0",
                    "resources": {"cpus": [{"id": "0", "slots": 1}, {"id": "1", "slots": 1}]},
                },
                {"id": "1", "resources": {"cpus": [{"id": "0", "slots": 1}]}},
            ]
        }
    )

    with pytest.raises(ResourceUnavailable):
        rp.count_per_node("cpus")


def test_slots_by_node_reports_capacity_not_availability():
    """slots_by_node must reflect total *configured* capacity, not free slots.

    Regression: previously slots_by_node returned currently-available slots,
    so after a checkout a homogeneous pool looked heterogeneous mid-run and
    slots_per_node raised spuriously (canary MR #562 flood of
    'Post-processing failure' errors).
    """
    rp = ResourcePool(
        {
            "nodes": [
                {
                    "id": "0",
                    "resources": {
                        "cpus": [{"id": str(i), "slots": 1} for i in range(4)],
                        "gpus": [{"id": str(i), "slots": 1} for i in range(4)],
                    },
                },
                {
                    "id": "1",
                    "resources": {
                        "cpus": [{"id": str(i), "slots": 1} for i in range(4)],
                        "gpus": [{"id": str(i), "slots": 1} for i in range(4)],
                    },
                },
            ]
        },
        allow_multinode=True,
    )

    assert rp.slots_by_node("gpus") == {"0": 4, "1": 4}

    # Check out a couple of GPUs on node 0 only -> availability now differs by
    # node, but capacity (and thus slots_by_node) must remain homogeneous.
    rp.checkout([counted_node_request(gpus=2)])
    assert rp.slots_by_node("gpus") == {"0": 4, "1": 4}
    # Sanity: raw availability really did change on the node.
    node0 = rp.get_node("0")
    assert node0.slots_available("gpus") < node0.slots_capacity("gpus")


def test_slots_capacity_survives_config_mutation():
    rp = ResourcePool({"nodes": [{"id": "0", "resources": {"cpus": [{"id": "0", "slots": 2}]}}]})
    node = rp.get_node("0")
    assert node.slots_capacity("cpus") == 2
    node.set_slots_per_resource("cpus", 8)
    assert node.slots_capacity("cpus") == 8
    node.set_resource_count("cpus", 3)
    assert node.slots_capacity("cpus") == 3


def test_checkin_requires_node_field():
    rp = ResourcePool(
        {"nodes": [{"id": "local", "resources": {"cpus": [{"id": "0", "slots": 1}]}}]}
    )

    with pytest.raises(ValueError, match="missing node"):
        rp.checkin({"metadata": {}, "resources": {"cpus": [{"id": "0", "slots": 1}]}})


def test_checkin_rejects_unknown_node():
    rp = ResourcePool(
        {"nodes": [{"id": "local", "resources": {"cpus": [{"id": "0", "slots": 1}]}}]}
    )

    with pytest.raises((ValueError, ResourceUnavailable), match="[Uu]nknown node"):
        rp.checkin({"resources": {"cpus": [{"node": "missing", "id": "0", "slots": 1}]}})


def test_empty_resource_pool_errors():
    rp = ResourcePool()

    with pytest.raises(EmptyResourcePoolError):
        rp.accommodates([counted_node_request(cpus=1)])

    with pytest.raises(EmptyResourcePoolError):
        rp.checkout([counted_node_request(cpus=1)])


def test_a_block_of_slots_comes_from_one_resource():
    gpus = [{"id": "0", "slots": 4}, {"id": "1", "slots": 4}]
    rp = ResourcePool({"nodes": [{"id": "local", "resources": {"gpus": gpus}}]})

    def request(*blocks: int):
        return [node_request([{"type": "gpus", "slots": n} for n in blocks])]

    assert not rp.accommodates(request(5))
    assert not rp.accommodates(request(3, 3, 2))
    assert rp.accommodates(request(1, 2, 2, 3))
    allocation = rp.checkout(request(1, 2, 2, 3))
    assert sorted(item["slots"] for item in allocation["resources"]["gpus"]) == [1, 2, 2, 3]
    rp.checkin(allocation)

    rp.checkout(request(2))
    rp.checkout(request(3))
    with pytest.raises(ResourceUnavailable):
        rp.checkout(request(3))  # 2 and 1 slots are free
