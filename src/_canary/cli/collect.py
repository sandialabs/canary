# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements the ``canary collect`` subcommand for finding and generating test cases."""

import argparse
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from .base import CanarySubcommand

if TYPE_CHECKING:
    from .argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Collect())


class Collect(CanarySubcommand):
    """Scan paths for test generators, expand parametrized test cases, and store them in the workspace."""

    name = "collect"
    group = "discovery"
    description = "Find and generate test cases"

    def setup_parser(self, parser: "Parser") -> None:
        add_collect_arguments(parser)
        parser.add_argument(
            "pathspec",
            nargs="*",
            metavar="pathspec",
            help="Filesystem paths to collect, using the same pathspec syntax as canary run",
        )

    def execute(self, args: "argparse.Namespace") -> int:
        from .. import app
        from .options import from_namespace

        app.collect(from_namespace(app.CollectOptions, args))
        return 0


def add_collect_arguments(parser: "Parser") -> None:
    """Add the arguments of :class:`~_canary.app.collect.CollectOptions`' fields."""
    from ..app.collect import CollectOptions
    from ..app.options import description

    parser.add_argument(
        "-f", dest="paths_file", metavar="file", help=description(CollectOptions, "paths_file")
    )
    parser.get_group("test spec generation").add_argument(
        "-o",
        dest="on_options",
        action="append",
        metavar="option",
        help=description(CollectOptions, "on_options"),
    )
    parser.add_argument(
        "-P",
        "--parsing-policy",
        dest="parsing_policy",
        choices=("pedantic", "permissive"),
        default=None,
        help=description(CollectOptions, "parsing_policy"),
    )
