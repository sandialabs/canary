# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary annotate``: add and list the notes on a job, a session or an epic."""

import os
from pathlib import Path

from ..core import jobjournal
from ..core import jobrecords
from ..core.job import ATTEMPT_ENV
from ..core.job import JOB_ID_ENV
from ..core.job import SESSION_ENV
from ..core.job import JobPhase
from ..core.jobspec import short_id
from ..core.note import Note
from ..core.note import On
from ..core.note import make_note
from ..core.note import note_from_row
from ..core.note import parse_object
from ..core.note import person
from ..persistence.journal_index import JournalIndex
from ..stop import UsageError
from ..util import logging
from ..util.journal import JournalWriter
from ..workspace.workspace import Workspace
from .epic import find_epic
from .query_helpers import resolve_job_id
from .query_helpers import resolve_session_dir

logger = logging.get_logger(__name__)


def add_note(
    workspace: Workspace, on: On, on_id: str, text: str, author: str | None = None
) -> Note:
    """Add a note by *author*, by default the user, to the object of :func:`resolve_object`."""
    note = make_note(on, on_id, text, person(author))
    with workspace.operation("annotate"):
        workspace.db.put_note(note)
    return note


def add_note_to_job(
    workspace: Workspace, job: str, text: str, session: str | None = None, author: str | None = None
) -> Note:
    """Add a note to *job*'s finished run in *session*, by default its latest; to the job if it has
    no finished run and no *session* is given.

    Raises:
        LookupError: If *session* is given and the job has no finished run there.
    """
    run = finished_run(workspace, job, session)
    if run is None:
        return add_note(workspace, "job", job, text, author)
    session, attempt = run
    note = make_note("job", job, text, person(author), session=session, attempt=attempt)
    with workspace.operation("annotate"):
        with JournalWriter(workspace.journal_dir) as out:
            jobjournal.extend(out, [jobrecords.note_record(note)])
        try:
            JournalIndex(workspace.db.path, workspace.journal_dir).finish_session(session)
        except Exception:
            logger.warning("Failed to pack the journal of session %s", session, exc_info=True)
    return note


def finished_run(workspace: Workspace, job: str, session: str | None) -> tuple[str, int] | None:
    """The session and attempt of *job*'s finished run in *session* (a name, a prefix or
    ``LATEST``), or of its latest when *session* is ``None`` and it has one."""
    runs = workspace.db.get_result_history(job)
    if session is not None:
        session = resolve_session_dir(workspace, session).name
        runs = [run for run in runs if run["session"] == session]
    for run in reversed(runs):
        attempt = workspace.db.run_attempt(job, run["session"])
        if attempt is not None and run["state"].phase is JobPhase.DONE:
            return run["session"], attempt
    if session is None:
        return None
    raise LookupError(f"job {short_id(job)} has no finished run in session {session}")


def add_note_to_this_run(text: str, author: str | None = None) -> Note:
    """Add a note to the run of the job this process is inside."""
    directory, session, job, attempt = this_run()
    note = make_note("job", job, text, person(author), session=session, attempt=attempt)
    out = jobjournal.writer(directory)
    assert out is not None  # given a directory
    jobjournal.extend(out, [jobrecords.note_record(note)])
    return note


def list_notes_on_this_run() -> list[Note]:
    """The notes on the run this process is inside, oldest first, read from the journal because a
    compute node may not be able to use the index."""
    folded = jobjournal.run_fold(*this_run())
    rows = sorted(folded.rows(jobrecords.NOTES), key=lambda row: (row[-1], row[0]))
    return [note_from_row(row[:-1]) for row in rows]


def this_run() -> tuple[Path, str, str, int]:
    """The journal, session, job and attempt of the run this process is inside."""
    env = os.environ
    try:
        directory, attempt = Path(env[jobjournal.JOURNAL_ENV]), int(env[ATTEMPT_ENV])
        return directory, env[SESSION_ENV], env[JOB_ID_ENV], attempt
    except KeyError as e:
        raise UsageError(
            f"without an OBJECT, annotate must run inside a canary job ({e.args[0]} is not set)"
        ) from None


def resolve_object(workspace: Workspace, object: str) -> tuple[On, str]:
    """Whether *object* names a job, a session or an epic, and its full ID.

    ``job:``, ``session:`` and ``epic:`` say which; without one, ``e-HEX`` is an epic, a session's
    name is a session, and anything else is a job, named as ``canary run`` names one: by its name,
    a prefix of its ID, or its file.

    Raises:
        ValueError: If *object* names nothing, or more than one thing.
    """
    on, prefix = parse_object(object) or ("job", object)
    if on == "epic":
        return on, find_epic(workspace.db.epics(), prefix).id
    if on == "session":
        return on, resolve_session_dir(workspace, prefix).name
    return on, resolve_job(workspace, prefix)


def resolve_job(workspace: Workspace, name: str) -> str:
    """The full ID of the job *name* names: its name, a prefix of its ID, or its file."""
    try:
        return resolve_job_id(workspace, name)
    except ValueError as exc:
        if "no matching spec found" in str(exc):
            raise ValueError(f"{name}: no such job") from None
        raise
