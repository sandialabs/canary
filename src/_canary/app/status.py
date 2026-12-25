# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""What ``canary status --json`` prints: the job records of the jobs chosen, or the groups
of the failures among them.

The jobs are every job (those that did not pass, unless *outcomes* says otherwise), the
jobs named, or the jobs of a session.
"""

from typing import Any

from ..core.jobspec import short_id
from ..core.status import Category
from ..core.status import Outcome
from ..persistence.database import WorkspaceDatabase
from ..workspace.workspace import Workspace
from .failure_analysis import collect_failure_groups
from .failure_analysis import needs_triage
from .meta import meta_row
from .query_helpers import resolve_job_id
from .query_helpers import row_to_job_entry
from .scope import resolve_session

#: What ``outcomes`` takes besides the outcome and category names.
OUTCOME_WORDS = ("all", "RUNNING")


def outcome_names() -> list[str]:
    """Every name ``outcomes`` takes."""
    return list(
        dict.fromkeys([*OUTCOME_WORDS, *(c.name for c in Category), *(o.name for o in Outcome)])
    )


def check_outcomes(names: list[str]) -> list[str]:
    """*names* (any case) as ``outcomes`` spells them.

    Raises:
        ValueError: If a name is none of :func:`outcome_names`.
    """
    known = {name.lower(): name for name in outcome_names()}
    found = []
    for name in names:
        if (spelled := known.get(name.strip().lower())) is None:
            raise ValueError(f"unknown outcome {name!r}, choose from {', '.join(known.values())}")
        found.append(spelled)
    return found


def job_rows(
    workspace: Workspace, ids: list[str], session: str | None
) -> dict[str, dict[str, Any]]:
    """The latest result of each job *ids* names, or with *session* its result there.

    Raises:
        ValueError: If an item names no job, or more than one.
        LookupError: If a job has no result (in *session*).
    """
    db = workspace.db
    only = resolve_session(workspace, session) if session is not None else None
    found: dict[str, dict[str, Any]] = {}
    for arg in ids:
        spec_id = resolve_job_id(workspace, arg)
        if only is None and spec_id in db.meta_ids():
            found[spec_id] = meta_row(workspace, spec_id)
            continue
        row = (
            db.get_results(ids=[spec_id]).get(spec_id)
            if only is None
            else db.get_result(spec_id, only)
        )
        if row is None:
            where = "" if only is None else f" in session {only}"
            raise LookupError(f"job {short_id(spec_id)} has no result{where}")
        found[spec_id] = row
    return found


def sortkey(row: dict[str, Any]) -> tuple:
    """A sort tuple for a result row: ``(category_rank, outcome, duration)``."""
    c = 1
    if row["status"].is_success():
        c = 0
    if row["status"].is_failure():
        c = 2
    return (c, row["status"].outcome, row["timekeeper"].duration())


def filter_by_outcome(rows: list[dict[str, Any]], names: list[str] | None) -> list[dict[str, Any]]:
    """The *rows* of a job whose outcome, its category, ``RUNNING`` (a job running that has
    no outcome yet) or ``NOTRUN`` (one waiting to) is one of *names*; ``all`` keeps every
    row, and ``None`` the rows of the jobs that did not pass."""
    if names is None:
        return [row for row in rows if row["status"].category != Category.PASS]
    if "all" in names:
        return rows
    wanted = set(names)

    def names_of(row: dict[str, Any]) -> set[str]:
        status, state = row["status"], row["state"]
        found = {status.outcome.name, status.category.name}
        if status.is_unset():
            found.add("RUNNING" if state.is_running() else "NOTRUN")
        return found

    return [row for row in rows if wanted & names_of(row)]


def attach_stale(db: WorkspaceDatabase, results: dict[str, dict[str, Any]]) -> None:
    """Set each row's ``stale``: whether an upstream job ran again after it.  A meta job's
    (:func:`~.meta.meta_row`) already says whether a job below it is."""
    stale = db.stale_runs()
    for id, row in results.items():
        if not row.get("meta"):
            row["stale"] = (id, row["session"]) in stale


def status_records(
    workspace: Workspace,
    *,
    jobs: list[str] | None = None,
    session: str | None = None,
    outcomes: list[str] | None = None,
    group: bool = False,
    full_ids: bool = False,
) -> list[dict[str, Any]]:
    """The job records (:func:`~.query_helpers.row_to_job_entry`, with the ``options`` the
    job was generated with and whether it is ``stale``) of the jobs that did not pass; of the
    jobs *jobs* names (their results in *session*, if given), or of *session*'s jobs.
    *outcomes*, as :func:`filter_by_outcome` takes them, chooses others: ``["all"]`` every
    job named, and the default with *jobs*.  With *group*, the failure groups
    (:func:`~.failure_analysis.collect_failure_groups`) of the jobs that did not pass.
    Job IDs are 7 characters unless *full_ids*.

    Raises:
        ValueError: If a job or session matches none, or several.
        LookupError: If a job has no result (in *session*).
        FileNotFoundError: For ``LATEST`` when no session has finished.
    """
    db = workspace.db
    if jobs:
        found = job_rows(workspace, jobs, session)
    elif session is not None:
        found = {
            r["id"]: r for r in db.get_results_for_session(resolve_session(workspace, session))
        }
    else:
        found = db.get_results()
    options = db.spec_options(list(found)) if found else {}
    attach_stale(db, found)
    for id, row in found.items():
        row["options"] = options.get(id)
    rows = sorted(found.values(), key=sortkey)
    if group:
        return collect_failure_groups(workspace, [row for row in rows if needs_triage(row)])
    rows = filter_by_outcome(rows, outcomes if outcomes is not None else ["all"] if jobs else None)
    cache: dict = {}  # the job that launched each session, read once per session
    records = [row_to_job_entry(workspace, row, cache) for row in rows]
    for record, row in zip(records, rows):
        record["options"] = row.get("options")
        record["stale"] = row["stale"]
        if not full_ids:
            record["id"] = short_id(record["id"])
    return records
