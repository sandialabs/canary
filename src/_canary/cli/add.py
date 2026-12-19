# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements the ``canary add`` subcommand: add the tests under paths to the workspace."""

import argparse
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from .base import CanarySubcommand

if TYPE_CHECKING:
    from .argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Add())


class Add(CanarySubcommand):
    """Scan paths for test generators and store the tests the filters keep in the workspace.

    The workspace is created in the current directory if there is none.  A bare
    ``canary run`` then runs the tests added.
    """

    name = "add"
    group = "discovery"
    description = "Find tests and add the ones that match to the workspace"
    epilog = """\
examples:
  canary add -k fast tests            add the tests under tests/ with keyword fast
  canary run                          run the workspace's tests that have not passed
  canary add --tag fast -k fast tests also save them as the selection 'fast'
  canary run fast                     run them
"""

    def setup_parser(self, parser: "Parser") -> None:
        from ..app.add import AddOptions
        from ..app.options import description
        from .options import tag_name
        from .select import GROUP
        from .select import add_selection_arguments

        add_generation_arguments(parser)
        add_selection_arguments(parser)
        parser.get_group(GROUP).add_argument(
            "--tag", dest="tag", type=tag_name, help=description(AddOptions, "tag")
        )
        parser.add_argument(
            "pathspec",
            nargs="*",
            metavar="pathspec",
            help="Filesystem paths to scan, using the same pathspec syntax as canary run",
        )

    def execute(self, args: "argparse.Namespace") -> int:
        from .. import app
        from .options import from_namespace

        app.add(from_namespace(app.AddOptions, args))
        return 0


def add_generation_arguments(parser: "Parser") -> None:
    """Add the arguments of :class:`~_canary.app.add.AddOptions`' fields."""
    from ..app.add import AddOptions
    from ..app.options import description

    parser.add_argument(
        "-f", dest="paths_file", metavar="file", help=description(AddOptions, "paths_file")
    )
    parser.get_group("test spec generation").add_argument(
        "-o",
        dest="on_options",
        action="append",
        metavar="option",
        help=description(AddOptions, "on_options"),
    )
    parser.add_argument(
        "-P",
        "--parsing-policy",
        dest="parsing_policy",
        choices=("pedantic", "permissive"),
        default=None,
        help=description(AddOptions, "parsing_policy"),
    )
