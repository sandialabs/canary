# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Base class for all Canary CLI subcommand plugin hooks."""

from argparse import Namespace
from typing import TYPE_CHECKING

from ..util import logging

if TYPE_CHECKING:
    from ..config.argparsing import Parser


logger = logging.get_logger(__name__)


class CanarySubcommand:
    """Canary subcommand used when defining a Canary subcommand plugin hook.

    Args:
      name: Subcommand name (e.g., ``canary my-subcommand``)
      description: Subcommand description, shown in ``canary --help``
      in_repo: Subcommand should be executed inside a test session folder
      execute: Called when the subcommand is invoked
      setup_parser: Called when the subcommand parser is initialized
      epilog: Epilog printed for ``canary my-subcommand --help``
      add_help: Whether to add subcommand to ``canary --help``
      group: Heading the subcommand is listed under in ``canary --help``; built-in
        headings are in :data:`~_canary.config.argparsing.COMMAND_GROUPS`.  Ungrouped
        subcommands are listed under ``other commands``.

    """

    name: str
    description: str
    epilog: str | None = None
    add_help: bool = True
    group: str | None = None

    def setup_parser(self, parser: "Parser") -> None:
        """Register subcommand-specific arguments on *parser*."""
        pass

    def execute(self, args: Namespace) -> int:
        """Execute the subcommand and return an exit code."""
        raise NotImplementedError
