# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import os
from pathlib import Path
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..util import logging
from .base import CanarySubcommand

logger = logging.get_logger(__name__)

if TYPE_CHECKING:
    from .argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(RemoveWorkspace())


class RemoveWorkspace(CanarySubcommand):
    name = "rm"
    group = "workspace"
    description = "Remove Canary workspace"

    def setup_parser(self, parser: "Parser"):
        parser.add_argument(
            "rm_path",
            metavar="PATH",
            nargs="?",
            default=None,
            help="Remove the workspace located at PATH (the directory containing .canary, "
            "or the .canary directory itself) [default: .].  Parent directories are "
            "never searched.",
        )
        parser.add_argument("--session", dest="rm_session", help=argparse.SUPPRESS)

    def execute(self, args: "argparse.Namespace") -> int:
        from ..workspace.workspace import Workspace

        if args.rm_session is not None:
            logger.error(
                "canary rm --session was removed: a later job may depend on what a session "
                "ran.  Rerun a job to supersede its run, or remove the whole workspace with "
                "canary rm"
            )
            return 1
        path = Path(args.rm_path) if args.rm_path else Path(os.getcwd())
        if not path.exists():
            logger.error(f"{path}: no such file or directory")
            return 1
        if p := Workspace.detach(start=path, cleanup_stale=True):
            logger.info(f"[bold]Removed[/] workspace at {p}")
        return 0
