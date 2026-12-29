# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""/canary/annotate, /canary/annotate/list, /canary/measurement and /canary/measurement/list:
``canary annotate`` and ``canary measurement``, each on an object that the request names."""

import contextlib
from typing import Any
from typing import Generator

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from _canary.app import annotate
from _canary.app import measurement
from _canary.core.note import Mention
from _canary.core.note import Note
from _canary.core.note import reference

from .dispatch import Context
from .dispatch import EndpointRegistry
from .dispatch import RequestError
from .scope import refusal


class NotesRequest(BaseModel):
    """Request for /canary/annotate/list."""

    model_config = ConfigDict(extra="forbid")

    object: str = Field(
        description="job:ID, a session's name or an epic's ID (a unique prefix is enough)"
    )


class AnnotateRequest(NotesRequest):
    """Request for /canary/annotate."""

    text: str = Field(description="The note")
    author: str | None = Field(
        default=None, description="The person who writes the note (default: the server's user)"
    )
    session: str | None = Field(
        default=None,
        description="With job:ID, the session of the run the note is on (a name, a prefix or "
        "LATEST; default: the job's latest finished run, or the job if it has none)",
    )


class MeasurementsRequest(BaseModel):
    """Request for /canary/measurement/list."""

    model_config = ConfigDict(extra="forbid")

    object: str = Field(description="The job, as job:ID (a unique prefix is enough)")
    session: str | None = Field(
        default=None,
        description="The session of the run (a name, a prefix or LATEST; default: the latest)",
    )


class MeasurementRequest(MeasurementsRequest):
    """Request for /canary/measurement."""

    measurements: dict[str, Any] = Field(description="The measurements, by name")
    replace: bool = Field(default=False, description="Replace measurements already recorded")
    author: str | None = Field(
        default=None, description="Who adds the measurements (default: the server's user)"
    )


def list_notes(request: NotesRequest, ctx: Context) -> list[Note]:
    """The notes on a job (those on its runs too), a session or an epic, oldest first."""
    with object_errors():
        on, on_id = annotate.resolve_object(ctx.workspace, request.object)
    return ctx.workspace.db.notes(on, on_id)


def list_mentions(request: NotesRequest, ctx: Context) -> list[Mention]:
    """The notes on other objects whose text refers to a job, a session or an epic, oldest
    first: each ``{"note": {...}, "refs": [...], "ambiguous": bool}``."""
    with object_errors():
        on, on_id = annotate.resolve_object(ctx.workspace, request.object)
    return ctx.workspace.db.mentions(on, on_id)


def add_note(request: AnnotateRequest, ctx: Context) -> dict[str, Any]:
    """Add a note to a job, a session or an epic: ``{"note": {...}, "reference": "OWNER#NOTEID"}``."""
    with object_errors():
        on, on_id = annotate.resolve_object(ctx.workspace, request.object)
    if request.session is not None and on != "job":
        raise RequestError(400, "a session is given only with a job")
    try:
        if on == "job":
            note = annotate.add_note_to_job(
                ctx.workspace, on_id, request.text, request.session, request.author
            )
        else:
            note = annotate.add_note(ctx.workspace, on, on_id, request.text, request.author)
    except (LookupError, FileNotFoundError) as exc:  # no finished run in the session
        raise RequestError(404, str(exc)) from None
    except ValueError as exc:  # no text, canary's name, or no such session
        raise RequestError(400, str(exc)) from None
    return {"note": note, "reference": reference(note)}


def list_measurements(request: MeasurementsRequest, ctx: Context) -> dict[str, Any]:
    """The measurements of a job's run, by name.  ``404`` for an unknown job or run."""
    job_id = job_of(request.object, ctx)
    try:
        return measurement.measurements_of(ctx.workspace, job_id, request.session)
    except (LookupError, FileNotFoundError) as exc:
        raise RequestError(404, str(exc)) from None
    except ValueError as exc:  # no such session
        raise RequestError(400, str(exc)) from None


def measure(request: MeasurementRequest, ctx: Context) -> dict[str, Any]:
    """Add measurements to a job's run in *session*, by default its latest.

    Its data is ``{"added": {...}}``, the measurements added, by name.  A measurement
    already recorded is kept, unless *replace*, and one under a name of canary's is ignored;
    neither is an error.  ``404`` for an unknown job or
    one without a result, ``409`` for a run that is not done.
    """
    job_id = job_of(request.object, ctx)
    try:
        added = measurement.measure_finished_run(
            ctx.workspace,
            job_id,
            request.measurements,
            replace=request.replace,
            session=request.session,
            author=request.author,
        )
    except measurement.RunNotDone as exc:
        raise RequestError(409, str(exc)) from None
    except (LookupError, FileNotFoundError) as exc:
        raise RequestError(404, str(exc)) from None
    except ValueError as exc:  # no measurements, or one with no name
        raise RequestError(400, str(exc)) from None
    return {"added": added}


def job_of(object: str, ctx: Context) -> str:
    """The full ID of the job *object* names; ``400`` if it names a session or an epic."""
    with object_errors():
        try:
            return measurement.resolve_job(ctx.workspace, object)
        except measurement.NotAJob as exc:
            raise RequestError(400, str(exc)) from None


@contextlib.contextmanager
def object_errors() -> Generator[None, None, None]:
    """Answer ``400`` for an object that is ambiguous, and ``404`` for one that does not exist."""
    try:
        yield
    except ValueError as exc:
        raise refusal(exc) from None


def register(registry: EndpointRegistry) -> None:
    registry.register("/canary/annotate", add_note, lane="work")
    registry.register("/canary/annotate/list", list_notes)
    registry.register("/canary/annotate/mentions", list_mentions)
    registry.register("/canary/measurement", measure, lane="work")
    registry.register("/canary/measurement/list", list_measurements)
