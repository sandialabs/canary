# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import cast

import hpc_connect

import canary
from _canary.execution.runtest import Runner
from _canary.execution.runtest import default_runtests
from canary_hpc.batching import BatchingSpec
from canary_hpc.conductor import batch_runners
from canary_hpc.conductor import create_batch_specs

from .adapter import DistributedResourcePoolAdapter

if TYPE_CHECKING:
    from _canary.resource_pool.rpool import ResourcePool

logger = canary.get_logger(__name__)

#: The hpc_connect backend dist batches are submitted with.
BACKEND = "remote_subprocess"

#: What a dist batch's id starts with, which tells its runner from HPC's on that backend.
PREFIX = "dist"


class DistributedPoolConductor:
    def __init__(self, *, server_url: str) -> None:
        logger.debug(f"Connecting to distributed pool at {server_url}")
        hpc_connect.get_backend(BACKEND)  # fail before any host is checked out
        self.dpool = DistributedResourcePoolAdapter(server_url=server_url)
        src = canary.config.resource_manager.get_property("source")
        if src != "canary-dist":
            raise ValueError(
                f"expected resource manager backend to be 'canary-dist' but got {src!r}"
            )

    def register(self, pluginmanager: canary.CanaryPluginManager) -> None:
        pluginmanager.register(self, "canary_dist_conductor")

    def pool_state(self) -> dict[str, Any]:
        """determine if the resources for this test are available"""
        return self.dpool.current_state()

    @canary.hookimpl
    def canary_select_modifyitems(self, selector: canary.Selector) -> None:
        width = canary.config.getoption("dist_batch_width") or 8
        for spec in selector.specs:
            if spec.mask:
                continue
            parameters = spec.parameters | spec.meta_parameters
            if int(parameters.get("nodes", 1)) > 1:
                spec.mask = canary.Mask.masked(
                    "Distributed execution does not support multi-node tests"
                )
                continue
            if int(parameters.get("cpus", 1)) > width:
                spec.mask = canary.Mask.masked("Required number of CPUs exceeds batch width")

    @canary.hookimpl
    def canary_runtests_start(self, runner: Runner) -> None:
        logger.info(f"Connected to distributed pool at {self.dpool.server_url}")

    @canary.hookimpl
    def canary_session_jobs(
        self, jobs: list["canary.Job"], session_dir: Path
    ) -> list["canary.Job"]:
        """Batch *jobs* and return a job for each batch, which runs it on a host it checks
        out of the pool."""
        if not jobs:
            return []
        width = canary.config.getoption("dist_batch_width") or 8
        if width <= 0:
            raise ValueError(f"dist batch width must be > 0, got {width}")
        batchspec = make_dist_batching_spec()
        batch_specs = create_batch_specs(
            jobs=jobs,
            batchspec=batchspec,
            cpus_per_node=width,
            workers=None,
            resources_per_node=None,
            exact_final_estimate=bool(canary.config.getoption("dist_batch_exact_estimate")),
        )
        for spec in batch_specs:
            spec.rparameters = batch_rparameters(spec.jobs, width)
        return batch_runners(
            jobs,
            batch_specs,
            session_dir,
            backend=BACKEND,
            batchspec=batchspec,
            workers=None,
            resources_per_node={"cpus": width},
            prefix=PREFIX,
        )

    @canary.hookimpl(tryfirst=True)
    def canary_runtests(self, runner: Runner) -> bool:
        """Run the batches, checking each one's host out of the distributed pool."""
        return default_runtests(runner, rpool=cast("ResourcePool", self.dpool))


def batch_rparameters(jobs: "list[canary.Job]", width: int) -> dict[str, int]:
    """What a batch of *jobs* checks out: one host with *width* CPUs and as many of each
    other resource as any one of them needs, since they run there in turn."""
    counts: dict[str, int] = {"gpus": 0}
    for job in jobs:
        request = job.required_resources()
        if len(request) != 1:
            raise ValueError(f"Distributed execution does not support multi-node job {job}")
        for rtype, count in request[0].totals().items():
            counts[rtype] = max(counts.get(rtype, 0), count)
    counts["cpus"] = width
    return counts


def export_splitter(arg: str) -> dict[str, Any]:
    export: dict[str, str] = {}
    items = [_.strip() for _ in arg.split(",") if _.split()]
    for item in items:
        if item == "ALL":
            export.clear()
            export["ALL"] = "==YES=="
            break
        if "=" in item:
            var, _, value = item.partition("=")
            export[var] = value
        else:
            export[item] = "==YES=="
    return export


def make_dist_batching_spec() -> BatchingSpec:
    count = canary.config.getoption("dist_batch_count")
    duration = canary.config.getoption("dist_batch_duration")

    if count is None and duration is None:
        duration = 10 * 60

    return BatchingSpec.with_defaults(layout="flat", nodes="any", count=count, duration=duration)
