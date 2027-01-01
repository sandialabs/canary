# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The resource pool of an HPC backend: one entry for its identical nodes."""

import json

import hpc_connect
from hpc_connect.local import LocalBackend

import canary_hpc
from _canary.resource_pool import ResourcePool
from _canary.testing import CanaryCommand


class FakeBackend(LocalBackend):
    """A backend with the nodes given, each a count, its CPUs and its GPUs."""

    def __init__(self, *nodes):
        super().__init__()
        self._resource_specs = [
            {
                "type": "node",
                "count": count,
                "resources": [{"type": "cpu", "count": cpus}, {"type": "gpu", "count": gpus}],
            }
            for count, cpus, gpus in nodes
        ]


def test_identical_nodes_are_one_entry(monkeypatch):
    monkeypatch.setattr(
        hpc_connect, "get_backend", lambda name, **kwargs: FakeBackend((1000, 112, 4))
    )

    data = canary_hpc.fill_hpc_resource_pool("fake")
    assert len(data["nodes"]) == 1
    assert data["nodes"][0]["id"] == [str(i) for i in range(1000)]

    pool = ResourcePool(data)
    assert [node.id for node in pool.nodes] == [str(i) for i in range(1000)]
    assert pool.count("cpus") == 112 * 1000

    # The saved pool, which the session's config.json holds, lists each node's id once.
    state = pool.getstate()
    assert len(state["nodes"]) == 1
    assert len(json.dumps(state)) < 20_000
    assert ResourcePool(state).getstate() == state


def test_nodes_that_differ_are_taken_to_have_the_fewest_of_any(monkeypatch, caplog):
    backend = FakeBackend((2, 64, 4), (3, 128, 0))
    monkeypatch.setattr(hpc_connect, "get_backend", lambda name, **kwargs: backend)
    (nodes,) = canary_hpc.fill_hpc_resource_pool("fake")["nodes"]
    assert len(nodes["id"]) == 5
    assert {rtype: len(specs) for rtype, specs in nodes["resources"].items()} == {
        "cpus": 64,
        "gpus": 0,
    }
    assert "The nodes of local differ" in caplog.text


def test_info_describes_the_backend_and_its_pool(monkeypatch):
    monkeypatch.setattr(
        hpc_connect, "get_backend", lambda name, **kwargs: FakeBackend((1000, 112, 4))
    )

    text = canary_hpc.describe_backend("fake")
    assert text.startswith("Name: local\n")
    assert text.splitlines()[-3:] == [
        "",
        "Resource pool:",
        "  1000 nodes, each with cpus=112, gpus=4",
    ]


def test_hpc_info_takes_the_backend_as_an_option_or_an_argument(tmp_path):
    hpc = CanaryCommand("hpc")
    for args in (["--backend", "shell"], ["shell"]):
        cp = hpc("info", *args, cwd=tmp_path, capture_output=True, text=True)
        assert cp.returncode == 0, cp.stderr
        assert "Resource pool:\n  1 node, each with cpus=" in cp.stdout


def test_canary_takes_no_hpc_backend_option(tmp_path):
    config = CanaryCommand("config")
    cp = config("show", cwd=tmp_path, capture_output=True, text=True)
    assert cp.returncode == 0, cp.stderr
    config.add_default_args("--hpc-backend=shell")
    cp = config("show", cwd=tmp_path, capture_output=True, text=True)
    assert cp.returncode != 0
    assert "--hpc-backend" in cp.stderr
