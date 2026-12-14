# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

from pathlib import Path
from typing import Any
from typing import cast

from _canary.core.execspace import ExecutionSpace
from _canary.core.status import Status
from _canary.core.timekeeper import Timekeeper
from _canary.resource_pool.rpool import NodeRequest
from canary_dist.batchspec import TestBatch as DistBatch
from canary_hpc.batchspec import BatchSpec


class FakeWorkspace:
    session = "fake-session"


class FakeState:
    def is_pending(self) -> bool:
        return True

    def is_running(self) -> bool:
        return False

    def is_done(self) -> bool:
        return False


class FakeJob:
    def __init__(self, *, id: str, cpus: int = 1, gpus: int = 0, runtime: float = 10.0) -> None:
        self.id = id
        self.name = id
        self.cpus = cpus
        self.gpus = gpus
        self.runtime = runtime
        self.workspace = FakeWorkspace()
        self.status = Status()
        self.timekeeper = Timekeeper()
        self.state = FakeState()

    def __serialize__(self) -> dict[str, Any]:
        return {"id": self.id, "cpus": self.cpus, "gpus": self.gpus, "runtime": self.runtime}

    def size(self) -> float:
        return float((self.cpus**2 + self.runtime**2) ** 0.5)

    # ``_canary.history.estimate_runtime`` inputs.  ``runtime`` is reported
    # as the recorded history; with timeout = 4 * runtime the history floor
    # (0.1 * timeout) never binds, so the estimate is exactly 1.25 * runtime.
    @property
    def timeout(self) -> float:
        return 4.0 * self.runtime

    def load_cached_runs(self) -> dict[str, Any]:
        return {"metrics": {"time": {"mean": self.runtime, "max": self.runtime}}}

    def required_resources(self) -> list[NodeRequest]:
        request = NodeRequest()
        request.add("cpus", self.cpus)
        request.add("gpus", self.gpus)
        return [request]

    def refresh(self) -> None:
        pass

    def save(self) -> None:
        pass

    def setstate(self, data: dict[str, Any]) -> None:
        pass


def make_batch(tmp_path: Path, jobs: list[FakeJob]) -> DistBatch:
    from _canary.core.job import Job

    spec = BatchSpec(layout="flat", jobs=cast(list[Job], jobs))
    workspace = ExecutionSpace(root=tmp_path, path=Path("batch"))
    return DistBatch(spec=spec, workspace=workspace)


def test_assign_resources_extracts_distributed_metadata(tmp_path):
    batch = make_batch(tmp_path, [FakeJob(id="job-1")])

    allocation = {
        "metadata": {
            "source": "distributed",
            "server_url": "http://server",
            "hostname": "host-a",
            "transaction_id": "tx-1",
        },
        "resources": {"cpus": [{"node": "host-a", "id": "0", "slots": 1}]},
    }

    batch.assign_resources(allocation)

    assert batch.hostname == "host-a"
    assert batch.transaction_id == "tx-1"
    assert batch.allocation["metadata"] == allocation["metadata"]
    assert batch.allocation["resources"] == allocation["resources"]
    assert batch.allocation["state"] == "active"


def test_assign_resources_derives_hostname_from_resources(tmp_path):
    batch = make_batch(tmp_path, [FakeJob(id="job-1")])

    allocation = {
        "metadata": {"source": "distributed", "transaction_id": "tx-1"},
        "resources": {"cpus": [{"node": "host-a", "id": "0", "slots": 1}]},
    }

    batch.assign_resources(allocation)

    assert batch.hostname == "host-a"
    assert batch.transaction_id == "tx-1"


def test_remote_resource_pool_is_single_node_batch_local_pool(tmp_path):
    batch = make_batch(tmp_path, [FakeJob(id="job-1")])

    allocation = {
        "metadata": {
            "source": "distributed-checkout",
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

    batch.assign_resources(allocation)

    assert batch.remote_resource_pool() == {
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


def test_required_resources_uses_max_per_job_resources(tmp_path):
    batch = make_batch(
        tmp_path, [FakeJob(id="job-1", cpus=4, gpus=1), FakeJob(id="job-2", cpus=2, gpus=2)]
    )

    request = batch.required_resources()

    assert request[0].resources.count({"type": "cpus", "slots": 1}) == 4
    assert request[0].resources.count({"type": "gpus", "slots": 1}) == 2


def test_resource_checkout_timeout_covers_queue_wait_plus_backstop(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "canary.config.get_timeout", lambda name: 600.0 if name == "queue" else None
    )
    monkeypatch.setattr("canary_hpc.batchspec.MIN_BATCH_WALL", 0.0)  # the formula, unfloored

    batch = make_batch(tmp_path, [FakeJob(id="job-1", runtime=40.0)])

    # wall_limit() for a single job is the job timeout; FakeJob.timeout = 4 * runtime = 160.
    assert batch.wall_limit() == 160.0
    assert batch.resource_checkout_timeout() == 600.0 + (2.0 * 160.0)


def test_setup_writes_resource_pool_and_allocation(tmp_path):
    batch = make_batch(tmp_path, [FakeJob(id="job-1")])

    allocation = {
        "metadata": {
            "source": "distributed",
            "server_url": "http://server",
            "hostname": "host-a",
            "transaction_id": "tx-1",
        },
        "resources": {"cpus": [{"node": "host-a", "id": "0", "slots": 1}]},
    }

    batch.assign_resources(allocation)
    batch.setup()

    data = DistBatch.loadconfig(str(batch.workspace.dir))

    assert data["allocation"]["metadata"] == allocation["metadata"]
    assert data["allocation"]["resources"] == allocation["resources"]
    assert data["allocation"]["state"] == "active"
    assert data["remote host"] == "host-a"
