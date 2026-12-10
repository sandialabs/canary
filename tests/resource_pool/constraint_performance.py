# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Regression tests for allocation constraints on the scheduling hot path."""

import copy

import pytest

from _canary.resource_pool import rpool


def _spec(rid: str, group: str | None = None, slots: int = 1) -> dict:
    result: dict = {"id": rid, "slots": slots}
    if group is not None:
        result["properties"] = {"allocation_group": group}
    return result


def _request(count: int) -> list[dict]:
    return [{"type": "gpus", "slots": 1} for _ in range(count)]


def test_plain_pool_does_not_inspect_constraint_metadata(monkeypatch):
    node = rpool.Node("n0", {"gpus": [_spec("0"), _spec("1")]})

    def unexpected(*args, **kwargs):
        pytest.fail("plain pool inspected allocation constraint metadata")

    monkeypatch.setattr(rpool, "allocation_group", unexpected)
    monkeypatch.setattr(rpool, "allocation_class", unexpected)
    assert node.accommodates(_request(2))
    allocation = node.checkout(_request(2))
    assert [x["id"] for x in allocation["gpus"]] == ["0", "1"]
    node.checkin(allocation)
    assert node.accommodates(_request(2))


def test_constraint_cache_tracks_resource_definition_mutations():
    node = rpool.Node("n0", {"gpus": [_spec("0"), _spec("1")]})
    assert node.accommodates(_request(2))
    grouped = [_spec("0", "g"), _spec("1", "g")]
    node.set_resource("gpus", grouped)
    assert not node.accommodates(_request(2))
    node.set_resource_count("gpus", 2)
    assert node.accommodates(_request(2))
    node.set_resources({"gpus": grouped})
    assert not node.accommodates(_request(2))
    node.multiply_slots_per_resource("gpus", 2)
    assert node.accommodates(_request(2))
    node.set_slots_per_resource("gpus", 1)
    assert not node.accommodates(_request(2))
    restored = rpool.Node(**node.getstate())
    assert not restored.accommodates(_request(2))
    node.pop("gpus")
    assert not node._has_allocation_constraints("gpus")
    node.set_resource("gpus", [_spec("0"), _spec("1")])
    assert node.accommodates(_request(2))


def test_pool_mutators_refresh_constraint_cache():
    pool = rpool.ResourcePool(
        {"nodes": [{"id": "n0", "resources": {"gpus": [_spec("0", "g"), _spec("1", "g")]}}]}
    )
    node = pool.first_node()
    assert not node.accommodates(_request(2))
    pool.multiply_slots_per_resource("gpus", 2)
    assert node.accommodates(_request(2))
    assert node.slots_capacity("gpus") == 4
    pool.set_resource_count("gpus", 2)
    assert node.accommodates(_request(2))
    assert not node._has_allocation_constraints("gpus")
    assert node.slots_capacity("gpus") == 2


def test_single_item_uses_exact_check_without_simulation(monkeypatch):
    node = rpool.Node("n0", {"gpus": [_spec("0", "g"), _spec("1", "g")]})

    def unexpected(*args, **kwargs):
        pytest.fail("single item should not need a dry run")

    monkeypatch.setattr(rpool.Node, "_dry_run_checkout", unexpected)
    assert node.accommodates(_request(1))
    # Two aggregate slots do not imply one device with two slots.
    assert not node.accommodates([{"type": "gpus", "slots": 2}])
    node.set_slots_per_resource("gpus", 2)
    assert node.accommodates([{"type": "gpus", "slots": 2}])


def test_simulation_does_not_deepcopy_or_mutate_inventory(monkeypatch):
    node = rpool.Node("n0", {"gpus": [_spec("0", "a"), _spec("1", "b")]})
    before = node.getstate()

    def unexpected(*args, **kwargs):
        pytest.fail("simulation deep-copied resource metadata")

    with monkeypatch.context() as m:
        m.setattr(rpool.copy, "deepcopy", unexpected)
        assert node.accommodates(_request(2))
    assert node.getstate() == before
    allocation = node.checkout(_request(2))
    allocation["gpus"][0]["properties"]["allocation_group"] = "changed"
    assert node.resources["gpus"][0]["properties"]["allocation_group"] == "a"
    node.checkin(allocation)
    assert node.getstate() == before


def test_group_membership_computed_once_per_acquire(monkeypatch):
    specs = [_spec(str(i), "g", slots=i + 1) for i in range(8)]
    inv = rpool.Inventory({"gpus": copy.deepcopy(specs)})
    original = rpool.allocation_group
    calls: list[str] = []

    def count(instance):
        calls.append(instance["id"])
        return original(instance)

    monkeypatch.setattr(rpool, "allocation_group", count)
    allocated = rpool.Allocator().acquire(inv, "gpus", 1)
    assert allocated["id"] == "7"
    assert sorted(calls) == sorted(x["id"] for x in specs)
