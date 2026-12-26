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

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field

from _canary import config
from _canary.app.add import AddOptions
from _canary.app.add import add as app_add
from _canary.app.annotate import AnnotateOptions
from _canary.app.annotate import AnnotationRecord
from _canary.app.annotate import RunNotDone
from _canary.app.annotate import annotate as app_annotate
from _canary.app.options import description
from _canary.app.pathspec import ScanPathsRequest
from _canary.app.pathspec import resolve_pathspec
from _canary.app.pathspec import resolve_scanpaths
from _canary.app.rebaseline import RebaselineOptions
from _canary.app.rebaseline import rebaseline as app_rebaseline
from _canary.app.run import Preview
from _canary.app.run import RunOptions
from _canary.app.run import preview as app_preview
from _canary.app.run import run as app_run
from _canary.app.selection import SelectionExists
from _canary.app.selection import TagOptions
from _canary.app.selection import delete_selection as app_delete_selection
from _canary.app.selection import rename_selection as app_rename_selection
from _canary.app.selection import tag as app_tag
from _canary.config import ConfigError
from _canary.persistence.database import NotASelection
from _canary.stop import SessionTerminated
from _canary.stop import StopExecution
from _canary.util import logging

from .dispatch import Context
from .dispatch import EndpointRegistry
from .dispatch import RequestError
from .models import ScopeRequest
from .roots import check_paths
from .roots import scanned_paths
from .scope import named_jobs
from .scope import resolve_job_id
from .scope import session_name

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
        return 9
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


def preview_result(
    request: RunOptions, preview: Callable[[Any], Preview] = app_preview
) -> dict[str, Any]:
    """What the run *request* would run (``dry_run``), as *preview* finds it: ``{"exit_code":
    0, "jobs": [{"id", "name", "last"}, ...], "excluded": {reason: count}}``; nothing runs or
    is stored."""
    try:
        found = preview(request)
    except ValueError as exc:
        raise RequestError(400, str(exc)) from None
    return {"exit_code": 0, "jobs": found.jobs, "excluded": found.excluded}


def check_run_paths(pathspec: list[str], ctx: Context, *, paths_first: bool = False) -> None:
    """Refuse a pathspec that does not resolve (``400``), or names a path outside the
    workspace and the allowed roots (``403``)."""
    try:
        request = resolve_pathspec(pathspec, paths_first=paths_first)
    except ValueError as exc:
        raise RequestError(400, str(exc)) from None
    if isinstance(request, ScanPathsRequest):
        check_paths(scanned_paths(request.value), ctx)


def run(request: RunOptions, ctx: Context) -> dict[str, Any]:
    """Run tests, as ``canary run`` does: ``{"exit_code": N}`` (see :func:`run_result`)."""
    start_run()
    check_run_paths(request.pathspec, ctx, paths_first=request.wipe)
    if request.dry_run:
        return preview_result(request)
    return run_result(ctx, lambda: app_run(request))


def add(request: AddOptions, ctx: Context) -> dict[str, Any]:
    """Add the tests under *pathspec* (relative to the request's cwd), as ``canary add`` does."""
    try:
        scanpaths = resolve_scanpaths(request.pathspec)
    except ValueError as exc:
        raise RequestError(400, str(exc)) from None
    check_paths(scanned_paths(scanpaths), ctx)
    return {"added": len(app_add(request, ctx.workspace))}


class TagRequest(BaseModel):
    """Request for /canary/tag: the options of ``canary tag``."""

    model_config = ConfigDict(extra="forbid")

    tag: str | None = Field(
        default=None,
        min_length=1,
        description="Name the matching tests 'tag' (with delete: the tag to delete; with move: "
        "its new name) [default: list the tags]",
    )
    keywords: list[str] = Field(
        default_factory=list, description=description(TagOptions, "keywords")
    )
    owners: list[str] = Field(default_factory=list, description=description(TagOptions, "owners"))
    parameter: str | None = Field(default=None, description=description(TagOptions, "parameter"))
    regex: str | None = Field(default=None, description=description(TagOptions, "regex"))
    pathspec: list[str] = Field(
        default_factory=list, description=description(TagOptions, "pathspec")
    )
    force: bool = Field(default=False, description=description(TagOptions, "force"))
    delete: bool = Field(default=False, description="Delete the tag")
    move: str | None = Field(default=None, description="Rename this tag to tag")
    message: str | None = Field(default=None, description=description(TagOptions, "message"))


def tag(request: TagRequest, ctx: Context) -> Any:
    """Create, rename or delete a tag, or list the tags: `canary tag`.

    ``tag`` with a ``pathspec`` or filters (``keywords``, ``owners``, ``parameter``,
    ``regex``), and ``force``, creates it: ``{"tag", "selected": N}`` (``409`` if it exists
    and not ``force``).  A ``message`` alone replaces that of a tag that exists.  With
    ``delete``: ``{"deleted": tag}``; with ``move`` (the old name): ``{"renamed": old, "to":
    tag}``; ``404`` for a tag that is not there.  Without ``tag``: ``{"tags": [...]}``, each
    ``{"tag", "tests", "created_on", "metadata"}``.
    """
    if request.tag is None:
        if request.delete or request.move:
            raise RequestError(400, "name the tag to delete, or the new name of the tag to move")
        return {"tags": list_tags(ctx)}
    if request.delete and request.move:
        raise RequestError(400, "delete and move cannot be combined")
    if (request.delete or request.move) and (request.pathspec or request.message):
        raise RequestError(400, "delete and move take tag names only")
    if request.delete:
        with selection_errors():
            app_delete_selection(request.tag, ctx.workspace)
        return {"deleted": request.tag}
    if request.move:
        with selection_errors():
            app_rename_selection(request.move, request.tag, ctx.workspace)
        return {"renamed": request.move, "to": request.tag}
    check_run_paths(request.pathspec, ctx)
    try:
        options = TagOptions(
            tag=request.tag,
            keywords=request.keywords,
            owners=request.owners,
            parameter=request.parameter,
            regex=request.regex,
            pathspec=request.pathspec,
            force=request.force,
            message=request.message,
        )
        with selection_errors():
            specs = app_tag(options, ctx.workspace)
    except ValueError as exc:
        raise RequestError(400, str(exc)) from None
    return {"tag": request.tag, "selected": len(specs)}


def list_tags(ctx: Context) -> list[dict[str, Any]]:
    """Each tag with the number of tests it names, when it was made, and how."""
    db = ctx.workspace.db
    tags = []
    for name, count in db.tag_counts().items():
        metadata = dict(db.get_selection_metadata(name))
        created = metadata.pop("created_on", None)
        tags.append({"tag": name, "tests": count, "created_on": created, "metadata": metadata})
    return tags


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


class AnnotateRequest(ScopeRequest):
    """Request for /canary/annotate: the options of ``canary annotate``, and the jobs."""

    records: list[AnnotationRecord] = Field(
        default_factory=list, description=description(AnnotateOptions, "records")
    )
    measurements: dict[str, Any] = Field(
        default_factory=dict, description=description(AnnotateOptions, "measurements")
    )
    replace: bool = Field(default=False, description=description(AnnotateOptions, "replace"))
    author: str | None = Field(default=None, description=description(AnnotateOptions, "author"))


def annotate(request: AnnotateRequest, ctx: Context) -> dict[str, Any]:
    """Add records and measurements to the finished run of each *job* (its latest, or *session*'s).

    Its data is ``{"records": [...], "jobs": {...}}``: the records added (a ``measurement``
    record for each measurement), all together and as ``jobs``, by job as named.  ``400`` without a job or anything to add, ``404`` for an unknown job or a
    job without a result there, ``409`` for a run that is not done.  A measurement already
    recorded is kept, unless *replace*, and is not an error.
    """
    if not request.job:
        raise RequestError(400, "give the jobs whose runs to annotate")
    session = session_name(request.session, ctx) if request.session is not None else None
    jobs = named_jobs(request, ctx)
    ids = {job: resolve_job_id(job, ctx) for job in jobs}
    added: dict[str, list[dict[str, Any]]] = {}
    for job, spec_id in ids.items():
        options = AnnotateOptions(
            records=request.records,
            measurements=request.measurements,
            replace=request.replace,
            author=request.author,
            job=spec_id,
            session=session,
        )
        try:
            added[job] = app_annotate(options, ctx.workspace)
        except RunNotDone as exc:
            raise RequestError(409, str(exc)) from None
        except LookupError as exc:
            raise RequestError(404, str(exc)) from None
        except ValueError as exc:  # nothing to add
            raise RequestError(400, str(exc)) from None
    return {"records": [r for records in added.values() for r in records], "jobs": added}


def register(registry: EndpointRegistry) -> None:
    registry.register("/canary/annotate", annotate, lane="work")
    registry.register("/canary/run", run, lane="work")
    registry.register("/canary/add", add, lane="work")
    registry.register("/canary/tag", tag, lane="work")
    registry.register("/canary/rebaseline", rebaseline, lane="work")
