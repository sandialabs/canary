# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import json
import shlex
import sys
import types
from pathlib import Path
from typing import Any
from typing import cast

import pytest

from _canary.core.execspace import ExecutionSpace
from _canary.resource_pool.rpool import NodeRequest
from canary_dist.batchexec import HPCConnectDistRunner
from canary_dist.conductor import batch_rparameters

ALLOCATION = {
    "metadata": {
        "source": "canary-dist",
        "server_url": "http://server",
        "hostname": "host-a",
        "transaction_id": "tx-1",
    },
    "resources": {
        "cpus": [
            {"node": "host-a", "id": "0", "slots": 1},
            {"node": "host-a", "id": "1", "slots": 1},
        ],
        "gpus": [{"node": "host-a", "id": "0", "slots": 1}],
    },
}


class FakeJob:
    def __init__(self, **resources: int) -> None:
        self.resources = resources

    def required_resources(self) -> list[NodeRequest]:
        request = NodeRequest()
        for rtype, count in self.resources.items():
            request.add(rtype, count)
        return [request]


def fake_batch(tmp_path: Path) -> Any:
    workspace = ExecutionSpace(root=tmp_path, path=Path("dist-abcdef0"))
    workspace.dir.mkdir(parents=True)
    job = types.SimpleNamespace(allocation=ALLOCATION)
    return types.SimpleNamespace(job=job, workspace=workspace)


def runner() -> HPCConnectDistRunner:
    return HPCConnectDistRunner(cast(Any, types.SimpleNamespace(name="remote_subprocess")))


def test_a_batch_checks_out_the_most_any_member_needs_on_a_host_of_its_width():
    jobs = [FakeJob(cpus=4, gpus=1), FakeJob(cpus=2, gpus=2, ssds=1)]
    assert batch_rparameters(cast(Any, jobs), width=8) == {"cpus": 8, "gpus": 2, "ssds": 1}
    assert batch_rparameters(cast(Any, [FakeJob(cpus=1)]), width=8) == {"cpus": 8, "gpus": 0}


def test_a_multi_node_job_is_refused():
    class TwoNodes(FakeJob):
        def required_resources(self) -> list[NodeRequest]:
            return super().required_resources() * 2

    with pytest.raises(ValueError, match="multi-node"):
        batch_rparameters(cast(Any, [TwoNodes(cpus=1)]), width=8)


def test_only_dist_batches_get_the_dist_runner():
    from canary_dist import canary_hpc_batch_runner

    backend = types.SimpleNamespace(name="remote_subprocess")
    dist = canary_hpc_batch_runner(types.SimpleNamespace(id="dist-" + "a" * 64), backend)
    assert isinstance(dist, HPCConnectDistRunner)
    hpc = types.SimpleNamespace(id="remote_subprocess-" + "a" * 64)
    assert canary_hpc_batch_runner(hpc, backend) is None


def test_the_batch_pool_is_the_checked_out_resources_on_their_host(tmp_path):
    batch = fake_batch(tmp_path)
    runner().generate_resource_pool(batch)
    pool = json.loads((batch.workspace.dir / "resource_pool.json").read_text())
    assert pool["resource_pool"] == {
        "allow_multinode": False,
        "additional_properties": {
            "source": "distributed-checkout",
            "server_url": "http://server",
            "hostname": "host-a",
            "transaction_id": "tx-1",
        },
        "nodes": [
            {
                "id": "host-a",
                "resources": {
                    "cpus": [{"id": "0", "slots": 1}, {"id": "1", "slots": 1}],
                    "gpus": [{"id": "0", "slots": 1}],
                },
            }
        ],
    }


def test_the_batch_is_submitted_to_its_host_to_run_canary_dist_exec(tmp_path):
    batch = fake_batch(tmp_path)
    assert runner().extensions(batch) == {"remote_subprocess": {"host": "host-a"}}
    assert runner().canary_invocation(batch) == shlex.join(
        [sys.executable, "-m", "canary_dist.exec", str(batch.workspace.dir)]
    )
