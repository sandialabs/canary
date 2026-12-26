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
    """Tag the workspace's tests in a pathspec or matching filters, or list the tags."""

    name = "tag"
    group = "discovery"
    description = "Tag tests in the workspace, or list the tags"
    epilog = """\
examples:

  canary tag                          list the tags and how many tests each has
  canary tag mesh ./mesh              tag the tests in ./mesh 'mesh'
  canary tag mesh mesh.pyt::mesh.h=1  tag the cases of family mesh with h=1
  canary tag broken FAILED            tag the tests that fail now 'broken'
  canary tag -k fast -k nightly fn    tag the tests with keywords fast and nightly 'fn'
  canary run fn                       run the tests tagged 'fn'
  canary run fn or gpu                run the tests tagged 'fn' or 'gpu'
  canary run fn and not gpu           run the tests tagged 'fn' but not 'gpu'
  canary tag -m 'Reproduces #12' fn   give the tag 'fn' a message
  canary tag --move fn fast_nightly   rename the tag 'fn' to 'fast_nightly'
  canary tag -d fast_nightly          delete the tag (its tests stay in the workspace)
  canary tag --force -k fast fn       re-tag: 'fn' becomes the tests with keyword fast

Only tests already in the workspace are tagged (canary add adds them).  A path tags the
tests in it with those they depend on; a path with none is an error.

A tag is a fixed set of tests, as a git tag is a fixed commit: adding tests again does not
change it.  Re-tag with --force, or delete it and tag again.

A tag name has letters, digits, '_' and '.'.  In a pathspec, a tag or job wins over a file
or directory of the same name: write ./name for the path.
"""

    def setup_parser(self, parser: "Parser") -> None:
        from ..app.options import description
        from ..app.selection import TagOptions

        add_selection_arguments(parser)
        group = parser.get_group(GROUP)
        group.add_argument(
            "-d", "--delete", dest="delete_tag", action="store_true", help="Delete the tag"
        )
        group.add_argument(
            "--force", dest="force", action="store_true", help=description(TagOptions, "force")
        )
        group.add_argument("--move", dest="move_tag", metavar="oldtag", help="Rename oldtag to tag")
        parser.add_argument(
            "-m", "--message", dest="message", help=description(TagOptions, "message")
        )
        parser.add_argument(
            "tag", nargs="?", help="Name the matching tests 'tag' [default: list the tags]"
        )
        parser.add_argument(
            "-f", dest="paths_file", metavar="file", help=description(TagOptions, "paths_file")
        )
        parser.add_argument(
            "pathspec", nargs="*", metavar="pathspec", help=description(TagOptions, "pathspec")
        )

    def execute(self, args: "argparse.Namespace") -> int:
        from .. import app
        from ..workspace.workspace import Workspace
        from .options import from_namespace

        if args.tag is None:
            if args.delete_tag or args.move_tag or args.paths_file or args.message:
                raise ValueError("-d, --move, -f and -m need a tag name")
            return list_tags()
        if (args.delete_tag or args.move_tag) and (
            args.pathspec or args.paths_file or args.message
        ):
            raise ValueError("-d and --move take tag names only")
        if args.delete_tag:
            app.delete_selection(args.tag)
        elif args.move_tag:
            app.rename_selection(args.move_tag, args.tag)
        else:
            existed = Workspace.load().is_tag(args.tag)
            specs = app.tag(from_namespace(app.TagOptions, args))
            if not specs:
                if existed:
                    logger.warning(
                        f"No tests in the workspace match; '{args.tag}' was left unchanged "
                        f"(remove it with 'canary tag -d {args.tag}')"
                    )
                else:
                    logger.warning(f"No tests in the workspace match; '{args.tag}' was not created")
                return 1
            logger.info(f"To run these tests execute '[bold]canary run {args.tag}[/]'")
        return 0


def list_tags() -> int:
    """Print each tag, the number of tests it names, when it was made and how, and its message."""
    from ..workspace.workspace import Workspace

    db = Workspace.load().db
    counts = db.tag_counts()
    if not counts:
        logger.info("No tags (create one with 'canary tag NAME PATH ...')")
        return 0
    ops = {op["op"]: op for op in db.get_operations()}
    rows = [("TAG", "TESTS", "CREATED", "MADE BY", "MESSAGE")]
    for tag, count in counts.items():
        meta = db.get_selection_metadata(tag)
        created = str(meta.get("created_on") or "")[:16].replace("T", " ")
        message = meta["message"]["text"].partition("\n")[0] if meta.get("message") else ""
        made = made_by(meta, ops.get(meta.get("op"))).replace("\n", " ")
        rows.append((tag, str(count), created, made, message))
    widths = [max(map(len, column)) for column in zip(*rows)]
    for row in rows:
        print("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())
    return 0


def made_by(meta: dict, op: dict | None = None) -> str:
    """How a tag was made: the command line of *op*, the operation that made it (``canary
    log``), or the filters *meta* records if *op* ran no canary command (the API, the server).
    """
    import shlex
    import sys

    argv = [arg.removeprefix(f"{sys.prefix}/bin/") for arg in (op or {}).get("argv") or []]
    if argv[:1] == ["canary"] and (op or {}).get("command") in argv[1:]:
        return shlex.join(argv)
    words: list[str] = []
    if meta.get("from_tag"):
        words += ["--from", meta["from_tag"]]
    for prefix in meta.get("prefixes") or []:
        words += ["--from-root", prefix]
    for option in meta.get("on_options") or []:
        words += ["-o", option]
    for expr in meta.get("keyword_exprs") or []:
        words += ["-k", expr]
    if meta.get("parameter_expr"):
        words += ["-p", meta["parameter_expr"]]
    for owner in meta.get("owners") or []:
        words += ["--owner", owner]
    if meta.get("regex"):
        words += ["--regex", meta["regex"]]
    if meta.get("paths_file"):
        words += ["-f", meta["paths_file"]]
    words += [*(meta.get("scanpaths") or {}), *(meta.get("pathspec") or [])]
    return shlex.join(words) if words else "(every test in the workspace)"
