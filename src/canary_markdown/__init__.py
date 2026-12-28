# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Markdown reports: ``canary markdown`` and ``canary run --markdown``."""

import argparse
import os
from pathlib import Path

import canary

from .writer import MarkdownReporter
from .writer import MarkdownReportRequest
from .writer import job_mentions
from .writer import job_notes

logger = canary.get_logger(__name__)

DEFAULT_OUTPUT_DIR = "MARKDOWN"


@canary.hookimpl
def canary_addoption(parser: canary.Parser) -> None:
    parser.add_argument(
        "--markdown",
        action="store_true",
        default=False,
        group="reports",
        command="run",
        help=f"Write or update a Markdown report of this session's jobs in ./{DEFAULT_OUTPUT_DIR}",
    )


@canary.hookimpl
def canary_session_finish(session: canary.Session) -> None:
    if not canary.config.getoption("markdown"):
        return
    output = DEFAULT_OUTPUT_DIR
    try:
        write(session.jobs, Path(canary.config.invocation_dir, output))
    except Exception:
        logger.exception("Failed to write the Markdown report to %s", output)


def write(jobs: list[canary.Job], output_dir: Path) -> None:
    request = MarkdownReportRequest(
        jobs=jobs, output_dir=output_dir, notes=job_notes(jobs), mentions=job_mentions(jobs)
    )
    entrypoint = MarkdownReporter().write(request)
    logger.info(
        f"Markdown report written to {os.path.relpath(entrypoint, canary.config.invocation_dir)}"
    )


@canary.hookimpl
def canary_addcommand(parser: canary.Parser) -> None:
    parser.add_command(Markdown())


class Markdown(canary.CanarySubcommand):
    name = "markdown"
    group = "reporting"
    description = (
        "Write or update a Markdown report of the latest result of every job in the workspace"
    )

    def setup_parser(self, parser: canary.Parser) -> None:
        parser.add_argument(
            "-o",
            "--output-dir",
            default=DEFAULT_OUTPUT_DIR,
            help="Output directory [default: %(default)s]",
        )

    def execute(self, args: argparse.Namespace) -> int:
        write(canary.Workspace.load().load_jobs(), Path(args.output_dir).absolute())
        return 0
