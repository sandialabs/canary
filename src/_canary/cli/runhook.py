# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import os
import typing
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..stop import UsageError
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
        "[pad]canary runhook canary_runtest_finish JOB\n\n"
        "[pad]canary runhook canary_runtest_finish JOB@2026-11-11T16-21-16\n\n"
        "[pad]canary runhook canary_session_finish LATEST"
    )

    def setup_parser(self, parser: "Parser") -> None:
        from .. import app
        from ..app.options import description
        from ..app.runhook import StrategyType
        from ..core.when import check_keyword_expression
        from .options import argument_type
        from .options import deprecated_action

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
        finish.add_argument(
            "items",
            nargs="*",
            metavar="JOB|SESSION|PATH|TAG",
            help="Replay the hook on these jobs, their runs in a session (JOB@SESSION), the runs "
            "in SESSION, or the jobs of view paths or a tag; a JOB may be a glob pattern, and - "
            "reads jobs from stdin, one per line [default: LATEST]",
        )

        sessionfinish = sub.add_parser(
            "canary_session_finish", help="Replay the session finish hook"
        )
        sub.choices["canary_sessionfinish"] = sessionfinish  # its former name
        sessionfinish.add_argument(
            "session",
            nargs="?",
            metavar="SESSION",
            help='The session to replay the hook on (a name, a unique prefix, or "LATEST") '
            "[default: LATEST]",
        )
        sessionfinish.add_argument(
            "--session",
            dest="flagged",
            action=deprecated_action(argparse._StoreAction, "name it without the option"),
            help=argparse.SUPPRESS,
        )

    def execute(self, args: argparse.Namespace) -> int:
        from .. import app
        from .options import from_namespace

        if args.runhook_command == "canary_runtest_finish":
            from ..app.scope import GLOB_CHARS
            from ..app.scope import split_run
            from ..core.note import parse_object
            from .scope import scope_from_objects

            def is_scope(item: str) -> bool:
                if os.path.exists(item):
                    return False
                return (
                    item == "-"
                    or bool(GLOB_CHARS.intersection(item))
                    or parse_object(item) is not None
                    or split_run(item)[1] is not None
                )

            args.session, args.jobs = None, []
            if any(is_scope(item) for item in args.items):
                scope = scope_from_objects(args.items, "runhook canary_runtest_finish")
                args.session = getattr(scope, "session", None)
                args.jobs = list(getattr(scope, "jobs", ()))
                args.items = []
            return app.run_finish_hook(from_namespace(app.RunHookOptions, args))
        if args.runhook_command in ("canary_session_finish", "canary_sessionfinish"):
            if args.session and args.flagged:
                raise UsageError("name one SESSION")
            session = args.session or args.flagged or "LATEST"
            return app.run_sessionfinish_hook(session.removeprefix("session:"))
        return 0
