# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Writing a job's records to the workspace journal.

A job's journal is the one in ``CANARY_JOURNAL``, which a session sets for itself and the
processes it starts, or else the ``journal`` beside the ``sessions`` directory that holds
the job.  A job outside any workspace session writes nothing.  Each process remembers what
it has written for each job (:class:`Sent`), so a save writes only what changed since that
process last wrote: a ``job.state`` when the job's narrow state changed, and the
measurements and records it has not written yet.

The job's runner, the process forked to run one job, writes with authority ``RUNNER``;
every other process (the session's parent, a tool) with ``OBSERVER``.
Writing the journal never fails a job: an error is logged and the job goes on.
"""

import dataclasses
import json as rawjson
import os
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from ..util import json_helper as json
from ..util import logging
from ..util.journal import JournalWriter
from ..util.journal import dumps
from . import jobrecords
from .status import Outcome
from .status import get_category

if TYPE_CHECKING:
    from .job import Job

logger = logging.get_logger(__name__)

JOURNAL_ENV = "CANARY_JOURNAL"

_authority = jobrecords.OBSERVER
_writer: JournalWriter | None = None


def set_authority(authority: int) -> None:
    """Make this process write its records with *authority*."""
    global _authority
    _authority = authority


def writer(directory: str | os.PathLike | None = None) -> JournalWriter | None:
    """This process's writer for the journal at *directory*, by default the one in
    ``CANARY_JOURNAL``; ``None`` if neither is given."""
    global _writer
    directory = str(directory) if directory is not None else os.getenv(JOURNAL_ENV)
    if not directory:
        return None
    if _writer is None or str(_writer.directory) != directory:
        if _writer is not None:
            _writer.close()
        _writer = JournalWriter(directory)
    return _writer


def journal_dir(job: "Job") -> Path | None:
    if directory := os.getenv(JOURNAL_ENV):
        return Path(directory)
    session_dir = Path(job.workspace.root)
    if job.workspace.session and session_dir.parent.name == "sessions":
        return session_dir.parent.parent / "journal"
    return None


def close() -> None:
    global _writer
    if _writer is not None:
        _writer.close()
        _writer = None


def attempt_of(submitted: float) -> int:
    """The run a job's records belong to, from when it was submitted (``Timekeeper``'s
    ``_submitted``): that time in microseconds.

    Results are ordered by submission time today, so a rerun's records outrank the earlier
    run's.  A job not yet submitted is attempt 0.
    """
    return int(round(submitted * 1e6)) if submitted >= 0 else 0


def plain(value: Any) -> Any:
    """*value* as the JSON canary stores it (typed objects keep their ``__type__`` tags)."""
    return rawjson.loads(json.dumps_min(value))


@dataclasses.dataclass
class Sent:
    attempt: int = -1
    created: bool = False
    state: tuple | None = None
    measurements: dict[str, str] = dataclasses.field(default_factory=dict)
    records: set[str] = dataclasses.field(default_factory=set)


def _sent(job: "Job", attempt: int) -> Sent:
    # A forked child inherits its parent's copy and so starts from what the parent wrote;
    # a spawned one starts empty and writes the job again, which the fold ignores.
    sent: Sent | None = job.__dict__.get("_journal_sent")
    if sent is None or sent.attempt != attempt:
        sent = Sent(attempt=attempt)
        job.__dict__["_journal_sent"] = sent
    return sent


def _time(value: float) -> float | None:
    return None if value < 0 else float(value)


def state_of(job: "Job") -> dict[str, Any]:
    tk = job.timekeeper
    return {
        "phase": job.state.phase.value,
        "category": job.status.category.value,
        "status": job.status.outcome.name,
        "reason": job.status.reason,
        "exit_code": job.status.code,
        "submitted": _time(tk._submitted),
        "staged": _time(tk._staged),
        "started": _time(tk._started),
        "stopped": _time(tk._stopped),
        "finished": _time(tk._finished),
    }


def record_job(job: "Job") -> None:
    """Write what changed in *job* since this process last wrote it."""
    try:
        _record_job(job)
    except Exception:
        logger.warning("Failed to write %s to the journal", job.display_name(), exc_info=True)


def _record_job(job: "Job") -> None:
    out = writer(journal_dir(job))
    session = job.workspace.session
    if out is None or not session:
        return
    attempt = attempt_of(job.timekeeper._submitted)
    sent = _sent(job, attempt)
    if not sent.created:
        spec = plain(job.spec)
        out.append(jobrecords.definition(spec))
        created = jobrecords.job_created(
            job.id,
            session,
            attempt,
            def_sha=jobrecords.definition_sha(spec),
            exec_path=str(job.workspace.path),
        )
        out.append(created)
        sent.created = True
    for name, value in job.measurements.data.items():
        value = plain(value)
        text = dumps(value)
        previous = sent.measurements.get(name)
        if previous == text:
            continue
        measurement = jobrecords.job_measurement(
            job.id, session, attempt, name, value, replace=previous is not None
        )
        out.append(measurement)
        sent.measurements[name] = text
    for record in job.records:
        if record["id"] not in sent.records:
            out.append(jobrecords.job_record(job.id, session, attempt, record))
            sent.records.add(record["id"])
    current = state_of(job)
    key = tuple(current.values())
    if key != sent.state:
        record = jobrecords.job_state(job.id, session, attempt, authority=_authority, **current)
        out.append(record, sync=job.state.is_done())
        sent.state = key


def record_additions(
    job: "Job",
    measurements: list[tuple[str, Any, bool]],
    records: list[dict[str, Any]],
    *,
    annotation: bool = False,
    directory: str | os.PathLike | None = None,
) -> None:
    """Write measurements ``(name, value, replace)`` and records added to *job* by a
    process that does not run it: the test, through ``TestInstance.open``, or
    ``canary annotate``."""
    session = job.workspace.session
    if session:
        directory = directory or journal_dir(job)
        attempt = attempt_of(job.timekeeper._submitted)
        record_additions_to(
            directory, job.id, session, attempt, measurements, records, annotation=annotation
        )


def record_additions_to(
    directory: str | os.PathLike | None,
    job_id: str,
    session: str,
    attempt: int,
    measurements: list[tuple[str, Any, bool]],
    records: list[dict[str, Any]],
    *,
    annotation: bool = False,
) -> None:
    """:func:`record_additions` for a run known only by its id, session and attempt."""
    try:
        out = writer(directory)
        if out is None:
            return
        for name, value, replace in measurements:
            value = plain(value)
            out.append(
                jobrecords.job_measurement(job_id, session, attempt, name, value, replace=replace)
            )
        for record in records:
            r = jobrecords.job_record(job_id, session, attempt, record, annotation=annotation)
            out.append(r)
        out.sync()
    except Exception:
        logger.warning("Failed to write %s to the journal", job_id[:7], exc_info=True)


def record_reconciled(job: "Job", *, outcome: str, reason: str) -> None:
    """Write that the session closed *job*, left unfinished, as *outcome*."""
    try:
        out = writer(journal_dir(job))
        session = job.workspace.session
        if out is None or not session:
            return
        o = Outcome.factory(outcome)
        current: dict[str, Any] = state_of(job) | {
            "phase": "DONE",
            "category": get_category(o).value,
            "status": o.name,
            "reason": reason,
            "exit_code": int(o.value),
        }
        attempt = attempt_of(job.timekeeper._submitted)
        record = jobrecords.job_state(
            job.id, session, attempt, authority=jobrecords.RECONCILER, **current
        )
        out.append(record, sync=True)
    except Exception:
        logger.warning("Failed to write %s to the journal", job.display_name(), exc_info=True)
