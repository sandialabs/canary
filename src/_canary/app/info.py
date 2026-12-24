# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""What ``canary info -s`` and ``canary info -j`` show: a session with the tree of its jobs,
and a job with its definition and its runs.

A job that ran other jobs in sessions of its own (a launching job: an HPC batch) is listed with
those jobs under it, as ``jobs``.  Each job and run is a :func:`run_entry`.
"""

from typing import Any

from ..core.jobspec import short_id
from ..workspace.workspace import Workspace
from .meta import meta_row
from .meta import status_label
from .paths import source_remapper
from .query_helpers import missing_inputs
from .query_helpers import resolve_job_id
from .query_helpers import row_to_job_entry
from .query_helpers import session_summary
from .scope import resolve_session


def run_entry(workspace: Workspace, row: dict[str, Any], cache: dict) -> dict[str, Any]:
    """One run of a job, from its result *row*: ``id``, ``name``, ``session``, ``outcome``,
    ``reason``, ``duration`` (seconds, or ``None``) and ``exit_code``."""
    entry = row_to_job_entry(workspace, row, cache)
    return {
        "id": entry["id"],
        "name": entry["name"],
        "session": entry["session"],
        "outcome": entry["status"]["outcome"],
        "reason": entry["status"]["reason"],
        "duration": entry["duration"],
        "exit_code": entry["exit_code"],
    }


def _with_launched(
    workspace: Workspace, row: dict[str, Any], launches: bool, cache: dict
) -> dict[str, Any]:
    entry = run_entry(workspace, row, cache)
    if launches:
        launched = workspace.db.get_launched_results(row["session"], row["id"])
        entry["jobs"] = [
            run_entry(workspace, r, cache) for r in sorted(launched, key=lambda r: r["spec_name"])
        ]
    return entry


def session_info(workspace: Workspace, session: str) -> dict[str, Any]:
    """*session* (a name, a unique prefix, or ``LATEST``): how it ran (``started_on``,
    ``finished_on``, ``state``, ``returncode``, ``error``, ``argv``, ``environment``),
    whether it is ``removed`` (``canary rm -s``), the job
    that launched it (``parent``), its ``outcomes``, as ``jobs`` the jobs that ran in it,
    each launching job with the jobs it ran under it, and as ``missing_inputs`` the staged inputs
    of its jobs whose source is gone now (:func:`.query_helpers.missing_inputs`).

    Raises:
        ValueError: If no session, or more than one, matches *session*.
    """
    name = resolve_session(workspace, session)
    found = [s for s in workspace.db.get_sessions() if s["name"] == name]
    if not found:
        raise ValueError(f"session {name!r} is not in the index")
    (row,) = found
    info = session_summary(workspace, row) | {"state": row["state"]}
    info["removed"] = name in workspace.db.removed_sessions()
    cache: dict = {}
    info["jobs"] = [
        _with_launched(workspace, job, job.pop("launches"), cache)
        for job in workspace.db.get_session_jobs(name)
    ]
    remap = source_remapper(workspace)
    info["missing_inputs"] = [
        item
        for result in workspace.db.get_results_for_session(name)
        for item in missing_inputs(workspace, result, remap)
    ]
    return info


def job_info(workspace: Workspace, job: str, session: str | None = None) -> dict[str, Any]:
    """The job *job* (an ID prefix or a name): what it is (``id``, ``name``, ``file``,
    ``keywords``, ``parameters``, ``timeout``, ``dependencies``) and, as ``runs``, each of its
    runs, oldest first, or with *session* its run there.  A run names the job that launched
    its session as ``launched_by`` (``{"id", "session"}``, or ``None``), says whether its
    session is ``removed`` (``canary rm -s``), and for a launching job has the jobs it ran as
    ``jobs``.  Each dependency has the
    ``labels`` that say what brought it (``glob=PATTERN``, ``job=NAME`` or ``tag=TAG``) and the
    ``outcome`` of its latest run.  Of
    the last run listed: ``blocked_by``, when it was blocked, the failures upstream (at any
    depth) that kept it from running, and ``missing_inputs`` its staged inputs whose source
    is gone now.

    Raises:
        ValueError: If *job* matches no job or more than one.
        LookupError: If the job did not run in *session*.
    """
    db = workspace.db
    spec_id = resolve_job_id(workspace, job)
    if session is None and spec_id in db.meta_ids():
        return meta_info(workspace, spec_id)
    rows = db.get_result_history(spec_id)
    if session is not None:
        name = resolve_session(workspace, session)
        rows = [row for row in rows if row["session"] == name]
        if not rows:
            raise LookupError(f"job {short_id(spec_id)} did not run in session {name}")
    cache: dict = {}
    removed = db.removed_sessions()
    runs = []
    for row in rows:
        launcher = db.session_parent(row["session"])
        entry = _with_launched(workspace, row, row.pop("launches"), cache)
        entry["launched_by"] = (
            {"id": launcher["job"], "session": launcher["session"]} if launcher else None
        )
        entry["removed"] = row["session"] in removed
        runs.append(entry)
    info = _definition(workspace, spec_id) | {"runs": runs}
    last = rows[-1] if rows else None
    info["blocked_by"] = _blocked_by(workspace, spec_id) if _was_blocked(last) else []
    info["missing_inputs"] = missing_inputs(workspace, last) if last else []
    return info


def meta_info(workspace: Workspace, spec_id: str) -> dict[str, Any]:
    """The meta job *spec_id*: its definition, ``status``, ``records`` and
    ``measurements``."""
    row = meta_row(workspace, spec_id)
    return _definition(workspace, spec_id) | {
        "status": status_label(row),
        "reason": row["status"].reason,
        "records": row["records"],
        "measurements": row["measurements"],
    }


def meta_record(workspace: Workspace, spec_id: str) -> dict[str, Any]:
    """The meta job *spec_id* as ``canary query -j`` prints a job's record: ``id``,
    ``name``, ``state``, ``status`` (from the jobs below it), ``records``,
    ``measurements`` and ``dependencies``."""
    row = meta_row(workspace, spec_id)
    status = row["status"]
    return {
        "id": spec_id,
        "name": row["spec_name"],
        "meta": True,
        "state": {"phase": row["state"].phase.name},
        "status": {
            "category": status.category.name,
            "outcome": status.outcome.name,
            "reason": status.reason,
            "code": status.code,
        },
        "records": row["records"],
        "measurements": row["measurements"],
        "dependencies": _definition(workspace, spec_id)["dependencies"],
    }


def meta_runs(workspace: Workspace, spec_id: str) -> list[dict[str, Any]]:
    """Every run of the jobs below the meta job *spec_id*, oldest first."""
    below = workspace.db.jobs_below([spec_id])
    runs = [run for id in below for run in job_info(workspace, id)["runs"]]
    return sorted(runs, key=lambda run: (run["session"], run["name"]))


def _was_blocked(row: dict[str, Any] | None) -> bool:
    from ..core.status import Outcome

    return row is not None and row["status"].outcome == Outcome.BLOCKED


def _blocked_by(workspace: Workspace, spec_id: str) -> list[dict[str, Any]]:
    """The jobs upstream of *spec_id*, at any depth, whose latest run did not pass and was
    not itself blocked: the failures that kept it from running."""
    from ..core.status import Category
    from ..core.status import Outcome

    upstream = workspace.db.get_upstream_ids({spec_id})
    rows = workspace.db.get_results(list(upstream)) if upstream else {}
    return [
        {
            "id": row["id"],
            "name": row["spec_name"],
            "outcome": row["status"].outcome.name,
            "reason": row["status"].reason,
        }
        for row in sorted(rows.values(), key=lambda r: r["spec_name"])
        if row["status"].category != Category.PASS and row["status"].outcome != Outcome.BLOCKED
    ]


def _definition(workspace: Workspace, spec_id: str) -> dict[str, Any]:
    # A launching job's spec is not among the specs canary found: it is in its run's lock.
    specs = workspace.db.load_specs([spec_id])
    spec = specs[0] if specs else workspace.find(job=spec_id).spec
    dep_ids = [dep.spec.id for dep in spec.dependencies]
    latest = workspace.db.get_results(dep_ids) if dep_ids else {}

    def outcome(dep_id: str) -> str | None:
        return latest[dep_id]["status"].outcome.name if dep_id in latest else None

    return {
        "id": spec.id,
        "name": spec.display_name(),
        "file": str(spec.file_root / spec.file_path),
        "keywords": list(spec.keywords),
        "parameters": dict(spec.parameters),
        "timeout": spec.timeout if spec.timeout > 0 else None,
        "dependencies": [
            {
                "id": dep.spec.id,
                "name": dep.spec.display_name(),
                "when": dep.when,
                "labels": dep.labels,
                "outcome": outcome(dep.spec.id),
                "gone": dep.spec.mask.is_stale,
            }
            for dep in spec.dependencies
        ],
    }


def workspace_info(workspace: Workspace) -> dict[str, Any]:
    """The workspace as ``canary info --json`` prints it: ``root``, ``version``,
    ``spec_count``, ``test_roots``, ``session_count``, ``latest_session``, ``tags`` and the
    ``sessions`` (:func:`workspace_sessions`)."""
    info = workspace.info()
    return {
        "root": info["root"],
        "version": info["version"],
        "spec_count": info["spec_count"],
        "test_roots": info["test_roots"],
        "session_count": info["session_count"],
        "latest_session": info["latest_session"],
        "tags": info["tags"],
        "sessions": workspace_sessions(workspace),
    }


def tag_info(workspace: Workspace, tag: str) -> dict[str, Any]:
    """The tag *tag* as ``canary info -t TAG --json`` prints it: ``tag``, ``created_on``,
    ``metadata`` (how it was made), ``spec_count`` and the ``specs`` in it (``id``, ``name``).

    Raises:
        ~_canary.persistence.database.NotASelection: If *tag* is not a tag.
    """
    info = workspace.tag_info(tag)
    specs = info["specs"]
    return {
        "tag": tag,
        "created_on": info["created_on"],
        "metadata": info["metadata"],
        "spec_count": len(specs),
        "specs": [{"id": spec.id, "name": spec.display_name(resolve=True)} for spec in specs],
    }


def workspace_sessions(workspace: Workspace) -> list[dict[str, Any]]:
    """Every session of *workspace* whose directory is still there, oldest first: its
    ``name``, the job that launched it (``parent``, or ``None``), ``started_on``,
    ``finished_on``, ``state``, ``returncode``, ``argv``, ``job_count``, ``outcomes`` and
    whether it is ``removed`` (``canary rm -s``)."""
    present = (
        {p.name for p in workspace.sessions_dir.iterdir()}
        if workspace.sessions_dir.is_dir()
        else set()
    )
    keys = ("name", "parent", "started_on", "finished_on", "state", "returncode", "argv")
    removed = workspace.db.removed_sessions()
    sessions = []
    for row in workspace.db.get_sessions():
        if row["name"] in present:
            summary = session_summary(workspace, row)
            sessions.append(
                {key: row[key] for key in keys}
                | {"job_count": summary["job_count"], "outcomes": summary["outcomes"]}
                | {"removed": row["name"] in removed}
            )
    return sorted(sessions, key=lambda s: (s["started_on"] or "", s["name"]))
