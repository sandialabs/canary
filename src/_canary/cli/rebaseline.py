# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from .base import CanarySubcommand

if TYPE_CHECKING:
    from .argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Rebaseline())


class Rebaseline(CanarySubcommand):
    name = "rebaseline"
    group = "results"
    description = "Update baseline files from existing test results"

    def setup_parser(self, parser: "Parser") -> None:
        from .. import app
        from ..app.options import description
        from ..core.when import check_keyword_expression
        from .options import argument_type

        parser.add_argument(
            "-k",
            dest="keywords",
            type=argument_type(check_keyword_expression),
            action="append",
            metavar="expression",
            help=description(app.RebaselineOptions, "keywords"),
        )
        parser.add_argument(
            "targets",
            nargs="*",
            default=["."],
            metavar="DIR_OR_JOBID",
            help="One or more results directories or job ids/names. "
            "Directories select the jobs whose results lie at or below them. "
            "Jobs selected by more than one target are rebaselined once. "
            "[default: current directory]",
        )

    def execute(self, args: argparse.Namespace) -> int:
        from .. import app
        from ..core.job import BaselineError
        from ..stop import StopExecution
        from .options import from_namespace

        try:
            app.rebaseline(from_namespace(app.RebaselineOptions, args))
        except BaselineError as exc:
            raise StopExecution(str(exc), 1) from None
        return 0
