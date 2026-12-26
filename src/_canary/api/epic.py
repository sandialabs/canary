# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The /canary/epic endpoints: a route for each ``canary epic`` command."""

import contextlib
from typing import Any
from typing import Generator

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from _canary.app import epic
from _canary.app.annotate import AnnotationRecord

from .dispatch import Context
from .dispatch import EndpointRegistry
from .dispatch import RequestError


class EpicListRequest(BaseModel):
    """Request for /canary/epic (no fields)."""

    model_config = ConfigDict(extra="forbid")


class EpicCreateRequest(BaseModel):
    """Request for /canary/epic/create."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(description="The title, one line")
    message: str = Field(default="", description="The description")


class EpicRequest(BaseModel):
    """Request that names an epic: /canary/epic/show, jobs and delete."""

    model_config = ConfigDict(extra="forbid")

    epic: str = Field(description="The epic's ID, or a prefix of it (e-5ec)")


class EpicEditRequest(EpicRequest):
    """Request for /canary/epic/edit."""

    title: str | None = Field(default=None, description="The new title")
    message: str | None = Field(default=None, description="The new description")


class EpicItemsRequest(EpicRequest):
    """Request for /canary/epic/add and /canary/epic/rm."""

    items: list[str] = Field(
        min_length=1, description="Tags, jobs (a name or ID) and other epics (an ID)"
    )


class EpicAnnotateRequest(EpicRequest):
    """Request for /canary/epic/annotate."""

    records: list[AnnotationRecord] = Field(
        min_length=1, description='The comments to add, each {"kind": K, "record": {...}}'
    )
    author: str | None = Field(
        default=None, description="Who comments (default: the server's user)"
    )


def overview(request: EpicListRequest, ctx: Context) -> list[dict[str, Any]]:
    """List the epics, each with how many of its jobs ran and their outcomes, as `canary epic
    --json` does."""
    return epic.overview(ctx.workspace)


def show(request: EpicRequest, ctx: Context) -> dict[str, Any]:
    """An epic, its members and its comments, as `canary epic show --json` prints them."""
    with epic_errors():
        return epic.show(ctx.workspace, request.epic)


def jobs(request: EpicRequest, ctx: Context) -> list[dict[str, Any]]:
    """The jobs of an epic, as `canary epic jobs --json` prints them.  To run some, send each
    ``id`` in the ``pathspec`` of /canary/run."""
    with epic_errors():
        return epic.jobs(ctx.workspace, request.epic)


def create(request: EpicCreateRequest, ctx: Context) -> dict[str, Any]:
    """Create an epic: ``{"epic": ID}``."""
    with epic_errors():
        return {"epic": epic.create(ctx.workspace, request.title, request.message).id}


def edit(request: EpicEditRequest, ctx: Context) -> dict[str, Any]:
    """Change an epic's title or description: ``{"epic": ID}``."""
    with epic_errors():
        changed = epic.edit(
            ctx.workspace, request.epic, title=request.title, description=request.message
        )
    return {"epic": changed.id}


def delete(request: EpicRequest, ctx: Context) -> dict[str, Any]:
    """Delete an epic.  Its jobs stay: ``{"epic": ID}``."""
    with epic_errors():
        return {"epic": epic.delete(ctx.workspace, request.epic).id}


def add(request: EpicItemsRequest, ctx: Context) -> dict[str, Any]:
    """Put items in an epic: ``{"epic": ID}``."""
    with epic_errors():
        return {"epic": epic.add(ctx.workspace, request.epic, request.items).id}


def rm(request: EpicItemsRequest, ctx: Context) -> dict[str, Any]:
    """Take items out of an epic: ``{"epic": ID}``."""
    with epic_errors():
        return {"epic": epic.remove(ctx.workspace, request.epic, request.items).id}


def annotate(request: EpicAnnotateRequest, ctx: Context) -> dict[str, Any]:
    """Comment on an epic: ``{"epic": ID}``."""
    with epic_errors():
        annotated = epic.annotate(ctx.workspace, request.epic, request.records, request.author)
    return {"epic": annotated.id}


@contextlib.contextmanager
def epic_errors() -> Generator[None, None, None]:
    """Answer ``404`` for an epic that does not exist and ``400`` for anything else refused."""
    try:
        yield
    except epic.NoSuchEpic as exc:
        raise RequestError(404, str(exc)) from None
    except ValueError as exc:
        raise RequestError(400, str(exc)) from None


def register(registry: EndpointRegistry) -> None:
    registry.register("/canary/epic", overview)
    registry.register("/canary/epic/show", show)
    registry.register("/canary/epic/jobs", jobs)
    registry.register("/canary/epic/create", create, lane="work")
    registry.register("/canary/epic/edit", edit, lane="work")
    registry.register("/canary/epic/delete", delete, lane="work")
    registry.register("/canary/epic/add", add, lane="work")
    registry.register("/canary/epic/rm", rm, lane="work")
    registry.register("/canary/epic/annotate", annotate, lane="work")
