# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The /canary/query endpoint: ``canary query``."""

import json
from typing import Any

from _canary.app import query_helpers as qh
from _canary.app.info import meta_record
from _canary.app.query_helpers import clean
from _canary.core.job import unnest_measurements
from _canary.util.query_data import list_json_object_paths
from _canary.util.query_data import query_json
from _canary.workspace.session import lock_from_index

from .dispatch import Context
from .dispatch import EndpointRegistry
from .dispatch import RequestError
from .models import QueryRequest
from .roots import publish_paths
from .scope import keyed
from .scope import named_jobs
from .scope import refusal


def query(request: QueryRequest, ctx: Context) -> Any:
    """The record of jobs or a session, or part of it, as `canary query` prints it.

    ``job``: each job's record (its latest run's ``testcase.lock``, with measurements by
    name and, under ``env``, its ``env.json``); with ``session``, of its run there.
    ``session`` alone: the session's record.  ``path`` selects part of it
    (``status.outcome``, ``measurements.flux``, ``env.HOME``), ``list`` lists the keys under
    ``path`` instead, ``clean`` strips the ``__type__`` wrappers.  An object keyed by job
    as named when more than one is named.  The paths a record holds (``spec.file_root``,
    ``root_at_creation``, ...) are relative to the workspace.
    """
    if not request.job:
        if request.session is None:
            raise RequestError(400, "name a job with job or a session with session")
        return session_value(request, ctx)
    jobs = named_jobs(request, ctx)
    values = {job: job_value(job, request, ctx) for job in jobs}
    return keyed(values, len(jobs) > 1)


def select(data: Any, request: QueryRequest, ctx: Context) -> Any:
    """The part of *data* at ``request.path`` (its keys with ``list``); ``404`` if there is none."""
    data = publish_paths(clean(data) if request.clean else data, ctx)
    try:
        if request.list:
            return list_json_object_paths(data, request.path)
        return query_json(data, request.path)
    except (LookupError, TypeError) as exc:
        raise RequestError(404, str(exc.args[0] if exc.args else exc).strip("'\"")) from None


def job_value(job: str, request: QueryRequest, ctx: Context) -> Any:
    """What ``canary query -j JOB`` prints for *job*."""
    try:
        if (job_id := qh.resolve_job_id(ctx.workspace, job)) in ctx.workspace.db.meta_ids():
            if request.session is not None:
                raise RequestError(400, f"{job}: a meta job does not run in a session")
            return select(meta_record(ctx.workspace, job_id), request, ctx)
        lockfile = qh.job_lockfile(ctx.workspace, job, session=request.session)
    except (LookupError, ValueError, FileNotFoundError) as exc:
        raise refusal(exc) from None
    data = json.loads(lockfile.read_text())
    # By name, also from an older lock (which stored them under "data").
    if isinstance(measurements := data.get("measurements"), dict):
        data["measurements"] = unnest_measurements(measurements)
    path = request.path.lstrip(".")
    if path == "env" or path.startswith(("env.", "env[")):
        env_file = lockfile.parent / "env.json"
        if not env_file.exists():
            raise RequestError(404, f"{job}: no env.json")
        data["env"] = json.loads(env_file.read_text())
    return select(data, request, ctx)


def session_value(request: QueryRequest, ctx: Context) -> Any:
    """What ``canary query -s SESSION`` prints."""
    assert request.session is not None
    try:
        session_dir = qh.resolve_session_dir(ctx.workspace, request.session)
    except (LookupError, ValueError, FileNotFoundError) as exc:
        raise refusal(exc) from None
    data = lock_from_index(ctx.workspace.db, session_dir.name)
    if data is None:
        raise RequestError(404, f"{session_dir.name}: no session record")
    return select(data, request, ctx)


def register(registry: EndpointRegistry) -> None:
    registry.register("/canary/query", query)
