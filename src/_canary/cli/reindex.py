# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import sqlite3
import time
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..util import logging
from .base import CanarySubcommand

logger = logging.get_logger(__name__)

if TYPE_CHECKING:
    from .argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Reindex())


class Reindex(CanarySubcommand):
    name = "reindex"
    group = "workspace"
    description = "Rebuild the workspace's index of job state from its journal"

    def execute(self, args: "argparse.Namespace") -> int:
        from ..workspace.workspace import Workspace

        workspace = Workspace.load()
        start = time.monotonic()
        try:
            result = workspace.reindex()
        except sqlite3.OperationalError as e:
            logger.error(f"cannot reindex {workspace.root.parent}: {e}")
            return 1
        logger.info(
            f"[bold]Reindexed[/] {result.records} record(s) from {result.segments} file(s) "
            f"in {time.monotonic() - start:.1f} s"
        )
        return 0
