# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``canary report`` was removed; it only points to the command that replaced it."""

import argparse
import shlex
import sys
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..config.argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Report())


# Options of each replacement command, and whether each takes a value.
REPLACEMENTS: dict[str, dict[str, bool]] = {
    "junit": {"-o": True, "--output": True},
    "json": {"-o": True, "--output": True},
    "markdown": {"-o": True, "--output-dir": True},
    "html": {"-o": True, "--output-dir": True, "--serve": False},
    "gitlab-mr": {"--cdash-url": True, "-a": True, "--access-token": True},
    "cdash": {},
}


class Report(CanarySubcommand):
    name = "report"
    description = "Removed: use canary junit, json, html, markdown, cdash or gitlab-mr"
    add_help = False

    def setup_parser(self, parser: "Parser") -> None:
        parser.add_argument("argv", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)

    def execute(self, args: argparse.Namespace) -> int:
        print(f"canary report: removed. {suggestion(args.argv)}", file=sys.stderr)
        return 2


def suggestion(argv: list[str]) -> str:
    """Return the replacement for ``canary report *argv``."""
    if not argv or argv[0] not in REPLACEMENTS:
        commands = ", ".join(f"canary {name}" for name in REPLACEMENTS)
        return f"Use one of: {commands}"
    fmt, rest = argv[0], argv[1:]
    if fmt == "cdash":
        return f"Use: {shlex.join(['canary', 'cdash', *rest])}"
    options = REPLACEMENTS[fmt]
    kept: list[str] = []
    tokens = iter(rest)
    for token in tokens:
        flag, eq, _ = token.partition("=")
        if fmt == "html" and token == "serve":
            kept.append("--serve")
        elif flag in options:
            kept.append(token)
            if options[flag] and not eq and (value := next(tokens, None)) is not None:
                kept.append(value)
    return f"Use: {shlex.join(['canary', fmt, *kept])}"
