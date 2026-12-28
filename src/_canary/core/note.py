# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Notes, and the names of what they are on."""

import re
import uuid
from typing import Any
from typing import Literal
from typing import NamedTuple
from typing import TypedDict

from ..stop import UsageError
from ..util import json_helper as json
from ..util.deprecation import deprecated
from ..util.time import now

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
    deprecated("add_record", "use add_note, or add_measurement for a value")
    return f"{kind}: {json.dumps(record)}"


def person(author: str | None) -> str:
    """*author*, or the user if it is not given; an error if that is canary's own name."""
    from .job import default_author

    author = author or default_author()
    if author == CANARY:
        raise UsageError(f"only canary's own notes have the author {CANARY!r}: name another")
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
        raise UsageError("a note needs text")
    return {
        "id": uuid.uuid4().hex,
        "on": on,
        "on_id": on_id,
        "session": session,
        "attempt": attempt,
        "author": author,
        "date": now().isoformat(timespec="seconds"),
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


class Ref(NamedTuple):
    """A reference in a note's text, as written: what it names, and the note on it it names."""

    #: ``job``, ``epic`` or ``session``.
    kind: On
    #: A prefix of the job's or epic's ID, or of the session's name.
    target: str
    #: A prefix of the ID of a note on the target, or ``""``.
    fragment: str = ""


#: The shortest prefix of an ID that a note's text refers by.
REF_MIN = 7
_HEX = f"[0-9a-f]{{{REF_MIN},64}}"
#: A session's name, to the minute at least.
_SESSION = r"\d{4}-\d{2}-\d{2}T\d{2}-\d{2}(?:-\d{2}(?:\.\d{1,6})?)?"
_REF = re.compile(
    rf"(?<![\w.#/-])(?:(?P<session>{_SESSION})|(?P<epic>e-{_HEX})|(?P<job>{_HEX}))"
    rf"(?:#(?P<fragment>[0-9a-f]{{{REF_MIN},32}}))?(?![\w-])"
)
#: Code, which refers to nothing: a fenced block, or a span in single or double backticks.
_CODE = re.compile(r"```.*?(?:```|\Z)|``[^\n]*?``|`[^`\n]*`", re.DOTALL)


class Mention(TypedDict):
    """A note elsewhere whose text refers to an object."""

    note: Note
    #: The references to the object, as written.
    refs: list[str]
    #: Whether a reference also begins the ID of another job.
    ambiguous: bool


#: The shortest reference to each kind of object.
REF_LENGTH: dict[str, int] = {"job": REF_MIN, "epic": 2 + REF_MIN, "session": 16}


def refs(text: str) -> list[Ref]:
    """The references in *text*, in order and each once, outside code.

    A job is a prefix of its ID (``3f1c9a2``), an epic its ID (``e-91c04aa``) and a session its
    name to the minute at least (``2026-12-26T08-54``); ``#`` and a prefix of a note's ID after
    one names a note on it (``3f1c9a2#9f3e2a1``).  A prefix is at least :data:`REF_MIN` hex
    digits.  What a reference names is found when it is read: a prefix of no ID names nothing.
    """
    found: dict[Ref, None] = {}
    for match in _REF.finditer(_CODE.sub(" ", text)):
        kind = next(k for k in ("session", "epic", "job") if match[k])
        found[Ref(kind, match[kind], match["fragment"] or "")] = None  # ty: ignore[invalid-argument-type]
    return list(found)
