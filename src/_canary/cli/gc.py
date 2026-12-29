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
    parser.add_command(GarbageCollect())


class GarbageCollect(CanarySubcommand):
    name = "gc"
    group = "workspace"
    description = "Remove the files of all but each job's latest run"
    epilog = (
        "An earlier run keeps its inputs, lock, logs and artifacts, and gets a note of what was "
        "removed.  "
        "A rerun that was interrupted or could not run does not make the run before it an "
        "earlier one.  A run whose files another job's latest run used is kept whole."
    )

    def setup_parser(self, parser: "Parser") -> None:
        parser.add_argument(
            "-n",
            "--dry-run",
            action="store_true",
            help="List what would be removed, and remove nothing",
        )

    def execute(self, args: argparse.Namespace) -> int:
        from ..app.gc import collect_garbage
        from ..app.gc import find_garbage
        from ..app.gc import format_size
        from ..core.jobspec import short_id
        from ..workspace.workspace import Workspace

        done = "Would remove" if args.dry_run else "Removed"
        collect = find_garbage if args.dry_run else collect_garbage
        runs = size = 0
        for garbage in collect(Workspace.load()):
            run = garbage.run
            print(
                f"{done} {garbage} of {run['name']} ({short_id(run['id'])}) "
                f"in session {run['session']}"
            )
            runs += 1
            size += garbage.size
        print(f"{done} {format_size(size)} from {runs} run{'s' if runs != 1 else ''}")
        return 0
