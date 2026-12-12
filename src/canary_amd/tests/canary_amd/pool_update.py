# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""GPU discovery fills a single-node pool without GPUs, and no other pool."""

import pytest

import canary_amd
from _canary.resource_pool import ResourcePool

FOUND = [{"id": "0", "slots": 1}, {"id": "1", "slots": 1}]


def _pool(nodes: int, gpus: int) -> ResourcePool:
    resources = {"cpus": [{"id": "0"}], "gpus": [{"id": str(i)} for i in range(gpus)]}
    return ResourcePool({"nodes": [{"id": [str(i) for i in range(nodes)], "resources": resources}]})


@pytest.mark.parametrize("nodes,gpus,expected", [(1, 0, 2), (1, 3, 3), (2, 0, 0)])
def test_discovered_gpus_fill_only_a_single_node_pool_without_gpus(
    monkeypatch, nodes, gpus, expected
):
    monkeypatch.setattr(canary_amd, "_amd_smi_list_gpus", lambda config: list(FOUND))
    pool = _pool(nodes, gpus)
    canary_amd.canary_resource_pool_update(config=None, pool=pool)  # ty: ignore[invalid-argument-type]
    assert [len(node.resources["gpus"]) for node in pool.nodes] == [expected] * nodes


@pytest.mark.parametrize("amd_smi", [None, []])
def test_rocm_smi_fills_the_pool_when_amd_smi_finds_no_gpus(monkeypatch, amd_smi):
    monkeypatch.setattr(canary_amd, "_amd_smi_list_gpus", lambda config: amd_smi)
    monkeypatch.setattr(canary_amd, "_rocm_smi_list_gpus", lambda config: list(FOUND))
    pool = _pool(1, 0)
    canary_amd.canary_resource_pool_update(config=None, pool=pool)  # ty: ignore[invalid-argument-type]
    assert len(pool.nodes[0].resources["gpus"]) == 2
