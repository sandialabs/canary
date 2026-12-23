# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""What a command acts on: the jobs it names, their runs in one session, or a session.

The CLI builds one from ``-j/--job`` and ``-s/--session``
(:func:`_canary.cli.scope.add_scope_arguments`); ``None`` means the command's default.
"""

from dataclasses import dataclass

from ..workspace.workspace import Workspace
from .query_helpers import resolve_session_dir


@dataclass(frozen=True)
class JobScope:
    """The jobs named by ID (a unique prefix) or name, in the order given: their latest
    runs or, with *session* (a name, unique prefix, or ``LATEST``), their runs in it."""

    jobs: tuple[str, ...]
    session: str | None = None


@dataclass(frozen=True)
class SessionScope:
    """A session, by name, unique prefix, or ``LATEST``."""

    session: str


Scope = JobScope | SessionScope | None


def resolve_session(workspace: Workspace, session: str) -> str:
    """The full name of *session* (a name, unique prefix, or ``LATEST``) in *workspace*.

    Raises:
        ValueError: If no session, or more than one, matches.
        FileNotFoundError: For ``LATEST`` when no session has finished.
    """
    return resolve_session_dir(workspace, session).name


#: The characters that make a ``-j`` item a pattern of job ids and names.
GLOB_CHARS = frozenset("*?[")


def expand_job_patterns(workspace: Workspace, jobs: list[str]) -> list[str]:
    """*jobs* with each glob pattern (an item holding ``*``, ``?`` or ``[``) replaced by the
    ids of the jobs whose id, name or full name it matches, each once.  Any other item is
    kept: it names one job, as does a pattern that is a job's name as written.

    Raises:
        ValueError: If a pattern matches no job.
    """
    expanded: list[str] = []
    for job in jobs:
        if not GLOB_CHARS.intersection(job) or _is_a_name(workspace, job):
            expanded.append(job)
            continue
        if not (ids := workspace.db.match_job_ids(job)):
            raise ValueError(f"no job matches {job!r}")
        expanded.extend(i for i in ids if i not in expanded)
    return expanded


def _is_a_name(workspace: Workspace, item: str) -> bool:
    """Whether *item* is the name of a job as written: a list parameter puts ``[`` in one
    (``a.x=[1, 2]``)."""
    try:
        return workspace.db.spec_id_for_name(item) is not None
    except ValueError:
        return True  # it names several jobs; resolving it says so
