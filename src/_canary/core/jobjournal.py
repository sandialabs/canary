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
every other process (the session's parent, a tool) with ``OBSERVER``.  The runner and the
processes its job starts (``CANARY_JOB_ID`` set) name their files with the job's tag; those
the job starts leave theirs in ``inflight/``, where the runner folds them into the job when
it ends (:func:`merge_job`) and then moves those whose writers have exited (:func:`running`).
Writing the journal never fails a job: an error is logged and the job goes on.
"""

import atexit
import contextlib
import contextvars
import hashlib
import json as rawjson
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Container
from typing import Generator

from ..util import journal
from ..util import json_helper as json
from ..util import layout
from ..util import logging
from ..util.journal import JournalWriter
from ..util.journal import dumps
from . import jobrecords
from .job import JOB_ID_ENV
from .job import attempt_of
from .status import Outcome
from .status import get_category

if TYPE_CHECKING:
    from .job import Job

logger = logging.get_logger(__name__)

JOURNAL_ENV = "CANARY_JOURNAL"

#: The workspace operation this code runs in (``Workspace.operation``): its journal, its
#: name and the outcome it will record.
OPERATION: contextvars.ContextVar[tuple[Path, str, dict[str, Any]] | None] = contextvars.ContextVar(
    "op", default=None
)


def current_operation(journal_dir: Path) -> str | None:
    """The operation of the workspace whose journal is *journal_dir* that this code runs in,
    if any."""
    current = OPERATION.get()
    return current[1] if current is not None and current[0] == journal_dir else None


_authority: int | None = None
#: The job this process runs, if it is a job's runner.
_runner_of: str | None = None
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


@contextlib.contextmanager
def running(job: "Job") -> Generator[None, None, None]:
    """Run *job* in this process as its runner: its files are named with the job's tag, and
    when the block ends they are closed and moved, with those the job's processes left."""
    global _runner_of
    _runner_of = job.id
    try:
        yield
    finally:
        close()
        complete_job(job)
        _runner_of = None


def job_tag(job_id: str) -> str:
    """The tag of the files a job's processes write: enough of its id to tell it apart."""
    return "".join(c for c in job_id if c.isalnum())[:16]


def writer(directory: str | os.PathLike | None = None) -> JournalWriter | None:
    """This process's writer for the journal at *directory*, by default the one in
    ``CANARY_JOURNAL``; ``None`` if neither is given."""
    global _writer
    directory = str(directory) if directory is not None else os.getenv(JOURNAL_ENV)
    if not directory:
        return None
    if _runner_of is not None:
        tag, leave = job_tag(_runner_of), False
    elif job := os.getenv(JOB_ID_ENV):
        tag, leave = job_tag(job), True
    else:
        tag, leave = None, False
    with _lock:
        if _writer is None or (str(_writer.directory), _writer.tag) != (directory, tag):
            close()
            _writer = JournalWriter(directory, tag=tag, leave=leave)
        return _writer


def journal_dir(job: "Job") -> Path | None:
    if directory := os.getenv(JOURNAL_ENV):
        return Path(directory)
    session_dir = Path(job.workspace.root)
    if job.workspace.session and session_dir.parent.name == layout.SESSIONS:
        return session_dir.parent.parent / layout.JOURNAL
    return None


def close(session: str | None = None, *, keep: str | None = None) -> None:
    """Close this process's journal files, which moves them to ``completed/``, and forget
    what it wrote: a later write starts new files, which the fold reads as copies.  With
    *session*, close only this process's file of that session, and forget nothing.  With
    *keep*, leave this process's file of that shard open (an operation still running)."""
    global _writer
    with _lock:
        if keep is not None and session is None and _writer is not None:
            _written.clear()
            try:
                _writer.close(keep=keep)
            except Exception:
                logger.warning("Failed to close the journal", exc_info=True)
            return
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


def plain(value: Any) -> Any:
    """*value* as the JSON canary stores it (typed objects keep their ``__type__`` tags)."""
    return rawjson.loads(json.dumps_min(value))


def _sent(job: "Job", attempt: int, directory: Path) -> dict[str, Any]:
    """What this process wrote of *job*'s run *attempt* to the journal at *directory*: its
    definition's sha, digests of its run fields, allocation and measurements (by name), its
    last state and its record ids.  Kept by job id, since a process may hold several copies
    of one job."""
    # A forked child inherits its parent's memo and so starts from what the parent wrote;
    # a spawned one starts empty and writes the job again, which the fold ignores.
    key = (directory, job.id, attempt)
    if (sent := _written.get(key)) is None:
        sent = _written[key] = {
            "def_sha": None,
            "run": None,
            "allocation": None,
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


def _digest(value: Any) -> bytes:
    """A short digest of *value*'s JSON, to tell whether it changed without keeping it."""
    return hashlib.blake2b(dumps(value).encode("utf-8"), digest_size=16).digest()


def allocation_of(job: "Job") -> dict[str, Any]:
    """*job*'s allocation as journaled: not its ``state``, which the executor flips when it
    frees the resources, and which a job's lock derives from whether it is done."""
    return {k: v for k, v in job._allocation.items() if k != "state"}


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
    if not sent["def_sha"]:
        spec = plain(job.spec)
        out.append(jobrecords.definition(spec, session=session))
        sent["def_sha"] = jobrecords.definition_sha(spec)
    # What the lock holds beyond the spec, set as the job is set up: written again when it
    # changes, the run's latest kept.
    created = {
        "exec_path": str(job.workspace.path),
        "name": job.spec.name,
        "fullname": job.spec.fullname,
        "file_root": str(job.spec.file_root),
        "file_path": str(job.spec.file_path),
        "variables": plain(job.variables),
        "rparameters": plain(job.rparameters),
        "mask": plain(job._mask),
        "script_args": plain(job.script_args),
        **({"meta": True} if job.spec.meta else {}),
        **({"parent": dict(job.workspace.parent)} if job.workspace.parent else {}),
    }
    if (digest := _digest(created)) != sent["run"]:
        out.append(
            jobrecords.job_created(job.id, session, attempt, def_sha=sent["def_sha"], **created)
        )
        sent["run"] = digest
    allocation = plain(allocation_of(job))
    if (digest := _digest(allocation)) != sent["allocation"]:
        out.append(jobrecords.job_allocation(job.id, session, attempt, allocation))
        sent["allocation"] = digest
    for name, value in job.measurements.data.items():
        value = plain(value)
        digest = _digest(value)
        previous = sent["measurements"].get(name)
        if previous == digest:
            continue
        action = jobrecords.SET if previous is None else jobrecords.REPLACE
        measurement = jobrecords.job_measurement(
            job.id, session, attempt, name, value, action=action
        )
        out.append(measurement)
        sent["measurements"][name] = digest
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
        jobrecords.job_measurement(
            job_id, session, attempt, name, plain(value), action=action, annotation=annotation
        )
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
            out.extend(records, sync=False)
            out.sync()
    except Exception:
        logger.warning("Failed to write %d record(s) to the journal", len(records), exc_info=True)


def extend(out: JournalWriter, records: list[dict[str, Any]]) -> list[journal.Span]:
    """Append *records* with *out*, synced, and return where they went; unlike
    :func:`append`, an error is raised."""
    with _lock:
        return out.extend(records)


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


def job_fold(job: "Job") -> jobrecords.Fold | None:
    """The fold of what the processes of *job*'s run wrote that they left in ``inflight/``
    (its runner's too, if it died), or ``None`` if the job has no journal.

    A job not submitted by this process (a batch's, which the batch's session submits)
    takes the latest run journaled in its session: its lock may be the one rendered at
    setup, or lost with a dead node."""
    directory, session = journal_dir(job), job.workspace.session
    if directory is None or not session:
        return None
    attempt = attempt_of(job.timekeeper._submitted)
    return run_fold(directory, session, job.id, attempt or None)


def run_fold(
    directory: str | os.PathLike, session: str, job_id: str, attempt: int | None
) -> jobrecords.Fold:
    """The fold of the records of *job_id*'s run *attempt* (``None``: its latest) in the
    files of *session* tagged with the job."""
    records = []
    for path in journal.job_files(directory, session, job_tag(job_id)):
        try:
            records.extend(r for r in journal.read_segment(path).records if r.get("job") == job_id)
        except FileNotFoundError:
            continue  # moved by the job's runner since it was listed; it has it
    if attempt is None:
        attempt = max((r.get("attempt") or 0 for r in records), default=0)
    result = jobrecords.Fold()
    for record in records:
        if record.get("attempt") == attempt:
            result.add(record)
    return result


def measurement_action(display: str, name: str, taken: Container[str], *, replace: bool) -> str:
    """How a measurement *name* added to a run merges: a name *taken* already this run is
    warned of and journaled as overruled, unless *replace*."""
    if replace:
        return jobrecords.REPLACE
    if name in taken:
        logger.warning(
            f"{display}: measurement {name!r} was already recorded this run; keeping the first "
            "value (give yours another name, or pass replace=True to update your own)"
        )
        return jobrecords.OVERRULED
    return jobrecords.SET


def merge_job(job: "Job", *, state: bool = False) -> bool:
    """Fold into *job* the measurements and records its processes journaled, and with
    *state* its latest state and run fields; returns whether they journaled any of this run.

    A measurement journaled twice keeps the value the fold keeps (the first, unless one
    replaced it); a warning says when that is not the value *job* held.
    """
    try:
        folded = job_fold(job)
        if folded is None or not folded.tables[jobrecords.EVENTS.name]:
            return False
        with _lock:
            _merge(job, folded, state=state)
            _mark_sent(job, folded)
        return True
    except Exception:
        logger.warning("Failed to read %s from the journal", job.display_name(), exc_info=True)
        return False


def _merge(job: "Job", folded: jobrecords.Fold, *, state: bool) -> None:
    from .job import JobPhase
    from .status import Status

    for row in folded.rows(jobrecords.MEASUREMENTS):
        m = dict(zip(jobrecords.MEASUREMENTS.columns, row))
        value = json.loads(m["value"])
        if m["name"] in job.measurements.data:
            held = job.measurements.data[m["name"]]
            if _digest(plain(held)) != _digest(rawjson.loads(m["value"])):
                logger.warning(
                    f"{job.display_name()}: measurement {m['name']!r} was recorded more "
                    f"than once; keeping {value!r}, not {held!r}"
                )
        job.measurements.data[m["name"]] = value
    have = {record["id"] for record in job.records}
    for r in sorted(
        (dict(zip(jobrecords.RECORDS.columns, row)) for row in folded.rows(jobrecords.RECORDS)),
        key=lambda r: (r["t"], r["rid"]),
    ):
        if r["rid"] not in have:
            record = {"author": r["author"], "date": r["date"], "kind": r["kind"]}
            job.records.append({"id": r["rid"], **record, "record": json.loads(r["body"])})
    if not state:
        return
    if runs := folded.rows(jobrecords.RUNS):
        created = rawjson.loads(dict(zip(jobrecords.RUNS.columns, runs[-1]))["payload"])
        job.variables = created.get("variables") or {}
    if latest := folded.rows(jobrecords.LATEST):
        fields = dict(zip(jobrecords.LATEST.columns, latest[-1]))
        job.status = Status.from_dict(
            {
                "category": fields["category"],
                "outcome": fields["status"],
                "reason": fields["reason"],
                "code": -1 if fields["exit_code"] is None else fields["exit_code"],
            }
        )
        job.state.phase = JobPhase(fields["phase"])
        for name in TIMES:
            if fields[name] is not None:
                setattr(job.timekeeper, f"_{name}", fields[name])


def _mark_sent(job: "Job", folded: jobrecords.Fold) -> None:
    """Take what *folded* holds of *job* as written by this process: it is journaled."""
    if (out := writer(journal_dir(job))) is None:
        return
    sent = _sent(job, attempt_of(job.timekeeper._submitted), out.directory)
    for row in folded.rows(jobrecords.MEASUREMENTS):
        m = dict(zip(jobrecords.MEASUREMENTS.columns, row))
        sent["measurements"][m["name"]] = _digest(rawjson.loads(m["value"]))
    sent["records"].update(row[0] for row in folded.rows(jobrecords.RECORDS))


def journaled(job: "Job", state: dict[str, Any]) -> None:
    """Take the measurements and records of *state*, which *job*'s runner journaled and sent
    (``Job.getstate``), as written by this process."""
    try:
        with _lock:
            if (out := writer(journal_dir(job))) is None:
                return
            sent = _sent(job, attempt_of(job.timekeeper._submitted), out.directory)
            if measurements := state.get("measurements"):
                for name, value in measurements.data.items():
                    sent["measurements"][name] = _digest(plain(value))
            sent["records"].update(record["id"] for record in state.get("records") or [])
    except Exception:
        logger.debug("Failed to note what %s journaled", job.display_name(), exc_info=True)


def complete_job(job: "Job") -> None:
    """Move to ``completed/`` the files *job*'s processes left in ``inflight/`` whose writers
    have exited: a helper the job left running on this host keeps its file where it is, still
    read, until its session is packed.  A writer on another host cannot be seen; the job's
    launcher having returned, it is taken to have exited with it."""
    try:
        directory, session = journal_dir(job), job.workspace.session
        if directory is not None and session:
            left = journal.job_files(directory, session, job_tag(job.id))
            journal.complete(
                directory,
                session,
                [p for p in left if journal.writer_gone(p.name, other_hosts=True)],
            )
    except Exception:
        logger.warning("Failed to complete the journal of %s", job.display_name(), exc_info=True)


def upstream_runs(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The run of each upstream job a job used, by upstream ID, from the ``dependency``
    records canary wrote (author ``canary``, with the upstream's ``id`` and ``session``).
    A workspace may hold a record of that kind a job added itself; it names no run."""
    runs: dict[str, dict[str, Any]] = {}
    for r in records:
        record = r.get("record")
        if r.get("kind") != "dependency" or r.get("author") != "canary":
            continue
        if isinstance(record, dict) and "id" in record and "session" in record:
            runs[record["id"]] = record
    return runs


def job_from_journal(
    directory: Path,
    sessions_dir: Path,
    session: str,
    job_id: str,
    _sessions: dict[str, list[dict[str, Any]]] | None = None,
    _made: dict[tuple[str, str], "Job"] | None = None,
) -> "Job | None":
    """*job_id*'s latest run in *session*, rebuilt from the journal at *directory* alone, with
    the runs of its upstreams that it used: what its lock file shows, or ``None`` if the
    session has no run of it.  It reads each session it needs whole: for rendering a lock
    again, not for a hot path."""
    from .execspace import ExecutionSpace
    from .job import Dependency
    from .job import Job

    sessions = {} if _sessions is None else _sessions
    made = {} if _made is None else _made
    if (session, job_id) in made:
        return made[(session, job_id)]
    if session not in sessions:
        sessions[session] = list(journal.session_records(directory, session))
    records = sessions[session]
    runs = [r for r in records if r.get("job") == job_id and isinstance(r.get("attempt"), int)]
    if not runs:
        return None
    attempt = max(r["attempt"] for r in runs)
    folded = jobrecords.fold(r for r in runs if r["attempt"] == attempt)
    (run,) = folded.rows(jobrecords.RUNS)
    created = rawjson.loads(dict(zip(jobrecords.RUNS.columns, run))["payload"])
    spec = next(r["payload"]["spec"] for r in records if r.get("id") == created["def"])
    space = ExecutionSpace(
        root=sessions_dir / session,
        path=Path(created["exec_path"]),
        session=session,
        parent=created.get("parent"),
    )
    job = Job(spec=json.loads(dumps(spec)), workspace=space, rparameters=created.get("rparameters"))
    made[(session, job_id)] = job
    job.script_args = list(created.get("script_args") or [])
    if (mask := created.get("mask")) is not None:
        job._mask = json.loads(dumps(mask))
    if allocations := folded.rows(jobrecords.ALLOCATIONS):
        allocation = rawjson.loads(allocations[-1][-1])
        job._allocation = {"metadata": {}, "resources": {}, **allocation, "state": "inactive"}
    _merge(job, folded, state=True)
    if not job.state.is_done() and job._allocation["resources"]:
        job._allocation["state"] = "active"
    upstreams = upstream_runs(job.records)
    for dep in job.spec.dependencies:
        used = upstreams.get(dep.spec["id"] if isinstance(dep.spec, dict) else dep.spec.id)
        if used is None:
            continue
        up = job_from_journal(directory, sessions_dir, used["session"], used["id"], sessions, made)
        if up is not None:
            job.dependencies.append(Dependency(job=up, when=used["when"]))
    return job
