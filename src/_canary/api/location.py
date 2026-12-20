# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The /canary/location endpoint: ``canary location``."""

from typing import Any

from _canary.app.paths import locate
from _canary.app.paths import locate_session

from .dispatch import Context
from .dispatch import EndpointRegistry
from .dispatch import RequestError
from .models import LocationRequest
from .roots import public_path
from .scope import keyed
from .scope import named_jobs
from .scope import refusal


def location(request: LocationRequest, ctx: Context) -> Any:
    """Where jobs' files are, or a session's directory, as `canary location` prints it.

    ``job``: each job's working directory (``selector`` ``workdir``, the default), log file
    (``log``), input file (``input``) or the directory holding it (``source``); with
    ``session``, in that session's run.  ``session`` alone: the session's directory.  A path
    string, or an object keyed by job as named when more than one is named.  Paths are
    relative to the workspace (or ``name:path`` under an allowed root).
    """
    selector = request.selector
    if not request.job:
        if request.session is None:
            raise RequestError(400, "name a job with job or a session with session")
        if selector is not None:
            raise RequestError(
                400, f"selector {selector}: not applicable to a session; it locates a job's file"
            )
        try:
            item = locate_session(request.session, start=ctx.workspace_root)
        except (LookupError, ValueError, FileNotFoundError) as exc:
            raise refusal(exc) from None
        return public_path(item["path"], ctx)
    jobs = named_jobs(request, ctx)
    try:
        items = locate(
            jobs,
            show_input=selector == "input",
            show_source_dir=selector == "source",
            show_log=selector == "log",
            remap=request.remap != "none",
            session=request.session,
            start=ctx.workspace_root,
        )
    except (LookupError, ValueError, FileNotFoundError) as exc:
        raise refusal(exc) from None
    found = {job: public_path(item["path"], ctx) for job, item in zip(jobs, items)}
    return keyed(found, len(jobs) > 1)


def register(registry: EndpointRegistry) -> None:
    registry.register("/canary/location", location)
