# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements the ``canary find`` subcommand for searching paths for test files and listing specs."""

import argparse
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from .. import config
from ..plugins.hookspec import hookimpl
from ..stop import StopExecution
from ..util import json_helper as json
from ..util import logging
from ..util.serialize import serialize
from .add import add_generation_arguments
from .base import CanarySubcommand
from .select import add_selection_arguments

if TYPE_CHECKING:
    from ..core.jobspec import JobSpec
    from .argparsing import Parser

logger = logging.get_logger(__name__)


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Find())


class Find(CanarySubcommand):
    """Scan one or more paths for test generators, apply filters, and display or export the results.

    Output modes: default table, ``--paths`` (grouped by root), ``--files`` (unique file list),
    ``--graph`` (dependency DAG), ``--keywords``, ``--lock`` (JSON lock file), and
    ``--testpaths`` (a ``canary run -f`` file naming each spec found).
    """

    name = "find"
    group = "discovery"
    description = "Search paths for test files"
    epilog = "See canary help --pathspec for help on the path specification"

    def setup_parser(self, parser: "Parser") -> None:
        """Register output-mode flags and :class:`~_canary.app.find.FindOptions`' arguments."""
        group = parser.add_mutually_exclusive_group()
        add_group_argument(group, "paths", "Print file paths, grouped by root", False)
        add_group_argument(group, "files", "Print file paths", False)
        add_group_argument(group, "graph", "Print DAG of test specs")
        add_group_argument(group, "lock", "Dump test specs to lock file")
        add_group_argument(group, "keywords", "Print keywords by root", False)
        group.add_argument(
            "--testpaths",
            dest="testpaths_file",
            nargs="?",
            const="testpaths.json",
            default=None,
            metavar="FILE",
            help="Write a testpaths file naming each test case found as path::name, to run "
            "with canary run -f FILE [default FILE: testpaths.json]",
        )
        add_generation_arguments(parser)
        add_selection_arguments(parser)
        parser.add_argument(
            "pathspec",
            nargs="*",
            help="Filesystem paths to search, using the same pathspec syntax as canary run "
            "[default: the current directory]",
        )

    def execute(self, args: argparse.Namespace) -> int:
        """Find the specs (``app.find``) and display them in the requested output mode."""
        from .. import app
        from .options import from_namespace

        final = app.find(from_namespace(app.FindOptions, args))
        if not final:
            raise StopExecution("No tests to run", 7)
        if args.print_paths:
            pprint_paths(final)
        elif args.print_files:
            pprint_files(final)
        elif args.print_graph:
            pprint_graph(final)
        elif args.print_keywords:
            pprint_keywords(final)
        elif getattr(args, "testpaths_file", None):
            write_testpaths(final, args.testpaths_file)
        elif args.print_lock:
            file = Path(config.invocation_dir) / "testspecs.lock"
            states = [serialize(spec) for spec in final]
            file.write_text(json.dumps({"testspecs": states}, indent=2))
            logger.info(f"test specs written to {file}")
        else:
            pprint(final)
        return 0


def write_testpaths(specs: list["JobSpec"], file: str) -> None:
    """Write a ``canary run -f`` file naming each of *specs* by a ``path::name`` selector."""
    from ..generation.scanpaths import testpaths_document

    path = Path(config.invocation_dir) / file
    command = " ".join(["canary", *sys.argv[1:]]) if sys.argv else "canary find"
    document = testpaths_document(specs, str(path.parent), f"Written by: {command}")
    path.write_text(json.dumps(document, indent=2) + "\n")
    logger.info(f"{len(specs)} test cases written to {path}; run them with: canary run -f {file}")


def add_group_argument(group, name, help_string, add_short_arg=True):
    """Add a ``--name`` (and optionally ``-n``) boolean flag to *group*."""
    args = [f"--{name}"]
    if add_short_arg:
        args.insert(0, f"-{name[0]}")
    kwargs = dict(dest=f"print_{name}", action="store_true", default=False, help=help_string)
    group.add_argument(*args, **kwargs)


def pprint_paths(specs: list["JobSpec"]) -> None:
    """Print spec file paths grouped by their scan root, one section per root."""
    groups: dict[str, set[str]] = {}
    for spec in specs:
        groups.setdefault(str(spec.file_root), set()).add(str(spec.file_path))
    page_columns({root: [(p, p) for p in sorted(paths)] for root, paths in groups.items()})


def pprint_files(specs: list["JobSpec"]) -> None:
    """Print deduplicated spec file paths in column format."""
    names = sorted(set([str(spec.file) for spec in specs]))
    page_columns({"": [(name, name) for name in names]})


def pprint_keywords(specs: list["JobSpec"]) -> None:
    """Print all unique keywords found across specs, grouped by scan root."""
    groups: dict[str, set[str]] = {}
    for spec in specs:
        groups.setdefault(str(spec.file_root), set()).update(spec.keywords)
    page_columns({root: [(k, k) for k in sorted(kwds)] for root, kwds in groups.items()})


def pprint_graph(specs: list["JobSpec"]) -> None:
    """Print the dependency DAG of *specs* in text form."""
    from _canary.core.jobspec_graph import format_spec_graph

    from ..util.pager import page

    page(format_spec_graph(specs), no_pager=config.get("no_pager"))


def pprint(specs: list["JobSpec"]) -> None:
    """Print spec display names in column format, grouped by scan root."""
    style = "ansi" if sys.stdout.isatty() else "none"
    groups: dict[str, list[tuple[str, str]]] = {}
    for spec in specs:
        item = (spec.display_name(resolve=True), spec.display_name(style=style, resolve=True))
        groups.setdefault(str(spec.file_root), []).append(item)
    page_columns(groups)


def page_columns(groups: dict[str, list[tuple[str, str]]]) -> None:
    """Page *groups* of ``(plain, shown)`` items under a rule per non-empty group key.

    On a terminal, items are laid out in columns sized from the plain text (``shown`` may
    carry ANSI color); otherwise one plain item per line, for piping.  The layout is done
    here because ``rich.columns.Columns`` costs ~0.2 ms per item (~20 s for 100k specs).
    """
    from ..util.pager import page

    lines: list[str] = []
    if not sys.stdout.isatty():
        for root, items in groups.items():
            if root:
                lines.append(f"# {root}")
            lines.extend(plain for plain, _ in items)
        page("\n".join(lines), no_pager=config.get("no_pager"))
        return
    width = shutil.get_terminal_size().columns
    for root, items in groups.items():
        if root:
            pad = max(width - len(root) - 2, 0)
            left = "─" * (pad // 2)
            right = "─" * (pad - pad // 2)
            lines.append(f"{left} \033[35m{root}\033[0m {right}")
        if not items:
            continue
        colwidth = max(len(plain) for plain, _ in items) + 2
        ncols = max(1, width // colwidth)
        for i in range(0, len(items), ncols):
            row = items[i : i + ncols]
            cells = [shown + " " * (colwidth - len(plain)) for plain, shown in row[:-1]]
            cells.append(row[-1][1])
            lines.append("".join(cells))
    page("\n".join(lines), no_pager=config.get("no_pager"))
