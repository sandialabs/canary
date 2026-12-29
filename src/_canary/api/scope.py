# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``job`` and ``session``: the one way a request names jobs or a session.

The CLI's ``JOB``, ``SESSION`` and ``JOB@SESSION`` (:mod:`_canary.cli.scope`) are the body's
``job`` (a list) and ``session``.  An item of ``job`` is an ID prefix, a name, or a glob
pattern (``rod.*``); with ``session``, the request is about the jobs' runs in that session
(a name, a unique prefix, or ``LATEST``), and without ``job`` about the session.
"""

from typing import Any

from _canary.app.query_helpers import resolve_job_id as app_resolve_job_id
from _canary.app.query_helpers import resolve_session_dir
from _canary.app.scope import expand_job_patterns

from .dispatch import Context
from .dispatch import RequestError
from .models import ScopeRequest


def refusal(exc: Exception) -> RequestError:
    """The error answering a lookup that failed: ``400`` for an ambiguous name, prefix or
    session, else ``404``."""
    text = str(exc.args[0] if exc.args else exc).strip("'\"")
    return RequestError(400 if "ambiguous" in text else 404, text)


def session_name(session: str, ctx: Context) -> str:
    """The full name of *session* (a name, a unique prefix, or ``LATEST``); ``404`` if it
    names none, ``400`` if it names several."""
    try:
        return resolve_session_dir(ctx.workspace, session).name
    except FileNotFoundError:
        raise RequestError(404, "the workspace has no sessions") from None
    except ValueError as exc:
        raise refusal(exc) from None


def resolve_job_id(job: str, ctx: Context) -> str:
    """The full spec ID of *job* (a name, else an ID prefix); ``400`` if ambiguous, ``404``
    if unknown."""
    try:
        return app_resolve_job_id(ctx.workspace, job)
    except ValueError as exc:
        raise refusal(exc) from None


def named_jobs(request: ScopeRequest, ctx: Context) -> list[str]:
    """The jobs *request* names, in order, each pattern replaced by the IDs it matches
    (``404`` if it matches none); an item that is no pattern stays as named."""
    jobs = list(request.job or [])
    try:
        return expand_job_patterns(ctx.workspace, jobs)
    except ValueError as exc:
        raise refusal(exc) from None


def keyed(values: dict[str, Any], several: bool) -> Any:
    """*values*, by job as named, when the request named *several* jobs; else the one value."""
    return values if several else next(iter(values.values()))
