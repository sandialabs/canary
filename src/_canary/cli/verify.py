# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import json
import sqlite3
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..util import logging
from .base import CanarySubcommand

logger = logging.get_logger(__name__)

if TYPE_CHECKING:
    from .argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Verify())


class Verify(CanarySubcommand):
    name = "verify"
    group = "workspace"
    description = "Check the workspace's journal, its index, and each session's seal"

    def setup_parser(self, parser: "Parser") -> None:
        parser.add_argument("--json", action="store_true", default=False, help="Emit JSON output")

    def execute(self, args: argparse.Namespace) -> int:
        from ..workspace.workspace import Workspace

        workspace = Workspace.load()
        try:
            report = workspace.verify()
        except (sqlite3.OperationalError, OSError) as e:
            logger.error(f"cannot verify {workspace.root.parent}: {e}")
            return 1
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            for problem in report["problems"]:
                print(f"problem: {problem}")
            for note in report["notes"]:
                print(f"note: {note}")
            found = len(report["problems"])
            print(
                f"Read {report['records']} record(s) in {report['files']} file(s): "
                f"{found or 'no'} problem(s)"
            )
        return 1 if report["problems"] else 0
