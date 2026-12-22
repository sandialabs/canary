# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""JUnit XML reports: ``canary junit`` and ``canary run --junit``."""

import argparse
from pathlib import Path

import canary

logger = canary.get_logger(__name__)

#: Defined here, not in ``writer`` (which imports ``xml.dom``), so loading the plugin is cheap.
DEFAULT_OUTPUT = "junit.xml"


@canary.hookimpl
def canary_addoption(parser: canary.Parser) -> None:
    parser.add_argument(
        "--junit",
        action="store_true",
        default=False,
        group="reports",
        command="run",
        help=f"Write a JUnit report of this session's jobs to ./{DEFAULT_OUTPUT}",
    )


@canary.hookimpl
def canary_session_finish(session: canary.Session) -> None:
    if not canary.config.getoption("junit"):
        return
    from .writer import JunitReporter
    from .writer import JunitReportRequest

    output = DEFAULT_OUTPUT
    try:
        path = Path(canary.config.invocation_dir, output)
        JunitReporter().write(JunitReportRequest(jobs=session.jobs, output=path))
    except Exception:
        logger.exception("Failed to write the JUnit report to %s", output)


@canary.hookimpl
def canary_addcommand(parser: canary.Parser) -> None:
    parser.add_command(Junit())


class Junit(canary.CanarySubcommand):
    name = "junit"
    group = "reporting"
    description = "Write a JUnit report of the latest result of every job in the workspace"

    def setup_parser(self, parser: canary.Parser) -> None:
        parser.add_argument(
            "-o", "--output", default=DEFAULT_OUTPUT, help="Output file [default: %(default)s]"
        )

    def execute(self, args: argparse.Namespace) -> int:
        from .writer import JunitReporter
        from .writer import JunitReportRequest

        jobs = canary.Workspace.load().load_jobs()
        JunitReporter().write(JunitReportRequest(jobs=jobs, output=Path(args.output).absolute()))
        return 0
