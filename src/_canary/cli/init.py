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
    from ..config.argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Init())


class Init(CanarySubcommand):
    name = "init"
    group = "workspace"
    description = "Initialize a Canary session"

    def setup_parser(self, parser: "Parser"):
        parser.add_argument("-w", action="store_true", help="Wipe any existing session first")
        parser.add_argument(
            "path",
            default=os.getcwd(),
            nargs="?",
            help="Initialize session in this directory [default: .]",
        )

    def execute(self, args: "argparse.Namespace") -> int:
        from ..workspace.workspace import Workspace

        Workspace.create(Path(args.path).absolute(), force=args.w)
        return 0
