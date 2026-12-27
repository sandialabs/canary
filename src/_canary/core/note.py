# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Notes, and the names of what they are on."""

import datetime
import json
import re
import uuid
import warnings
from typing import Any
from typing import Literal
from typing import TypedDict

#: The author of canary's own notes; nothing else tells them from a person's.
CANARY = "canary"

On = Literal["job", "session", "epic"]


class Note(TypedDict):
    """Text on a job, a session or an epic."""

    id: str
    on: On
    on_id: str
    #: With ``attempt``, the run of the job the note is on, or ``None``.
    session: str | None
    attempt: int | None
    author: str
    date: str
    text: str


def record_text(kind: str, record: dict[str, Any]) -> str:
    """The note that the deprecated ``add_record(kind, record)`` adds, with its warning."""
    warnings.warn(
        "add_record is deprecated: add a note (add_note) or a measurement (add_measurement)",
        DeprecationWarning,
        stacklevel=3,
    )
    return f"{kind}: {json.dumps(record, sort_keys=True, default=str)}"


def person(author: str | None) -> str:
    """*author*, or the user if it is not given; an error if that is canary's own name."""
    from .job import default_author

    author = author or default_author()
    if author == CANARY:
        raise ValueError(f"only canary's own notes have the author {CANARY!r}: name another")
    return author


def make_note(
    on: On,
    on_id: str,
    text: str,
    author: str,
    *,
    session: str | None = None,
    attempt: int | None = None,
) -> Note:
    """A new note, with an ID and the date.

    Raises:
        ValueError: If *text* is blank.
    """
    if not text.strip():
        raise ValueError("a note needs text")
    return {
        "id": uuid.uuid4().hex,
        "on": on,
        "on_id": on_id,
        "session": session,
        "attempt": attempt,
        "author": author,
        "date": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "text": text,
    }


def note_from_row(row: tuple[Any, ...]) -> Note:
    """The note whose fields *row* holds, in the order of :class:`Note`."""
    id, on, on_id, session, attempt, author, date, text = row
    return {
        "id": id,
        "on": on,
        "on_id": on_id,
        "session": session,
        "attempt": attempt,
        "author": author,
        "date": date,
        "text": text,
    }


#: The form of a session's name (``new_session_name``), each digit as 0.
SESSION_FORM = "0000-00-00T00-00-00.000000"


def parse_object(token: str) -> tuple[On, str] | None:
    """The kind of object *token* names, and its ID or a prefix of it; ``None`` if *token* has none
    of the forms ``job:ID``, ``[session:]YYYY-MM-DDTHH-MM-SS.ffffff`` and ``[epic:]e-HEX``.

    A session's name without ``session:`` needs at least the year and its dash, so that a number is
    not one.
    """
    if match := re.fullmatch(r"job:(\S+)", token):
        return "job", match[1]
    if match := re.fullmatch(r"(?:epic:)?(e-[0-9a-f]+)", token):
        return "epic", match[1]
    name = token.removeprefix("session:")
    named = name != "" and (name != token or "-" in name)
    if named and SESSION_FORM.startswith(re.sub("[0-9]", "0", name)):
        return "session", name
    return None
