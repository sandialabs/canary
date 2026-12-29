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

  canary location JOB               the job's working directory (--workdir, the default)
  canary location JOB --log         its log file
  canary location JOB --input       its test file, where it is now
  canary location JOB --source      the directory holding its test file
  canary location JOB@SESSION       its working directory in that session's run
  canary location LATEST            the latest session's directory
"""

    def setup_parser(self, parser: "Parser") -> None:
        from .options import add_removed_option
        from .scope import add_object_argument

        add_object_argument(parser, "Locate the jobs' files, or the session's directory")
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
        for flag, replacement in (
            ("-i", "--input"),
            ("-l", "--log"),
            ("-s", "--source"),
            ("-x", "--workdir"),
        ):
            add_removed_option(parser, flag, replacement=f"canary location JOB {replacement}")

    def execute(self, args: argparse.Namespace) -> int:
        from ..app.paths import locate
        from ..app.paths import locate_session
        from ..app.scope import SessionScope
        from .scope import scope_from_objects

        scope = scope_from_objects(args.objects, "location")
        selector = getattr(args, "selector", None)
        if scope is None:
            logger.error("canary location: name a job or a session")
            return USAGE_ERROR
        if isinstance(scope, SessionScope):
            if selector is not None:
                logger.error(
                    f"canary location SESSION --{selector}: not applicable; "
                    f"--{selector} locates a job's file (canary location JOB --{selector})"
                )
                return USAGE_ERROR
            try:
                items = [locate_session(scope.session)]
            except (ValueError, FileNotFoundError) as exc:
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
