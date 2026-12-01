# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements ``canary select``: create, rename or delete a tagged selection of tests."""

import argparse
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..util import logging
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..config.argparsing import Parser

logger = logging.get_logger(__name__)


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Select())


class Select(CanarySubcommand):
    name = "select"
    group = "discovery"
    description = "Create tagged selection of tests"

    def setup_parser(self, parser: "Parser") -> None:
        from ..app.options import add_arguments
        from ..app.selection import GROUP
        from ..app.selection import SelectOptions

        add_arguments(parser, SelectOptions)
        group = parser.get_group(GROUP)
        group.add_argument(
            "-d", "--delete", dest="delete_tag", action="store_true", help="Delete tag"
        )
        group.add_argument(
            "-m", "--move", dest="move_tag", metavar="oldtag", help="Move/rename oldtag to tag"
        )
        parser.add_argument("tag", help="Name this selection 'tag'")
        parser.add_argument(
            "pathspec",
            nargs="*",
            help="Collect the tests under these filesystem paths (pathspec syntax, as for "
            "canary run) and select from them [default: the workspace's collected tests]",
        )

    def execute(self, args: "argparse.Namespace") -> int:
        from .. import app
        from ..app.options import from_namespace

        if args.delete_tag:
            app.delete_selection(args.tag)
        elif args.move_tag:
            app.rename_selection(args.move_tag, args.tag)
        else:
            app.select(from_namespace(app.SelectOptions, args))
            logger.info(f"To run this selection execute '[bold]canary run {args.tag}[/]'")
        return 0
