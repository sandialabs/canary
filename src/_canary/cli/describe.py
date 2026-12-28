# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""canary describe: what a job file will make, before it runs (a job is ``canary info -j``)."""

import argparse
from typing import TYPE_CHECKING

from .. import config
from ..plugins.hookspec import hookimpl
from ..util import logging
from ..util.returncode import NOT_FOUND
from ..util.rich import colorize
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..generation.generator import AbstractTestGenerator
    from .argparsing import Parser

logger = logging.get_logger(__name__)


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Describe())


class Describe(CanarySubcommand):
    """Print what a job file (a test generator) describes: its keywords and the jobs it makes."""

    name = "describe"
    group = "discovery"
    description = "Print what a test file will make"

    def setup_parser(self, parser: "Parser") -> None:
        """Register the ``file`` positional and ``-o`` option-enable flag."""
        parser.add_argument(
            "-o",
            dest="on_options",
            default=None,
            metavar="option",
            action="append",
            help="Turn option(s) on, such as '-o dbg' or '-o intel'",
        )
        parser.add_argument("file", help="The test file (a job: canary info -j JOB)")

    def execute(self, args: argparse.Namespace) -> int:
        """Describe the job file ``args.file`` and return 0, or 3 if no generator reads it."""
        from ..generation.collect import Collector

        collector = Collector()
        config.pluginmanager.hook.canary_collect_start(collector=collector)
        for type in collector.types:
            if gen := type.factory(args.file):
                describe_generator(gen, on_options=args.on_options)
                return 0
        logger.error(f"canary describe: {args.file}: not a job file (a job: canary info -j JOB)")
        return NOT_FOUND


def describe_generator(file: "AbstractTestGenerator", on_options: list[str] | None = None) -> None:
    """Print the colorized description of a test generator, optionally with options enabled."""
    description = file.describe(on_options=on_options)
    print(colorize(description.rstrip()))
