# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Application read-model queries for interfaces (TUI/GUI/CLI/API).

These functions project the workspace's persisted results into the one job record
(:data:`JobRecord`) so that an interface never has to touch the database, reconstruct
domain objects, or know Canary's internal types; an interface derives its own display
fields from it (the TUI's :class:`~_canary.tui.views.JobView`).  This keeps the business logic in the application layer and the
interfaces as thin adapters (see the redesign's interface architecture: CLI,
TUI, GUI, and REST all sit on the same ``_canary.app`` surface).
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any
from typing import TypedDict

from ..core.jobspec import short_id
from ..core.note import Note
from ..workspace.session import lock_from_index
from ..workspace.workspace import Workspace
from .failure_analysis import collect_failure_groups
from .query_helpers import clean
from .query_helpers import db_results_for_session
from .query_helpers import parse_where
from .query_helpers import resolve_job_id
from .query_helpers import resolve_session_dir
from .query_helpers import row_to_job_entry
from .query_helpers import session_summary
from .query_helpers import spec_to_job_entry

__all__ = [
    "JobRecord",
    "WorkspaceSummary",
    "job_document",
    "job_history",
    "job_log",
    "list_jobs",
    "lookup",
    "session_document",
    "session_jobs",
    "session_summaries",
    "workspace_summary",
]


JobRecord = dict[str, Any]
"""The one job record every interface shows (see :func:`.query_helpers.row_to_job_entry`).

``id``, ``name``, ``fullname``, ``file_path`` and ``exec_dir`` (relative to the workspace's
anchor when under it), ``session``, ``phase``, ``exit_code``, ``status`` (``category``,
``outcome``, ``reason``), ``timings``, ``duration``, ``started_at``, ``stopped_at``,
``last_activity`` and ``measurements`` (``Job.add_measurement``'s values, by name).  A spec added to the workspace with no result yet has category ``NOTRUN``, an empty
``session`` and no timings.
"""


def job_history(spec_id: str, start: Path | str | None = None) -> list[JobRecord]:
    """Every result recorded for *spec_id*, oldest first, each with its run's ``notes``.

    Args:
        spec_id: The spec ID (a unique prefix, or a name) to get history for
        start: Optional workspace root or start path for workspace search

    Raises:
        ValueError: If *spec_id* matches no spec or is an ambiguous prefix.
    """
    ws = Workspace.load(start) if start else Workspace.load()
    spec_id = resolve_job_id(ws, spec_id)
    cache: dict = {}
    notes = ws.db.notes("job", spec_id)
    return [
        row_to_job_entry(ws, r, cache) | {"notes": run_notes(notes, r["session"])}
        for r in ws.db.get_result_history(spec_id)
    ]


def run_notes(notes: list[Note], session: str) -> list[Note]:
    """The *notes* on a job that are on its run in *session*."""
    return [note for note in notes if note.get("session") == session]


#: The sections of a job's ``testcase.lock`` its document adds to its record.
JOB_LOCK_SECTIONS = ("spec", "dependencies", "variables", "allocation", "rparameters")


def job_document(
    spec_id: str, session: str | None = None, start: Path | str | None = None, *, env: bool = False
) -> dict[str, Any]:
    """Everything recorded about one run of *spec_id*: its record and its lock's sections.

    The run is the job's latest, or its run in *session* (a name, a unique prefix, or
    ``LATEST``).  To the :data:`JobRecord` it adds
    :data:`JOB_LOCK_SECTIONS` from the run's ``testcase.lock``, without ``__type__``
    wrappers, the run's ``notes``, and with *env* the run's environment (``env.json``) as
    ``env``.

    Raises:
        ValueError: If *spec_id* matches no spec or is an ambiguous prefix.
        LookupError: If the job has no result (in *session*).
    """
    ws = Workspace.load(start) if start else Workspace.load()
    spec_id = resolve_job_id(ws, spec_id)
    rows = ws.db.get_result_history(spec_id)
    if session is not None:
        session = resolve_session_dir(ws, session).name
        rows = [r for r in rows if r["session"] == session]
    if not rows:
        where = f" in session {session}" if session is not None else ""
        raise LookupError(f"job {short_id(spec_id)} has no result{where}")
    record = row_to_job_entry(ws, rows[-1], {})
    exec_dir = Path(record["exec_dir"])
    document: dict[str, Any] = dict(record)
    if (lockfile := exec_dir / "testcase.lock").exists():
        lock = clean(json.loads(lockfile.read_text()))
        document.update({k: lock[k] for k in JOB_LOCK_SECTIONS if k in lock})
    document["notes"] = run_notes(ws.db.notes("job", spec_id), rows[-1]["session"])
    if env and (env_file := exec_dir / "env.json").exists():
        document["env"] = json.loads(env_file.read_text())
    return document


def session_document(session: str, start: Path | str | None = None) -> dict[str, Any]:
    """Everything recorded about *session* (a name, a unique prefix, or ``LATEST``): its
    outcome counts, its lock and its jobs' records.

    ``session_id``, ``result_count`` and ``outcome_counts``, then the ``session.lock``'s
    fields (``started_on``, ``finished_on``, ``returncode``, ``argv``, ``config``, ...)
    without ``__type__`` wrappers, then ``jobs``: every job's :data:`JobRecord`, by name.
    """
    ws = Workspace.load(start) if start else Workspace.load()
    session = resolve_session_dir(ws, session).name
    cache: dict = {}
    jobs = [row_to_job_entry(ws, r, cache) for r in ws.db.get_results_for_session(session)]
    document: dict[str, Any] = {
        "session_id": session,
        "result_count": len(jobs),
        "outcome_counts": ws.db.get_outcome_counts_for_session(session),
    }
    if (lock := lock_from_index(ws.db, session)) is not None:
        document.update({k: v for k, v in clean(lock).items() if k not in document})
    document["jobs"] = jobs
    return document


def session_summaries(start: Path | str | None = None) -> list[dict[str, Any]]:
    """Every session's summary (``canary info --json``'s sessions), by name."""
    ws = Workspace.load(start) if start else Workspace.load()
    return [session_summary(ws, session) for session in _sessions(ws)]


def operation_history(ws: Workspace) -> list[dict[str, Any]]:
    """Every operation of *ws* in the order it started (see
    :meth:`~_canary.persistence.database.WorkspaceDatabase.get_operations`), with its
    ``duration`` in seconds and each session it prepared as a :func:`session_summary` with
    its ``state``, ``duration`` and, as ``children``, the sessions its jobs (batches)
    launched, in turn; a session removed since is left out.

    A session no job launched and no operation the index holds prepared (one made through
    the engine directly, or whose operation failed to journal) is listed as an operation of
    its own, with ``op`` ``None``.
    """
    history: list[dict[str, Any]] = ws.db.get_operations()
    prepared: dict[str | None, list[dict[str, Any]]] = {op["op"]: [] for op in history}
    sessions = _sessions(ws)
    summaries: dict[str, dict[str, Any]] = {
        session["name"]: session_summary(ws, session) | {"state": session["state"], "children": []}
        for session in sessions
    }
    for session in sessions:
        summary = summaries[session["name"]]
        if launcher := session["parent"]:
            if launcher["session"] in summaries:
                summaries[launcher["session"]]["children"].append(summary)
        elif session["op"] in prepared:
            prepared[session["op"]].append(summary)
        else:
            keys = ("started_on", "finished_on", "returncode", "error", "argv", "state")
            fields = {key: session[key] for key in keys}
            fields["environment"] = session["environment"]
            history.append({"op": None, "command": None, **fields, "sessions": [summary]})
    for op in history:
        op.setdefault("sessions", prepared.get(op["op"], []))
    for entry in [*history, *summaries.values()]:
        started, finished = entry.get("started_on"), entry.get("finished_on")
        entry["duration"] = (
            (datetime.fromisoformat(finished) - datetime.fromisoformat(started)).total_seconds()
            if started and finished
            else None
        )
    return sorted(history, key=lambda entry: (entry.get("started_on") or "", entry["op"] or ""))


def _sessions(ws: Workspace) -> list[dict[str, Any]]:
    """The sessions of the index whose directory is still there."""
    present = {p.name for p in ws.sessions_dir.iterdir()} if ws.sessions_dir.is_dir() else set()
    return [s for s in ws.db.get_sessions() if s["name"] in present]


def lookup(data: Any, path: str) -> Any:
    """The value at *path* in *data*: keys separated by ``/``; a list's items by index.

    Keys are taken whole, so a key holding a dot (``loss.l2``) needs no quoting.

    Raises:
        LookupError: naming the first key that is missing, and what is there instead.
    """
    keys = [k for k in path.split("/") if k]
    for i, key in enumerate(keys):
        if isinstance(data, dict) and key in data:
            data = data[key]
        elif (
            isinstance(data, list)
            and key.lstrip("-").isdigit()
            and -len(data) <= int(key) < len(data)
        ):
            data = data[int(key)]
        else:
            where = "/".join(keys[:i]) or "the top"
            if isinstance(data, dict):
                there = f"keys: {', '.join(sorted(data)) or 'none'}"
            elif isinstance(data, list):
                there = f"a list of {len(data)}"
            else:
                there = f"a {type(data).__name__}, not a key"
            raise LookupError(f"no {key!r} at {where} ({there})")
    return data


def session_jobs(session: str, start: Path | str | None = None) -> list[JobRecord]:
    """Every result recorded in *session*, ordered by name.

    Args:
        session: The session's name, a unique prefix of it, or ``LATEST``
        start: Optional workspace root or start path for workspace search
    """
    ws = Workspace.load(start) if start else Workspace.load()
    session = resolve_session_dir(ws, session).name
    cache: dict = {}
    return [row_to_job_entry(ws, r, cache) for r in ws.db.get_results_for_session(session)]


def list_jobs(
    ids: list[str] | None = None,
    include_upstreams: bool = False,
    start: Path | str | None = None,
    *,
    details: bool = False,
) -> list[JobRecord]:
    """The latest result of every spec in the workspace (or of *ids*), ordered by name.

    Specs that were added but never ran are included (category ``NOTRUN``) so
    interfaces can select and launch them.

    Args:
        ids: Optional list of spec IDs to filter to
        include_upstreams: Whether to include upstream dependencies
        start: Optional workspace root or start path for workspace search
        details: Read the job that launched each HPC session for batch timings and
            ``last_activity`` (``canary query``'s detail).  Off by default: the
            listing then comes from the database alone, fast enough for status views.
    """
    ws = Workspace.load(start) if start else Workspace.load()
    db = ws.db
    results = db.get_results(ids, include_upstreams=include_upstreams)
    if ids and include_upstreams:
        ids = [*ids, *db.get_upstream_ids(ids)]
    cache: dict = {}
    records: list[JobRecord] = [
        row_to_job_entry(ws, result, cache, details=details) for result in results.values()
    ]
    records.extend(spec_to_job_entry(ws, spec) for spec in db.specs_without_results(ids))
    records.sort(key=lambda r: (r["name"], r["id"]))
    return records


def job_log(spec_id: str, *, stream: str = "stdout") -> str:
    """Return the captured output of a job's execution as text.

    Resolves the job for *spec_id* in the current workspace and reads the file
    for the requested *stream* (``"stdout"`` or ``"stderr"``) from the job's
    execution directory.  Returns an empty string when the job has not produced
    that stream (e.g. it never ran, or wrote no stderr), so callers -- an
    interface showing a not-yet-run job -- do not have to special-case a missing
    file.  Bytes that are not valid UTF-8 are replaced with U+FFFD.

    Raises:
        ValueError: If *spec_id* matches no job in the workspace.
    """
    workspace = Workspace.load()
    try:
        job = workspace.find(job=spec_id)
    except ValueError:
        if workspace.db.resolve_spec_id(spec_id) is None:
            raise
        return ""
    if stream == "stderr":
        relpath = job.stderr
    else:
        relpath = job.stdout
    if relpath is None:
        return ""
    path = job.workspace.joinpath(relpath)
    if not path.exists():
        return ""
    return path.read_text(errors="replace")


class WorkspaceSummary(TypedDict):
    """A render-ready summary of the current workspace."""

    root: str
    session_count: int
    latest_session: str
    spec_count: int
    tags: list[str]
    version: str


def workspace_summary() -> WorkspaceSummary:
    """Return a render-ready :class:`WorkspaceSummary` for the current workspace."""
    info = Workspace.load().info()
    return WorkspaceSummary(
        root=str(info.get("root", "")),
        session_count=int(info.get("session_count", 0)),
        latest_session=str(info.get("latest_session") or ""),
        spec_count=int(info.get("spec_count", 0)),
        tags=list(info.get("tags", []) or []),
        version=str(info.get("version", "")),
    )


def failure_groups(
    *,
    session: str = "LATEST",
    where: str | None = None,
    group_by: str = "signature",
    frame_filter: str | None = None,
    include_pass_with_errors: bool = False,
    log_names: list[str] | None = None,
) -> list[dict[str, Any]]:
    """The failures of *session*'s jobs (``canary status --group``), grouped by signature.

    *where* filters the jobs first (see :func:`~.query_helpers.parse_where`); *group_by*,
    *frame_filter*, *include_pass_with_errors* and *log_names* go to
    :func:`~.failure_analysis.collect_failure_groups`.
    """
    workspace = Workspace.load()
    session_dir = resolve_session_dir(workspace, session)
    rows = db_results_for_session(workspace, session_dir.name)
    predicate = parse_where(where) if where else None
    if predicate is not None:
        rows = [row for row in rows if predicate(row_to_job_entry(workspace, row))]
    return collect_failure_groups(
        workspace,
        rows,
        group_by=group_by,
        frame_filter=frame_filter,
        include_pass_with_errors=include_pass_with_errors,
        log_names=log_names,
    )
