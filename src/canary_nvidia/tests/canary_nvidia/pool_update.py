# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""GPU discovery fills a single-node pool without GPUs, and no other pool."""

import types

import pytest

import canary_nvidia
from _canary.resource_pool import ResourcePool

FOUND = [{"id": "0", "slots": 1}, {"id": "1", "slots": 1}]


def _pool(nodes: int, gpus: int) -> ResourcePool:
    resources = {"cpus": [{"id": "0"}], "gpus": [{"id": str(i)} for i in range(gpus)]}
    return ResourcePool({"nodes": [{"id": [str(i) for i in range(nodes)], "resources": resources}]})


@pytest.mark.parametrize("nodes,gpus,expected", [(1, 0, 2), (1, 3, 3), (2, 0, 0)])
def test_discovered_gpus_fill_only_a_single_node_pool_without_gpus(
    monkeypatch, nodes, gpus, expected
):
    monkeypatch.setattr(
        canary_nvidia,
        "_nvidia_smi_discover",
        lambda config: types.SimpleNamespace(gpus=list(FOUND), mig_parents=[]),
    )
    pool = _pool(nodes, gpus)
    canary_nvidia.canary_resource_pool_update(config=None, pool=pool)  # ty: ignore[invalid-argument-type]
    assert [len(node.resources["gpus"]) for node in pool.nodes] == [expected] * nodes
