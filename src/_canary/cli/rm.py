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
        parser.add_argument(
            "--session",
            dest="rm_sessions",
            metavar="NAME",
            action="append",
            default=None,
            help="Remove only this session (a name, unique prefix, or 'latest'; "
            "repeatable).  Jobs it ran fall back to their previous results.",
        )

    def execute(self, args: "argparse.Namespace") -> int:
        from ..workspace.workspace import Workspace

        path = Path(args.rm_path) if args.rm_path else Path(os.getcwd())
        if not path.exists():
            logger.error(f"{path}: no such file or directory")
            return 1
        if args.rm_sessions:
            return self.remove_sessions(path, args.rm_sessions)
        if p := Workspace.detach(start=path, cleanup_stale=True):
            logger.info(f"[bold]Removed[/] workspace at {p}")
        return 0

    @staticmethod
    def remove_sessions(path: Path, sessions: list[str]) -> int:
        from ..app.query_helpers import resolve_session_dir
        from ..workspace.workspace import Workspace

        root = Workspace.workspace_at(path)
        if root is None:
            logger.error(f"{path}: not a Canary workspace")
            return 1
        workspace = Workspace.load(start=root)
        names = [resolve_session_dir(workspace, session).name for session in sessions]
        with workspace.operation("rm") as op:
            op["jobs"] = 0
            for name in dict.fromkeys(names):
                n = workspace.remove_session(name)
                op["jobs"] += n
                logger.info(f"[bold]Removed[/] session {name} ({n} result(s))")
        return 0
