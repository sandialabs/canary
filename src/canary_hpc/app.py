# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""canary_hpc's application layer: what ``canary hpc run`` and ``/canary/hpc/run`` both call.

:class:`HPCRunOptions` is ``canary run``'s options plus the batching options
(:class:`HPCOptions`).  :func:`run` registers the conductor, which turns the selected jobs
into batches and runs them through the scheduler, then runs the session as ``canary run``
does (:func:`_canary.app.run.run`).
"""

import os
from dataclasses import dataclass
from typing import Any

import canary
from _canary.app.options import field
from _canary.app.options import install
from _canary.app.run import Preview
from _canary.app.run import RunOptions
from _canary.app.run import preview as run_preview
from _canary.app.run import run as run_session
from _canary.stop import UsageError
from _canary.util import cpu_count

from .argparsing import CanaryHPCBatchSpec
from .argparsing import CanaryHPCSchedulerArgs
from .argparsing import _allow_hyperthreading_default
from .conductor import CanaryHPCConductor

logger = canary.get_logger(__name__)

#: The live console's columns for a session of batches.
LIVE_COLUMNS = "Job,ID,Status,Queued,Running,Elapsed,Rank"

#: How many batches are submitted and waited on at once unless ``--workers`` says.
SUBMIT_WORKERS = 10


@dataclass
class HPCOptions:
    """How to batch the selected jobs and submit them to an HPC scheduler.

    The field names are the dests ``config.getoption`` answers to in canary_hpc.
    """

    hpc_backend: str | None = field(
        default_factory=lambda: os.getenv("CANARY_HPC_BACKEND"),
        description="Submit batches to this HPC scheduler [default: $CANARY_HPC_BACKEND]",
    )
    hpc_submit_args: list[str] = field(
        default_factory=CanaryHPCSchedulerArgs.defaults,
        description="Comma separated list of options to pass directly to the scheduler",
    )
    hpc_batchspec: dict[str, Any] = field(
        default_factory=CanaryHPCBatchSpec.defaults,
        description="Comma separated list of options to partition jobs into batches. "
        "See canary hpc help --spec for help on batch specification syntax",
    )
    hpc_batch_name: str | None = field(
        default=None,
        description="Template for the batch's name in the scheduler, expanded with batch fields "
        "such as {batch_short_id} [default: canary.{batch_short_id}]",
    )
    hpc_batch_workers: int | None = field(
        default=None, description="Run jobs in batches using WORKERS workers"
    )
    hpc_allow_hyperthreading: bool = field(
        default_factory=_allow_hyperthreading_default,
        description="Count hardware threads as schedulable CPUs on the HPC backend",
    )
    hpc_batch_exact_estimate: bool = field(
        default=False,
        description="After forming batches with cheap schedule estimates, run an exact "
        "scalar scheduler simulation once per final batch to refine the "
        "stored runtime estimate.  This is slower for very large suites.",
    )


@dataclass
class HPCRunOptions(HPCOptions, RunOptions):
    """``canary run``'s options, batched and submitted to an HPC scheduler."""


def run(options: HPCRunOptions) -> int:
    """Batch the selected jobs and run them through the scheduler ``options.hpc_backend``.

    Returns the session's exit code.
    """
    setup(options)
    return run_session(options, command="hpc")


def preview(options: HPCRunOptions) -> "Preview":
    """What :func:`run` would run (``dry_run``), selected against the backend's pool."""
    setup(options)
    return run_preview(options)


def setup(options: HPCRunOptions) -> None:
    """Check *options* and install the backend's pool and conductor, as a run needs."""
    backend = options.hpc_backend
    if backend is None:
        raise UsageError("canary hpc run requires --backend")
    try:
        CanaryHPCBatchSpec.validate_and_set_defaults(options.hpc_batchspec)
    except ValueError as e:
        raise UsageError(f"batch spec: {e}") from None
    if (n := options.hpc_batch_workers) is not None and n > cpu_count():
        logger.warning(f"--batch-workers={n} > cpu_count={cpu_count()}")
    if not canary.config.get("console_style:live_columns"):
        canary.config.set("console_style:live_columns", LIVE_COLUMNS)
    install(options)
    logger.trace(
        f"hpc run: backend={backend} batchspec={options.hpc_batchspec} "
        f"batch_workers={options.hpc_batch_workers}"
    )
    # The jobs run in the batches, which get the setting back in their configuration.
    canary.config.set("hpc:exec_prefix", canary.config.pop("exec_prefix", None))
    if options.workers is None:
        options.workers = SUBMIT_WORKERS
    conductor = CanaryHPCConductor(backend=backend)
    conductor.register(canary.config.pluginmanager)
