# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements ``canary tag``: name, list, rename and delete tagged sets of workspace tests."""

import argparse
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..util import logging
from .base import CanarySubcommand
from .select import GROUP
from .select import add_selection_arguments

if TYPE_CHECKING:
    from .argparsing import Parser

logger = logging.get_logger(__name__)


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Tag())


class Tag(CanarySubcommand):
    """Tag the workspace's tests that match the filters, or list the tags."""

    name = "tag"
    group = "discovery"
    description = "Tag tests in the workspace, or list the tags"
    epilog = """\
examples:
  canary tag                          list the tags and how many tests each has
  canary tag -k fast -k nightly fn    tag the tests with keywords fast and nightly 'fn'
  canary run fn                       run the tests tagged 'fn'
  canary run fn or gpu                run the tests tagged 'fn' or 'gpu'
  canary run fn and not gpu           run the tests tagged 'fn' but not 'gpu'
  canary tag -m fn fast_nightly       rename the tag 'fn' to 'fast_nightly'
  canary tag -d fast_nightly          delete the tag (its tests stay in the workspace)
  canary tag -f -k fast fn            re-tag: 'fn' becomes the tests with keyword fast

A tag is a fixed set of tests, as a git tag is a fixed commit: collecting again does not
change it.  Re-tag with -f, or delete it and tag again.

A tag name has letters, digits, '_' and '.'.  In a pathspec, a tag wins over a file or
directory of the same name: write ./name for the path.
"""

    def setup_parser(self, parser: "Parser") -> None:
        from ..app.options import description
        from ..app.selection import SelectOptions

        add_selection_arguments(parser)
        group = parser.get_group(GROUP)
        group.add_argument(
            "--from", dest="from_tag", metavar="tag", help=description(SelectOptions, "from_tag")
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
            "-d", "--delete", dest="delete_tag", action="store_true", help="Delete the tag"
        )
        group.add_argument(
            "-f",
            "--force",
            dest="force",
            action="store_true",
            help=description(SelectOptions, "force"),
        )
        group.add_argument(
            "-m", "--move", dest="move_tag", metavar="oldtag", help="Rename oldtag to tag"
        )
        parser.add_argument(
            "tag", nargs="?", help="Name the matching tests 'tag' [default: list the tags]"
        )

    def execute(self, args: "argparse.Namespace") -> int:
        from .. import app
        from .options import from_namespace

        if args.tag is None:
            if args.delete_tag or args.move_tag:
                raise ValueError("name the tag to delete, or the new name of the tag to move")
            return list_tags()
        if args.delete_tag:
            app.delete_selection(args.tag)
        elif args.move_tag:
            app.rename_selection(args.move_tag, args.tag)
        else:
            specs = app.select(from_namespace(app.SelectOptions, args))
            if not specs:
                logger.warning(f"No tests in the workspace match; '{args.tag}' was not created")
                return 1
            logger.info(f"To run these tests execute '[bold]canary run {args.tag}[/]'")
        return 0


def list_tags() -> int:
    """Print each tag and the number of tests it names."""
    from ..workspace.workspace import Workspace

    counts = Workspace.load().db.tag_counts()
    if not counts:
        logger.info("No tags (create one with 'canary tag [filters] NAME')")
        return 0
    width = max(len(tag) for tag in counts)
    for tag, count in counts.items():
        print(f"{tag:<{width}}  {count}")
    return 0
