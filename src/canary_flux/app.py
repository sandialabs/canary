# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""canary_flux's application layer: what ``canary flux run`` and ``canary_flux.exec`` call.

:class:`FluxRunOptions` is ``canary run``'s options plus the Flux allocation's
(:class:`FluxOptions`).  :func:`run` runs the session as ``canary run`` does
(:func:`_canary.app.run.run`), each job submitted inside a Flux allocation;
:func:`exec_job` runs one of those jobs inside it.
"""

from dataclasses import dataclass

import canary
from _canary.app.exec_ import exec_job as exec_one
from _canary.app.options import field
from _canary.app.options import install
from _canary.app.run import RunOptions
from _canary.app.run import run as run_session
from _canary.core.status import Outcome

logger = canary.get_logger(__name__)


@dataclass
class FluxOptions:
    """The Flux allocation to run jobs in.

    The field names are the dests ``config.getoption`` answers to in canary_flux.
    """

    flux_nodes: int | None = field(
        default=None,
        description="Minimum number of nodes to request for the Flux allocation [default: auto]",
    )
    flux_submit_args: list[str] = field(
        default_factory=list,
        description="Additional argument passed to inner Flux/hpc_connect job submission; may be repeated",
    )
    flux_alloc_args: list[str] = field(
        default_factory=list,
        description="Additional argument passed to Flux/hpc_connect allocation request; may be repeated",
    )


@dataclass
class FluxRunOptions(FluxOptions, RunOptions):
    """``canary run``'s options, each job run inside a Flux allocation."""


def run(options: FluxRunOptions) -> int:
    """Run the selected jobs inside a Flux allocation; return the session's exit code."""
    from . import FluxConductor
    from . import allocation_queue_timeout
    from . import allocation_time_limit

    install(options)
    # The jobs run in the canary_flux.exec processes, which get the setting back in their
    # configuration.
    canary.config.set("flux:exec_prefix", canary.config.pop("exec_prefix", None))
    FluxConductor().register(canary.config.pluginmanager)
    logger.info(
        "[bold]Flux run requested[/]: nodes=%s, queue_timeout=%ss, time_limit=%ss",
        options.flux_nodes if options.flux_nodes is not None else "auto",
        allocation_queue_timeout(),
        allocation_time_limit(),
    )
    return run_session(options, command="flux")


def exec_job(spec_id: str, session: str) -> int:
    """Run the job *spec_id* of *session* inside the active Flux allocation.

    :func:`~_canary.app.exec_.exec_job` with the allocation's resources assigned to the job.  A job an
    upstream outcome blocks is recorded as BLOCKED without running (returns 0).
    """
    from . import assign_flux_resources

    job = exec_one(spec_id, session=session, prepare=assign_flux_resources)
    if job.status.outcome == Outcome.BLOCKED:
        return 0
    return int(job.status.code if job.status.code is not None else 0)
