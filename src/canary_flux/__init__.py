# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import math
import subprocess
import time
from typing import TYPE_CHECKING
from typing import Any

import canary
from _canary.core.error import TestCancelled
from _canary.execution.launcher import MeasuredProcess
from _canary.execution.launcher import SubprocessLauncher
from _canary.execution.runtest import default_runtests
from _canary.plugins.hookspec import hookimpl
from _canary.plugins.user_execspace import add_exec_prefix_option
from _canary.util import procutil
from _canary.util.rich import bold
from _canary.util.time import time_in_seconds

if TYPE_CHECKING:
    from _canary.cli.argparsing import Parser
    from _canary.config.config import Config as CanaryConfig
    from _canary.execution.runtest import Runner


logger = canary.get_logger(__name__)


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Flux())


@hookimpl
def canary_addoption(parser: "Parser") -> None:
    add_exec_prefix_option(parser, command="flux::run")


class Flux(canary.CanarySubcommand):
    name = "flux"
    group = "schedulers"
    description = "Run Canary tests through Flux"

    def setup_parser(self, parser: "Parser") -> None:
        subparsers = parser.add_subparsers(dest="flux_command", required=True)

        p = subparsers.add_parser(
            "run",
            help="Run Canary jobs individually inside a Flux allocation",
            description="Run Canary jobs individually inside a Flux allocation",
        )
        FluxRun.setup_parser(p)

    def execute(self, args: argparse.Namespace) -> int:
        if args.flux_command == "run":
            return FluxRun().execute(args)
        raise ValueError(f"canary flux: unknown subcommand {args.flux_command!r}")


class FluxRun:
    """
    Implements:

        canary flux run ...

    """

    @staticmethod
    def setup_parser(parser: "Parser") -> None:
        from _canary.app.options import description

        from .app import FluxOptions

        group = parser.add_argument_group("flux options")
        group.add_argument(
            "--nodes",
            dest="flux_nodes",
            type=int,
            metavar="N",
            help=description(FluxOptions, "flux_nodes"),
        )
        group.add_argument(
            "--submit-arg",
            dest="flux_submit_args",
            action="append",
            metavar="ARG",
            help=description(FluxOptions, "flux_submit_args"),
        )
        group.add_argument(
            "--alloc-arg",
            dest="flux_alloc_args",
            action="append",
            metavar="ARG",
            help=description(FluxOptions, "flux_alloc_args"),
        )

        from _canary.cli.run import Run

        Run().setup_parser(parser)

        parser.update_argument(
            "--workers",
            help="Maximum number concurrent jobs to submit to the flux allocation [default: None]",
        )
        parser.update_argument(
            "--timeout",
            help=f"""%(orig)s\n\n\n
Flux timeout types:\n\n
• type={bold("queue")}, maximum time to wait for the Flux allocation [default: 4h].\n\n
• type={bold("allocation")}, time limit of the Flux allocation [default: 1h].
""",
        )

    def execute(self, args: argparse.Namespace) -> int:
        from _canary.cli.options import from_namespace

        from . import app

        return app.run(from_namespace(app.FluxRunOptions, args))


class FluxConductor:
    """The hooks of one ``canary flux run``: its resource pool, the allocation its session
    runs in and the launcher of its jobs."""

    def register(self, pluginmanager: canary.CanaryPluginManager) -> None:
        pluginmanager.register(self, "canary_flux_conductor")

    @hookimpl(tryfirst=True)
    def canary_resource_pool_fill(self, config: "CanaryConfig") -> dict[str, Any] | None:
        """Create a Canary resource pool from the root Flux/hpc_connect backend.

        This is independent of canary_hpc.
        """
        import hpc_connect

        # The shell backend asks the flux command, so canary's Python need not be able to
        # import Flux's bindings, which are built for the Python Flux was built with.
        backend = hpc_connect.get_backend("flux:sh")
        resources_per_node = _flux_resources_per_node(backend)
        nodes: list[dict[str, Any]] = []
        node_count: int = int(config.getoption("flux_nodes") or backend.node_count)
        for i in range(node_count):
            resources: dict[str, list[dict[str, Any]]] = {}
            for rtype, count in sorted(resources_per_node.items()):
                resources[rtype] = _resource_specs(count, rtype=rtype)
            nodes.append({"id": str(i), "resources": resources})
        pool = {
            "allow_multinode": True,
            "additional_properties": {
                "source": "canary_flux",
                "backend": backend.name,
                "node_count": node_count,
                **{f"{rtype}_per_node": count for rtype, count in resources_per_node.items()},
            },
            "nodes": nodes,
        }
        logger.debug("Created Flux resource pool from backend %s", backend.name)
        return pool

    @hookimpl
    def canary_runtest_launcher(self, case: "canary.Job") -> "FluxLauncher":
        return FluxLauncher()

    @hookimpl(tryfirst=True)
    def canary_runtests(self, runner: "Runner") -> bool:
        """Run the session as ``canary run`` does, inside a Flux allocation its jobs are
        launched into."""
        from hpcc_flux.allocation import FluxAllocation  # type: ignore[import-untyped]

        node_count = allocation_node_count(runner.jobs)
        queue_timeout = allocation_queue_timeout()
        time_limit = allocation_time_limit()
        if time_limit == math.inf:
            time_limit = 0.0
        logger.info(
            "[bold]Starting[/] Flux allocation for %d jobs: nodes=%d, "
            "queue_timeout=%.1fs, time_limit=%.1fs",
            len(runner.jobs),
            node_count,
            queue_timeout,
            time_limit,
        )
        alloc_args: list[str] = [
            *(canary.config.getoption("flux_alloc_args") or []),
            f"--time-limit={minutes(time_limit)}",  # last, so that Flux uses it
        ]
        allocation = FluxAllocation(nodes=node_count)
        pm = logger.progress_monitor("[bold]Waiting[/] for Flux allocation")
        try:
            # Sets FLUX_URI for the workers, whose launchers submit into the allocation.
            allocation.open(
                alloc_args,
                timeout=None if queue_timeout == math.inf else queue_timeout,  # ty: ignore[invalid-argument-type]
            )
        except BaseException:
            pm.done(status="failed")
            raise
        pm.done()
        if time_limit > 0:
            # The jobs' launchers travel to the workers with the jobs, after this.
            deadline = time.time() + time_limit
            for job in runner.jobs:
                if isinstance(job.launcher, FluxLauncher):
                    job.launcher.deadline = deadline
        with allocation as alloc:
            logger.info("[bold]Flux allocation active[/]: jobid=%s uri=%s", alloc.jobid, alloc.uri)
            default_runtests(runner)
        logger.info("[bold]Flux allocation closed[/]")
        return True


class FluxLauncher(SubprocessLauncher):
    """Runs a job's command in the Flux allocation ``FLUX_URI`` names.

    The job's resource ids (``CANARY_CPU_IDS`` and the like) come from canary's pool of
    the allocation, which bounds how many jobs run at once; Flux places the command.
    """

    #: When the allocation ends.  A job is not started past it: Flux would refuse it.
    deadline: float | None = None

    def command(self, job: "canary.Job") -> list[str]:
        nodes = max(1, job.nodes)
        # Flux's limit is a backstop: with less margin, a loaded host lets Flux kill the
        # job (exit 142) in the second canary would have timed it out.
        wall_limit = math.ceil(canary.config.timeout_multiplier() * job.timeout) + 60
        if self.deadline is not None:
            remaining = math.floor(self.deadline - time.time())
            if remaining <= 0:
                raise TestCancelled("Flux allocation expired")
            wall_limit = min(wall_limit, remaining)
        if nodes == 1:
            args = ["flux", "run", "--nodes=1", "--ntasks=1", f"--cores-per-task={job.cpus}"]
            if job.gpus:
                args.append(f"--gpus-per-task={job.gpus}")
        else:
            # flux run would run the command on every node; an instance of the nodes runs
            # it once, at about 3 s a job against 0.4 s.
            args = ["flux", "alloc", f"--nodes={nodes}", f"--nslots={nodes}"]
            args.append(f"--cores-per-slot={math.ceil(job.cpus / nodes)}")
            if job.gpus:
                args.append(f"--gpus-per-slot={math.ceil(job.gpus / nodes)}")
        args.append(f"--time-limit={wall_limit}s")
        args.extend(canary.config.getoption("flux_submit_args") or [])
        return [*args, "--", *super().command(job)]

    def stop(self, mp: "MeasuredProcess") -> None:
        # The flux run client cancels its job when it gets SIGTERM, but only if its
        # connection to the allocation lives: over an ssh:// URI that is a child in its
        # process group, so signalling the group first leaves the job running.
        if mp.popen is not None:
            try:
                mp.popen.terminate()
                mp.popen.wait(timeout=procutil.kill_grace_period())
            except (OSError, subprocess.TimeoutExpired):
                pass
        mp.kill_tree()


def allocation_queue_timeout() -> float:
    return canary.config.get_timeout("queue") or 1200.0


def allocation_time_limit() -> float:
    """The time limit of the allocation in seconds; 0 and ``inf`` are no limit."""
    if t := canary.config.get_timeout("allocation"):
        return float(t)
    if alloc_args := canary.config.getoption("flux_alloc_args"):
        p = argparse.ArgumentParser()
        p.add_argument("--time-limit", "-t", dest="qtime")
        a, _ = p.parse_known_args(alloc_args)
        if a.qtime:
            try:
                return time_in_seconds(float(a.qtime) * 60.0)
            except ValueError:
                return time_in_seconds(a.qtime)
    if (t := canary.config.get_timeout("session")) and t > 0:  # -1, the default, is no limit
        return float(t)
    return 3600.0


def allocation_node_count(jobs: list["canary.Job"]) -> int:
    node_count = canary.config.resource_manager.count("nodes")
    for job in jobs:
        job_node_count = len(job.required_resources())
        if job_node_count > node_count:
            raise ValueError(f"{job=} requires more nodes than exist in this flux resource pool")
    return node_count


def _flux_resources_per_node(backend: Any) -> dict[str, int]:
    """
    Best-effort per-node resource discovery from hpc_connect.
    """
    rtypes: set[str] = {"cpus", "gpus"}
    try:
        rtypes.update(_canonical_resource_type(rtype) for rtype in backend.resource_types())
    except Exception:
        logger.debug("Flux backend did not report resource_types()", exc_info=True)
    resources: dict[str, int] = {}
    for rtype in sorted(rtypes):
        count = _backend_count_per_node(backend, rtype)
        if rtype == "cpus" and count <= 0:
            count = 1
        if count > 0:
            resources[rtype] = count
    resources.setdefault("cpus", 1)
    resources.setdefault("gpus", 0)
    return resources


def _backend_count_per_node(backend: Any, rtype: str) -> int:
    candidates = [rtype]

    singular = _singular_resource_type(rtype)
    plural = _canonical_resource_type(rtype)

    for candidate in (singular, plural):
        if candidate not in candidates:
            candidates.append(candidate)

    for candidate in candidates:
        count = 0
        try:
            count = int(backend.count_per_node(candidate))
        except Exception as e:
            logger.debug("Flux backend count_per_node(%r) failed: %s", candidate, e)

        if count > 0:
            return count

    return 0


def _canonical_resource_type(rtype: str) -> str:
    return rtype if rtype.endswith("s") else f"{rtype}s"


def _singular_resource_type(rtype: str) -> str:
    return rtype[:-1] if rtype.endswith("s") else rtype


def _resource_specs(count: int, *, rtype: str) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for i in range(count):
        spec: dict[str, Any] = {"id": str(i), "slots": 1}
        if rtype == "gpus":
            spec["properties"] = {"vendor": "UNKNOWN"}
        specs.append(spec)
    return specs


def minutes(seconds: float) -> float:
    return math.ceil(float(seconds) / 60.0)
