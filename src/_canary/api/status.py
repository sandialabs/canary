# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The /canary/status endpoint: ``canary status --json``."""

from typing import Any

from _canary.app.status import check_outcomes
from _canary.app.status import status_records

from .dispatch import Context
from .dispatch import EndpointRegistry
from .dispatch import RequestError
from .models import StatusRequest
from .roots import publish
from .roots import publish_paths
from .scope import named_jobs
from .scope import refusal


def status(request: StatusRequest, ctx: Context) -> list[dict[str, Any]]:
    """The job records of the jobs that did not pass, as `canary status --json` prints them.

    ``job`` names jobs (every one is listed, whatever its outcome), ``session`` takes the
    jobs of a session (with ``job``, their runs there), ``outcome`` chooses the jobs by
    outcome or category (``"all"``), ``group`` returns the failure groups of the jobs that
    did not pass instead, and ``full_ids`` the full 64-character IDs.
    """
    outcomes = None
    if request.outcome is not None:
        names = request.outcome.split(",") if isinstance(request.outcome, str) else request.outcome
        try:
            outcomes = check_outcomes(names)
        except ValueError as exc:
            raise RequestError(400, f"outcome: {exc}") from None
    jobs = named_jobs(request, ctx) if request.job else None
    try:
        records = status_records(
            ctx.workspace,
            jobs=jobs,
            session=request.session,
            outcomes=outcomes,
            group=request.group,
            full_ids=request.full_ids,
        )
    except (LookupError, ValueError, FileNotFoundError) as exc:
        raise refusal(exc) from None
    return publish_paths(records, ctx) if request.group else publish(records, ctx)


def register(registry: EndpointRegistry) -> None:
    registry.register("/canary/status", status)
