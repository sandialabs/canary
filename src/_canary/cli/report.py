# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``canary report FORMAT``: the old spelling of ``canary FORMAT``, kept for existing scripts.

Frozen: new reporters are their own commands or ``canary_session_finish`` hooks; do not add
formats here.
"""

import argparse
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..util.logging import get_logger
from .base import CanarySubcommand

if TYPE_CHECKING:
    from .argparsing import Parser


logger = get_logger(__name__)


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Report())


def commands() -> dict[str, CanarySubcommand]:
    import canary_cdash
    import canary_gitlab
    import canary_html
    import canary_json
    import canary_junit
    import canary_markdown

    return {
        "cdash": canary_cdash.CDash(),
        "gitlab-mr": canary_gitlab.GitLabMR(),
        "html": canary_html.Html(),
        "json": canary_json.Json(),
        "junit": canary_junit.Junit(),
        "markdown": canary_markdown.Markdown(),
    }


# The optional action word the old reporters took, e.g. ``canary report junit create``.
# cdash keeps its actions as subcommands of ``canary cdash``.
OLD_ACTIONS: dict[str, tuple[str, ...]] = {
    "gitlab-mr": ("create",),
    "html": ("create", "serve"),
    "json": ("create",),
    "junit": ("create",),
    "markdown": ("create",),
}


class Report(CanarySubcommand):
    name = "report"
    add_help = False
    description = "Deprecated: use canary junit, json, html, markdown, cdash or gitlab-mr"

    def setup_parser(self, parser: "Parser") -> None:
        subparsers = parser.add_subparsers(dest="report_cmd", metavar="format", required=True)
        for name, command in commands().items():
            p = subparsers.add_parser(name, help=f"Same as canary {name}")
            if name in OLD_ACTIONS:
                p.add_argument(
                    "report_action",
                    nargs="?",
                    choices=OLD_ACTIONS[name],
                    metavar="",
                    help=argparse.SUPPRESS,
                )
            command.setup_parser(p)

    def execute(self, args: argparse.Namespace) -> int:
        name = args.report_cmd
        from ..util.deprecation import deprecated

        deprecated(f"canary report {name}", f"use canary {name}")
        if getattr(args, "report_action", None) == "serve":
            args.serve = True
        return commands()[name].execute(args)
