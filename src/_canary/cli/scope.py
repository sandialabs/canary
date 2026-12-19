# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""``-j/--job`` and ``-s/--session``: the one way a command names jobs or a session."""

import argparse
import sys
from typing import TYPE_CHECKING

from ..util import logging

if TYPE_CHECKING:
    from ..app.scope import Scope
    from .argparsing import Parser

logger = logging.get_logger(__name__)

LEGACY_DEST = "scope_positional"


def add_scope_arguments(
    parser: "Parser",
    *,
    job_help: str = "Act on JOB (an ID prefix or a name); repeatable; - reads IDs from stdin, "
    "one per line",
    session_help: str = 'Act on SESSION (a name, a unique prefix, or "latest")',
    positional: bool = True,
) -> None:
    """Add ``-j/--job JOB`` (repeatable) and ``-s/--session SESSION``, mutually exclusive.

    With *positional*, a bare ``JOB ...`` is still accepted: it is the deprecated spelling
    of ``-j JOB``, hidden from the help.  Read the result with :func:`scope_from_namespace`.
    """
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "-j", "--job", dest="scope_jobs", action="append", metavar="JOB", help=job_help
    )
    group.add_argument(
        "-s", "--session", dest="scope_session", metavar="SESSION", help=session_help
    )
    if positional:
        parser.add_argument(LEGACY_DEST, nargs="*", metavar="JOB", help=argparse.SUPPRESS)


def scope_from_namespace(args: argparse.Namespace, command: str) -> "Scope":
    """The :data:`~_canary.app.scope.Scope` that *args* name for ``canary COMMAND``.

    ``-j -`` is replaced by the IDs on stdin, one per line (blank lines skipped).  A bare
    positional job is taken as ``-j`` with one warning naming the replacement.

    Raises:
        ValueError: A positional job together with ``-s``, or ``-j -`` with nothing on stdin.
    """
    from ..app.scope import JobScope
    from ..app.scope import SessionScope

    jobs: list[str] = list(getattr(args, "scope_jobs", None) or [])
    legacy: list[str] = list(getattr(args, LEGACY_DEST, None) or [])
    session: str | None = getattr(args, "scope_session", None)
    if legacy:
        if session is not None:
            raise ValueError(f"canary {command}: give jobs with -j JOB, not with -s SESSION")
        named = " ".join(f"-j {job}" for job in legacy)
        logger.warning(f"canary {command} JOB is deprecated: use canary {command} {named}")
        jobs.extend(legacy)
    if session is not None:
        return SessionScope(session)
    if not jobs:
        return None
    if "-" in jobs:
        jobs = expand_stdin(jobs, command)
    return JobScope(tuple(jobs))


def expand_stdin(jobs: list[str], command: str) -> list[str]:
    """*jobs* with each ``-`` replaced by the job IDs read from stdin, one per line."""
    from_stdin = [line.strip() for line in sys.stdin if line.strip()]
    if not from_stdin:
        raise ValueError(f"canary {command} -j -: no job IDs on stdin")
    expanded: list[str] = []
    for job in jobs:
        if job == "-":
            expanded.extend(from_stdin)
            from_stdin = []  # a second '-' reads what is left: nothing
        else:
            expanded.append(job)
    return expanded
