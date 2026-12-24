# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..util import logging
from .base import CanarySubcommand

if TYPE_CHECKING:
    from .argparsing import Parser

logger = logging.get_logger(__name__)


class InstallSkills(CanarySubcommand):
    name = "install-skills"
    group = "help & configuration"
    description = "Install Canary's skills and agent guidance in the current directory"
    epilog = (
        "Writes each skill as SKILL.md under the layout's skills directory and refreshes the\n"
        "Canary block (between BEGIN/END CANARY GUIDANCE comments) in CLAUDE.md or\n"
        "AGENTS.md, leaving the rest of the file alone.\n\n"
        "[pad]--claude    CLAUDE.md and .claude/skills/\n\n"
        "[pad]--opencode  AGENTS.md and .opencode/skills/\n\n"
        "[pad]--generic   AGENTS.md and .agents/skills/ (the default)\n\n"
        "Examples:\n\n"
        "[pad]canary install-skills --claude\n\n"
        "[pad]canary install-skills --all"
    )

    def setup_parser(self, parser: "Parser") -> None:
        from ..agent import TARGETS

        for target in TARGETS:
            parser.add_argument(
                f"--{target}",
                dest="targets",
                action="append_const",
                const=target,
                help=f"Install the {target} layout",
            )
        parser.add_argument(
            "--all",
            dest="targets",
            action="store_const",
            const=list(TARGETS),
            help="Install every layout",
        )

    def execute(self, args: argparse.Namespace) -> int:
        from ..agent import install_skills

        written = install_skills(args.targets or ["generic"])
        for path in dict.fromkeys(
            str(p.parent.parent) + "/" if p.name == "SKILL.md" else str(p) for p in written
        ):
            logger.info(f"[bold]Wrote[/] {path}")
        return 0


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(InstallSkills())
