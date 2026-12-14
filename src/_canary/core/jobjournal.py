# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Writing a job's records to the workspace journal.

A job's journal is the one in ``CANARY_JOURNAL``, which a session sets for itself and the
processes it starts, or else the ``journal`` beside the ``sessions`` directory that holds
the job.  A job outside any workspace session writes nothing.  Each process remembers what
it has written for each job (``_sent``), so a save writes only what changed since that
process last wrote: a ``job.state`` when the job's narrow state changed, and the
measurements and records it has not written yet.

The job's runner, the process forked to run one job, writes with authority ``RUNNER``;
every other process (the session's parent, a tool) with ``OBSERVER``.
Writing the journal never fails a job: an error is logged and the job goes on.
"""

import atexit
import json as rawjson
import os
import threading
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

_authority: int | None = None
_writer: JournalWriter | None = None
_written: dict[tuple[Path, str, int], dict[str, Any]] = {}
#: Guards the writer and the memo, which every thread of a process shares.
_lock = threading.RLock()


def _new_lock() -> None:
    global _lock
    _lock = threading.RLock()  # a fork may happen while another thread holds it


os.register_at_fork(after_in_child=_new_lock)


def set_authority(authority: int) -> None:
    """Make this process write its records with *authority*."""
    global _authority
    _authority = authority


def authority() -> int:
    """The authority of this process's ``job.state`` records: as set, else ``OBSERVER``."""
    return jobrecords.OBSERVER if _authority is None else _authority


def writer(directory: str | os.PathLike | None = None) -> JournalWriter | None:
    """This process's writer for the journal at *directory*, by default the one in
    ``CANARY_JOURNAL``; ``None`` if neither is given."""
    global _writer
    directory = str(directory) if directory is not None else os.getenv(JOURNAL_ENV)
    if not directory:
        return None
    with _lock:
        if _writer is None or str(_writer.directory) != directory:
            close()
            _writer = JournalWriter(directory)
        return _writer


def journal_dir(job: "Job") -> Path | None:
    if directory := os.getenv(JOURNAL_ENV):
        return Path(directory)
    session_dir = Path(job.workspace.root)
    if job.workspace.session and session_dir.parent.name == "sessions":
        return session_dir.parent.parent / "journal"
    return None


def close(session: str | None = None) -> None:
    """Close this process's journal files, which moves them to ``completed/``, and forget
    what it wrote: a later write starts new files, which the fold reads as copies.  With
    *session*, close only this process's file of that session, and forget nothing."""
    global _writer
    with _lock:
        if session is not None:
            if _writer is not None:
                try:
                    _writer.close(session)
                except Exception:
                    logger.warning("Failed to close the journal of %s", session, exc_info=True)
            return
        out, _writer = _writer, None
        _written.clear()
        if out is not None:
            try:
                out.close()
            except Exception:
                logger.warning("Failed to close the journal", exc_info=True)


atexit.register(close)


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


def _sent(job: "Job", attempt: int, directory: Path) -> dict[str, Any]:
    """What this process wrote of *job*'s run *attempt* to the journal at *directory*:
    whether its definition, its last state, its measurements' JSON by name, and its record
    ids.  Kept by job id, since a process may hold several copies of one job."""
    # A forked child inherits its parent's memo and so starts from what the parent wrote;
    # a spawned one starts empty and writes the job again, which the fold ignores.
    key = (directory, job.id, attempt)
    if (sent := _written.get(key)) is None:
        sent = _written[key] = {
            "created": False,
            "state": None,
            "measurements": {},
            "records": set(),
        }
    return sent


#: The times of a job's state, which ``Timekeeper`` keeps as ``_<name>``.
TIMES = ("submitted", "staged", "started", "stopped", "finished")


def time_or_none(value: float) -> float | None:
    """A ``Timekeeper`` time, whose negative value means not yet."""
    return None if value < 0 else float(value)


def state_of(job: "Job") -> dict[str, Any]:
    tk = job.timekeeper
    return {
        "phase": job.state.phase.value,
        "category": job.status.category.value,
        "status": job.status.outcome.name,
        "reason": job.status.reason,
        "exit_code": job.status.code,
        **{name: time_or_none(getattr(tk, f"_{name}")) for name in TIMES},
    }


def record_job(job: "Job", directory: str | os.PathLike | None = None) -> None:
    """Write what changed in *job* since this process last wrote it, to the journal at
    *directory* or else the job's."""
    try:
        with _lock:
            _record_job(job, directory)
    except Exception:
        logger.warning("Failed to write %s to the journal", job.display_name(), exc_info=True)


def _record_job(job: "Job", directory: str | os.PathLike | None) -> None:
    out = writer(directory or journal_dir(job))
    session = job.workspace.session
    if out is None or not session:
        return
    attempt = attempt_of(job.timekeeper._submitted)
    sent = _sent(job, attempt, out.directory)
    if not sent["created"]:
        spec = plain(job.spec)
        out.append(jobrecords.definition(spec, session=session))
        created = jobrecords.job_created(
            job.id,
            session,
            attempt,
            def_sha=jobrecords.definition_sha(spec),
            exec_path=str(job.workspace.path),
            name=job.spec.name,
            fullname=job.spec.fullname,
            file_root=str(job.spec.file_root),
            file_path=str(job.spec.file_path),
            **({"runs": list(job.spec.runs)} if job.spec.runs else {}),
            **({"parent": dict(job.workspace.parent)} if job.workspace.parent else {}),
        )
        out.append(created)
        sent["created"] = True
    for name, value in job.measurements.data.items():
        value = plain(value)
        text = dumps(value)
        previous = sent["measurements"].get(name)
        if previous == text:
            continue
        action = jobrecords.SET if previous is None else jobrecords.REPLACE
        measurement = jobrecords.job_measurement(
            job.id, session, attempt, name, value, action=action
        )
        out.append(measurement)
        sent["measurements"][name] = text
    for record in job.records:
        if record["id"] not in sent["records"]:
            out.append(jobrecords.job_record(job.id, session, attempt, record))
            sent["records"].add(record["id"])
    current = state_of(job)
    key = tuple(current.values())
    if key != sent["state"]:
        record = jobrecords.job_state(job.id, session, attempt, authority=authority(), **current)
        out.append(record, sync=job.state.is_done())
        sent["state"] = key


def record_additions(
    out: JournalWriter | None,
    job_id: str,
    session: str,
    attempt: int,
    measurements: list[tuple[str, Any, str]],
    records: list[dict[str, Any]],
    *,
    annotation: bool = False,
) -> None:
    """Write measurements ``(name, value, action)`` and records added to run *attempt* of
    job *job_id* by a process that does not run it: the test, through
    ``TestInstance.open``, or ``canary annotate``."""
    new = [
        jobrecords.job_measurement(job_id, session, attempt, name, plain(value), action=action)
        for name, value, action in measurements
    ]
    new += [
        jobrecords.job_record(job_id, session, attempt, record, annotation=annotation)
        for record in records
    ]
    append(out, new)


def append(out: JournalWriter | None, records: list[dict[str, Any]]) -> None:
    """Append *records* with *out* and sync; an error is logged, never raised."""
    try:
        with _lock:
            if out is None:
                return
            for record in records:
                out.append(record)
            out.sync()
    except Exception:
        logger.warning("Failed to write %d record(s) to the journal", len(records), exc_info=True)


def reconciled_state(
    job_id: str, session: str, attempt: int, times: dict[str, Any], *, outcome: str, reason: str
) -> dict[str, Any]:
    """The state of a run the session closed unfinished, as *outcome*."""
    o = Outcome.factory(outcome)
    return jobrecords.job_state(
        job_id,
        session,
        attempt,
        authority=jobrecords.RECONCILER,
        phase="DONE",
        category=get_category(o).value,
        status=o.name,
        reason=reason,
        exit_code=int(o.value),
        **times,
    )


def record_reconciled(job: "Job", *, outcome: str, reason: str) -> None:
    """Write that the session closed *job*, left unfinished, as *outcome*."""
    if not (session := job.workspace.session):
        return
    times = {k: v for k, v in state_of(job).items() if k in TIMES}
    attempt = attempt_of(job.timekeeper._submitted)
    record = reconciled_state(job.id, session, attempt, times, outcome=outcome, reason=reason)
    append(writer(journal_dir(job)), [record])


def record_overruled(job: "Job", name: str, value: Any) -> None:
    """Write a value of *job*'s measurement *name* that lost to the one recorded already: it
    is journaled, as everything recorded is, though no reader shows it."""
    try:
        if session := job.workspace.session:
            attempt = attempt_of(job.timekeeper._submitted)
            out = writer(journal_dir(job))
            record_additions(
                out, job.id, session, attempt, [(name, value, jobrecords.OVERRULED)], []
            )
    except Exception:
        logger.warning("Failed to journal a value of %s that lost", name, exc_info=True)
