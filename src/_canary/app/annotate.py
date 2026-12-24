# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Annotate a job's run with records and measurements: the running job, or a finished run."""

import dataclasses
import hashlib
import os
from dataclasses import dataclass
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
from .meta import meta_row
from .options import field
from .query_helpers import job_row_in_session
from .query_helpers import resolve_job_id
from .query_helpers import resolve_session_dir
from .query_helpers import row_exec_dir

if TYPE_CHECKING:
    from ..core.job import Job

logger = logging.get_logger(__name__)


@dataclass
class AnnotationRecord:
    """A record to add: its *kind* (``note``, ``software``, ...) and its fields."""

    kind: str
    record: dict[str, Any] = dataclasses.field(default_factory=dict)


@dataclass
class AnnotateOptions:
    """What to add to a job's run (*records* and *measurements*, by *author*), and which run.

    Without *job*, the job this process runs inside (``CANARY_LOCKFILE``); with it, that
    job's finished run: its latest, or the one in *session*.
    """

    records: list[AnnotationRecord] = field(
        default_factory=list, description="Records to add, each a kind and its fields"
    )
    measurements: dict[str, Any] = field(
        default_factory=dict,
        description="Add a measurement; the value is parsed as JSON, falling back to a string "
        "(repeatable)",
    )
    replace: bool = field(default=False, description="Replace measurements already recorded")
    author: str | None = field(
        default=None, description="Who adds the annotations (default: the user)"
    )
    job: str | None = field(
        default=None, description="Annotate this job's finished run (an ID prefix or a name)"
    )
    session: str | None = field(
        default=None,
        description="With job, the run in this session (a name, a prefix or 'LATEST'; default: "
        "the job's latest run)",
    )


class RunNotDone(ValueError):
    """The run to annotate after the fact has not finished."""


def annotate(options: AnnotateOptions, workspace: Workspace | None = None) -> list[dict[str, Any]]:
    """Add *options*' records and measurements to the run it names; return the records added.

    Raises:
        ValueError: If there is nothing to add, or *session* is given without *job*, or
            without *job* this is not inside a canary job.
        LookupError: If the job has no result (in *session*).
        RunNotDone: If the run is not done.
    """
    if not options.records and not options.measurements:
        raise ValueError("nothing to add: give records or measurements")
    if options.session and not options.job:
        raise ValueError("a session needs a job")
    if options.job is None:
        return annotate_this_job(options)
    workspace = workspace or Workspace.load()
    with workspace.operation("annotate") as op:
        op["jobs"] = 1
        return annotate_run(options, workspace)


def annotate_this_job(options: AnnotateOptions) -> list[dict[str, Any]]:
    """Annotate the job this process runs inside, found through ``CANARY_LOCKFILE``."""
    lockfile = os.getenv(LOCKFILE_ENV)
    if not lockfile:
        raise ValueError(
            f"without a job, annotate must run inside a canary job ({LOCKFILE_ENV} is not set)"
        )
    instance = load_instance(Path(lockfile))
    if (job_id := os.getenv(JOB_ID_ENV)) and job_id != instance.id:
        raise ValueError(f"{lockfile} is not the lock of job {job_id} ({JOB_ID_ENV})")
    with instance.open() as f:
        added = [f.add_record(r.kind, r.record, author=options.author) for r in options.records]
        for name, value in options.measurements.items():
            f.add_measurement(name, value, replace=options.replace)
    return added


def annotate_run(options: AnnotateOptions, workspace: Workspace) -> list[dict[str, Any]]:
    """Annotate the finished run *options* names.

    Its lock file is updated and the annotations journaled into the run's session, so
    which run is the job's latest does not change.  Each measurement also gets a ``measurement`` record by the
    author, so a value added after the fact is told apart from one the job produced.
    Nothing is written if a measurement exists and not *replace*.
    """
    assert options.job is not None
    job_id = resolve_job_id(workspace, options.job)
    if options.session is None and job_id in workspace.db.meta_ids():
        return annotate_meta(workspace, job_id, options)
    if options.session is None:
        row = workspace.db.get_results([job_id]).get(job_id)
    else:
        session = resolve_session_dir(workspace, options.session).name
        row = job_row_in_session(workspace, job_id, session)
    if row is None:
        where = f" in session {options.session}" if options.session is not None else ""
        raise LookupError(f"job {short_id(job_id)} has no result{where}")
    if row["state"].phase is not JobPhase.DONE:
        raise RunNotDone(f"job {short_id(job_id)} in session {row['session']} is not done")

    lockfile = row_exec_dir(workspace, row) / "testcase.lock"
    if lockfile.exists():
        with file_lock(lockfile):
            stored: "Job" = json.loads(lockfile.read_text())
            added = add_annotations(stored.records, stored.measurements, options)
            json.safesave(lockfile, stored)
    else:
        logger.warning(f"{lockfile} is gone; annotating the journal only")
        records, measurements = list(row["records"]), as_measurements(row["measurements"])
        added = add_annotations(records, measurements, options)
    attempt = workspace.db.run_attempt(job_id, row["session"])
    if attempt is None:
        raise LookupError(f"job {short_id(job_id)} has no run in session {row['session']}")
    journal_annotations(workspace, job_id, row["session"], attempt, options, added)
    return added


def annotate_meta(
    workspace: Workspace, job_id: str, options: AnnotateOptions
) -> list[dict[str, Any]]:
    """Annotate a meta job, which has no run: its spec keeps the annotations, each with the
    ``basis`` it was made on, the latest run of each job below it.  The spec keeps each
    distinct basis once, in ``bases``, and a record names its basis by digest."""
    with workspace.db.edit_meta_job(job_id) as spec:
        basis = meta_row(workspace, job_id)["basis"]
        digest = hashlib.sha256(json.dumps(basis, sort_keys=True).encode()).hexdigest()[:16]
        spec.attributes.setdefault("bases", {})[digest] = basis
        measurements = as_measurements(spec.attributes["measurements"])
        added = add_annotations(spec.attributes["records"], measurements, options)
        for record in added:
            record["basis"] = digest
        spec.attributes["measurements"] = measurements.data
    return added


def journal_annotations(
    workspace: Workspace,
    job_id: str,
    session: str,
    attempt: int,
    options: AnnotateOptions,
    added: list[dict[str, Any]],
) -> None:
    """Write the annotations to the session's journal and pack it again, so an ended session
    stays one file."""
    kept = {r["record"]["name"] for r in added if r["kind"] == "measurement"}

    def action(name: str) -> str:
        if options.replace:
            return jobrecords.REPLACE
        return jobrecords.SET if name in kept else jobrecords.OVERRULED

    with JournalWriter(workspace.journal_dir) as out:
        jobjournal.record_additions(
            out,
            job_id,
            session,
            attempt,
            [(name, value, action(name)) for name, value in options.measurements.items()],
            added,
            annotation=True,
        )
    try:
        JournalIndex(workspace.db.path, workspace.journal_dir).finish_session(session)
    except Exception:
        logger.warning("Failed to pack the journal of session %s", session, exc_info=True)


def add_annotations(
    records: list[dict[str, Any]], measurements: Measurements, options: AnnotateOptions
) -> list[dict[str, Any]]:
    """Add the annotations to *records* and *measurements*; a measurement already recorded is
    kept, and warned of, unless *options* replace it (it is still journaled)."""
    taken = [] if options.replace else [n for n in options.measurements if n in measurements.data]
    if taken:
        logger.warning(
            f"measurements {taken} were already recorded; keeping the recorded values "
            "(replace them to change them)"
        )
    author = options.author or default_author()
    added = [make_record(r.kind, r.record, author=author) for r in options.records]
    for name, value in options.measurements.items():
        if name in taken:
            continue
        entry: dict[str, Any] = {"name": name, "value": value}
        if name in measurements.data:
            entry["previous"] = measurements.data[name]
        measurements.add_measurement(name, value)
        added.append(make_record("measurement", entry, author=author))
    records.extend(added)
    return added


def as_measurements(value: Any) -> Measurements:
    if isinstance(value, Measurements):
        return value
    return Measurements(data=unnest_measurements(value or {}))
