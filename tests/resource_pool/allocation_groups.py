# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Allocation-group semantics of the core resource pool.

Resource instances may declare ``properties.allocation_group``.  A single
checkout from one node takes at most one distinct instance of a resource type
from each group; ungrouped instances are unaffected.
"""

import pytest

from _canary.resource_pool.rpool import ALLOCATION_CLASS_LIMIT_PROPERTY
from _canary.resource_pool.rpool import ALLOCATION_CLASS_PROPERTY
from _canary.resource_pool.rpool import ALLOCATION_GROUP_PROPERTY
from _canary.resource_pool.rpool import NodeRequest
from _canary.resource_pool.rpool import ResourcePool
from _canary.resource_pool.rpool import ResourceUnavailable
from _canary.resource_pool.rpool import allocation_class
from _canary.resource_pool.rpool import allocation_group


def dev(rid: str, group: str | None = None, slots: int = 1) -> dict:
    spec: dict = {"id": rid, "slots": slots}
    if group is not None:
        spec["properties"] = {ALLOCATION_GROUP_PROPERTY: group}
    return spec


def pool(*devs: dict) -> ResourcePool:
    return ResourcePool(
        {"nodes": [{"id": "n0", "resources": {"cpus": [dev("0"), dev("1")], "devs": list(devs)}}]}
    )


def req(n: int) -> list[NodeRequest]:
    r = NodeRequest()
    r.add("cpus", 1)
    r.add("devs", n)
    return [r]


def test_allocation_group_helper():
    assert allocation_group(dev("a")) is None
    assert allocation_group(dev("a", "g")) == "g"
    assert allocation_group({"id": "a", "properties": {ALLOCATION_GROUP_PROPERTY: ""}}) is None
    assert allocation_group({"id": "a", "properties": "junk"}) is None


def test_ungrouped_pool_behaviour_unchanged():
    p = pool(dev("a"), dev("b"), dev("c"))
    a = p.checkout(req(3))
    assert sorted(x["id"] for x in a["resources"]["devs"]) == ["a", "b", "c"]


def test_one_instance_per_group_per_checkout():
    p = pool(dev("a", "g1"), dev("b", "g1"), dev("c", "g2"), dev("d"))
    assert p.accommodates(req(3))
    a = p.checkout(req(3))
    got = sorted(x["id"] for x in a["resources"]["devs"])
    assert got[-2:] == ["c", "d"] and got[0] in {"a", "b"}
    p.checkin(a)

    outcome = p.accommodates(req(4))
    assert not outcome
    assert "allocation-group" in (outcome.reason or "")
    with pytest.raises(ResourceUnavailable):
        p.checkout(req(4))
    assert p.slots_available("devs") == 4


def test_groups_only_constrain_a_single_checkout():
    p = pool(dev("a", "g"), dev("b", "g"))
    first = p.checkout(req(1))
    second = p.checkout(req(1))
    assert {first["resources"]["devs"][0]["id"], second["resources"]["devs"][0]["id"]} == {"a", "b"}


def test_same_instance_may_repeat_when_oversubscribed():
    p = pool(dev("a", "g", slots=2), dev("b", "g", slots=2))
    a = p.checkout(req(2))
    ids = [x["id"] for x in a["resources"]["devs"]]
    assert len(set(ids)) == 1


def test_groups_are_per_node_in_multinode_checkout():
    p = ResourcePool(
        {
            "nodes": [
                {"id": "n0", "resources": {"devs": [dev("a", "g"), dev("b", "g")]}},
                {"id": "n1", "resources": {"devs": [dev("a", "g"), dev("b", "g")]}},
            ]
        }
    )
    r0, r1 = NodeRequest(), NodeRequest()
    r0.add("devs", 1)
    r1.add("devs", 1)
    a = p.checkout([r0, r1])
    assert sorted(x["node"] for x in a["resources"]["devs"]) == ["n0", "n1"]


def test_exclusive_checkout_ignores_groups():
    p = pool(dev("a", "g"), dev("b", "g"))
    r = NodeRequest()
    r.add("devs", 1)
    r.exclusive = True
    a = p.checkout([r])
    assert sorted(x["id"] for x in a["resources"]["devs"]) == ["a", "b"]


def test_group_claimed_by_member_with_most_free_slots():
    # Fresh hand-written pool: one group whose members have 1 and 3 slots.
    p = pool(dev("a", "g", slots=1), dev("b", "g", slots=3))
    assert p.accommodates(req(3))
    a = p.checkout(req(3))
    assert [x["id"] for x in a["resources"]["devs"]] == ["b", "b", "b"]


def test_partially_used_oversubscribed_group_still_satisfiable():
    p = pool(dev("a", "g", slots=2), dev("b", "g", slots=2))
    held = p.checkout(req(1))
    assert p.accommodates(req(2))
    a = p.checkout(req(2))
    assert len({x["id"] for x in a["resources"]["devs"]}) == 1
    p.checkin(a)
    p.checkin(held)
    assert p.slots_available("devs") == 4


def cdev(rid: str, limit: int, group: str | None = None, slots: int = 1) -> dict:
    spec = dev(rid, group, slots)
    spec.setdefault("properties", {}).update(
        {ALLOCATION_CLASS_PROPERTY: "c", ALLOCATION_CLASS_LIMIT_PROPERTY: limit}
    )
    return spec


def test_allocation_class_helper_validates_limit():
    assert allocation_class(cdev("a", 2)) == ("c", 2)
    for bad in (0, -1, True, "2", None):
        spec = cdev("a", 1)
        spec["properties"][ALLOCATION_CLASS_LIMIT_PROPERTY] = bad
        assert allocation_class(spec) is None


def test_class_limit_caps_one_checkout_not_the_pool():
    p = pool(cdev("a", 2), cdev("b", 2), cdev("c", 2), dev("d"))
    assert p.accommodates(req(3))
    assert not p.accommodates(req(4))
    a = p.checkout(req(3))
    classed = [x for x in a["resources"]["devs"] if x["id"] != "d"]
    assert len(classed) == 2
    # The remaining class member is still available to another job.
    b = p.checkout(req(1))
    assert b["resources"]["devs"][0]["id"] in {"a", "b", "c"}
    p.checkin(a)
    p.checkin(b)
    assert p.slots_available("devs") == 4


def test_class_limit_counts_distinct_instances():
    p = pool(cdev("a", 1, slots=3), cdev("b", 1, slots=3))
    a = p.checkout(req(3))
    assert len({x["id"] for x in a["resources"]["devs"]}) == 1


def test_class_and_group_together_rollback_cleanly():
    p = pool(cdev("a", 2, "g"), cdev("b", 2, "g"), cdev("c", 2, "h"))
    before = p.getstate()
    with pytest.raises(ResourceUnavailable):
        p.checkout(req(3))
    assert p.getstate() == before
