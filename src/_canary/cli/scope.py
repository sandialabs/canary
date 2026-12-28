# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``-j/--job`` and ``-s/--session``: the one way a command names jobs or a session.

``-s`` with ``-j`` picks the jobs' runs in that session; alone it names the session."""

import argparse
import sys
from typing import TYPE_CHECKING

from ..util import logging
from ..util.deprecation import deprecated
from ..util.returncode import NOT_FOUND
from ..util.returncode import USAGE_ERROR

if TYPE_CHECKING:
    from ..app.scope import Scope
    from .argparsing import Parser

logger = logging.get_logger(__name__)

LEGACY_DEST = "scope_positional"


def add_scope_arguments(
    parser: "Parser",
    *,
    job_help: str = "Act on JOB (an ID prefix, a name, or a glob pattern); repeatable; "
    "- reads IDs from stdin, one per line",
    session_help: str = "With -j, the jobs' runs in SESSION; alone, act on SESSION (a name, "
    'a unique prefix, or "LATEST")',
    positional: bool = True,
) -> None:
    """Add ``-j/--job JOB`` (repeatable) and ``-s/--session SESSION``.

    With *positional*, a bare ``JOB ...`` is still accepted: it is the deprecated spelling
    of ``-j JOB``, hidden from the help.  Read the result with :func:`scope_from_namespace`.
    """
    parser.add_argument(
        "-j", "--job", dest="scope_jobs", action="append", metavar="JOB", help=job_help
    )
    parser.add_argument(
        "-s", "--session", dest="scope_session", metavar="SESSION", help=session_help
    )
    if positional:
        parser.add_argument(LEGACY_DEST, nargs="*", metavar="JOB", help=argparse.SUPPRESS)


def scope_from_namespace(args: argparse.Namespace, command: str) -> "Scope":
    """The :data:`~_canary.app.scope.Scope` that *args* name for ``canary COMMAND``.

    ``-j -`` is replaced by the IDs on stdin, one per line (blank lines skipped), and a
    glob pattern (``-j 'rod.*'``) by the ids of the jobs it matches.  Any other item names
    one job: an ID prefix, a name or a file that is not unique is an error.  A bare
    positional job is taken as ``-j`` with one warning naming the replacement.  ``-s`` with
    jobs is the session of their runs.

    Raises:
        StopExecution: ``-j -`` with nothing on stdin (exit code 5), or a pattern that
            matches no job (exit code 3).
    """
    from ..app.scope import GLOB_CHARS
    from ..app.scope import JobScope
    from ..app.scope import SessionScope
    from ..app.scope import expand_job_patterns

    jobs: list[str] = list(getattr(args, "scope_jobs", None) or [])
    legacy: list[str] = list(getattr(args, LEGACY_DEST, None) or [])
    session: str | None = getattr(args, "scope_session", None)
    if legacy:
        named = " ".join(f"-j {job}" for job in legacy)
        deprecated(f"canary {command} JOB", f"use canary {command} {named}")
        jobs.extend(legacy)
    if not jobs:
        return None if session is None else SessionScope(session)
    from ..stop import StopExecution

    if "-" in jobs:
        try:
            jobs = expand_stdin(jobs, f"canary {command} -j -")
        except ValueError as e:
            raise StopExecution(str(e), USAGE_ERROR) from None
    if any(GLOB_CHARS.intersection(job) for job in jobs):
        from ..workspace.workspace import Workspace

        try:
            jobs = expand_job_patterns(Workspace.load(), jobs)
        except ValueError as e:
            raise StopExecution(f"canary {command} -j: {e}", NOT_FOUND) from None
    return JobScope(tuple(jobs), session)


def expand_stdin(jobs: list[str], source: str) -> list[str]:
    """*jobs* with each ``-`` replaced by the job IDs read from stdin, one per line.  With none,
    raise ``ValueError`` naming *source*."""
    from_stdin = [line.strip() for line in sys.stdin if line.strip()]
    if not from_stdin:
        raise ValueError(f"{source}: no job IDs on stdin")
    expanded: list[str] = []
    for job in jobs:
        if job == "-":
            expanded.extend(from_stdin)
            from_stdin = []  # a second '-' reads what is left: nothing
        else:
            expanded.append(job)
    return expanded
