# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""canary_hpc's application layer: what ``canary hpc run`` and ``/canary/hpc/run`` both call.

:class:`HPCRunOptions` is ``canary run``'s options plus the batching options
(:class:`HPCOptions`).  :func:`run` registers the conductor, which turns the selected jobs
into batches and runs them through the scheduler, then runs the session as ``canary run``
does (:func:`_canary.app.run.run`).
"""

import dataclasses
import os
from dataclasses import dataclass
from typing import Any

import canary
from _canary.app.options import field
from _canary.app.options import install
from _canary.app.run import RunOptions
from _canary.app.run import run as run_session
from _canary.util import cpu_count

from .argparsing import CanaryHPCBatchSpec
from .argparsing import CanaryHPCSchedulerArgs
from .argparsing import _allow_hyperthreading_default
from .conductor import CanaryHPCConductor

logger = canary.get_logger(__name__)

#: The live console's columns for a session of batches.
LIVE_COLUMNS = "Job,ID,Status,Queued,Running,Elapsed,Rank"


@dataclass
class HPCOptions:
    """How to batch the selected jobs and submit them to an HPC scheduler.

    The field names are the dests ``config.getoption`` answers to in canary_hpc.
    """

    hpc_backend: str | None = field(
        default_factory=lambda: os.getenv("CANARY_HPC_BACKEND"),
        flags=("--backend", "--scheduler"),
        metavar="BACKEND",
        help="Submit batches to this HPC scheduler [alias: -b backend=BACKEND] "
        "[default: $CANARY_HPC_BACKEND]",
    )
    hpc_submit_args: list[str] = field(
        default_factory=CanaryHPCSchedulerArgs.defaults,
        flags=("--submit-arg", "--scheduler-args"),
        metavar="ARGS",
        parse=CanaryHPCSchedulerArgs.parse,
        help="Comma separated list of options to pass directly "
        "to the scheduler [alias: -b options=ARGS]",
    )
    hpc_batchspec: dict[str, Any] = field(
        default_factory=CanaryHPCBatchSpec.defaults,
        flags=("--batch-spec",),
        metavar="SPEC",
        parse=CanaryHPCBatchSpec.parse,
        help="Comma separated list of options to partition jobs into batches. "
        "See canary batch help --spec for help on batch specification syntax "
        "[alias: -b spec=SPEC]",
    )
    hpc_batch_workers: int | None = field(
        default=None,
        flags=("--batch-workers",),
        metavar="WORKERS",
        help="Run jobs in batches using WORKERS workers [alias: -b workers=WORKERS]",
    )
    hpc_allow_hyperthreading: bool = field(
        default_factory=_allow_hyperthreading_default,
        flags=("--allow-hyperthreading",),
        help="Count hardware threads as schedulable CPUs on the HPC backend "
        "[alias: -b allow_hyperthreading]",
    )
    hpc_batch_exact_estimate: bool = field(
        default=False,
        flags=("--batch-exact-estimate",),
        help="After forming batches with cheap schedule estimates, run an exact "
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
    backend = options.hpc_backend
    if backend is None:
        raise ValueError("canary hpc run requires --backend")
    CanaryHPCBatchSpec.validate_and_set_defaults(options.hpc_batchspec)
    if (n := options.hpc_batch_workers) is not None and n > cpu_count():
        logger.warning(f"--batch-workers={n} > cpu_count={cpu_count()}")
    style = {"live_columns": LIVE_COLUMNS, **options.console_style}
    options = dataclasses.replace(options, console_style=style)
    install(options)
    logger.trace(
        f"hpc run: backend={backend} batchspec={options.hpc_batchspec} "
        f"batch_workers={options.hpc_batch_workers}"
    )
    forward_exec_prefix()
    conductor = CanaryHPCConductor(backend=backend)
    conductor.register(canary.config.pluginmanager)
    return run_session(options)


def forward_exec_prefix() -> None:
    """Hand ``--exec-prefix`` to the batches: their jobs execute there, not here."""
    exec_prefix = canary.config.getoption("exec_prefix")
    setattr(canary.config.options, "hpc_exec_prefix", exec_prefix)
    setattr(canary.config.options, "exec_prefix", None)
