# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import os
from pathlib import Path
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..util import logging
from ..util.returncode import NOT_FOUND
from ..util.returncode import USAGE_ERROR
from .base import CanarySubcommand

logger = logging.get_logger(__name__)

if TYPE_CHECKING:
    from .argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(RemoveWorkspace())


class RemoveWorkspace(CanarySubcommand):
    """Remove the workspace, or remove or delete (``--hard``) one session."""

    name = "rm"
    group = "workspace"
    description = "Remove a session from view, delete it, or remove the workspace"
    epilog = (
        "A removed session is taken out of view and out of future use: none of its runs is "
        "its job's latest result any more, so canary status and canary run --only see each "
        "job's run before it, or none.  It stays recorded, in canary log and canary info, "
        "and its directory stays, so --undo restores it.  --hard deletes the session from "
        "the journal and the disk, as if it never ran.  Either way the sessions its "
        "batches launched go with it.\n\n"
        "Examples:\n\n"
        "[pad]canary rm 2026-12-20T05-36-34.025297\n\n"
        "[pad]canary rm 2026-12-20T05-36-34.025297 --undo\n\n"
        "[pad]canary rm 2026-12-20T05-36-34.025297 --hard"
    )

    def setup_parser(self, parser: "Parser"):
        from .options import deprecated_action

        parser.add_argument(
            "target",
            metavar="SESSION|PATH",
            nargs="?",
            help='Remove SESSION (a name, a unique prefix, or "LATEST"): its runs stay '
            "recorded but stop counting as their jobs' latest results.  Or remove the workspace "
            "located at PATH (the directory containing .canary, or the .canary directory "
            "itself), e.g. . for the one here; parent directories are never searched.",
        )
        parser.add_argument(
            "--session",
            dest="flagged",
            type=lambda session: f"session:{session}",
            action=deprecated_action(argparse._StoreAction, "use canary rm SESSION"),
            help=argparse.SUPPRESS,
        )
        how = parser.add_mutually_exclusive_group()
        how.add_argument(
            "--hard",
            action="store_true",
            help="Delete the session from the journal and the disk instead of "
            "removing it from view; this cannot be undone",
        )
        how.add_argument("--undo", action="store_true", help="Restore a removed session")
        parser.add_argument(
            "-f",
            "--force",
            action="store_true",
            help="With --hard, delete the session even though later runs used what it ran; "
            "their upstreams' files are then gone",
        )

    def execute(self, args: "argparse.Namespace") -> int:
        from ..core.note import parse_object
        from ..workspace.workspace import Workspace

        if args.flagged and args.target:
            logger.error("canary rm: name one SESSION or PATH")
            return USAGE_ERROR
        target = args.flagged or args.target
        if not target:  # an empty PATH would be the workspace here
            logger.error(
                "canary rm: name a session to remove, or the workspace (canary rm PATH, "
                "e.g. canary rm .)"
            )
            return USAGE_ERROR
        kind, name = parse_object(target) or ("path", target)
        if kind == "session":
            if os.path.exists(target):
                logger.error(
                    f"canary rm: {target} is a path and has the form of a session's name; name "
                    f"./{target} or session:{name}"
                )
                return USAGE_ERROR
            if args.force and not args.hard:
                logger.error("canary rm: -f/--force goes with --hard")
                return USAGE_ERROR
            return rm_session(name, hard=args.hard, undo=args.undo, force=args.force)
        if args.hard or args.undo or args.force:
            flag = "--hard" if args.hard else "--undo" if args.undo else "-f/--force"
            logger.error(f"canary rm: {flag} needs a session, which {target} is not")
            return USAGE_ERROR
        path = Path(target)
        if not path.exists():
            logger.error(f"{path}: no such file or directory")
            return NOT_FOUND
        if p := Workspace.detach(start=path, cleanup_stale=True):
            logger.info(f"[bold]Removed[/] workspace at {p}")
        return 0


def rm_session(session: str, *, hard: bool, undo: bool, force: bool = False) -> int:
    """Remove *session* from view (with *undo*, restore it; with *hard*, delete it, and with
    *force* even if later runs used it)."""
    from ..app.scope import resolve_session
    from ..core.note import LATEST
    from ..workspace.workspace import SessionInUse
    from ..workspace.workspace import Workspace

    if undo and session in LATEST:
        # LATEST skips removed sessions, so it would name another one
        logger.error(
            "canary rm --undo: name the session to restore; canary info lists the removed ones"
        )
        return USAGE_ERROR
    workspace = Workspace.load()
    try:
        name = resolve_session(workspace, session)
        if hard:
            changed = workspace.delete_session(name, force=force)
        else:
            changed = workspace.remove_session(name, undo=undo)
    except SessionInUse as e:
        listed = "\n".join(f"  {job} in session {later}" for later, job in e.users)
        logger.error(
            f"canary rm: later runs used what session {name} ran, and deleting it takes "
            f"their upstreams' files:\n{listed}\nDelete those sessions first, remove {name} "
            f"from view instead (canary rm {name}), or delete it anyway with --force"
        )
        return 1
    except (ValueError, FileNotFoundError) as e:
        logger.error(str(e.args[0] if e.args else e))
        return NOT_FOUND
    if not changed:
        logger.info(f"Session {name} is {'not' if undo else 'already'} removed")
        return 0
    done = "Deleted" if hard else "Restored" if undo else "Removed"
    for s in changed:
        restore = "" if hard or undo else f" (canary rm {s} --undo restores it)"
        logger.info(f"[bold]{done}[/] session {s}{restore}")
    return 0
