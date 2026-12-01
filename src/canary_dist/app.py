# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""canary_dist's application layer: what ``canary dist run`` calls.

:class:`DistRunOptions` is ``canary run``'s options plus the distributed pool's
(:class:`DistOptions`).  :func:`run` registers the conductor, which batches the selected
jobs and runs the batches on the pool's machines, then runs the session as ``canary run``
does (:func:`_canary.app.run.run`).
"""

import os
from dataclasses import dataclass
from typing import Any

import canary
from _canary.app.options import field
from _canary.app.options import install
from _canary.app.run import RunOptions
from _canary.app.run import run as run_session

from .conductor import DistributedPoolConductor
from .conductor import export_splitter

logger = canary.get_logger(__name__)


def parse_tags(value: str) -> list[str]:
    return [tag.strip() for tag in value.split(",") if tag.strip()]


@dataclass
class DistServerOptions:
    """Where the distributed pool's server is.

    The field names are the dests ``config.getoption`` answers to in canary_dist.
    """

    dist_server_url: str | None = field(
        default_factory=lambda: os.getenv("CANARY_DIST_SERVER_URL"),
        flags=("--server-url",),
        metavar="URL",
        help="Distributed pool server location (URL). "
        "Defaults to CANARY_DIST_SERVER_URL environment variable, if defined.",
    )

    def server_url(self) -> str:
        if self.dist_server_url is None:
            raise ValueError(
                "canary dist: missing required argument --server-url or CANARY_DIST_SERVER_URL"
            )
        return self.dist_server_url


@dataclass
class DistOptions(DistServerOptions):
    """How to batch the selected jobs and run them on the pool's machines."""

    dist_tags: list[str] = field(
        default_factory=list,
        flags=("--tags",),
        metavar="TAGS",
        parse=parse_tags,
        help="Only run on machines matching all tags (comma separated list of tags)",
    )
    dist_batch_width: int = field(
        default=8,
        flags=("--batch-width",),
        metavar="N",
        help="Width of job batches (in CPUs) [default: 8]",
    )
    dist_batch_count: int | None = field(
        default=None,
        flags=("--batch-count",),
        metavar="N",
        help="Number of job batches [default: auto]",
    )
    dist_batch_duration: float | None = field(
        default=None,
        flags=("--batch-duration",),
        metavar="T",
        parse=canary.time.time_in_seconds,
        help="Approximate test batch duration in seconds [default: 10m]",
    )
    dist_batch_exact_estimate: bool = field(
        default=False,
        flags=("--batch-exact-estimate",),
        help="After forming distributed batches with cheap schedule estimates, "
        "run an exact scalar scheduler simulation once per final batch to "
        "refine the stored runtime estimate.  This is slower for very large suites.",
    )
    dist_export: dict[str, Any] = field(
        default_factory=dict,
        flags=("-E", "--export"),
        metavar="<variables>|ALL",
        parse=export_splitter,
        help="Identify which environment variables from the submission environment are "
        "propagated to the remote host.  By default, no variables are propagated.\n\n"
        "--export=ALL: All environment variables will be propagated.\n\n"
        "--export=<variables>: Comma separated list of variables to propagate. "
        "Environment variable names may be specified to propagate the current value "
        "(e.g. '--export=SPAM') or specific values may be exported "
        "(e.g. '--export=SPAM=eggs').  If the variable LOADEDMODULES is exported, the "
        "the modules will be explicitly loaded on the remote host.",
    )

    def __post_init__(self) -> None:
        count, duration = self.dist_batch_count, self.dist_batch_duration
        if count is not None and duration is not None:
            raise ValueError(
                "canary dist: --batch-count and --batch-duration are mutually exclusive"
            )
        if count is not None and int(count) <= 0:
            raise ValueError("canary dist: --batch-count must be > 0")
        if duration is not None and float(duration) <= 0:
            raise ValueError("canary dist: --batch-duration must be > 0")


@dataclass
class DistRunOptions(DistOptions, RunOptions):
    """``canary run``'s options, batched and run across the distributed pool."""


def run(options: DistRunOptions) -> int:
    """Batch the selected jobs and run them across the pool; return the session's exit code."""
    server_url = options.server_url()
    install(options)
    logger.trace(f"dist run: server {server_url}")
    conductor = DistributedPoolConductor(server_url=server_url)
    conductor.register(canary.config.pluginmanager)
    return run_session(options)
