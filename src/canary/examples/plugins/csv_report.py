# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
from pathlib import Path

import canary

logger = canary.get_logger(__name__)


def write_csv(jobs, output: Path) -> None:
    with open(output, "w") as fh:
        fh.write("name,status,duration\n")
        for job in jobs:
            fh.write(f"{job.name},{job.status.outcome.name},{job.timekeeper.total():.2f}\n")


@canary.hookimpl
def canary_addcommand(parser: canary.Parser) -> None:
    parser.add_command(Csv())


class Csv(canary.CanarySubcommand):
    name = "csv"
    description = "Write a CSV report of the latest result of every job"
    group = "reporting"

    def setup_parser(self, parser: canary.Parser) -> None:
        parser.add_argument("-o", "--output", default="canary.csv", help="file to write")

    def execute(self, args: argparse.Namespace) -> int:
        write_csv(canary.Workspace.load().load_jobs(), Path(args.output).absolute())
        return 0


@canary.hookimpl
def canary_addoption(parser: canary.Parser) -> None:
    parser.add_argument(
        "--csv",
        action="store_true",
        default=False,
        command="run",
        group="reports",
        help="Write a CSV report of this session's jobs to ./canary.csv",
    )


@canary.hookimpl
def canary_session_finish(session: canary.Session) -> None:
    if not canary.config.getoption("csv"):
        return
    try:
        write_csv(session.jobs, Path(canary.config.invocation_dir, "canary.csv"))
    except Exception:
        logger.exception("Failed to write the CSV report")
