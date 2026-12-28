# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import typing
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from .base import CanarySubcommand

if TYPE_CHECKING:
    from .argparsing import Parser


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
        "[pad]canary runhook canary_runtest_finish -j JOB\n\n"
        "[pad]canary runhook canary_runtest_finish -j JOB -s 2026-11-11T16-21-16\n\n"
        "[pad]canary runhook canary_session_finish -s LATEST"
    )

    def setup_parser(self, parser: "Parser") -> None:
        from .. import app
        from ..app.options import description
        from ..app.runhook import StrategyType
        from ..core.when import check_keyword_expression
        from .options import argument_type

        sub = parser.add_subparsers(dest="runhook_command", metavar="HOOK", required=True)

        finish = sub.add_parser("canary_runtest_finish", help="Replay the per-job finish hook")
        finish.add_argument(
            "-k",
            dest="keywords",
            type=argument_type(check_keyword_expression),
            action="append",
            metavar="expression",
            help=description(app.RunHookOptions, "keywords"),
        )
        finish.add_argument(
            "--only",
            dest="only",
            choices=typing.get_args(StrategyType),
            help=description(app.RunHookOptions, "only"),
        )
        from .scope import add_scope_arguments

        add_scope_arguments(
            finish,
            job_help="Replay the hook on JOB (an ID prefix, a name, or a glob pattern); repeatable; - reads IDs "
            "from stdin, one per line",
            session_help="Replay it on the runs in SESSION (a name, a unique prefix, or "
            '"LATEST") [default: LATEST]',
            positional=False,
        )
        finish.add_argument(
            "items",
            nargs="*",
            metavar="PATH|TAG",
            help="View paths or a tag naming the jobs [default: the jobs of the session]",
        )

        sessionfinish = sub.add_parser(
            "canary_session_finish", help="Replay the session finish hook"
        )
        sub.choices["canary_sessionfinish"] = sessionfinish  # its former name
        sessionfinish.add_argument(
            "-s",
            "--session",
            default="LATEST",
            help='The session to replay the hook on (a name, a unique prefix, or "LATEST") '
            "[default: LATEST]",
        )

    def execute(self, args: argparse.Namespace) -> int:
        from .. import app
        from .options import from_namespace

        if args.runhook_command == "canary_runtest_finish":
            from .scope import scope_from_namespace

            scope = scope_from_namespace(args, command="runhook canary_runtest_finish")
            args.session = getattr(scope, "session", None)
            args.jobs = list(getattr(scope, "jobs", ()))
            return app.run_finish_hook(from_namespace(app.RunHookOptions, args))
        if args.runhook_command in ("canary_session_finish", "canary_sessionfinish"):
            return app.run_sessionfinish_hook(args.session)
        return 0
