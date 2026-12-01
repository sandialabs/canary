# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..config.argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(RunHook())


class RunHook(CanarySubcommand):
    name = "runhook"
    group = "execution"
    description = "Replay stored hooks against existing results"
    epilog = (
        "Examples:\n\n"
        "[pad]canary runhook canary_runtest_finish\n\n"
        "[pad]canary runhook canary_runtest_finish --only failed\n\n"
        "[pad]canary runhook canary_runtest_finish -k fast\n\n"
        "[pad]canary runhook canary_runtest_finish --session latest TEST_ID\n\n"
        "[pad]canary runhook canary_sessionfinish --session latest"
    )

    def setup_parser(self, parser: "Parser") -> None:
        from .. import app
        from ..app.options import add_arguments

        sub = parser.add_subparsers(dest="runhook_command", metavar="HOOK")

        finish = sub.add_parser("canary_runtest_finish", help="Replay the per-job finish hook")
        add_arguments(finish, app.RunHookOptions)
        finish.add_argument(
            "items",
            nargs="*",
            help="Optional spec ids, view paths, or tag names "
            "[default: configured run tag in latest session]",
        )

        sessionfinish = sub.add_parser(
            "canary_sessionfinish", help="Replay the session finish hook"
        )
        sessionfinish.add_argument(
            "--session",
            default="latest",
            help='Session name, prefix, or "latest" identifying the stored session to replay',
        )

    def execute(self, args: argparse.Namespace) -> int:
        from .. import app
        from ..app.options import from_namespace

        if args.runhook_command == "canary_runtest_finish":
            return app.run_finish_hook(from_namespace(app.RunHookOptions, args))
        if args.runhook_command == "canary_sessionfinish":
            return app.run_sessionfinish_hook(args.session)
        return 0
