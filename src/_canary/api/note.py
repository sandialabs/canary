# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""/canary/annotate, /canary/annotate/list and /canary/measurement: ``canary annotate`` and
``canary measurement``, each on an object that the request names."""

import contextlib
from typing import Any
from typing import Generator

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from _canary.app import annotate
from _canary.app import measurement
from _canary.core.note import Note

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


class MeasurementRequest(BaseModel):
    """Request for /canary/measurement."""

    model_config = ConfigDict(extra="forbid")

    object: str = Field(description="The job, as job:ID (a unique prefix is enough)")
    measurements: dict[str, Any] = Field(description="The measurements, by name")
    replace: bool = Field(default=False, description="Replace measurements already recorded")


def list_notes(request: NotesRequest, ctx: Context) -> list[Note]:
    """The notes on a job (those on its runs too), a session or an epic, oldest first."""
    with object_errors():
        on, on_id = annotate.resolve_object(ctx.workspace, request.object)
    return ctx.workspace.db.notes(on, on_id)


def add_note(request: AnnotateRequest, ctx: Context) -> dict[str, Any]:
    """Add a note to a job, a session or an epic: ``{"note": {...}}``."""
    with object_errors():
        on, on_id = annotate.resolve_object(ctx.workspace, request.object)
    try:
        note = annotate.add_note(ctx.workspace, on, on_id, request.text, request.author)
    except ValueError as exc:  # no text, or canary's name
        raise RequestError(400, str(exc)) from None
    return {"note": note}


def measure(request: MeasurementRequest, ctx: Context) -> dict[str, Any]:
    """Add measurements to a job's latest run.

    Its data is ``{"records": [...]}``, a ``measurement`` record for each one added.  A measurement
    already recorded is kept, unless *replace*, and is not an error.  ``404`` for an unknown job or
    one without a result, ``409`` for a run that is not done.
    """
    with object_errors():
        job_id = measurement.resolve_job(ctx.workspace, request.object)
    try:
        added = measurement.measure_finished_run(
            ctx.workspace, job_id, request.measurements, replace=request.replace
        )
    except measurement.RunNotDone as exc:
        raise RequestError(409, str(exc)) from None
    except LookupError as exc:
        raise RequestError(404, str(exc)) from None
    except ValueError as exc:  # no measurements, or one with no name
        raise RequestError(400, str(exc)) from None
    return {"records": added}


@contextlib.contextmanager
def object_errors() -> Generator[None, None, None]:
    """Answer ``400`` for an object that has none of the forms or is ambiguous, and ``404`` for one
    that does not exist."""
    try:
        yield
    except annotate.InvalidObject as exc:
        raise RequestError(400, str(exc)) from None
    except ValueError as exc:
        raise refusal(exc) from None


def register(registry: EndpointRegistry) -> None:
    registry.register("/canary/annotate", add_note, lane="work")
    registry.register("/canary/annotate/list", list_notes)
    registry.register("/canary/measurement", measure, lane="work")
