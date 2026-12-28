# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""``canary measurement``: add measurements to a job's run, the running job's or a finished one."""

import json as rawjson
import os
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from ..core import jobjournal
from ..core import jobrecords
from ..core.job import CANARY_MEASUREMENTS
from ..core.job import JOB_ID_ENV
from ..core.job import LOCKFILE_ENV
from ..core.job import JobPhase
from ..core.job import Measurements
from ..core.job import unnest_measurements
from ..core.jobspec import short_id
from ..core.note import Note
from ..core.note import make_note
from ..core.note import parse_object
from ..core.note import person
from ..core.testinst import load_instance
from ..persistence.journal_index import JournalIndex
from ..stop import UsageError
from ..util import json_helper as json
from ..util import logging
from ..util.filesystem import file_lock
from ..util.journal import JournalWriter
from ..workspace.workspace import Workspace
from .annotate import resolve_object
from .annotate import this_run
from .query_helpers import resolve_session_dir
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
        raise UsageError(
            f"without job:ID, measurement must run inside a canary job ({LOCKFILE_ENV} is not set)"
        )
    instance = load_instance(Path(lockfile))
    if (job_id := os.getenv(JOB_ID_ENV)) and job_id != instance.id:
        raise ValueError(f"{lockfile} is not the lock of job {job_id} ({JOB_ID_ENV})")
    with instance.open() as f:
        for name, value in measurements.items():
            f.add_measurement(name, value, replace=replace)


class NotAJob(UsageError):
    """A measurement was given a session or an epic."""


def resolve_job(workspace: Workspace, object: str) -> str:
    """The full ID of the job *object* names, as :func:`~.annotate.resolve_object` reads it.

    Raises:
        NotAJob: If *object* names a session or an epic.
        ValueError: If it names no job, or more than one.
    """
    if (parsed := parse_object(object)) and parsed[0] != "job":
        raise NotAJob(f"a measurement is on a job, not {parsed[0]} {object!r}")
    return resolve_object(workspace, object)[1]


def measure_finished_run(
    workspace: Workspace,
    job_id: str,
    measurements: dict[str, Any],
    *,
    replace: bool = False,
    session: str | None = None,
    author: str | None = None,
) -> dict[str, Any]:
    """Add *measurements*, by name, to a job's run in *session* (a name, a prefix or ``LATEST``),
    by default its latest; return those added.

    The run's lock file is updated and the measurements journaled into its session, so which run is
    the job's latest does not change.  A note by the user, or *author*, says which were added, so a
    value added after the fact is told apart from one the job produced.  A measurement already
    recorded is kept, with a warning, unless *replace*.  One under a name of canary's is
    ignored, with a warning.

    Raises:
        ValueError: If there are no measurements, or one has no name.
        LookupError: If the job has no run there.
        RunNotDone: If the run is not done.
    """
    check_names(measurements)
    row = run_row(workspace, job_id, session)
    for name in CANARY_MEASUREMENTS.intersection(measurements):
        jobjournal.warn_ignored(row["spec_name"], name)
    measurements = {k: v for k, v in measurements.items() if k not in CANARY_MEASUREMENTS}
    if not measurements:
        return {}
    if row["state"].phase is not JobPhase.DONE:
        raise RunNotDone(f"job {short_id(job_id)} in session {row['session']} is not done")
    with workspace.operation("measurement") as op:
        op["jobs"] = 1
        return measure_run(workspace, row, measurements, replace, person(author))


def run_row(workspace: Workspace, job_id: str, session: str | None = None) -> dict[str, Any]:
    """The result of *job_id*'s run in *session* (a name, a prefix or ``LATEST``), by default its
    latest.

    Raises:
        LookupError: If it has no run there.
    """
    if session is None:
        row = workspace.db.get_results([job_id]).get(job_id)
    else:
        session = resolve_session_dir(workspace, session).name
        row = workspace.db.get_result(job_id, session)
    if row is None:
        where = f"run in session {session}" if session else "result"
        raise LookupError(f"job {short_id(job_id)} has no {where}")
    return row


def measurements_of(
    workspace: Workspace, job_id: str, session: str | None = None
) -> dict[str, Any]:
    """The measurements of *job_id*'s run in *session*, by default its latest."""
    return as_measurements(run_row(workspace, job_id, session)["measurements"]).data


def measurements_of_this_run() -> dict[str, Any]:
    """The measurements of the run of the job this process is inside, read from the journal."""
    folded = jobjournal.run_fold(*this_run())
    return {row[3]: json.loads(row[-1]) for row in folded.rows(jobrecords.MEASUREMENTS)}


def check_names(measurements: dict[str, Any]) -> None:
    if not measurements:
        raise UsageError("no measurements to add")
    if "" in measurements:
        raise UsageError("a measurement needs a name")


def measure_run(
    workspace: Workspace,
    row: dict[str, Any],
    measurements: dict[str, Any],
    replace: bool,
    author: str,
) -> dict[str, Any]:
    """Add *measurements* to the finished run of the result *row*, and a note by *author* that
    says which, so a value added after the fact is told apart from one the job produced; return
    the measurements added."""
    job_id, session = row["id"], row["session"]
    lockfile = row_exec_dir(workspace, row) / "testcase.lock"
    if lockfile.exists():
        with file_lock(lockfile):
            stored: "Job" = json.loads(lockfile.read_text())
            added = merge(stored.measurements, measurements, replace)
            json.safesave(lockfile, stored)
    else:
        logger.warning(f"{lockfile} is gone; writing to the journal only")
        added = merge(as_measurements(row["measurements"]), measurements, replace)
    attempt = workspace.db.run_attempt(job_id, session)
    if attempt is None:
        raise LookupError(f"job {short_id(job_id)} has no run in session {session}")
    note = None
    if added:
        text = "added measurements: " + ", ".join(
            f"{name} = {rawjson.dumps(value)}"
            + (f" (was {rawjson.dumps(previous[0])})" if previous else "")
            for name, (value, previous) in added.items()
        )
        note = make_note("job", job_id, text, author, session=session, attempt=attempt)
    journal_measurements(workspace, job_id, session, attempt, measurements, replace, added, note)
    return {name: value for name, (value, _) in added.items()}


def journal_measurements(
    workspace: Workspace,
    job_id: str,
    session: str,
    attempt: int,
    measurements: dict[str, Any],
    replace: bool,
    added: dict[str, Any],
    note: Note | None,
) -> None:
    """Write the measurements and *note* to the session's journal and pack it again, so an
    ended session stays one file."""

    def action(name: str) -> str:
        if replace:
            return jobrecords.REPLACE
        return jobrecords.SET if name in added else jobrecords.OVERRULED

    with JournalWriter(workspace.journal_dir) as out:
        jobjournal.record_additions(
            out,
            job_id,
            session,
            attempt,
            [(name, value, action(name)) for name, value in measurements.items()],
            annotation=True,
        )
        if note is not None:
            jobjournal.extend(out, [jobrecords.note_record(note)])
    try:
        JournalIndex(workspace.db.path, workspace.journal_dir).finish_session(session)
    except Exception:
        logger.warning("Failed to pack the journal of session %s", session, exc_info=True)


def merge(
    recorded: Measurements, new: dict[str, Any], replace: bool
) -> dict[str, tuple[Any, tuple[Any] | None]]:
    """Add *new* to *recorded*; return those added, each with ``(previous,)`` if it replaced one.
    Unless *replace*, a measurement already recorded is kept, with a warning."""
    taken = [] if replace else [n for n in new if n in recorded.data]
    if taken:
        logger.warning(
            f"measurements {taken} were already recorded; keeping the recorded values "
            "(replace them to change them)"
        )
    added: dict[str, tuple[Any, tuple[Any] | None]] = {}
    for name, value in new.items():
        if name in taken:
            continue
        previous = (recorded.data[name],) if name in recorded.data else None
        recorded.add_measurement(name, value)
        added[name] = (value, previous)
    return added


def as_measurements(value: Any) -> Measurements:
    if isinstance(value, Measurements):
        return value
    return Measurements(data=unnest_measurements(value or {}))
