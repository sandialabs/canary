# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The /canary/log endpoint: ``canary log --json``, and ``canary log -j`` for the output."""

from typing import Any

from _canary.app.info import meta_runs
from _canary.app.logs import output_entry
from _canary.app.logs import session_log
from _canary.app.queries import operation_history
from _canary.app.query_helpers import job_row
from _canary.app.query_helpers import resolve_job_id
from _canary.app.query_helpers import row_exec_dir

from .dispatch import Context
from .dispatch import EndpointRegistry
from .dispatch import RequestError
from .models import LogRequest
from .roots import public_path
from .roots import publish_paths
from .scope import keyed
from .scope import named_jobs
from .scope import refusal


def log(request: LogRequest, ctx: Context) -> Any:
    """What `canary log --json` prints, and a job's output.

    Without ``job`` or ``session``: the operation history, as a list (``tail``: the last
    operations).  ``session``: the records canary logged for the session, as a list
    (``tail``: the last records).  ``job``: each job's output (``error``: its stderr),
    ``{"id", "name", "path", "text", "omitted"}``: the file (relative to the workspace),
    its text (``tail``: its last lines), and whether earlier lines were left out; an
    object keyed by job as named when more than one is named.  A job with no such output:
    ``404``.  A meta job has no output: ``{"id", "name", "runs"}``, every run of the jobs
    below it, oldest first (``tail``: the last runs), as ``canary log -j META --json``.
    """
    if request.job:
        jobs = named_jobs(request, ctx)
        found = {job: job_output(job, request, ctx) for job in jobs}
        return keyed(found, len(jobs) > 1)
    if request.error:
        raise RequestError(400, "error needs job: it is a job's stderr")
    if request.session is not None:
        return session_records(request, ctx)
    history = operation_history(ctx.workspace)
    if request.tail is not None:
        history = history[-request.tail :] if request.tail > 0 else []
    return publish_paths(history, ctx)


def session_records(request: LogRequest, ctx: Context) -> list[dict[str, Any]]:
    """The records canary logged for ``request.session``, the last ``tail`` of them."""
    assert request.session is not None
    try:
        records = session_log(request.session, ctx.workspace)
    except (LookupError, ValueError, FileNotFoundError) as exc:
        raise refusal(exc) from None
    if request.tail is not None:
        return records.tail(request.tail)[0]
    return list(records.records())


def job_output(job: str, request: LogRequest, ctx: Context) -> dict[str, Any]:
    """The stdout (``error``: stderr) of *job*'s latest run, or of its run in ``session``."""
    workspace = ctx.workspace
    try:
        if (job_id := resolve_job_id(workspace, job)) in workspace.db.meta_ids():
            return meta_output(job, job_id, request, ctx)
        found = workspace.find(job=job_id)
        run_dir = (
            row_exec_dir(workspace, job_row(workspace, job, request.session))
            if request.session is not None
            else None
        )
    except (LookupError, ValueError, FileNotFoundError) as exc:
        raise refusal(exc) from None
    name = found.stderr if request.error else found.stdout
    if name is None:
        raise RequestError(404, f"{job}: has no separate stderr; it is in its output")
    path = run_dir / name if run_dir is not None else found.workspace.joinpath(name)
    if not path.is_file():
        raise RequestError(404, f"{job}: no {'stderr' if request.error else 'output'} yet")
    entry = output_entry(found.id, found.name, path, request.tail)
    return entry | {"file": public_path(entry["file"], ctx)}


def meta_output(job: str, job_id: str, request: LogRequest, ctx: Context) -> dict[str, Any]:
    """The runs of the jobs below the meta job *job_id* (*job* as named)."""
    if request.session is not None:
        raise RequestError(400, f"{job}: a meta job does not run in a session")
    if request.error:
        raise RequestError(400, f"{job}: a meta job has no stderr; it lists the runs below it")
    runs = meta_runs(ctx.workspace, job_id)
    if request.tail is not None:
        runs = runs[-request.tail :] if request.tail > 0 else []
    name = ctx.workspace.db.load_specs([job_id])[0].name
    return {"id": job_id, "name": name, "runs": publish_paths(runs, ctx)}


def register(registry: EndpointRegistry) -> None:
    registry.register("/canary/log", log)
