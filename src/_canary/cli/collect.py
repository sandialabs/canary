# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Implements ``canary collect``, the deprecated name of ``canary add``."""

import argparse
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..util import logging
from .add import Add

if TYPE_CHECKING:
    from .argparsing import Parser

logger = logging.get_logger(__name__)


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Collect())


class Collect(Add):
    """Deprecated: ``canary add`` takes the same arguments."""

    name = "collect"
    add_help = False  # deprecated: not listed in canary --help
    description = (
        "Find tests and add the ones that match to the workspace (deprecated: use canary add)"
    )

    def execute(self, args: "argparse.Namespace") -> int:
        from ..util.deprecation import deprecated

        deprecated("canary collect", "use 'canary add', which takes the same arguments")
        return super().execute(args)
