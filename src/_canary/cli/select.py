# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements ``canary select``: create, rename or delete a tagged selection of tests."""

import argparse
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..util import logging
from ..util.string import tag_name
from .base import CanarySubcommand
from .collect import add_collect_arguments

if TYPE_CHECKING:
    from .argparsing import Parser

logger = logging.get_logger(__name__)


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Select())


class Select(CanarySubcommand):
    """Deprecated: ``canary collect`` adds tests to the workspace, ``canary tag`` tags them."""

    name = "select"
    group = "discovery"
    add_help = False  # deprecated: not listed in canary --help
    description = "Create tagged selection of tests (deprecated: use canary collect and canary tag)"

    def setup_parser(self, parser: "Parser") -> None:
        from ..app.options import description
        from ..app.selection import SelectOptions

        add_collect_arguments(parser)
        add_selection_arguments(parser)
        group = parser.get_group(GROUP)
        group.add_argument(
            "--from",
            dest="from_tag",
            metavar="tag",
            type=tag_name,
            help=description(SelectOptions, "from_tag"),
        )
        group.add_argument(
            "-r",
            "--from-root",
            dest="from_root",
            action="append",
            metavar="root",
            help=description(SelectOptions, "from_root"),
        )
        group.add_argument(
            "-d", "--delete", dest="delete_tag", action="store_true", help="Delete tag"
        )
        group.add_argument(
            "-m",
            "--move",
            dest="move_tag",
            metavar="oldtag",
            type=tag_name,
            help="Move/rename oldtag to tag",
        )
        parser.add_argument("tag", type=tag_name, help="Name this selection 'tag' (or '^tag')")
        parser.add_argument(
            "pathspec",
            nargs="*",
            help="Collect the tests under these filesystem paths (pathspec syntax, as for "
            "canary run) and select from them [default: the workspace's collected tests]",
        )

    def execute(self, args: "argparse.Namespace") -> int:
        from .. import app
        from .options import from_namespace

        logger.warning(
            "canary select is deprecated: 'canary collect [filters] PATH ...' adds tests to the "
            "workspace and 'canary tag [filters] TAG' tags the workspace's tests"
        )
        if args.delete_tag:
            app.delete_selection(args.tag)
        elif args.move_tag:
            app.rename_selection(args.move_tag, args.tag)
        else:
            app.select(from_namespace(app.SelectOptions, args))
            logger.info(f"To run this selection execute '[bold]canary run ^{args.tag}[/]'")
        return 0


GROUP = "test spec selection"


def add_selection_arguments(parser: "Parser") -> None:
    """Add the arguments of :class:`~_canary.app.selection.SelectionFilters`' fields."""
    from ..app.collect import SelectionFilters
    from ..app.options import description

    group = parser.get_group(GROUP)
    group.add_argument(
        "-k",
        dest="keywords",
        action="append",
        metavar="expression",
        help=description(SelectionFilters, "keywords"),
    )
    group.add_argument(
        "--owner",
        dest="owners",
        action="append",
        metavar="owner",
        help=description(SelectionFilters, "owners"),
    )
    group.add_argument(
        "-p",
        dest="parameter",
        metavar="expression",
        help=description(SelectionFilters, "parameter"),
    )
    group.add_argument(
        "--regex", dest="regex", metavar="regex", help=description(SelectionFilters, "regex")
    )
