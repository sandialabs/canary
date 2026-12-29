# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The one way a command names jobs or a session: ``JOB``, ``JOB@SESSION`` or ``SESSION``."""

import sys
from typing import TYPE_CHECKING

from ..stop import StopExecution
from ..stop import UsageError
from ..util.returncode import NOT_FOUND
from ..util.returncode import USAGE_ERROR

if TYPE_CHECKING:
    from ..app.scope import Scope
    from .argparsing import Parser

#: How to write a job or a session, for the help of a command that takes one.
FORMS = (
    "A JOB is an ID prefix, a name, or a glob pattern, and JOB@SESSION its run in SESSION; "
    "- reads jobs from stdin, one per line.  A SESSION is a name, a unique prefix such as "
    '2026-12-26T08, or "LATEST".'
)


def add_object_argument(parser: "Parser", help: str) -> None:
    """Add the positional ``JOB|SESSION ...``; read it with :func:`scope_from_objects`."""
    parser.add_argument("objects", nargs="*", metavar="JOB|SESSION", help=f"{help}.  {FORMS}")


def scope_from_objects(objects: list[str], command: str) -> "Scope":
    """The :data:`~_canary.app.scope.Scope` that *objects* name for ``canary COMMAND``.

    Raises:
        StopExecution: ``-`` with nothing on stdin, or objects that do not go together (exit
            code 5), or a pattern that matches no job (exit code 3).
    """
    from ..app.scope import parse_scope

    try:
        if "-" in objects:
            objects = expand_stdin(objects, "-")
        return parse_scope(objects)
    except UsageError as e:
        raise StopExecution(f"canary {command}: {e}", USAGE_ERROR) from None
    except ValueError as e:
        raise StopExecution(f"canary {command}: {e}", NOT_FOUND) from None


def expand_stdin(jobs: list[str], source: str) -> list[str]:
    """*jobs* with each ``-`` replaced by the job IDs read from stdin, one per line.  With none,
    raise ``UsageError`` naming *source*."""
    from_stdin = [line.strip() for line in sys.stdin if line.strip()]
    if not from_stdin:
        raise UsageError(f"{source}: no job IDs on stdin")
    expanded: list[str] = []
    for job in jobs:
        if job == "-":
            expanded.extend(from_stdin)
            from_stdin = []  # a second '-' reads what is left: nothing
        else:
            expanded.append(job)
    return expanded
