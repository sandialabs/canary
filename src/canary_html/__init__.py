# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""HTML reports: ``canary html`` and ``canary run --html``."""

import argparse
import os
from pathlib import Path

import canary

from .writer import HTMLReporter
from .writer import HTMLReportRequest
from .writer import job_mentions
from .writer import job_notes
from .writer import serve_html_report

logger = canary.get_logger(__name__)

DEFAULT_OUTPUT_DIR = "HTML"


@canary.hookimpl
def canary_addoption(parser: canary.Parser) -> None:
    parser.add_argument(
        "--html",
        action="store_true",
        default=False,
        group="reports",
        command="run",
        help=f"Write or update an HTML report of this session's jobs in ./{DEFAULT_OUTPUT_DIR}",
    )


@canary.hookimpl
def canary_session_finish(session: canary.Session) -> None:
    if not canary.config.getoption("html"):
        return
    output = DEFAULT_OUTPUT_DIR
    try:
        write(session.jobs, Path(canary.config.invocation_dir, output))
    except Exception:
        logger.exception("Failed to write the HTML report to %s", output)


def write(jobs: list[canary.Job], output_dir: Path) -> None:
    request = HTMLReportRequest(
        jobs=jobs, output_dir=output_dir, notes=job_notes(jobs), mentions=job_mentions(jobs)
    )
    entrypoint = HTMLReporter().write(request)
    rel = os.path.relpath(entrypoint, canary.config.invocation_dir)
    logger.info(f"HTML report written to {rel}")


@canary.hookimpl
def canary_addcommand(parser: canary.Parser) -> None:
    parser.add_command(Html())


class Html(canary.CanarySubcommand):
    name = "html"
    group = "reporting"
    description = (
        "Write or update an HTML report of the latest result of every job in the workspace"
    )

    def setup_parser(self, parser: canary.Parser) -> None:
        parser.add_argument(
            "-o",
            "--output-dir",
            default=DEFAULT_OUTPUT_DIR,
            help="Output directory [default: %(default)s]",
        )
        parser.add_argument(
            "--serve",
            action="store_true",
            default=False,
            help=(
                "Serve the HTML report in the output directory from a local HTTP server "
                "instead of writing it. Prints the localhost URL and blocks until "
                "interrupted. Useful for remote development workflows where tools such as "
                "VS Code can forward the printed port."
            ),
        )

    def execute(self, args: argparse.Namespace) -> int:
        output_dir = Path(args.output_dir).absolute()
        if not args.serve:
            write(canary.Workspace.load().load_jobs(), output_dir)
            return 0
        index = output_dir / "index.html"
        if not index.is_file():
            raise ValueError(
                f"No HTML report found to serve at {index}. Write one first with "
                "'canary html' or 'canary run --html'."
            )
        serve_html_report(index)
        return 0
