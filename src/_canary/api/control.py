# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Endpoints on requests and the server: a request's result, cancel, stop.

``/requests/{id}`` is a read.  Cancel and stop run in the server at once (the
``control`` lane: never queued behind work or reads).  Each authorizes the caller
itself: a request is read or cancelled by whoever submitted it, or by an ``admin``;
only an ``admin`` may stop the server.
"""

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from . import requests
from .dispatch import REQUEST_ID
from .dispatch import Context
from .dispatch import EndpointRegistry
from .dispatch import RequestError


class RequestRequest(BaseModel):
    """Request for /requests/{request_id}."""

    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(..., description="In the route: the request")


class CancelRequest(BaseModel):
    """Request for /requests/{request_id}/cancel."""

    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(..., description="In the route: the request to cancel")


class StopRequest(BaseModel):
    """Request for /server/stop (no fields)."""

    model_config = ConfigDict(extra="forbid")


def _owned(rid: str, ctx: Context, verb: str) -> tuple[Path, dict[str, Any]]:
    """Request *rid*'s directory and status, if the caller may *verb* it (theirs, or admin)."""
    if not REQUEST_ID.match(rid) or rid == ctx.id:
        raise RequestError(404, f"no request {rid!r}")
    directory = requests.request_dir(ctx.workspace_root, rid)
    status = requests.read_status(directory)
    if not directory.is_dir() or "owner" not in status:
        raise RequestError(404, f"no request {rid!r}")
    if status["owner"] != ctx.principal.key and not ctx.principal.may("admin"):
        raise RequestError(403, f"{ctx.principal.name} may not {verb} {rid}: it is not theirs")
    return directory, status


def show(request: RequestRequest, ctx: Context) -> dict[str, Any]:
    """A request's result document, or its ``status.json`` while it is unfinished (yours)."""
    directory, status = _owned(request.request_id, ctx, "read")
    try:
        return json.loads((directory / "result.json").read_text())
    except FileNotFoundError:
        return status


def cancel(request: CancelRequest, ctx: Context) -> dict[str, Any]:
    """Cancel a queued or running request (yours, or anyone's as an admin).

    ``{"id": ..., "state": ...}``: ``cancelling`` if it was unfinished, else its final state
    (cancelling a finished request changes nothing).  It ends ``cancelled`` (``499``).
    """
    rid = request.request_id
    directory, status = _owned(rid, ctx, "cancel")
    if (directory / "result.json").exists():
        return {"id": rid, "state": status.get("state")}
    (directory / "cancel").touch()  # the server's own marker: its loop and read lane act on it
    return {"id": rid, "state": "cancelling"}


def stop(request: StopRequest, ctx: Context) -> dict[str, Any]:
    """Stop the server (admin): the running work and reads end failed; queued work stays queued."""
    if not ctx.principal.may("admin"):
        raise RequestError(403, f"{ctx.principal.name} may not stop this server (no 'admin' scope)")
    if ctx.stop_server is None:
        raise RequestError(503, "this server cannot be stopped by a request")
    ctx.stop_server()
    return {"stopping": True}


def register(registry: EndpointRegistry) -> None:
    registry.register("/requests/{request_id}", show)
    registry.register("/requests/{request_id}/cancel", cancel, lane="control")
    registry.register("/server/stop", stop, lane="control")
