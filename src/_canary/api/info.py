# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The /canary/info endpoint: ``canary info --json``."""

from typing import Any

from _canary.app.info import job_info
from _canary.app.info import session_info
from _canary.app.info import tag_info
from _canary.app.info import workspace_info
from _canary.persistence.database import NotASelection

from .dispatch import Context
from .dispatch import EndpointRegistry
from .dispatch import RequestError
from .models import InfoRequest
from .roots import publish_paths
from .scope import keyed
from .scope import named_jobs
from .scope import refusal


def info(request: InfoRequest, ctx: Context) -> Any:
    """The workspace, a tag, a session or jobs, as `canary info --json` prints them.

    Without a body: the workspace (its test roots, tags and ``sessions``).  ``tag``: the
    tag and the specs in it.  ``session``: the session and the tree of its jobs.  ``job``:
    each job, its definition and its runs (with ``session``, its run there); an object
    keyed by job as named when more than one is named.
    """
    workspace = ctx.workspace
    if request.tag is not None:
        if request.job or request.session:
            raise RequestError(400, "tag cannot be combined with job or session")
        try:
            return publish_paths(tag_info(workspace, request.tag), ctx)
        except NotASelection as exc:
            raise RequestError(404, str(exc)) from None
    try:
        if request.job:
            jobs = named_jobs(request, ctx)
            found = {job: job_info(workspace, job, request.session) for job in jobs}
            return publish_paths(keyed(found, len(jobs) > 1), ctx)
        if request.session is not None:
            return publish_paths(session_info(workspace, request.session), ctx)
        return publish_paths(workspace_info(workspace), ctx)
    except (LookupError, ValueError, FileNotFoundError) as exc:
        raise refusal(exc) from None


def register(registry: EndpointRegistry) -> None:
    registry.register("/canary/info", info)
