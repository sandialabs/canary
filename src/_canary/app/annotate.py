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
from ..core.job import default_author
from ..core.note import CANARY
from ..core.note import Note
from ..core.note import On
from ..core.note import make_note
from ..core.note import note_from_row
from ..core.note import parse_object
from ..workspace.workspace import Workspace
from .epic import find_epic
from .query_helpers import resolve_session_dir


class InvalidObject(ValueError):
    """The text given for an object has none of its forms."""


def add_note(
    workspace: Workspace, on: On, on_id: str, text: str, author: str | None = None
) -> Note:
    """Add a note by *author*, by default the user, to the object of :func:`resolve_object`."""
    note = make_note(on, on_id, text, person(author))
    with workspace.operation("annotate"):
        workspace.db.put_note(note)
    return note


def add_note_to_this_run(text: str, author: str | None = None) -> None:
    """Add a note to the run of the job this process is inside."""
    directory, session, job, attempt = this_run()
    note = make_note("job", job, text, person(author), session=session, attempt=attempt)
    out = jobjournal.writer(directory)
    assert out is not None  # given a directory
    jobjournal.extend(out, [jobrecords.note_record(note)])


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
        raise ValueError(
            f"without an OBJECT, annotate must run inside a canary job ({e.args[0]} is not set)"
        ) from None


def resolve_object(workspace: Workspace, object: str) -> tuple[On, str]:
    """Whether *object* names a job, a session or an epic, and its full ID.

    Raises:
        InvalidObject: If *object* has none of the forms.
        ValueError: If it names nothing, or more than one thing.
    """
    if (parsed := parse_object(object)) is None:
        raise InvalidObject(
            f"{object!r} names no job (job:ID), session (YYYY-MM-DDTHH-MM-SS.ffffff) or epic (e-HEX)"
        )
    on, prefix = parsed
    if on == "epic":
        return on, find_epic(workspace.db.epics(), prefix).id
    if on == "session":
        return on, resolve_session_dir(workspace, prefix).name
    if (id := workspace.db.resolve_spec_id(prefix)) is None:
        raise ValueError(f"{object}: no such job")
    return on, id


def person(author: str | None) -> str:
    """*author*, or the user if it is not given; an error if that is canary's own name."""
    author = author or default_author()
    if author == CANARY:
        raise ValueError(f"only canary's own notes have the author {CANARY!r}: name another")
    return author
