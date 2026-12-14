# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import logging
import threading
from graphlib import TopologicalSorter
from pathlib import Path
from typing import Any
from typing import cast

import hpc_connect

import canary
from _canary.core.execspace import ExecutionSpace
from _canary.execution.queue_executor import ResourceQueueExecutor
from _canary.execution.runtest import Runner
from _canary.util.multiprocessing import SimpleQueue
from canary_hpc.batching import BatchingSpec
from canary_hpc.batchspec import BatchSpec
from canary_hpc.batchspec import TestBatch as HPCTestBatch
from canary_hpc.batchspec import close_sessions
from canary_hpc.batchspec import launch_in_sessions
from canary_hpc.conductor import batch_result_listener
from canary_hpc.conductor import create_batch_specs

from .adapter import DistributedResourcePoolAdapter
from .batchspec import TestBatch
from .queue import ResourceQueue

global_lock = threading.Lock()
logger = canary.get_logger(__name__)


class DistributedPoolConductor:
    def __init__(self, *, server_url: str) -> None:
        logger.debug(f"Connecting to distributed pool at {server_url}")
        hpc_connect.config.export()
        self.backend: hpc_connect.Backend = hpc_connect.get_backend("remote_subprocess")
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

    @canary.hookimpl(tryfirst=True)
    def canary_runtests(self, runner: Runner) -> bool:
        """Run each test job in batches across the distributed pool."""
        width = canary.config.getoption("dist_batch_width") or 8
        if width <= 0:
            raise ValueError(f"dist batch width must be > 0, got {width}")

        batching_spec = make_dist_batching_spec()

        resource_capacity = self.dpool.max_capacity_by_type()
        resource_capacity["cpus"] = int(width)
        logger.trace(f"dist: batch width {width}, capacity {resource_capacity}")

        batch_specs = create_batch_specs(
            jobs=runner.jobs,
            batchspec=batching_spec,
            cpus_per_node=width,
            workers=None,
            resources_per_node=None,
            exact_final_estimate=bool(canary.config.getoption("dist_batch_exact_estimate")),
        )

        # set_batch_dependencies is called inside create_batch_specs
        if not batch_specs:
            raise ValueError("No test batches generated")

        fmt = "[bold]Generated[/] %d batches from %d jobs"
        logger.info(fmt % (len(batch_specs), len(runner.jobs)))

        root = runner.context.sessions_dir / runner.session
        batches: dict[str, TestBatch] = {}
        graph: dict[str, list[str]] = {}
        specmap: dict[str, BatchSpec] = {}
        for batch_spec in batch_specs:
            graph[batch_spec.id] = [d.id for d in batch_spec.dependencies]
            specmap[batch_spec.id] = batch_spec

        ts = TopologicalSorter(graph)
        for id in ts.static_order():
            batch_spec = specmap[id]
            path = batch_spec.id[:7]
            workspace = ExecutionSpace(root=root, path=Path(path), session=runner.session)
            dependencies = [batches[dep.id] for dep in batch_spec.dependencies]
            batch = TestBatch(
                batch_spec, workspace=workspace, dependencies=cast(list[HPCTestBatch], dependencies)
            )
            if width > batch.cpus:
                batch.cpus = width
            batches[batch.id] = batch
        launch_in_sessions(list(batches.values()), runner.context.sessions_dir)

        try:
            queue = ResourceQueue(global_lock, resource_pool=self.dpool)  # type: ignore
            queue.put(*batches.values())  # type: ignore
        except Exception:
            logger.exception("failed")
            raise

        executor = DistExecutor()
        max_workers = runner.workers or -1
        logger.trace(f"dist: dispatching {len(batches)} batch(es), max_workers={max_workers}")

        try:
            with ResourceQueueExecutor(
                queue, executor, max_workers=max_workers, fail_fast=runner.fail_fast
            ) as ex:
                ex.add_listener(batch_result_listener(runner.context))
                ex.run(backend=self.backend.name)
        finally:
            close_sessions(list(batches.values()))

        return True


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


class DistExecutor:
    """Class for running ``AbstractJob``."""

    def __call__(self, batch: TestBatch, queue: SimpleQueue, **kwargs: Any) -> None:
        # Ensure the config is loaded, since this may be called in a new subprocess
        canary.config.ensure_loaded()
        hpc = logging.getLogger("hpc_connect")
        hpc.handlers.clear()
        hpc.propagate = True
        hpc.setLevel(logging.NOTSET)
        backend_name = kwargs["backend"]
        assert backend_name == "remote_subprocess"
        backend = hpc_connect.get_backend(backend_name)
        batch.setup()
        batch.run(backend=backend, queue=queue)


def make_dist_batching_spec() -> BatchingSpec:
    count = canary.config.getoption("dist_batch_count")
    duration = canary.config.getoption("dist_batch_duration")

    if count is None and duration is None:
        duration = 10 * 60

    return BatchingSpec.with_defaults(layout="flat", nodes="any", count=count, duration=duration)
