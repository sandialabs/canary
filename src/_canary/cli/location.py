# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements ``canary location``: where a job's files are, or a session's directory."""

import argparse
import json
import sys
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..util import logging
from ..util.returncode import NOT_FOUND
from ..util.returncode import USAGE_ERROR
from .base import CanarySubcommand

if TYPE_CHECKING:
    from .argparsing import Parser

logger = logging.get_logger(__name__)


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Location())


class Location(CanarySubcommand):
    name = "location"
    group = "results"
    description = "Print where a job's files are, or a session's directory"
    epilog = """\
examples:

  canary location -j ID             the job's working directory (--workdir, the default)
  canary location -j ID --log       its log file
  canary location -j ID --input     its test file, where it is now
  canary location -j ID --source    the directory holding its test file
  canary location -j ID -s S        its working directory in session S's run
  canary location -s LATEST         the latest session's directory
"""

    def setup_parser(self, parser: "Parser") -> None:
        from .options import add_removed_option
        from .scope import add_scope_arguments

        add_scope_arguments(
            parser,
            job_help="Locate JOB's files (an ID prefix, a name, or a glob pattern); repeatable; - reads IDs from "
            "stdin, one per line",
            session_help="With -j, locate the jobs' files in SESSION's run; alone, print the "
            'directory of SESSION (a name, a unique prefix, or "LATEST")',
        )
        group = parser.add_mutually_exclusive_group()
        for flag, what in (
            ("--workdir", "the job's working directory (the default)"),
            ("--log", "the job's log file"),
            ("--input", "the job's input file"),
            ("--source", "the directory holding the job's input file"),
        ):
            group.add_argument(
                flag, dest="selector", action="store_const", const=flag[2:], help=f"Print {what}"
            )
        parser.add_argument(
            "--remap",
            choices=("auto", "none"),
            default="auto",
            help=(
                "Where --input and --source point: auto (default) applies the paths:remap "
                "rules and moves paths that moved with the workspace; none shows them as recorded"
            ),
        )
        parser.add_argument("--json", action="store_true", default=False, help="Emit JSON output")
        for flag, replacement in (("-i", "--input"), ("-l", "--log"), ("-x", "--workdir")):
            add_removed_option(parser, flag, replacement=f"canary location -j ID {replacement}")

    def execute(self, args: argparse.Namespace) -> int:
        from ..app.paths import locate
        from ..app.paths import locate_session
        from ..app.scope import SessionScope
        from .scope import scope_from_namespace

        scope = scope_from_namespace(args, command="location")
        selector = getattr(args, "selector", None)
        if scope is None:
            logger.error("canary location: name a job with -j JOB or a session with -s SESSION")
            return USAGE_ERROR
        if isinstance(scope, SessionScope):
            if selector is not None:
                logger.error(
                    f"canary location -s SESSION --{selector}: not applicable; "
                    f"--{selector} locates a job's file (canary location -j JOB --{selector})"
                )
                return USAGE_ERROR
            try:
                items = [locate_session(scope.session)]
            except ValueError as exc:
                logger.error(
                    f"{exc} (-s names a session; a job's source directory is "
                    f"canary location -j {scope.session} --source)"
                )
                return NOT_FOUND
            except FileNotFoundError as exc:
                logger.error(str(exc))
                return NOT_FOUND
        else:
            try:
                items = locate(
                    list(scope.jobs),
                    show_input=selector == "input",
                    show_source_dir=selector == "source",
                    show_log=selector == "log",
                    remap=getattr(args, "remap", "auto") != "none",
                    session=scope.session,
                )
            except ValueError as exc:
                logger.error(str(exc))
                return NOT_FOUND
        if getattr(args, "json", False):
            json.dump(items, fp=sys.stdout, indent=2)
            sys.stdout.write("\n")
            return 0
        for item in items:
            print(item["path"])
        return 0
