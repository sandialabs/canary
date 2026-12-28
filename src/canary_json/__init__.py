# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""JSON reports: ``canary json`` and ``canary run --json``."""

import argparse
from pathlib import Path

import canary

from .writer import JsonReporter
from .writer import JsonReportRequest

logger = canary.get_logger(__name__)


@canary.hookimpl
def canary_addoption(parser: canary.Parser) -> None:
    parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        group="reports",
        command="run",
        help=f"Write a JSON report of this session's jobs to ./{JsonReporter.default_output}",
    )


@canary.hookimpl
def canary_session_finish(session: canary.Session) -> None:
    if not canary.config.getoption("json"):
        return
    output = JsonReporter.default_output
    try:
        path = Path(canary.config.invocation_dir, output)
        write(session.jobs, path)
    except Exception:
        logger.exception("Failed to write the JSON report to %s", output)


def write(jobs: list[canary.Job], output: Path) -> None:
    notes = mentions = None
    ids = [job.id for job in jobs]
    try:
        workspace = canary.Workspace.load()
        notes = workspace.job_notes(ids)
        mentions = workspace.job_mentions(ids)
    except Exception as e:
        logger.warning(f"The report leaves out the jobs' notes: {e}")
    request = JsonReportRequest(jobs=jobs, output=output, notes=notes, mentions=mentions)
    JsonReporter().write(request)


@canary.hookimpl
def canary_addcommand(parser: canary.Parser) -> None:
    parser.add_command(Json())


class Json(canary.CanarySubcommand):
    name = "json"
    group = "reporting"
    description = "Write a JSON report of the latest result of every job in the workspace"

    def setup_parser(self, parser: canary.Parser) -> None:
        parser.add_argument(
            "-o",
            "--output",
            default=JsonReporter.default_output,
            help="Output file [default: %(default)s]",
        )

    def execute(self, args: argparse.Namespace) -> int:
        write(canary.Workspace.load().load_jobs(), Path(args.output).absolute())
        return 0
