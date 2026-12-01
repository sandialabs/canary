# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements the ``canary collect`` subcommand for finding and generating test cases."""

import argparse
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..config.argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Collect())


class Collect(CanarySubcommand):
    """Scan paths for test generators, expand parametrized test cases, and store them in the workspace."""

    name = "collect"
    group = "discovery"
    description = "Find and generate test cases"

    def setup_parser(self, parser: "Parser") -> None:
        from .. import app
        from ..app.options import add_arguments

        add_arguments(parser, app.CollectOptions)
        parser.add_argument(
            "pathspec",
            nargs="*",
            metavar="pathspec",
            help="Filesystem paths to collect, using the same pathspec syntax as canary run",
        )

    def execute(self, args: "argparse.Namespace") -> int:
        from .. import app
        from ..app.options import from_namespace

        app.collect(from_namespace(app.CollectOptions, args))
        return 0
