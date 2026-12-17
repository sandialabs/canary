# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary server``: run a workspace's request server (:mod:`_canary.service.fs`).

``canary server start`` runs a server for the current workspace in the foreground (use
``nohup canary server start &`` to keep one running after the terminal closes) and
``canary server stop`` stops it.  Callers need no canary: they drop typed requests into
``.canary/var/server/inbox/`` and read the results under ``requests/<id>/`` (see
:mod:`_canary.service.fs.inbox` and :mod:`_canary.api.dispatch`).
"""

import argparse
import os
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..util import logging
from .base import CanarySubcommand

if TYPE_CHECKING:
    from ..config.config import Config
    from .argparsing import Parser

logger = logging.get_logger(__name__)


class ServerCommand(CanarySubcommand):
    name = "server"
    group = "workspace"
    description = "Run and manage this workspace's request server"

    def setup_parser(self, parser: "Parser") -> None:
        sub = parser.add_subparsers(dest="server_cmd", metavar="", title="subcommands")
        p = sub.add_parser(
            "start", help="Run the server for this workspace (blocks; background it with the shell)"
        )
        p.set_defaults(banner_default=True)  # the server's terminal is long-lived: greet it
        p.add_argument(
            "--accept-single-user",
            action="store_true",
            help="Acknowledge that the server is a beta capability for single-user use; "
            "required to start it",
        )
        p.add_argument(
            "-w",
            dest="wipe",
            action="store_true",
            help="Remove the workspace here (if any) and start with a fresh one",
        )
        sub.add_parser("stop", help="Stop the server (interrupts the running request)")

    def execute(self, args: argparse.Namespace) -> int:
        from ..service.fs import server

        if args.server_cmd == "start":
            if not args.accept_single_user:
                logger.warning(SINGLE_USER_WARNING)
                return 1
            root = server.workspace_root(os.getcwd(), wipe=args.wipe)
            server.Server(root).run()
            return 0
        if args.server_cmd == "stop":
            from ..workspace.workspace import Workspace

            try:
                stopped = server.stop(Workspace.load().root)
            except PermissionError as exc:
                logger.error(f"The server refused to stop: {exc}")
                return 1
            if stopped:
                logger.info("[bold]Stopped[/] canary server")
            else:
                logger.info("No canary server is running for this workspace")
            return 0
        raise ValueError("canary server: expected start or stop")


SINGLE_USER_WARNING = """\
canary server is a beta capability, for single-user use only.
  A work request runs tests and plugins as you: whoever can submit work can run code as
  your user.  Read 'canary learn capabilities server.security' (or "Security Model" in
  the server docs) before admitting anyone else with server:principals.
  To start the server, run 'canary server start --accept-single-user'."""


@hookimpl
def canary_addconfig(config: "Config") -> None:
    from ..api.auth import SCOPES

    positive_int = {"type": "integer", "minimum": 1}
    strings = {"type": "array", "items": {"type": "string"}}
    schema = {
        "type": "object",
        "properties": {
            "retain_days": positive_int,
            "read_workers": positive_int,
            "read_timeout": positive_int,
            "allowed_roots": {"type": "object", "additionalProperties": {"type": "string"}},
            "env_deny": strings,
            "env_allow": strings,
            # A principal is a user name or, as YAML reads a number, a uid.
            "principals": {
                "type": "object",
                "additionalProperties": {"type": "array", "items": {"enum": list(SCOPES)}},
            },
        },
        "additionalProperties": False,
    }
    config.add_section(name="server", schema=schema)


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(ServerCommand())


@hookimpl
def canary_capabilities() -> dict | None:
    from ..util.query_data import load_query_data

    return load_query_data("canary.data", "server-capabilities.json")


@hookimpl
def canary_skills() -> dict | None:
    from ..util.query_data import load_query_data

    return load_query_data("canary.data", "server-skills.json")
