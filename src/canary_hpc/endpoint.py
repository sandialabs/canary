# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``/canary/hpc/run``: ``canary hpc run`` as a request-server endpoint.

Registered through ``canary_addendpoint`` (see ``canary_hpc/__init__.py``).  Like
``/canary/run`` it takes the command's options (:class:`~canary_hpc.app.HPCRunOptions`) and
calls the same application function as ``canary hpc run`` (:func:`canary_hpc.app.run`).
"""

from typing import Any

from _canary.api.dispatch import Context
from _canary.api.work import check_run_paths
from _canary.api.work import preview_result
from _canary.api.work import run_result
from _canary.api.work import start_run

from . import app


def hpc_run(request: app.HPCRunOptions, ctx: Context) -> dict[str, Any]:
    """Run tests through an HPC scheduler, as ``canary hpc run`` does: ``{"exit_code": N}``.

    ``session_error`` is there too if canary crashed in the session (see ``run_result``).
    """
    start_run()
    check_run_paths(request.pathspec, ctx, paths_first=request.wipe)
    if request.dry_run:
        return preview_result(request, app.preview)
    return run_result(ctx, lambda: app.run(request))
