# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Journal records of a job's life and their fold into table rows.

Each record converts to *candidate rows* of the tables below (:func:`candidate_rows`).
Two candidates with the same key are merged by the table's rule, which depends only on
the rows themselves, so the folded state depends on the set of records and not on the
order they are read in, and a record read twice changes nothing.  :class:`Fold` applies
the rules in Python; ``persistence.journal_index`` applies the same rules as SQL upserts over
the same candidate rows.  A new kind or rule must be added to both, and to the randomized
equivalence test.

Rules:

``max``
    The candidate with the greatest version (a tuple of the row's columns) wins.
``set``
    The first row for a key is kept.  Writers guarantee that one id never names two
    different records (ids are random or content hashes), so any copy is the same row.
``measurement``
    Within one run: the first value recorded (least ``(t, rid)``), unless a value was
    recorded with ``replace``, in which case the last of those (greatest ``(t, rid)``).
"""

import dataclasses
import hashlib
from collections import Counter
from typing import Any
from typing import Iterable
from typing import TypeGuard

from ..util.journal import RECORD_VERSION
from ..util.journal import dumps
from ..util.journal import make_record
from ..util.json_helper import finite
from .epic import Epic
from .job import JobPhase
from .note import Note

#: A higher phase always wins over a lower one in the same attempt.
PHASE_RANK: dict[str, int] = {phase.value: rank for rank, phase in enumerate(JobPhase)}

# Authority orders writers that report the same phase of the same attempt.  The parent that
# runs the session copies the runner's state when the job ends normally, and otherwise knows
# why it stopped the job (a timeout, --fail-fast, a signal) where the runner saw only an
# interrupt, so it outranks the runner.  The reconciler, which closes jobs left unfinished
# when a session ends, ranks below them both.
OBSERVER = 2
RUNNER = 1
RECONCILER = 0

DEFINITION = "definition"
JOB_CREATED = "job.created"
JOB_STATE = "job.state"
JOB_MEASUREMENT = "job.measurement"
JOB_RECORD = "job.record"
JOB_ANNOTATION = "job.annotation"
JOB_ALLOCATION = "job.allocation"
SESSION_CREATED = "session.created"
SESSION_STATE = "session.state"
SESSION_SEAL = "session.seal"
SESSION_REMOVE = "session.remove"
OP_BEGIN = "op.begin"
OP_END = "op.end"
SPEC = "spec"
SPEC_ALIAS = "spec.alias"
TAG = "tag"
EPIC = "epic"
#: No longer written; one with text folds into a note, any other is dropped.
EPIC_COMMENT = "epic.comment"
NOTE = "note"
KINDS = frozenset(
    (
        SPEC,
        SPEC_ALIAS,
        TAG,
        EPIC,
        EPIC_COMMENT,
        NOTE,
        DEFINITION,
        JOB_CREATED,
        JOB_STATE,
        JOB_MEASUREMENT,
        JOB_RECORD,
        JOB_ANNOTATION,
        JOB_ALLOCATION,
        SESSION_CREATED,
        SESSION_STATE,
        SESSION_SEAL,
        SESSION_REMOVE,
        OP_BEGIN,
        OP_END,
    )
)

#: A session that ended, however, outranks one running; between two ends, authority decides.
SESSION_PHASE_RANK: dict[str, int] = {"running": 0, "finished": 1, "crashed": 1}

# ``overruled`` is a value the process recording it knew lost to one already recorded; it is
# kept as an event only, so it cannot win however the clocks of its writers compare.
SET = "set"
REPLACE = "replace"
OVERRULED = "overruled"
APPEND = "append"
MEASUREMENT_ACTIONS = frozenset((SET, REPLACE, OVERRULED))
RECORD_ACTIONS = frozenset((APPEND,))

STATE_FIELDS = (
    "category",
    "status",
    "reason",
    "exit_code",
    "submitted",
    "staged",
    "started",
    "stopped",
    "finished",
    "failure_sig",
)
_TIME_FIELDS = frozenset(("submitted", "staged", "started", "stopped", "finished"))

#: Event payloads longer than this are left in the journal; the row keeps ``NULL``.
EVENT_PAYLOAD_LIMIT = 512


@dataclasses.dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[str, ...]
    key: tuple[str, ...]
    rule: str
    version: tuple[str, ...] = ()
    #: Whether the table keeps SQLite's rowid: rows of kilobytes, as a spec's blob, are
    #: slow in a ``WITHOUT ROWID`` table.
    rowid: bool = False

    def key_of(self, row: tuple) -> tuple:
        return tuple(row[self.columns.index(c)] for c in self.key)

    def version_of(self, row: tuple) -> tuple:
        return tuple(row[self.columns.index(c)] for c in self.version)


DEFINITIONS = Table(
    "job_definitions",
    ("sha", "spec_id", "family", "keywords", "file_root", "file_path"),
    key=("sha",),
    rule="set",
)
RUNS = Table(
    "job_runs",
    (
        "spec_id",
        "session",
        "attempt",
        "t",
        "rid",
        "def_sha",
        "exec_path",
        "launches",
        "parent_session",
        "parent_job",
        "payload",
    ),
    key=("spec_id", "session", "attempt"),
    rule="max",
    version=("t", "rid"),
)
LATEST = Table(
    "job_latest",
    ("spec_id", "session", "attempt", "rank", "authority", "t", "rid", "phase", *STATE_FIELDS),
    key=("spec_id", "session"),
    rule="max",
    version=("attempt", "rank", "authority", "t", "rid"),
)
ALLOCATIONS = Table(
    "job_allocations",
    ("spec_id", "session", "attempt", "t", "rid", "resources"),
    key=("spec_id", "session"),
    rule="max",
    version=("attempt", "t", "rid"),
)
MEASUREMENTS = Table(
    "job_measurements",
    ("spec_id", "session", "attempt", "name", "replace", "t", "rid", "value"),
    key=("spec_id", "session", "attempt", "name"),
    rule="measurement",
)
RECORDS = Table(
    "job_records",
    ("rid", "spec_id", "session", "attempt", "source", "kind", "author", "date", "t", "body"),
    key=("rid",),
    rule="set",
)
EVENTS = Table(
    "job_events",
    ("rid", "spec_id", "session", "attempt", "kind", "annotation", "t", "payload"),
    key=("rid",),
    rule="set",
)
SESSIONS = Table(
    "sessions",
    ("session", "t", "rid", "parent_session", "parent_job", "op", "root", "payload"),
    key=("session",),
    rule="max",
    version=("t", "rid"),
)
SESSION_LATEST = Table(
    "session_latest",
    (
        "session",
        "rank",
        "authority",
        "t",
        "rid",
        "phase",
        "started_on",
        "finished_on",
        "returncode",
        "error",
        "payload",
    ),
    key=("session",),
    rule="max",
    version=("rank", "authority", "t", "rid"),
)
SESSION_SEALS = Table(
    "session_seals",
    ("session", "t", "rid", "seal"),
    key=("session",),
    rule="max",
    version=("t", "rid"),
)
#: Whether a session is removed (``canary rm -s``): its runs stay recorded, but none of them
#: is its job's latest result.  The latest record wins, so an undo is a later record.
SESSION_REMOVALS = Table(
    "session_removals",
    ("session", "t", "rid", "removed"),
    key=("session",),
    rule="max",
    version=("t", "rid"),
)
# Keyed by ``op``, not ``session``: removing a session keeps the operations that made it.
OPERATIONS = Table(
    "operations",
    (
        "op",
        "rank",
        "t",
        "rid",
        "command",
        "started_on",
        "finished_on",
        "returncode",
        "error",
        "payload",
    ),
    key=("op",),
    rule="max",
    version=("rank", "t", "rid"),
)
#: The columns of ``specs_meta`` that a ``spec`` record carries, read without loading the
#: blob; ``options`` and ``assets`` are JSON.
SPEC_FIELDS = (
    "digest",
    "file_root",
    "file_path",
    "exec_dir",
    "options",
    "stdout",
    "assets",
    "source",
    "view",
)
# The blob is the last column: ``WorkspaceDatabase`` reads it as a row's last field.
SPECS = Table(
    "specs",
    ("spec_id", "t", "rid", "data"),
    key=("spec_id",),
    rule="max",
    version=("t", "rid"),
    rowid=True,
)
SPECS_META = Table(
    "specs_meta",
    ("spec_id", "t", "rid", *SPEC_FIELDS, "deps"),
    key=("spec_id",),
    rule="max",
    version=("t", "rid"),
)
#: The IDs jobs had before ``canary reindex --ids`` gave them new ones, so that an old ID
#: still names its job.
SPEC_ALIASES = Table(
    "spec_aliases", ("old", "t", "rid", "new"), key=("old",), rule="max", version=("t", "rid")
)
#: A tag's members (a JSON array of spec ids, ``NULL`` once deleted) and how it was made.
TAGS = Table(
    "tags",
    ("tag", "t", "rid", "members", "payload"),
    key=("tag",),
    rule="max",
    version=("t", "rid"),
)
#: An epic; its members are a JSON array of ``[kind, id]``, ``NULL`` once deleted.
EPICS = Table(
    "epics",
    ("epic", "t", "rid", "title", "description", "members", "created"),
    key=("epic",),
    rule="max",
    version=("t", "rid"),
)
#: One row per note, so that two made at once are both kept.  A note's ``on`` is the column
#: ``object``, because ``on`` is an SQL keyword.
NOTES = Table(
    "notes",
    ("rid", "object", "on_id", "session", "attempt", "author", "date", "text", "t"),
    key=("rid",),
    rule="set",
)
_MEASUREMENT_ORDER = tuple(MEASUREMENTS.columns.index(c) for c in ("replace", "t", "rid"))
TABLES: tuple[Table, ...] = (
    DEFINITIONS,
    RUNS,
    LATEST,
    ALLOCATIONS,
    MEASUREMENTS,
    RECORDS,
    EVENTS,
    SESSIONS,
    SESSION_LATEST,
    SESSION_SEALS,
    SESSION_REMOVALS,
    OPERATIONS,
    SPECS,
    SPECS_META,
    SPEC_ALIASES,
    TAGS,
    EPICS,
    NOTES,
)


def column_json(value: Any) -> str:
    """The JSON of *value* for a column of the index, which SQL and other tools parse: NaN
    and infinities, which the journal keeps, are ``null`` (SQLite before 3.42 fails on them,
    and with them every query of the results)."""
    text = dumps(value)
    if "NaN" in text or "Infinity" in text:
        text = dumps(finite(value))
    return text


class InvalidRecord(ValueError):
    pass


class UnknownKind(ValueError):
    """A record of a kind, or envelope version, that this version of canary does not fold."""


def definition_sha(spec: dict[str, Any]) -> str:
    return hashlib.sha256(dumps(spec).encode("utf-8")).hexdigest()


def definition(spec: dict[str, Any], **fields: Any) -> dict[str, Any]:
    """The record of a job's frozen definition, *spec* as plain JSON; its id is its hash."""
    return make_record(DEFINITION, {"spec": spec}, id=definition_sha(spec), **fields)


def _job_record(
    kind: str, job: str, session: str, attempt: int, payload: dict, **fields: Any
) -> dict[str, Any]:
    return make_record(kind, payload, job=job, session=session, attempt=attempt, **fields)


def job_created(
    job: str, session: str, attempt: int, *, def_sha: str, exec_path: str, **payload: Any
) -> dict[str, Any]:
    payload = {"def": def_sha, "exec_path": exec_path, **payload}
    return _job_record(JOB_CREATED, job, session, attempt, payload)


def job_state(
    job: str,
    session: str,
    attempt: int,
    *,
    phase: str,
    authority: int = RUNNER,
    t: float | None = None,
    **state: Any,
) -> dict[str, Any]:
    """A job's whole narrow state at *phase*.  It replaces the previous state, so it must
    repeat the fields (``started``, say) that still hold."""
    unknown = set(state) - set(STATE_FIELDS)
    if unknown:
        raise TypeError(f"unknown job state fields: {', '.join(sorted(unknown))}")
    return _job_record(
        JOB_STATE, job, session, attempt, {"phase": phase, **state}, authority=authority, t=t
    )


def job_measurement(
    job: str,
    session: str,
    attempt: int,
    name: str,
    value: Any,
    *,
    action: str = SET,
    annotation: bool = False,
) -> dict[str, Any]:
    """A measurement of run *attempt*; one made by ``canary measurement`` after the run is an
    *annotation*, which a session's seal leaves out."""
    payload = {"name": name, "value": value, "action": action}
    if annotation:
        payload["annotation"] = True
    return _job_record(JOB_MEASUREMENT, job, session, attempt, payload)


def job_record(
    job: str, session: str, attempt: int, record: dict[str, Any], *, annotation: bool = False
) -> dict[str, Any]:
    """*record* as made by ``core.job.make_record``; its id becomes the record's id."""
    payload = {k: record[k] for k in ("kind", "author", "date", "record")} | {"action": APPEND}
    kind = JOB_ANNOTATION if annotation else JOB_RECORD
    return make_record(kind, payload, id=record["id"], job=job, session=session, attempt=attempt)


def job_allocation(job: str, session: str, attempt: int, resources: Any) -> dict[str, Any]:
    return _job_record(JOB_ALLOCATION, job, session, attempt, {"resources": resources})


def session_created(
    session: str, *, parent: dict[str, str] | None, root: str, **payload: Any
) -> dict[str, Any]:
    """What a session was asked to run, where and by whom: written once, when it is prepared."""
    payload = {"parent": parent, "root": root, **payload}
    return make_record(SESSION_CREATED, payload, session=session)


def session_state(
    session: str,
    *,
    phase: str,
    authority: int,
    started_on: str | None,
    finished_on: str | None,
    returncode: int | None,
    error: str | None,
    **payload: Any,
) -> dict[str, Any]:
    """A session's state at *phase*, which replaces the previous one; times are ISO text."""
    payload = {
        "phase": phase,
        "started_on": started_on,
        "finished_on": finished_on,
        "returncode": returncode,
        "error": error,
        **payload,
    }
    return make_record(SESSION_STATE, payload, session=session, authority=authority)


def session_seal(session: str, *, seal: str) -> dict[str, Any]:
    """The *seal* of *session*'s jobs (see :func:`seal`) when a process that wrote into it has
    done."""
    return make_record(SESSION_SEAL, {"seal": seal}, session=session)


def session_remove(session: str, *, removed: bool = True, op: str | None = None) -> dict[str, Any]:
    """Remove *session* from view (``canary rm -s``), or with *removed* false restore it; *op* names
    the operation that did it."""
    return make_record(SESSION_REMOVE, {"removed": removed, "op": op}, session=session)


def spec_alias(old: str, new: str, *, op: str) -> dict[str, Any]:
    """The job once *old* is *new* now (``canary reindex --ids``)."""
    return make_record(SPEC_ALIAS, {"old": old, "new": new}, op=op)


def seal(jobs: Iterable[tuple]) -> str:
    """The seal of a session's *jobs*: for each, its id, the definition of its latest
    attempt, the id and status of its winning state, and how many records it has other than
    annotations (:func:`seal_jobs`).

    Records are counted, not hashed: a record is never rewritten, so a lost or added one
    changes the count, and a replaced state changes the winner.
    """
    lines = sorted(" ".join(str(field) for field in job) for job in jobs)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def seal_jobs(latest: list[tuple], runs: list[tuple], events: list[tuple]) -> list[tuple]:
    """The jobs :func:`seal` hashes, from a session's rows of ``job_latest``, ``job_runs`` and
    ``job_events``: one per job with a state."""
    job, attempt, rid, status = (
        LATEST.columns.index(c) for c in ("spec_id", "attempt", "rid", "status")
    )
    run_job, run_attempt, def_sha = (
        RUNS.columns.index(c) for c in ("spec_id", "attempt", "def_sha")
    )
    event_job, annotation = EVENTS.columns.index("spec_id"), EVENTS.columns.index("annotation")
    definitions = {(row[run_job], row[run_attempt]): row[def_sha] for row in runs}
    counts = Counter(row[event_job] for row in events if not row[annotation])
    return [
        (
            row[job],
            definitions.get((row[job], row[attempt])),
            row[rid],
            row[status],
            counts[row[job]],
        )
        for row in latest
    ]


def op_record(kind: str, op: str, **payload: Any) -> dict[str, Any]:
    """An ``op.begin`` or ``op.end`` of the operation *op*, a command that changed the
    workspace: its ``command``, ``argv``, ``environment`` and ``started_on``, and for an end
    ``finished_on``, ``returncode`` and ``error``.  An end repeats the begin's payload, so
    the latest record is the whole operation; one with no ``returncode`` was found
    interrupted."""
    return make_record(kind, payload, op=op)


def spec_record(op: str, spec_id: str, data: str, deps: list[str], **fields: Any) -> dict:
    """A ``spec`` record: the spec *spec_id* as stored, its blob *data* (text, so that the
    row folded from the record is the text written), the ids of its dependencies and the
    :data:`SPEC_FIELDS`."""
    unknown = set(fields) ^ set(SPEC_FIELDS)
    if unknown:
        raise TypeError(f"a spec record needs exactly the fields {SPEC_FIELDS}: {unknown}")
    return make_record(SPEC, {"id": spec_id, "data": data, "deps": deps, **fields}, op=op)


def tag_record(
    op: str, tag: str, members: list[str] | None, meta: dict[str, Any] | None = None
) -> dict:
    """A ``tag`` record: *tag* is now *members*, sorted, and *meta* says how they were
    chosen; ``None`` deletes the tag."""
    payload = {
        "tag": tag,
        "members": None if members is None else sorted(members),
        "meta": meta or {},
    }
    return make_record(TAG, payload, op=op)


def epic_record(op: str, epic: Epic, *, deleted: bool = False) -> dict:
    """An ``epic`` record: *epic* as it is now, or with ``null`` members once deleted."""
    payload = dataclasses.asdict(epic)
    if deleted:
        payload["members"] = None
    return make_record(EPIC, payload, op=op)


def note_record(note: Note, *, op: str | None = None) -> dict:
    """The ``note`` record of *note*, filed under the session of the run it is on, or else under
    *op*."""
    payload = {name: note[name] for name in ("on", "on_id", "author", "date", "text")}
    id, session, attempt = note["id"], note["session"], note["attempt"]
    if session is None:
        return make_record(NOTE, payload, id=id, op=op)
    return make_record(NOTE, payload, id=id, job=note["on_id"], session=session, attempt=attempt)


def unknown_label(record: dict[str, Any]) -> str:
    kind, v, payload = record.get("kind"), record.get("v"), record.get("payload")
    if v == RECORD_VERSION and kind in KINDS and isinstance(payload, dict):
        return f"{kind} action {payload.get('action')!r} (v{v})"
    return f"{kind} (v{v})"


def _invalid(record: dict[str, Any], what: str) -> InvalidRecord:
    return InvalidRecord(f"record {record.get('id')!r} ({record.get('kind')}): {what}")


def _is_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _optional_time(record: dict, payload: dict, name: str) -> float | None:
    value = payload.get(name)
    if value is None:
        return None
    if not (_is_number(value)):
        raise _invalid(record, f"{name} must be a number")
    return float(value)


def _optional_text(record: dict, payload: dict, name: str) -> str | None:
    value = payload.get(name)
    if not (value is None or isinstance(value, str)):
        raise _invalid(record, f"{name} must be text")
    return value


def candidate_rows(record: dict[str, Any]) -> list[tuple[Table, tuple]]:
    """The rows *record* proposes, one per table it touches.

    Raises :class:`UnknownKind` for a kind or envelope version this version does not fold and
    :class:`InvalidRecord` for a malformed record.
    """
    kind = record.get("kind")
    if record.get("v") != RECORD_VERSION:
        raise UnknownKind(f"record version {record.get('v')!r}")
    if kind not in KINDS:
        raise UnknownKind(f"unknown record kind {kind!r}")
    rid, t, payload = record.get("id"), record.get("t"), record.get("payload")
    if not (isinstance(rid, str) and bool(rid)):
        raise _invalid(record, "id must be non-empty text")
    if not (_is_number(t)):
        raise _invalid(record, "t must be a number")
    if not (isinstance(payload, dict)):
        raise _invalid(record, "payload must be an object")
    t = float(t)

    if kind == DEFINITION:
        spec = payload.get("spec")
        if not (isinstance(spec, dict)):
            raise _invalid(record, "spec must be an object")
        if not (rid == definition_sha(spec)):
            raise _invalid(record, "id is not the hash of the spec")
        row = (
            rid,
            spec.get("id"),
            spec.get("family"),
            column_json(spec.get("keywords") or []),
            None if spec.get("file_root") is None else str(spec["file_root"]),
            None if spec.get("file_path") is None else str(spec["file_path"]),
        )
        return [(DEFINITIONS, row)]

    if kind in (SESSION_CREATED, SESSION_STATE):
        return _session_rows(record, rid, t, payload)
    if kind == SESSION_SEAL:
        session, value = record.get("session"), payload.get("seal")
        if not (isinstance(session, str) and session and isinstance(value, str)):
            raise _invalid(record, "a seal needs a session and a seal")
        return [(SESSION_SEALS, (session, t, rid, value))]
    if kind == SESSION_REMOVE:
        session, value = record.get("session"), payload.get("removed")
        if not (isinstance(session, str) and session and isinstance(value, bool)):
            raise _invalid(record, "a removal needs a session and whether it is removed")
        return [(SESSION_REMOVALS, (session, t, rid, int(value)))]
    if kind in (OP_BEGIN, OP_END):
        return [(OPERATIONS, _op_row(record, rid, t, payload))]
    if kind == SPEC:
        if payload.get("file_path") == "memory":  # a meta job, which can no longer be loaded
            return []
        return _spec_rows(record, rid, t, payload)
    if kind == SPEC_ALIAS:
        old, new = payload.get("old"), payload.get("new")
        if not (isinstance(old, str) and old and isinstance(new, str) and new):
            raise _invalid(record, "an alias needs an old and a new id")
        return [(SPEC_ALIASES, (old, t, rid, new))]
    if kind == TAG:
        return [(TAGS, _tag_row(record, rid, t, payload))]
    if kind == EPIC:
        return [(EPICS, _epic_row(record, rid, t, payload))]
    if kind == NOTE:
        return [(NOTES, _note_row(record, rid, t, payload))]
    if kind == EPIC_COMMENT:
        body = payload.get("record")
        if not (isinstance(body, dict) and isinstance(body.get("text"), str) and body["text"]):
            return []
        note = {**payload, "on": "epic", "on_id": payload.get("epic"), "text": body["text"]}
        return [(NOTES, _note_row(record, rid, t, note))]

    job, session, attempt = record.get("job"), record.get("session"), record.get("attempt")
    if not (isinstance(job, str) and bool(job)):
        raise _invalid(record, "job must be non-empty text")
    if not (isinstance(session, str) and bool(session)):
        raise _invalid(record, "session must be non-empty text")
    if not (_is_int(attempt) and attempt >= 0):
        raise _invalid(record, "attempt must be a non-negative integer")
    text = column_json(payload)
    annotated = payload.get("annotation", False)
    if not isinstance(annotated, bool):
        raise _invalid(record, "annotation must be true or false")
    event = (
        rid,
        job,
        session,
        attempt,
        kind,
        int(kind == JOB_ANNOTATION or annotated),
        t,
        text if len(text) <= EVENT_PAYLOAD_LIMIT else None,
    )
    rows: list[tuple[Table, tuple]] = [(EVENTS, event)]

    if kind == JOB_CREATED:
        def_sha = _optional_text(record, payload, "def")
        exec_path = _optional_text(record, payload, "exec_path")
        launches = payload.get("launches", False)
        if not isinstance(launches, bool):
            raise _invalid(record, "launches must be true or false")
        parent = payload.get("parent") or {}
        if not (isinstance(parent, dict) and all(isinstance(v, str) for v in parent.values())):
            raise _invalid(record, "parent must name a session and a job")
        row = (job, session, attempt, t, rid, def_sha, exec_path, int(launches))
        rows.append((RUNS, (*row, parent.get("session"), parent.get("job"), text)))
    elif kind == JOB_STATE:
        phase = payload.get("phase")
        if not (phase in PHASE_RANK):
            raise _invalid(record, f"unknown phase {phase!r}")
        authority = record.get("authority", RUNNER)
        if not (_is_int(authority)):
            raise _invalid(record, "authority must be an integer")
        exit_code = payload.get("exit_code")
        if not (exit_code is None or _is_int(exit_code)):
            raise _invalid(record, "exit_code must be an integer")
        state = []
        for name in STATE_FIELDS:
            if name in _TIME_FIELDS:
                state.append(_optional_time(record, payload, name))
            elif name == "exit_code":
                state.append(exit_code)
            else:
                state.append(_optional_text(record, payload, name))
        row = (job, session, attempt, PHASE_RANK[phase], authority, t, rid, phase, *state)
        rows.append((LATEST, row))
    elif kind == JOB_MEASUREMENT:
        name = payload.get("name")
        if not (isinstance(name, str) and bool(name)):
            raise _invalid(record, "name must be non-empty text")
        if not ("value" in payload):
            raise _invalid(record, "a measurement needs a value")
        action = payload.get("action", SET)
        if action not in MEASUREMENT_ACTIONS:
            raise UnknownKind(f"unknown measurement action {action!r}")
        if action == OVERRULED:
            return rows
        replace = 1 if action == REPLACE else 0
        value = column_json(payload["value"])
        rows.append((MEASUREMENTS, (job, session, attempt, name, replace, t, rid, value)))
    elif kind in (JOB_RECORD, JOB_ANNOTATION):
        if payload.get("action", APPEND) not in RECORD_ACTIONS:
            raise UnknownKind(f"unknown record action {payload.get('action')!r}")
        source = "annotation" if kind == JOB_ANNOTATION else "record"
        row = (
            rid,
            job,
            session,
            attempt,
            source,
            _optional_text(record, payload, "kind"),
            _optional_text(record, payload, "author"),
            _optional_text(record, payload, "date"),
            t,
            column_json(payload.get("record")),
        )
        rows.append((RECORDS, row))
    elif kind == JOB_ALLOCATION:
        rows.append(
            (ALLOCATIONS, (job, session, attempt, t, rid, column_json(payload.get("resources"))))
        )
    return rows


def _session_rows(record: dict, rid: str, t: float, payload: dict) -> list[tuple[Table, tuple]]:
    session = record.get("session")
    if not (isinstance(session, str) and bool(session)):
        raise _invalid(record, "session must be non-empty text")
    if record["kind"] == SESSION_CREATED:
        parent = payload.get("parent") or {}
        if not (isinstance(parent, dict) and all(isinstance(v, str) for v in parent.values())):
            raise _invalid(record, "parent must name a session and a job")
        op = _optional_text(record, payload, "op")
        row = (session, t, rid, parent.get("session"), parent.get("job"), op)
        return [(SESSIONS, (*row, _optional_text(record, payload, "root"), column_json(payload)))]
    phase = payload.get("phase")
    if phase not in SESSION_PHASE_RANK:
        raise _invalid(record, f"unknown session phase {phase!r}")
    authority = record.get("authority")
    if not _is_int(authority):
        raise _invalid(record, "authority must be an integer")
    returncode = payload.get("returncode")
    if not (returncode is None or _is_int(returncode)):
        raise _invalid(record, "returncode must be an integer")
    row = (
        session,
        SESSION_PHASE_RANK[phase],
        authority,
        t,
        rid,
        phase,
        _optional_text(record, payload, "started_on"),
        _optional_text(record, payload, "finished_on"),
        returncode,
        _optional_text(record, payload, "error"),
        column_json(payload),
    )
    return [(SESSION_LATEST, row)]


def _spec_rows(record: dict, rid: str, t: float, payload: dict) -> list[tuple[Table, tuple]]:
    spec_id, data, deps = payload.get("id"), payload.get("data"), payload.get("deps")
    if not (isinstance(spec_id, str) and spec_id and isinstance(data, str)):
        raise _invalid(record, "a spec needs an id and its data as text")
    if not (isinstance(deps, list) and all(isinstance(d, str) for d in deps)):
        raise _invalid(record, "deps must be a list of spec ids")
    fields = [_optional_text(record, payload, name) for name in SPEC_FIELDS]
    return [
        (SPECS, (spec_id, t, rid, data)),
        (SPECS_META, (spec_id, t, rid, *fields, column_json(deps))),
    ]


def _tag_row(record: dict, rid: str, t: float, payload: dict) -> tuple:
    tag, members, meta = payload.get("tag"), payload.get("members"), payload.get("meta", {})
    if not (isinstance(tag, str) and tag):
        raise _invalid(record, "tag must be non-empty text")
    if not (
        members is None or isinstance(members, list) and all(isinstance(m, str) for m in members)
    ):
        raise _invalid(record, "members must be a list of spec ids or null")
    if not isinstance(meta, dict):
        raise _invalid(record, "meta must be an object")
    return (tag, t, rid, None if members is None else column_json(members), column_json(meta))


def _epic_row(record: dict, rid: str, t: float, payload: dict) -> tuple:
    id, members = payload.get("id"), payload.get("members")
    if not (isinstance(id, str) and id):
        raise _invalid(record, "id must be an epic's ID")
    if not (members is None or isinstance(members, list)):
        raise _invalid(record, "members must be a list or null")
    title, description, created = (
        _optional_text(record, payload, name) for name in ("title", "description", "created")
    )
    held = None if members is None else column_json(members)
    return (id, t, rid, title, description, held, created)


def _note_row(record: dict, rid: str, t: float, payload: dict) -> tuple:
    on, on_id, text = (payload.get(name) for name in ("on", "on_id", "text"))
    if on not in ("job", "session", "epic"):
        raise _invalid(record, f"a note is not on a {on!r}")
    if not (isinstance(on_id, str) and on_id and isinstance(text, str) and text):
        raise _invalid(record, "a note needs the ID of what it is on, and text")
    session, attempt = _optional_text(record, record, "session"), record.get("attempt")
    if not (attempt is None if session is None else _is_int(attempt)):
        raise _invalid(record, "a note on a run needs its session and attempt")
    author, date = (_optional_text(record, payload, name) for name in ("author", "date"))
    return (rid, on, on_id, session, attempt, author, date, text, t)


def _op_row(record: dict, rid: str, t: float, payload: dict) -> tuple:
    op = record.get("op")
    if not (isinstance(op, str) and bool(op)):
        raise _invalid(record, "op must be non-empty text")
    returncode = payload.get("returncode")
    if not (returncode is None or _is_int(returncode)):
        raise _invalid(record, "returncode must be an integer")
    return (
        op,
        int(record["kind"] == OP_END),
        t,
        rid,
        _optional_text(record, payload, "command"),
        _optional_text(record, payload, "started_on"),
        _optional_text(record, payload, "finished_on"),
        returncode,
        _optional_text(record, payload, "error"),
        column_json(payload),
    )


def wins(table: Table, candidate: tuple, current: tuple) -> bool:
    """Whether *candidate* replaces *current*, two rows of *table* with the same key."""
    if table.rule == "set":
        return False
    if table.rule == "max":
        return table.version_of(candidate) > table.version_of(current)
    replace, t, rid = _MEASUREMENT_ORDER
    if candidate[replace] != current[replace]:
        return candidate[replace] > current[replace]
    if candidate[replace]:
        return (candidate[t], candidate[rid]) > (current[t], current[rid])
    return (candidate[t], candidate[rid]) < (current[t], current[rid])


class Fold:
    """The folded state of a set of records: for each table, its rows by key."""

    def __init__(self) -> None:
        self.tables: dict[str, dict[tuple, tuple]] = {table.name: {} for table in TABLES}
        #: Records skipped by kind, and malformed records with the reason.
        self.unknown: dict[str, int] = {}
        self.invalid: list[str] = []

    def offer(self, table: Table, row: tuple) -> None:
        rows = self.tables[table.name]
        key = table.key_of(row)
        current = rows.get(key)
        if current is None or wins(table, row, current):
            rows[key] = row

    def add(self, record: dict[str, Any]) -> bool:
        """Fold *record* in; returns whether it was folded rather than skipped."""
        try:
            candidates = candidate_rows(record)
        except UnknownKind:
            label = unknown_label(record)
            self.unknown[label] = self.unknown.get(label, 0) + 1
            return False
        except InvalidRecord as e:
            self.invalid.append(str(e))
            return False
        for table, row in candidates:
            self.offer(table, row)
        return True

    def update(self, other: "Fold") -> None:
        """Fold *other* into this fold; the result is the fold of both sets of records."""
        for table in TABLES:
            for row in other.tables[table.name].values():
                self.offer(table, row)
        for kind, n in other.unknown.items():
            self.unknown[kind] = self.unknown.get(kind, 0) + n
        self.invalid.extend(other.invalid)

    def rows(self, table: Table) -> list[tuple]:
        return sorted(self.tables[table.name].values(), key=table.key_of)


def fold(records: Any) -> Fold:
    result = Fold()
    for record in records:
        result.add(record)
    return result
