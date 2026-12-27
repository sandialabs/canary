# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary measurement``: add measurements to a job's run, the running job's or a finished one."""

import os
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from ..core import jobjournal
from ..core import jobrecords
from ..core.job import JOB_ID_ENV
from ..core.job import LOCKFILE_ENV
from ..core.job import JobPhase
from ..core.job import Measurements
from ..core.job import default_author
from ..core.job import make_record
from ..core.job import unnest_measurements
from ..core.jobspec import short_id
from ..core.testinst import load_instance
from ..persistence.journal_index import JournalIndex
from ..util import json_helper as json
from ..util import logging
from ..util.filesystem import file_lock
from ..util.journal import JournalWriter
from ..workspace.workspace import Workspace
from .annotate import InvalidObject
from .annotate import resolve_object
from .query_helpers import row_exec_dir

if TYPE_CHECKING:
    from ..core.job import Job

logger = logging.get_logger(__name__)


class RunNotDone(ValueError):
    """The run to add measurements to has not finished."""


def measure_this_run(measurements: dict[str, Any], *, replace: bool = False) -> None:
    """Add *measurements*, by name, to the run of the job this process is inside, found through
    ``CANARY_LOCKFILE``."""
    check_names(measurements)
    lockfile = os.getenv(LOCKFILE_ENV)
    if not lockfile:
        raise ValueError(
            f"without job:ID, measurement must run inside a canary job ({LOCKFILE_ENV} is not set)"
        )
    instance = load_instance(Path(lockfile))
    if (job_id := os.getenv(JOB_ID_ENV)) and job_id != instance.id:
        raise ValueError(f"{lockfile} is not the lock of job {job_id} ({JOB_ID_ENV})")
    with instance.open() as f:
        for name, value in measurements.items():
            f.add_measurement(name, value, replace=replace)


def resolve_job(workspace: Workspace, object: str) -> str:
    """The full ID of the job *object* (``job:ID``) names."""
    if not object.startswith("job:"):
        raise InvalidObject(f"a measurement is on a job, named job:ID, not {object!r}")
    return resolve_object(workspace, object)[1]


def measure_finished_run(
    workspace: Workspace, job_id: str, measurements: dict[str, Any], *, replace: bool = False
) -> list[dict[str, Any]]:
    """Add *measurements*, by name, to the latest run of a job; return the records added.

    The run's lock file is updated and the measurements journaled into its session, so which run is
    the job's latest does not change.  Each measurement also gets a ``measurement`` record by the
    user, so a value added after the fact is told apart from one the job produced.  A measurement
    already recorded is kept, with a warning, unless *replace*.

    Raises:
        ValueError: If there are no measurements, or one has no name.
        LookupError: If the job has no result.
        RunNotDone: If the run is not done.
    """
    check_names(measurements)
    row = workspace.db.get_results([job_id]).get(job_id)
    if row is None:
        raise LookupError(f"job {short_id(job_id)} has no result")
    if row["state"].phase is not JobPhase.DONE:
        raise RunNotDone(f"job {short_id(job_id)} in session {row['session']} is not done")
    with workspace.operation("measurement") as op:
        op["jobs"] = 1
        return measure_run(workspace, row, measurements, replace)


def check_names(measurements: dict[str, Any]) -> None:
    if not measurements:
        raise ValueError("no measurements to add")
    if "" in measurements:
        raise ValueError("a measurement needs a name")


def measure_run(
    workspace: Workspace, row: dict[str, Any], measurements: dict[str, Any], replace: bool
) -> list[dict[str, Any]]:
    """Add *measurements* to the finished run of the result *row*."""
    job_id, session = row["id"], row["session"]
    lockfile = row_exec_dir(workspace, row) / "testcase.lock"
    if lockfile.exists():
        with file_lock(lockfile):
            stored: "Job" = json.loads(lockfile.read_text())
            added = merge(stored.records, stored.measurements, measurements, replace)
            json.safesave(lockfile, stored)
    else:
        logger.warning(f"{lockfile} is gone; writing to the journal only")
        recorded = as_measurements(row["measurements"])
        added = merge(list(row["records"]), recorded, measurements, replace)
    attempt = workspace.db.run_attempt(job_id, session)
    if attempt is None:
        raise LookupError(f"job {short_id(job_id)} has no run in session {session}")
    journal_measurements(workspace, job_id, session, attempt, measurements, replace, added)
    return added


def journal_measurements(
    workspace: Workspace,
    job_id: str,
    session: str,
    attempt: int,
    measurements: dict[str, Any],
    replace: bool,
    added: list[dict[str, Any]],
) -> None:
    """Write the measurements to the session's journal and pack it again, so an ended session
    stays one file."""
    kept = {r["record"]["name"] for r in added}

    def action(name: str) -> str:
        if replace:
            return jobrecords.REPLACE
        return jobrecords.SET if name in kept else jobrecords.OVERRULED

    with JournalWriter(workspace.journal_dir) as out:
        jobjournal.record_additions(
            out,
            job_id,
            session,
            attempt,
            [(name, value, action(name)) for name, value in measurements.items()],
            added,
            annotation=True,
        )
    try:
        JournalIndex(workspace.db.path, workspace.journal_dir).finish_session(session)
    except Exception:
        logger.warning("Failed to pack the journal of session %s", session, exc_info=True)


def merge(
    records: list[dict[str, Any]], recorded: Measurements, new: dict[str, Any], replace: bool
) -> list[dict[str, Any]]:
    """Add *new* to *recorded*, and a record of each to *records*; return those records.  Unless
    *replace*, a measurement already recorded is kept, with a warning."""
    taken = [] if replace else [n for n in new if n in recorded.data]
    if taken:
        logger.warning(
            f"measurements {taken} were already recorded; keeping the recorded values "
            "(replace them to change them)"
        )
    added = []
    for name, value in new.items():
        if name in taken:
            continue
        entry: dict[str, Any] = {"name": name, "value": value}
        if name in recorded.data:
            entry["previous"] = recorded.data[name]
        recorded.add_measurement(name, value)
        added.append(make_record("measurement", entry, author=default_author()))
    records.extend(added)
    return added


def as_measurements(value: Any) -> Measurements:
    if isinstance(value, Measurements):
        return value
    return Measurements(data=unnest_measurements(value or {}))
