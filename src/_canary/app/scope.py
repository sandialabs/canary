# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""What a command acts on: the jobs it names, their runs in one session, or a session.

The CLI builds one from the objects named on the command line (:func:`parse_scope`); ``None``
means the command's default.
"""

from dataclasses import dataclass

from ..core.note import is_session_name
from ..core.note import parse_object
from ..stop import UsageError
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


#: The characters that make an item a pattern of job ids and names.
GLOB_CHARS = frozenset("*?[")


def parse_scope(items: list[str]) -> Scope:
    """What *items* name: jobs, their runs in one session (``JOB@SESSION``), or a session.
    A glob pattern is replaced by the ids of the jobs it matches.

    Raises:
        UsageError: If *items* name an epic, both jobs and a session, several sessions, or
            runs in different sessions.
        ValueError: If a pattern matches no job.
    """
    jobs: list[str] = []
    sessions: list[str] = []
    job_sessions: set[str | None] = set()
    for item in items:
        job, session = split_run(item)
        kind, name = parse_object(job) or ("job", job)
        if kind == "epic":
            raise UsageError(
                f"{item} is an epic: pipe in the IDs 'canary epic jobs {name}' prints "
                f"(a job of that name is job:{name})"
            )
        if kind == "session":
            sessions.append(name)
        else:
            jobs.append(name)
            job_sessions.add(session)
    if len(sessions) > 1 or (sessions and jobs):
        raise UsageError("name jobs or one session; JOB@SESSION is a job's run in a session")
    if len(job_sessions) > 1:
        raise UsageError("name runs in one session at a time")
    if sessions:
        return SessionScope(sessions[0])
    if not jobs:
        return None
    if any(GLOB_CHARS.intersection(job) for job in jobs):
        jobs = expand_job_patterns(Workspace.load(), jobs)
    return JobScope(tuple(jobs), job_sessions.pop())


def split_run(item: str) -> tuple[str, str | None]:
    """The job and the session of ``JOB@SESSION``; *item* and ``None`` if it is not one.

    A parameter's value may hold an ``@``, so an *item* that is a job's name stays whole.

    Raises:
        UsageError: If what is before the ``@`` is a session or an epic.
    """
    job, _, session = item.rpartition("@")
    if not (job and is_session_name(session)):
        return item, None
    if _is_a_name(Workspace.load(), item.removeprefix("job:")):
        return item, None
    if (parse_object(job) or ("job",))[0] != "job":
        raise UsageError(f"{job} is not a job, so it has no run in a session")
    return job, session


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
