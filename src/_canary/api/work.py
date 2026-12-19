# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Work endpoints.  Each runs in the worker child (:mod:`_canary.service.fs.worker`).

Each works through the application layer and returns the result's data.  ``/canary/run``
sets the worker up for a run (:func:`start_run`) and runs its options; its data is
``{"exit_code": N}`` (:func:`exit_code`).  ``canary_hpc``'s ``/canary/hpc/run`` does the
same with ``canary_hpc.app.run``.
"""

import argparse
import contextlib
import os
from typing import Any
from typing import Callable
from typing import Generator

from _canary import config
from _canary.app.add import AddOptions
from _canary.app.add import add as app_add
from _canary.app.annotate import AnnotateOptions
from _canary.app.annotate import RunNotDone
from _canary.app.annotate import annotate as app_annotate
from _canary.app.pathspec import ScanPathsRequest
from _canary.app.pathspec import resolve_pathspec
from _canary.app.pathspec import resolve_scanpaths
from _canary.app.rebaseline import RebaselineOptions
from _canary.app.rebaseline import rebaseline as app_rebaseline
from _canary.app.run import RunOptions
from _canary.app.run import run as app_run
from _canary.app.selection import SelectionExists
from _canary.app.selection import SelectOptions
from _canary.app.selection import delete_selection as app_delete_selection
from _canary.app.selection import rename_selection as app_rename_selection
from _canary.app.selection import select as app_select
from _canary.config import ConfigError
from _canary.persistence.database import NotASelection
from _canary.stop import SessionTerminated
from _canary.stop import StopExecution
from _canary.util import logging

from .dispatch import Context
from .dispatch import EndpointRegistry
from .dispatch import RequestError
from .models import DeleteSelectionRequest
from .models import RenameSelectionRequest
from .query import _session
from .query import resolve_job_id
from .roots import check_paths
from .roots import scanned_paths

logger = logging.get_logger(__name__)


def start_run() -> None:
    """Set the worker up for a run as canary's start-up would, with no command line.

    The server's command line is not the request's, and a request has none:
    ``config.getoption`` answers only what the operation installs (a plugin command's
    options) and the bootstrap options.  The request's
    ``canaryhooks.py`` (its cwd) is loaded here, so its session hooks run and an import
    error fails the request instead of being skipped.
    """
    config.set_options(argparse.Namespace())
    config.apply_main_options()
    for spec in config.session_plugins:
        config.pluginmanager.consider_plugin_spec(spec)


def exit_code(session: Callable[[], int]) -> int:
    """Run *session* and return canary's exit code for it.

    The codes ``canary`` gives the exceptions a session ends with (see
    ``_canary.main.console_main``); a configuration error is the caller's (``400``).
    """
    try:
        return session()
    except StopExecution as exc:
        (logger.info if exc.exit_code == 0 else logger.error)(exc.message)
        return exc.exit_code
    except TimeoutError as exc:
        logger.error(exc.args[0] if exc.args else "timed out")
        return 4
    except SessionTerminated as exc:
        logger.error(f"Terminated by {exc.signame}.")
        return 128 + exc.signum
    except ConfigError as exc:
        raise RequestError(400, str(exc)) from None


def run_result(ctx: Context, session: Callable[[], int]) -> dict[str, Any]:
    """Run *session*: ``{"exit_code": N}``, with what the exit code does not show.

    ``session_error`` if canary crashed in it (its jobs are left cancelled or unfinished;
    the session's ``session.lock`` says why), and ``pass_with_errors``, the number of jobs
    that passed but whose finish hook failed (they pass, so the exit code omits them).
    """
    before = ctx.workspace.latest_session()
    data: dict[str, Any] = {"exit_code": exit_code(session)}
    latest = ctx.workspace.latest_session()
    if latest is not None and latest != before:
        found = ctx.workspace.db.get_session(latest) or {"state": {}}
        if error := found["state"].get("error"):
            data["session_error"] = error
        counts = ctx.workspace.db.get_outcome_counts_for_session(latest)
        if n := counts.get("PASS_WITH_ERRORS"):
            data["pass_with_errors"] = n
    return data


def check_run_paths(pathspec: list[str], ctx: Context) -> None:
    """Refuse a run whose pathspec does not resolve (``400``), or scans outside the
    workspace and the allowed roots (``403``)."""
    try:
        request = resolve_pathspec(pathspec)
    except ValueError as exc:
        raise RequestError(400, str(exc)) from None
    if isinstance(request, ScanPathsRequest):
        check_paths(scanned_paths(request.value), ctx)


def run(request: RunOptions, ctx: Context) -> dict[str, Any]:
    """Run tests, as ``canary run`` does: ``{"exit_code": N}`` (see :func:`run_result`)."""
    start_run()
    check_run_paths(request.pathspec, ctx)
    return run_result(ctx, lambda: app_run(request))


def add(request: AddOptions, ctx: Context) -> dict[str, Any]:
    """Add the tests under *pathspec* (relative to the request's cwd), as ``canary add`` does."""
    try:
        scanpaths = resolve_scanpaths(request.pathspec)
    except ValueError as exc:
        raise RequestError(400, str(exc)) from None
    check_paths(scanned_paths(scanpaths), ctx)
    return {"added": len(app_add(request, ctx.workspace))}


def collect(request: AddOptions, ctx: Context) -> dict[str, Any]:
    """Deprecated: ``/canary/add``, whose ``added`` this returns as ``collected``."""
    return {"collected": add(request, ctx)["added"]}


def select(request: SelectOptions, ctx: Context) -> dict[str, Any]:
    """Create the selection *tag*: from *pathspec*'s tests, *from_tag*'s, or all tests."""
    if request.pathspec:
        try:
            scanpaths = resolve_scanpaths(request.pathspec)
        except ValueError as exc:
            raise RequestError(400, str(exc)) from None
        check_paths(scanned_paths(scanpaths), ctx)
    check_paths([os.path.abspath(p) for p in request.from_root], ctx)
    with selection_errors():
        specs = app_select(request, ctx.workspace)
    return {"tag": request.tag, "selected": len(specs)}


def delete_selection(request: DeleteSelectionRequest, ctx: Context) -> dict[str, Any]:
    """Delete the selection *tag*."""
    with selection_errors():
        app_delete_selection(request.tag, ctx.workspace)
    return {"deleted": request.tag}


def rename_selection(request: RenameSelectionRequest, ctx: Context) -> dict[str, Any]:
    """Rename the selection *old* to *new*."""
    with selection_errors():
        app_rename_selection(request.old, request.new, ctx.workspace)
    return {"renamed": request.old, "to": request.new}


@contextlib.contextmanager
def selection_errors() -> Generator[None, None, None]:
    """A missing selection is ``404``; one that exists where it may not, ``409``."""
    try:
        yield
    except NotASelection as exc:
        raise RequestError(404, str(exc)) from None
    except SelectionExists as exc:
        raise RequestError(409, str(exc)) from None


def rebaseline(request: RebaselineOptions, ctx: Context) -> dict[str, Any]:
    """Rebaseline *targets* (job ids or names, or results directories)."""
    check_paths([t for t in request.targets if os.path.exists(t)], ctx)  # results dirs
    return {"rebaselined": app_rebaseline(request, ctx.workspace)}


def annotate(request: AnnotateOptions, ctx: Context) -> dict[str, Any]:
    """Add records and measurements to *job*'s finished run (its latest, or *session*'s).

    Its data is ``{"records": [...]}``, the records added (a ``measurement`` record for
    each measurement).  ``400`` without a job or anything to add, ``404`` for an unknown
    job or a job without a result there, ``409`` for a run that is not done.  A
    measurement already recorded is kept, unless *replace*, and is not an error.
    """
    if request.job is None:
        raise RequestError(400, "give the job whose run to annotate")
    request.job = resolve_job_id(request.job, ctx)
    if request.session is not None:
        request.session = _session(request.session, ctx)
    try:
        return {"records": app_annotate(request, ctx.workspace)}
    except RunNotDone as exc:
        raise RequestError(409, str(exc)) from None
    except LookupError as exc:
        raise RequestError(404, str(exc)) from None
    except ValueError as exc:  # nothing to add
        raise RequestError(400, str(exc)) from None


def register(registry: EndpointRegistry) -> None:
    registry.register("/canary/annotate", annotate, lane="work")
    registry.register("/canary/run", run, lane="work")
    registry.register("/canary/add", add, lane="work")
    registry.register("/canary/collect", collect, lane="work")
    registry.register("/canary/select", select, lane="work")
    registry.register("/canary/selection/delete", delete_selection, lane="work")
    registry.register("/canary/selection/rename", rename_selection, lane="work")
    registry.register("/canary/rebaseline", rebaseline, lane="work")
