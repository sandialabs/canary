# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Application-level rebaseline operation.

Resolve the jobs implied by one or more targets (results directories or job
ids/names), optionally filter them by keyword, and invoke the
``canary_runtest_rebaseline`` hook for each.  ``canary rebaseline``, ``/canary/rebaseline``
and the TUI build a :class:`RebaselineOptions` and call :func:`rebaseline`.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from .. import config
from ..core.job import BaselineError
from ..core.rules import KeywordRule
from ..util import logging
from ..workspace import inuse
from ..workspace.reconstruction import job_from_result
from ..workspace.workspace import Workspace
from .options import field

if TYPE_CHECKING:
    from ..core.job import Job

logger = logging.get_logger(__name__)


@dataclass
class RebaselineOptions:
    """Which jobs to rebaseline: those *targets* select, filtered by *keywords*."""

    targets: list[str] = field(
        default_factory=lambda: ["."],
        description="Results directories or job ids/names.  Directories select the jobs whose "
        "results lie at or below them.  Jobs selected by more than one target are "
        "rebaselined once",
    )
    keywords: list[str] = field(
        default_factory=list, description="Restrict rebaseline to jobs matching keyword expression"
    )


def rebaseline(options: RebaselineOptions, workspace: Workspace | None = None) -> int:
    """Rebaseline the jobs *options* selects, in *workspace* (the current one).

    Resolves every target into jobs, applies the keyword filter, and runs the
    ``canary_runtest_rebaseline`` hook for each selected job.  All targets are resolved
    before any baseline is touched, so an unresolvable target aborts the operation
    without partial updates.  A job selected by more than one target is rebaselined
    once; no targets select nothing.

    None is rebaselined if the job file of any, as it ran, differs from its source: the new
    baseline would hold results that the source does not give.

    A job whose baseline script fails does not stop the others.

    Returns:
        The number of jobs rebaselined.

    Raises:
        BaselineError: Before any job is, if a job file differs from its source.  After every
            job was tried, if the baseline script of any failed.
    """
    if not options.targets:
        logger.warning("No jobs selected for rebaseline")
        return 0
    workspace = workspace or Workspace.load()
    keywords = options.keywords or None
    jobs = resolve_rebaseline_targets(workspace, options.targets, keyword_exprs=keywords)

    if not jobs:
        logger.warning("No jobs selected for rebaseline")
        return 0

    if drifted := [job for job in jobs if job_file_drifted(job)]:
        for job in drifted:
            logger.error(
                f"{job.display_name()}: {job.workspace.dir / job.spec.file.name} differs from "
                f"its source, {job.spec.file}"
            )
        raise BaselineError(
            f"nothing rebaselined: the job file of {len(drifted)} of {len(jobs)} job(s) differs "
            "from its source.  Make the source what you want to keep, run it in a new session "
            f"(canary run {' '.join(job.id[:7] for job in drifted[:5])}"
            f"{' ...' if len(drifted) > 5 else ''}), and rebaseline that"
        )

    with workspace.operation("rebaseline") as op, inuse.using(workspace.root):
        op["jobs"] = len(jobs)
        failed: list[str] = []
        for job in jobs:
            logger.info(f"[bold]Rebaselining[/] {job.display_name(style='rich', resolve=True)}")
            try:
                config.pluginmanager.hook.canary_runtest_rebaseline(case=job)
            except BaselineError as exc:
                logger.error(f"{job.display_name()}: {exc}")
                failed.append(job.display_name())
        logger.info(f"[bold]Rebaselined[/] {len(jobs) - len(failed)} job(s)")
        if failed:
            raise BaselineError(
                f"{len(failed)} of {len(jobs)} job(s) not rebaselined: {', '.join(failed)}"
            )

    return len(jobs)


def job_file_drifted(job: "Job") -> bool:
    """Whether the copy of its job file that *job* ran differs from the source, because either
    was edited since the copy was made.  (A meta job's file is made for it.)"""
    copy = job.workspace.dir / job.spec.file.name
    if job.spec.meta or not copy.is_file():
        return False
    return not job.spec.file.is_file() or copy.read_bytes() != job.spec.file.read_bytes()


def resolve_rebaseline_targets(
    workspace: Workspace, targets: Sequence[str], keyword_exprs: list[str] | None = None
) -> list["Job"]:
    """Resolve every target in *targets* and return the de-duplicated union of jobs.

    Order follows *targets* (then each target's own ordering).  Two selections
    are duplicates when they name the same job *and* the same results
    directory, so naming a job twice (e.g. by id and by name) rebaselines it
    once, while explicitly selecting results from two sessions keeps both.
    """
    seen: set[tuple[str, str | None]] = set()
    jobs: list[Job] = []
    for target in targets:
        for job in resolve_rebaseline_jobs(workspace, target, keyword_exprs=keyword_exprs):
            space = getattr(job, "workspace", None)
            key = (job.id, str(space.dir) if space is not None else None)
            if key in seen:
                continue
            seen.add(key)
            jobs.append(job)
    return jobs


def resolve_rebaseline_jobs(
    workspace: Workspace, target: str, keyword_exprs: list[str] | None = None
) -> list["Job"]:
    """Return the jobs implied by *target* (a results path or a job id/name)."""
    path = Path(target)
    if path.exists():
        return jobs_from_path(workspace, path, keyword_exprs=keyword_exprs)
    jobs = [workspace.find(job=target)]
    return filter_jobs_by_keywords(jobs, keyword_exprs)


def jobs_from_path(
    workspace: Workspace, path: Path, keyword_exprs: list[str] | None = None
) -> list["Job"]:
    """Resolve *path* to jobs using workspace metadata before materializing Job objects."""
    job_ids, rows = _select_rebaseline_jobs_from_path(workspace, path)
    if rows is not None:
        rows = _filter_result_rows_by_keywords(workspace, rows, keyword_exprs)
        return _jobs_from_result_rows(workspace, rows)

    job_ids = _filter_job_ids_by_keywords(workspace, job_ids, keyword_exprs)
    return workspace.load_jobs(job_ids)


def _select_rebaseline_jobs_from_path(
    workspace: Workspace, path: Path
) -> tuple[list[str], list[dict[str, Any]] | None]:
    """Return either latest-result spec ids or exact historical result rows for *path*."""
    resolved = path.absolute()

    if resolved.is_file():
        if resolved.name != "testcase.lock":
            raise ValueError(f"{resolved}: expected testcase.lock")
        resolved = resolved.parent

    if not resolved.is_dir():
        raise ValueError(f"{resolved}: no such file or directory")

    if rel_view := workspace.relative_to_view(resolved):
        prefix = rel_view if resolved.is_file() else rel_view.rstrip("/") + "/%"
        return workspace.db.select_from_view([prefix]), None

    if resolved in (workspace.root.absolute(), workspace.sessions_dir.absolute()):
        return list(workspace.db.get_results().keys()), None

    if workspace.is_session_dir(resolved):
        return [], _select_rebaseline_result_rows_from_session_path(workspace, resolved)

    return _select_rebaseline_job_ids_from_source_path(workspace, resolved), None


def _select_rebaseline_result_rows_from_session_path(
    workspace: Workspace, path: Path
) -> list[dict[str, Any]]:
    rel = path.absolute().relative_to(workspace.sessions_dir)
    session = rel.parts[0]
    session_root = workspace.sessions_dir / session
    rows = workspace.db.get_results_for_session(session)
    if len(rel.parts) == 1:
        return rows

    selected: list[dict[str, Any]] = []
    for row in rows:
        job_dir = (session_root / row["workspace"]).resolve()
        if job_dir == path or job_dir.is_relative_to(path) or path.is_relative_to(job_dir):
            selected.append(row)
    return selected


def _select_rebaseline_job_ids_from_source_path(workspace: Workspace, path: Path) -> list[str]:
    candidates = workspace.db.get_partial_specs()
    selected: list[str] = []
    for spec in candidates:
        source = spec.file.resolve()
        if source == path or source.is_relative_to(path):
            selected.append(spec.id)
    return selected


def _filter_job_ids_by_keywords(
    workspace: Workspace, job_ids: list[str], keyword_exprs: list[str] | None
) -> list[str]:
    if not keyword_exprs or not job_ids:
        return job_ids
    specs = workspace.db.load_specs(job_ids)
    rule = KeywordRule(keyword_exprs)
    return [spec.id for spec in specs if rule(spec)]


def _filter_result_rows_by_keywords(
    workspace: Workspace, rows: list[dict[str, Any]], keyword_exprs: list[str] | None
) -> list[dict[str, Any]]:
    if not keyword_exprs or not rows:
        return rows
    selected_ids = set(
        _filter_job_ids_by_keywords(workspace, [row["id"] for row in rows], keyword_exprs)
    )
    return [row for row in rows if row["id"] in selected_ids]


def _jobs_from_result_rows(workspace: Workspace, rows: list[dict[str, Any]]) -> list["Job"]:
    if not rows:
        return []
    specs = workspace.db.load_specs([row["id"] for row in rows])
    spec_map = {spec.id: spec for spec in specs}
    jobs: list[Job] = []
    for row in rows:
        spec = spec_map[row["id"]]
        job = job_from_result(workspace.sessions_dir, spec, [], row)
        if job.workspace.joinpath("testcase.lock").exists():
            job.refresh()
            # The journal has every record of the run, and the row has them from it; a lock
            # can have lost some (canary runhook saved it with only its own until 26.12.19).
            have = {record["id"] for record in job.records}
            job.records = [r for r in row.get("records") or [] if r["id"] not in have] + list(
                job.records
            )
            job.records.sort(key=lambda r: r["date"])
        jobs.append(job)
    return jobs


def iter_lockfiles(path: Path):
    """Yield ``testcase.lock`` paths at or under *path*.

    Raises:
        ValueError: If *path* is a non-lock file or does not exist.
    """
    if path.is_file():
        if path.name != "testcase.lock":
            raise ValueError(f"{path}: expected testcase.lock")
        yield path
        return

    if not path.is_dir():
        raise ValueError(f"{path}: no such file or directory")

    for root, _dirs, files in os.walk(path, followlinks=True):
        if "testcase.lock" in files:
            yield Path(root) / "testcase.lock"


def filter_jobs_by_keywords(jobs: list["Job"], keyword_exprs: list[str] | None) -> list["Job"]:
    """Return the subset of *jobs* whose spec matches all *keyword_exprs*."""
    if not keyword_exprs:
        return jobs
    rule = KeywordRule(keyword_exprs)
    return [job for job in jobs if rule(job.spec)]
