# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

import argparse
import sqlite3
import sys
import time
from typing import TYPE_CHECKING

from ..plugins.hookspec import hookimpl
from ..util import logging
from ..util.returncode import USAGE_ERROR
from .base import CanarySubcommand

logger = logging.get_logger(__name__)

if TYPE_CHECKING:
    from ..app import idmigration
    from ..workspace.workspace import Workspace
    from .argparsing import Parser


@hookimpl
def canary_addcommand(parser: "Parser") -> None:
    parser.add_command(Reindex())


class Reindex(CanarySubcommand):
    name = "reindex"
    group = "workspace"
    description = "Rebuild the workspace's database from its journal"

    def setup_parser(self, parser: "Parser") -> None:
        parser.add_argument(
            "--close",
            metavar="SESSION",
            help="Instead of rebuilding, end SESSION, which a canary on another host left "
            "running when it exited: its unfinished jobs become INTERRUPTED, as do those of "
            "the sessions its batches launched.  Only the host that ran a canary can see "
            "it exit, so this is left to you",
        )
        parser.add_argument(
            "--ids",
            action="store_true",
            help="Instead of rebuilding, give the jobs the IDs this canary computes: a file "
            "outside any checkout is anchored at the workspace, not at /, so its ID no "
            "longer depends on where the workspace is mounted.  Jobs whose files are the same "
            "file in the workspace merge.  Old IDs still name their jobs",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="With --ids, list each job's old and new ID, and the jobs that merge with "
            "the runs of each, and change nothing",
        )

    def execute(self, args: "argparse.Namespace") -> int:
        from ..workspace.workspace import Workspace

        if args.dry_run and not args.ids:
            logger.error("canary reindex: --dry-run goes with --ids")
            return USAGE_ERROR
        if args.ids and args.close:
            logger.error("canary reindex: --ids and --close are separate runs")
            return USAGE_ERROR
        workspace = Workspace.load()
        if args.ids:
            return migrate_ids(workspace, dry_run=args.dry_run)
        if args.close:
            for name in workspace.close_session(args.close):
                print(f"Closed {name}")
            return 0
        start = time.monotonic()
        try:
            result = workspace.reindex()
        except sqlite3.OperationalError as e:
            logger.error(f"cannot reindex {workspace.root.parent}: {e}")
            return 1
        logger.info(
            f"[bold]Reindexed[/] {result.records} record(s) from {result.segments} file(s) "
            f"in {time.monotonic() - start:.1f} s"
        )
        return 0


def migrate_ids(workspace: "Workspace", *, dry_run: bool) -> int:
    """``canary reindex --ids``: list the new IDs (:func:`~_canary.app.idmigration.plan`)
    and, unless *dry_run*, give them (:func:`~_canary.app.idmigration.apply`)."""
    from ..app import idmigration

    migration = idmigration.plan(workspace)
    print_plan(migration)
    if dry_run or not migration.moves:
        return 0
    sys.stdout.flush()
    try:
        kept = idmigration.apply(workspace, migration)
    except ValueError as e:
        logger.error(str(e))
        return 1
    logger.info(
        f"[bold]Gave[/] {len(migration.moves)} job(s) new IDs; the old journal is in {kept}"
    )
    return 0


def print_plan(migration: "idmigration.Plan") -> None:
    """The moves, then each merge with the runs of its jobs and which run will be latest."""
    from ..core.jobspec import short_id

    if not migration.moves:
        print("Every job has its ID.")
        return
    print(f"{len(migration.moves)} job(s) get new IDs:")
    for old, new in sorted(migration.moves.items(), key=lambda m: migration.names[m[0]]):
        print(f"  {short_id(old)} -> {short_id(new)}  {migration.names[old]}")
    for new, olds in sorted(migration.merged.items()):
        print(f"\n{migration.names[olds[0]]} ({short_id(new)}) merges {len(olds)} jobs:")
        runs = sorted((run.session, old, run) for old in olds for run in migration.runs[old])
        for session, old, run in runs:
            removed = " (removed)" if run.removed else ""
            print(f"  {session}  {short_id(old)}  {run.outcome}{removed}")
        if not runs:
            print("  none of them ran")
        if (latest := migration.latest.get(new)) is None:
            print("  latest after: none (every run is in a removed session)")
            continue
        old, session = latest
        outcome = next(r.outcome for r in migration.runs[old] if r.session == session)
        print(f"  latest after: {outcome} (session {session}, was {short_id(old)})")
        if any(r.session != session and not r.removed for _, _, r in runs):
            print(f"  to set that run aside first: canary rm -s {session}")
    for new, session, attempt in migration.collisions:
        print(f"\n{short_id(new)}: two of its old jobs ran in session {session}, attempt {attempt}")
        print(f"  delete that session first: canary rm -s {session} --hard")
