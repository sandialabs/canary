# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Annotate a finished run of a job: add records and measurements after the fact."""

from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from ..core.job import JobPhase
from ..core.job import MeasurementExists
from ..core.job import Measurements
from ..core.job import default_author
from ..core.job import make_record
from ..core.job import unnest_measurements
from ..util import json_helper as json
from ..util import logging
from ..util.filesystem import file_lock
from ..workspace.workspace import Workspace
from .query_helpers import job_row_in_session
from .query_helpers import resolve_job_id
from .query_helpers import resolve_session_dir
from .query_helpers import row_exec_dir

if TYPE_CHECKING:
    from ..core.job import Job

logger = logging.get_logger(__name__)


def annotate_run(
    job: str,
    *,
    session: str | None = None,
    records: list[tuple[str, dict[str, Any]]] | None = None,
    measurements: dict[str, Any] | None = None,
    replace: bool = False,
    author: str | None = None,
    start: Path | str | None = None,
) -> None:
    """Add *records* and *measurements* to the finished run of *job* in *session*.

    The run is the job's latest, or its run in *session* (a name, a unique prefix, or
    ``latest``).  Its lock file is updated, then its database row in place, so which run
    is the job's latest does not change.  Each measurement also gets a ``measurement``
    record by *author* (the user by default), so a value added after the fact is told
    apart from one the job produced.  Nothing is written if a measurement exists and not
    *replace*.

    Raises:
        ValueError: If *job* matches no job, or the run is not done.
        LookupError: If the job has no result (in *session*).
        MeasurementExists: If a measurement was recorded already (and not *replace*).
    """
    ws = Workspace.load(start) if start else Workspace.load()
    job_id = resolve_job_id(ws, job)
    if session is None:
        row = ws.db.get_results([job_id]).get(job_id)
    else:
        row = job_row_in_session(ws, job_id, resolve_session_dir(ws, session).name)
    if row is None:
        where = f" in session {session}" if session is not None else ""
        raise LookupError(f"job {job_id[:7]} has no result{where}")
    if row["state"].phase is not JobPhase.DONE:
        raise ValueError(f"job {job_id[:7]} in session {row['session']} is not done")

    author = author or default_author()
    records = records or []
    measurements = measurements or {}
    lockfile = row_exec_dir(ws, row) / "testcase.lock"
    if lockfile.exists():
        with file_lock(lockfile):
            stored: "Job" = json.loads(lockfile.read_text())
            add_annotations(
                stored.records, stored.measurements, records, measurements, replace, author
            )
            json.safesave(lockfile, stored)
        all_records, all_measurements = stored.records, stored.measurements
    else:
        logger.warning(f"{lockfile} is gone; annotating the database only")
        all_records = list(row["records"])
        all_measurements = as_measurements(row["measurements"])
        add_annotations(all_records, all_measurements, records, measurements, replace, author)
    ws.db.update_annotations(job_id, row["session"], all_measurements, all_records)


def add_annotations(
    stored_records: list[dict[str, Any]],
    stored: Measurements,
    records: list[tuple[str, dict[str, Any]]],
    measurements: dict[str, Any],
    replace: bool,
    author: str,
) -> None:
    if not replace and (taken := [name for name in measurements if name in stored.data]):
        raise MeasurementExists(
            f"measurements {taken} were already recorded; pass --replace to replace them"
        )
    for kind, fields in records:
        stored_records.append(make_record(kind, fields, author=author))
    for name, value in measurements.items():
        entry: dict[str, Any] = {"name": name, "value": value}
        if name in stored.data:
            entry["previous"] = stored.data[name]
        stored.add_measurement(name, value)
        stored_records.append(make_record("measurement", entry, author=author))


def as_measurements(value: Any) -> Measurements:
    if isinstance(value, Measurements):
        return value
    return Measurements(data=unnest_measurements(value or {}))
