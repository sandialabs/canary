# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The /canary/log endpoint: ``canary log --json``, and ``canary log JOB`` for the output."""

from typing import Any

from _canary.app.logs import output_entry
from _canary.app.logs import session_log
from _canary.app.queries import operation_history
from _canary.app.query_helpers import job_row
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
    ``{"id", "name", "file", "text", "omitted"}``: the file (relative to the workspace),
    its text (``tail``: its last lines), and whether earlier lines were left out; an
    object keyed by job as named when more than one is named.  A job with no such output:
    ``404``.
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
        found = workspace.find(job=job)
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


def register(registry: EndpointRegistry) -> None:
    registry.register("/canary/log", log)
