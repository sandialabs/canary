# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Replay hooks against stored Canary results: ``canary runhook``."""

from __future__ import annotations

import copy
import datetime
from dataclasses import dataclass
from typing import Any

from .. import config
from ..core import jobjournal
from ..core.job import Measurements
from ..engine import rerun
from ..engine.rerun import RerunRule
from ..engine.rerun import StrategyType
from ..engine.selector import RuntimeSelector
from ..plugins import canaryconf
from ..util import logging
from ..workspace.session import Session
from ..workspace.workspace import Workspace
from .options import field
from .pathspec import RequestNode
from .pathspec import ScanPathsRequest
from .pathspec import resolve_pathspec
from .query_helpers import resolve_job_id
from .query_helpers import resolve_session_dir
from .rebaseline import _jobs_from_result_rows
from .rebaseline import filter_jobs_by_keywords

logger = logging.get_logger(__name__)

FINISH = "canary_runtest_finish"
SESSIONFINISH = "canary_session_finish"


@dataclass
class RunHookOptions:
    """Which stored results to replay ``canary_runtest_finish`` against."""

    items: list[str] = field(
        default_factory=list, description="View paths or a tag (default: the jobs of *session*)"
    )
    jobs: list[str] = field(
        default_factory=list,
        description="Jobs to replay on, each an ID prefix or a name: their latest runs, or "
        "with *session* their runs there",
    )
    keywords: list[str] = field(
        default_factory=list,
        description="Restrict hook replay to stored jobs matching keyword expression",
    )
    only: StrategyType | None = field(
        default=None, description=rerun.only_help() + "\n\n  [default: all]"
    )
    session: str | None = field(
        default=None,
        description='The session whose runs to replay on (a name, prefix, or "latest"; '
        "default: latest, or for *jobs* their latest runs)",
    )


def run_finish_hook(options: RunHookOptions, workspace: Workspace | None = None) -> int:
    """Run ``canary_runtest_finish`` on the stored jobs *options* selects.

    What the hook changes (its measurements, say) is saved to each job's lock file and
    journaled.  Returns the number of jobs whose hook raised.
    """
    workspace = workspace or Workspace.load()
    with workspace.operation("runhook") as op:
        op["returncode"] = failures = _run_finish_hook(workspace, options, op)
    return failures


def _run_finish_hook(workspace: Workspace, options: RunHookOptions, op: dict[str, Any]) -> int:
    if options.jobs and options.items:
        raise ValueError("name the jobs or give paths or a tag, not both")
    ids = [resolve_job_id(workspace, job) for job in options.jobs]
    jobs = _resolve_hook_jobs(workspace, _request(ids or options.items), options)
    op["jobs"] = len(jobs)
    if not jobs:
        logger.warning(f"No jobs selected for {FINISH}")
        return 0

    for directory, n in canaryconf.not_found(job.spec for job in jobs).items():
        logger.warning(
            f"{directory} ({n} job(s)) is not found on this machine, so any canaryconf.py "
            "hooks of its jobs do not run; if it is elsewhere, say where with paths:remap in "
            ".canary/etc/config.json (see 'Moving a workspace' in the docs)"
        )
    failures = 0
    for job in jobs:
        logger.info(
            f"[bold]Running hook[/] {FINISH} on {job.display_name(style='rich', resolve=True)}"
        )
        try:
            # The stored run is journaled first, so what the hook changes is journaled as
            # replacing it rather than as a first value, which the run's own would outrank.
            jobjournal.record_job(job)
            with job.workspace.enter():
                config.pluginmanager.hook.canary_runtest_finish(case=job)
            job.save()
        except Exception:
            failures += 1
            logger.exception("%s failed for %s", FINISH, job.short_id)

    _seal_and_pack(workspace, {job.workspace.session for job in jobs if job.workspace.session})
    logger.info(f"[bold]Ran hook[/] {FINISH} for {len(jobs)} job(s)")
    return failures


def run_sessionfinish_hook(session: str = "latest", workspace: Workspace | None = None) -> int:
    """Run ``canary_session_finish`` on the stored *session*; 1 if the hook raised."""
    workspace = workspace or Workspace.load()
    with workspace.operation("runhook") as op:
        op["returncode"] = returncode = _run_sessionfinish_hook(workspace, session, op)
    return returncode


def _run_sessionfinish_hook(workspace: Workspace, session: str, op: dict[str, Any]) -> int:
    stored = _load_stored_session(workspace, session)
    op["jobs"] = len(stored.jobs)
    logger.info(f"[bold]Running hook[/] {SESSIONFINISH} on session {stored.name}")
    try:
        config.pluginmanager.hook.canary_session_finish(session=stored)
        stored.save()
        _seal_and_pack(workspace, {stored.name})
    except Exception:
        logger.exception("%s failed for session %s", SESSIONFINISH, stored.name)
        return 1

    logger.info(f"[bold]Ran hook[/] {SESSIONFINISH} for session {stored.name}")
    return 0


def _seal_and_pack(workspace: Workspace, sessions: set[str]) -> None:
    """Seal the *sessions* the hooks wrote into and pack each again, so it stays one file."""
    from ..persistence.journal_index import JournalIndex

    workspace.seal(sessions)
    jobjournal.close()
    for name in sorted(sessions):
        try:
            JournalIndex(workspace.db.path, workspace.journal_dir).finish_session(name)
        except Exception:
            logger.warning("Failed to pack the journal of session %s", name, exc_info=True)


def _request(items: list[str]) -> RequestNode | None:
    """The stored jobs *items* names: spec ids, view paths or a tag (None if none)."""
    request = resolve_pathspec(items)
    if request is None:
        return None
    if isinstance(request, ScanPathsRequest):
        raise ValueError("runhook does not accept scan path requests")
    return request


def _resolve_hook_jobs(
    workspace: Workspace, request: RequestNode | None, options: RunHookOptions
) -> list[Any]:
    rows = _result_rows_for_request(workspace, request, session=options.session)
    if options.jobs and options.session is not None:
        session = resolve_session_dir(workspace, options.session).name
        named = {row["id"] for row in rows}
        rows = [row for row in workspace.db.get_results_for_session(session) if row["id"] in named]
        if missing := named - {row["id"] for row in rows}:
            raise LookupError(f"no result in session {session!r} for {', '.join(sorted(missing))}")
    jobs = _jobs_from_result_rows(workspace, rows)
    # The selector readies the jobs for a run, which resets what the stored run recorded;
    # the hook replays on that run, so put it back.
    saved = {
        job.id: (
            copy.deepcopy(job.status),
            copy.deepcopy(job.timekeeper),
            copy.deepcopy(job.measurements),
            copy.deepcopy(job.state),
            copy.deepcopy(job.records),
        )
        for job in jobs
    }
    selector = RuntimeSelector(jobs, workspace=workspace.root)
    selector.add_rule(RerunRule(strategy=options.only or "all"))
    selector.run()
    for job in jobs:
        job.status, job.timekeeper, job.measurements, job.state, job.records = saved[job.id]
    selected = [job for job in jobs if not job.mask]
    return filter_jobs_by_keywords(selected, options.keywords or None)


def _result_rows_for_request(
    workspace: Workspace, request: RequestNode | None, *, session: str | None
) -> list[dict[str, Any]]:
    if request is None:
        session_dir = resolve_session_dir(workspace, session or "latest")
        return workspace.db.get_results_for_session(session_dir.name)
    if request.kind == "tag":
        ids = sorted(workspace.db.tag_spec_ids(request.value))
        result_map = workspace.db.get_results(ids)
        return [result_map[spec_id] for spec_id in ids if spec_id in result_map]
    if request.kind == "specids":
        result_map = workspace.db.get_results(list(request.value))
        return list(result_map.values())
    if request.kind == "viewpaths":
        ids = workspace.db.select_from_view(list(request.value))
        result_map = workspace.db.get_results(ids)
        return [result_map[spec_id] for spec_id in ids if spec_id in result_map]
    raise ValueError(f"Unsupported runhook request kind: {request.kind!r}")


def _load_stored_session(workspace: Workspace, session: str) -> Session:
    session_dir = resolve_session_dir(workspace, session)
    found = workspace.db.get_session(session_dir.name)
    if found is None:
        raise FileNotFoundError(f"{session_dir.name}: no such session in the workspace's journal")
    created, state = found["created"], found["state"]
    ids = [row["id"] for row in workspace.db.get_results_for_session(session_dir.name)]
    stored = Session(
        name=session_dir.name,
        jobs=workspace.load_jobs(ids) if ids else [],
        prefix=session_dir,
        parent=created.get("parent"),
        op=created.get("op"),
        excluded=created.get("excluded") or {},
        request=created.get("request") or {},
        environment=created.get("environment") or {},
        argv=created.get("argv") or [],
    )
    stored.measurements = Measurements(state.get("measurements") or {})
    if state.get("returncode") is not None:
        stored.returncode = state["returncode"]
    stored.error = state.get("error")
    stored.started_on = _parse_datetime(state.get("started_on"))
    stored.finished_on = _parse_datetime(state.get("finished_on"))
    stored.created_journaled = True  # what it was asked is the run's, not this replay's
    return stored


def _parse_datetime(value: Any) -> datetime.datetime:
    if isinstance(value, str) and value:
        return datetime.datetime.fromisoformat(value)
    return datetime.datetime.min
