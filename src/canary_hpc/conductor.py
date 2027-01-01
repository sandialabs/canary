# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
import argparse
import dataclasses
import json
import sys
import threading
from collections.abc import Mapping
from graphlib import TopologicalSorter
from pathlib import Path
from typing import Any
from typing import TypedDict

import hpc_connect

import canary
from _canary.cli.options import deprecated_action
from _canary.core.execspace import ExecutionSpace
from _canary.history import HistoryStore
from _canary.util.time import now

from .argparsing import CanaryHPCResourceSetter
from .batching import BatchingSpec
from .batching import CountTarget
from .batching import allocate_partition_counts
from .batching import batch_jobs
from .batching import normalize_batching_spec
from .batching import partition_jobs
from .batching import set_batch_dependencies
from .batchspec import BatchJob
from .batchspec import BatchSpec
from .batchspec import automatic_wall_limit
from .batchspec import batch_job
from .batchspec import launch_in_sessions

global_lock = threading.Lock()
logger = canary.get_logger(__name__)


class _BatchRow(TypedDict):
    id: str
    n_jobs: int
    est_s: float
    wall_s: float
    cheap_s: float | None
    algorithm: str
    node_count: int
    width: str | int


def _batch_rows(batch_specs: "list[BatchSpec]") -> list[_BatchRow]:
    """Per-batch summary data (used for the console table and ``batches.json``)."""
    rows: list[_BatchRow] = []
    for spec in batch_specs:
        meta = spec.schedule_metadata or {}
        n_jobs = len(spec.jobs)
        est_s = float(spec.estimated_runtime or 0.0)
        algorithm = str(meta.get("algorithm", "unknown"))
        node_count = int(meta.get("node_count", 1))
        width = meta.get("width", "?")
        cheap_raw = meta.get("cheap_runtime")
        cheap_s: float | None = float(cheap_raw) if cheap_raw is not None else None
        rows.append(
            _BatchRow(
                id=spec.short_id,
                n_jobs=n_jobs,
                est_s=est_s,
                wall_s=automatic_wall_limit(spec.jobs, upper_bound=spec.runtime_upper_bound),
                cheap_s=cheap_s,
                algorithm=algorithm,
                node_count=node_count,
                width=width,
            )
        )
    return rows


def write_meta(
    root: Path,
    *,
    session: str,
    backend: str,
    batchspec: BatchingSpec,
    workers: int | None,
    resources_per_node: dict[str, int],
    batch_specs: "list[BatchSpec]",
) -> None:
    """Write a human readable ``batches.json`` describing this session's batching to *root*."""
    from _canary.util.time import hhmmss

    count: int | str | None = batchspec.count
    if batchspec.count_is_max():
        count = "max"
    meta = {
        "session": session,
        "created_on": now().isoformat(timespec="seconds"),
        "backend": backend,
        "batching": {
            "layout": batchspec.layout,
            "nodes": batchspec.node_policy,
            "count": count,
            "duration": None if batchspec.duration is None else hhmmss(batchspec.duration),
        },
        "batch_workers": workers,
        "submit_args": list(canary.config.getoption("hpc_submit_args") or []),
        "resources_per_node": dict(resources_per_node),
        "batches": [
            {
                "id": spec.id,
                "dir": row["id"],
                "jobs": row["n_jobs"],
                "nodes": row["node_count"],
                "width": row["width"],
                "estimated_runtime": hhmmss(row["est_s"]),
                "wall_limit": hhmmss(row["wall_s"]),
            }
            for spec, row in zip(batch_specs, _batch_rows(batch_specs))
        ],
    }
    root.mkdir(parents=True, exist_ok=True)
    (root / "batches.json").write_text(json.dumps(meta, indent=2) + "\n")


def _log_batch_summary(batch_specs: "list[BatchSpec]") -> None:
    """Log a table summarising the batch pack.

    The table shows one row per batch sorted by descending job count so the
    most loaded batches are immediately visible.
    """
    from rich import box
    from rich.console import Console
    from rich.table import Table

    if not batch_specs:
        return

    rows = _batch_rows(batch_specs)
    rows.sort(key=lambda r: -r["n_jobs"])

    def _fmt_min(seconds: float) -> str:
        return f"{seconds / 60:.1f} min"

    # ---- emit per-batch debug lines (captured in log file) --------------
    algo_full = rows[0]["algorithm"] if rows else "unknown"
    algo_label = {
        "pack_by_count_simulated": "count/flat",
        "pack_by_count_atomic_simulated": "count/atomic",
        "pack_to_height_simulated": "duration",
    }.get(algo_full, algo_full)
    total_jobs = sum(r["n_jobs"] for r in rows)
    logger.debug(
        "Batch packing summary: algorithm=%s  batches=%d  jobs=%d",
        algo_label,
        len(rows),
        total_jobs,
    )
    for r in rows:
        cheap_note = ""
        if r["cheap_s"] is not None and abs(r["cheap_s"] - r["est_s"]) > 1.0:
            cheap_note = f"  cheap={_fmt_min(r['cheap_s'])}"
        logger.debug(
            "  batch=%s  jobs=%d  nodes=%s  est=%s  wall=%s%s",
            r["id"],
            r["n_jobs"],
            r["node_count"],
            _fmt_min(r["est_s"]),
            _fmt_min(r["wall_s"]),
            cheap_note,
        )

    # ---- build the Rich table (stderr / terminal only) ------------------
    table = Table(expand=False, box=box.SQUARE)
    table.add_column("Batch", no_wrap=True)
    table.add_column("Jobs", justify="right")
    table.add_column("Nodes", justify="right")
    table.add_column("Width", justify="right")
    table.add_column("Est.", justify="right")
    table.add_column("Wall", justify="right")

    for r in rows:
        # Only annotate with the cheap (pre-simulation) estimate when it differs
        # from the final estimated_runtime — i.e. when exact simulation refined it.
        cheap_s = r["cheap_s"]
        if cheap_s is not None and abs(cheap_s - r["est_s"]) > 1.0:
            cheap_str = f"  [{_fmt_min(cheap_s)} cheap]"
        else:
            cheap_str = ""
        table.add_row(
            r["id"],
            str(r["n_jobs"]),
            str(r["node_count"]),
            str(r["width"]),
            f"{_fmt_min(r['est_s'])}{cheap_str}",
            _fmt_min(r["wall_s"]),
        )

    console = Console(file=sys.stderr, emoji=False)
    console.print(table)


def create_batch_specs(
    *,
    jobs: list["canary.Job"],
    batchspec: BatchingSpec | Mapping[str, Any] | None,
    cpus_per_node: int,
    workers: int | None,
    resources_per_node: dict[str, int] | None = None,
    exact_final_estimate: bool = False,
) -> list[BatchSpec]:
    """Create BatchSpec objects from jobs using the HPC batching policy.

    This helper is intentionally side-effect light so conductor batching can be
    tested without submitting to a backend.
    """

    store = HistoryStore.open(jobs[0].workspace.root)
    spec = normalize_batching_spec(batchspec)
    partitions = partition_jobs(
        jobs=jobs,
        layout=spec.layout,
        nodes=spec.node_policy,
        cpus_per_node=cpus_per_node,
        resources_per_node=resources_per_node,
        store=store,
    )

    # A positive batch count with layout=flat,nodes=same is not meaningful when
    # jobs span multiple node counts: each distinct node count is its own
    # partition submitted as its own allocation, so a single global count cannot
    # be honoured.  This path is only reached when the caller explicitly set
    # nodes=same together with a count; the with_defaults() normaliser already
    # silently chooses nodes=any whenever count is given without an explicit
    # nodes value, so this guard exists purely for the explicit-conflict case.
    if spec.layout == "flat" and spec.node_policy == "same" and spec.count is not None:
        if not spec.count_is_max():
            node_counts = {partition.node_count for partition in partitions}
            if len(node_counts) > 1:
                raise ValueError(
                    "A batch count (-b count=N) is not supported for layout=flat,nodes=same "
                    f"when jobs span multiple node counts (found {sorted(node_counts)}). "
                    "Use nodes=any to treat all node counts as a single pool "
                    "(-b spec=count:N,nodes:any), use a duration target "
                    "(-b duration=T) instead, or restrict the selection to jobs "
                    "with a single node count."
                )

    # count=1 is a special case: the user wants a single atomic Slurm
    # submission containing all jobs.  DAG partitioning is irrelevant because
    # the per-job dependency runner inside the batch handles ordering.  We
    # short-circuit here so that suites with dependent jobs (>1 DAG partition)
    # don't crash with "count=1 is insufficient for N partitions".
    # We force layout=atomic so the packer does not re-split jobs by
    # topological level.
    if spec.count == 1:
        node_count = max((p.node_count for p in partitions), default=1)
        width = node_count * cpus_per_node
        resource_capacity: dict[str, int] | None = None
        if resources_per_node is not None:
            resource_capacity = {k: v * node_count for k, v in resources_per_node.items()}
            resource_capacity.setdefault("cpus", width)

        single_spec = dataclasses.replace(
            spec, layout="atomic", node_policy="any", target=CountTarget(1)
        )

        batch_specs = batch_jobs(
            jobs=jobs,
            width=width,
            workers=workers,
            spec=single_spec,
            resource_capacity=resource_capacity,
            node_count=node_count,
            exact_final_estimate=exact_final_estimate,
            store=store,
        )
        set_batch_dependencies(batch_specs)
        return batch_specs

    partition_counts = allocate_partition_counts(spec.count, partitions)

    batch_specs = []

    for partition, partition_count in zip(partitions, partition_counts):
        if partition_count is None:
            partition_spec = spec
        else:
            partition_spec = dataclasses.replace(spec, target=CountTarget(partition_count))

        logger.debug(
            "Batching partition %s: jobs=%d node_count=%d "
            "cpus_per_node=%d width=%d resources=%r count=%r target=%r workers=%r",
            partition.key,
            len(partition.jobs),
            partition.node_count,
            partition.cpus_per_node,
            partition.width,
            partition.resource_capacity,
            partition_count,
            partition_spec.duration,
            workers,
        )

        batch_specs.extend(
            batch_jobs(
                jobs=partition.jobs,
                width=partition.width,
                workers=workers,
                spec=partition_spec,
                resource_capacity=partition.resource_capacity,
                node_count=partition.node_count,
                exact_final_estimate=exact_final_estimate,
                store=store,
            )
        )

    set_batch_dependencies(batch_specs)

    return batch_specs


class CanaryHPCConductor:
    def __init__(self, *, backend: str) -> None:
        hpc_connect.config.export()
        options = self._backend_options()
        self.backend: hpc_connect.Backend = hpc_connect.get_backend(backend, **options)
        pool = canary.config.resource_manager.get_pool()
        if pool.get_property("hpc_backend") != self.backend.name:
            source = pool.get_property("source") or "a configured resource_pool"
            raise ValueError(
                f"canary hpc run: the resource pool was not built by the {self.backend.name!r} "
                f"backend (its source: {source}).  The backend defines the pool; run "
                "without -r/--resource-pool, --resource-pool-file and a configured "
                "resource_pool, and configure CPUs, GPUs and nodes in the hpc_connect backend"
            )

    def register(self, pluginmanager: canary.CanaryPluginManager) -> None:
        pluginmanager.register(self, "canary_hpc_conductor")

    @staticmethod
    def _backend_options() -> dict[str, Any]:
        """The options the backend is constructed with."""
        from . import backend_options

        return backend_options()

    def backend_count_per_node(self, rtype: str) -> int:
        """Return homogeneous backend resource count per node.

        Tries both plural and singular resource type spellings.
        """
        candidates = [rtype]

        if rtype.endswith("s"):
            candidates.append(rtype[:-1])
        else:
            candidates.append(f"{rtype}s")

        errors: list[str] = []

        for candidate in candidates:
            try:
                count = int(self.backend.count_per_node(candidate))
            except Exception as e:
                errors.append(f"{candidate}: {e}")
                continue

            if count <= 0:
                raise ValueError(
                    f"Backend {self.backend.name!r} reports non-positive "
                    f"{candidate}_per_node={count}"
                )

            return count

        details = "; ".join(errors)
        raise ValueError(
            f"Could not determine {rtype!r} count per node for backend "
            f"{self.backend.name!r}: {details}"
        )

    def backend_resources_per_node(self) -> dict[str, int]:
        """Return homogeneous resource capacities per backend node.

        CPU capacity is required.  Other resource types are included when they
        are available and homogeneous across backend nodes.
        """
        resources: dict[str, int] = {}

        resources["cpus"] = self.backend_count_per_node("cpus")

        # Prefer resource-manager types because they include plugin-provided
        # resources known to Canary.
        rtypes: set[str] = set()
        try:
            rtypes.update(canary.config.resource_manager.types())
        except Exception:
            logger.debug("Could not query Canary resource manager types", exc_info=True)

        # Ensure common resource types are considered.
        rtypes.update({"cpus", "gpus"})

        for rtype in sorted(rtypes):
            if rtype in ("cpu", "cpus"):
                continue

            try:
                count = self.backend_count_per_node(rtype)
            except Exception:
                logger.debug("Skipping backend resource type %r", rtype, exc_info=True)
                continue

            if count > 0:
                resources[rtype] = int(count)

        return resources

    @canary.hookimpl
    def canary_session_jobs(
        self, jobs: list["canary.Job"], session_dir: Path
    ) -> list["canary.Job"]:
        """Batch *jobs* and return a job for each batch, which submits it and waits."""
        batchspec = canary.config.getoption("hpc_batchspec")
        if not batchspec:
            raise ValueError("Cannot partition jobs: missing batching options")

        workers = canary.config.getoption("hpc_batch_workers")
        if workers is not None:
            workers = int(workers)

        logger.info(
            "[bold]Batching[/] %d jobs for submission to the [bold]%s[/] backend",
            len(jobs),
            self.backend.name,
        )
        resources_per_node = self.backend_resources_per_node()
        cpus_per_node = resources_per_node["cpus"]
        logger.trace(f"hpc: resources per node {resources_per_node}, batch workers={workers}")
        if not jobs:
            return []

        batch_specs = create_batch_specs(
            jobs=jobs,
            batchspec=batchspec,
            cpus_per_node=cpus_per_node,
            workers=workers,
            resources_per_node=resources_per_node,
            exact_final_estimate=bool(canary.config.getoption("hpc_batch_exact_estimate")),
        )

        return batch_runners(
            jobs,
            batch_specs,
            session_dir,
            backend=self.backend.name,
            batchspec=batchspec,
            workers=workers,
            resources_per_node=resources_per_node,
        )


def batch_runners(
    jobs: list["canary.Job"],
    batch_specs: list[BatchSpec],
    session_dir: Path,
    *,
    backend: str,
    batchspec: BatchingSpec,
    workers: int | None,
    resources_per_node: dict[str, int],
    prefix: str | None = None,
) -> list["canary.Job"]:
    """The job of each of *batch_specs* (the batches of *jobs*), which runs it on
    *backend* in a session of its own.  Batch ids start with *prefix*, by default the
    backend's name."""
    if not batch_specs:
        raise ValueError(
            "No test batches generated (this should never happen, "
            "the default batching scheme should have been used)"
        )
    if missing := {c.id for c in jobs} - {c.id for b in batch_specs for c in b.jobs}:
        raise ValueError(f"Jobs missing from batches: {', '.join(missing)}")
    for spec in batch_specs:
        spec.id = f"{prefix or backend}-{spec.id}"
    key = canary.string.pluralize("batch", n=len(batch_specs))
    logger.info("[bold]Generated[/] %d %s from %d jobs", len(batch_specs), key, len(jobs))
    _log_batch_summary(batch_specs)
    write_meta(
        session_dir,
        session=session_dir.name,
        backend=backend,
        batchspec=normalize_batching_spec(batchspec),
        workers=workers,
        resources_per_node=resources_per_node,
        batch_specs=batch_specs,
    )
    graph = {spec.id: [d.id for d in spec.dependencies] for spec in batch_specs}
    specmap = {spec.id: spec for spec in batch_specs}
    batches: dict[str, BatchJob] = {}
    for id in TopologicalSorter(graph).static_order():
        spec = specmap[id]
        workspace = ExecutionSpace(
            root=session_dir, path=Path(spec.short_id), session=session_dir.name
        )
        dependencies = [batches[dep.id] for dep in spec.dependencies]
        batches[id] = BatchJob(spec, workspace=workspace, dependencies=dependencies)
    launch_in_sessions(list(batches.values()))
    runners: dict[str, canary.Job] = {}
    for batch in batches.values():
        canary.config.pluginmanager.hook.canary_hpc_batch_setup(batch=batch)
        deps = [runners[d.id] for d in batch.dependencies]
        runners[batch.id] = batch_job(batch, backend=backend, dependencies=deps)
    return list(runners.values())


#: The help of ``canary run -b``.
BATCH_OPTIONS = """\
Run the jobs in batches submitted to an HPC scheduler, as canary hpc run
does.  Repeat -b for each setting:

• backend=NAME: the scheduler: slurm, flux, pbs or shell

• spec=SPEC: how to group the jobs, e.g. count=4 or duration=30m,nodes=any (all keys: canary hpc help --spec)

• options=ARGS: options for the scheduler, separated by commas

• workers=N: run the jobs of a batch with N workers

• name=TEMPLATE: the batch's name in the scheduler, e.g. canary.{batch_short_id}

• allow_hyperthreading: count hardware threads as CPUs

• exact_estimate: refine each batch's runtime estimate by simulating its schedule
"""


class RunBatchArguments:
    """Adds ``canary hpc run``'s options to ``canary run``: as ``-b``, and hidden, as ``--hpc-*``."""

    #: What replaces each deprecated ``--hpc-*`` option.
    REPLACEMENTS = {
        "--backend": "backend=BACKEND",
        "--submit-arg": "options=ARGS",
        "--batch-spec": "spec=SPEC",
        "--batch-workers": "workers=N",
        "--allow-hyperthreading": "allow_hyperthreading",
        "--batch-exact-estimate": "exact_estimate",
    }

    def __init__(self, parser: "canary.Parser") -> None:
        self.parser = parser
        self.parser.add_argument(
            "-b",
            command="run",
            group="canary hpc",
            metavar="KEY=VALUE",
            action=CanaryHPCResourceSetter,
            help=BATCH_OPTIONS,
        )

    def add_argument(self, flag: str, *args, **kwargs):
        if flag not in self.REPLACEMENTS:
            return  # canary run never had it as --hpc-*, only as -b
        action = kwargs.pop("action", argparse._StoreAction)
        if action == "store_true":
            action = argparse._StoreTrueAction
        kwargs["action"] = deprecated_action(action, f"use -b {self.REPLACEMENTS[flag]}")
        kwargs["help"] = argparse.SUPPRESS
        self.parser.add_argument(f"--hpc-{flag[2:]}", *args, command="run", **kwargs)
