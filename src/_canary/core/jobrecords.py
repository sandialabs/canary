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
from typing import Any
from typing import TypeGuard

from ..util.journal import RECORD_VERSION
from ..util.journal import dumps
from ..util.journal import make_record
from .job import JobPhase

#: A higher phase always wins over a lower one in the same attempt.
PHASE_RANK: dict[str, int] = {phase.value: rank for rank, phase in enumerate(JobPhase)}

# Authority orders writers that report the same phase of the same attempt.  The parent that
# runs the session copies the runner's state when the job ends normally, and otherwise knows
# why it stopped the job (a timeout, --fail-fast, a signal) where the runner saw only an
# interrupt, so it outranks the runner.  The reconciler, which closes jobs left unfinished
# when a session ends, ranks below them both, and results journaled from an earlier canary's
# database below that.  Records an unreleased canary wrote with authority 3 still fold by
# their number.
OBSERVER = 2
RUNNER = 1
RECONCILER = 0
MIGRATED = -1

DEFINITION = "definition"
JOB_CREATED = "job.created"
JOB_STATE = "job.state"
JOB_MEASUREMENT = "job.measurement"
JOB_RECORD = "job.record"
JOB_ANNOTATION = "job.annotation"
JOB_ALLOCATION = "job.allocation"
KINDS = frozenset(
    (
        DEFINITION,
        JOB_CREATED,
        JOB_STATE,
        JOB_MEASUREMENT,
        JOB_RECORD,
        JOB_ANNOTATION,
        JOB_ALLOCATION,
    )
)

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
        "runs",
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
    ("rid", "spec_id", "session", "attempt", "kind", "t", "payload"),
    key=("rid",),
    rule="set",
)
_MEASUREMENT_ORDER = tuple(MEASUREMENTS.columns.index(c) for c in ("replace", "t", "rid"))
TABLES: tuple[Table, ...] = (DEFINITIONS, RUNS, LATEST, ALLOCATIONS, MEASUREMENTS, RECORDS, EVENTS)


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
    job: str, session: str, attempt: int, name: str, value: Any, *, action: str = SET
) -> dict[str, Any]:
    payload = {"name": name, "value": value, "action": action}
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
            dumps(spec.get("keywords") or []),
            None if spec.get("file_root") is None else str(spec["file_root"]),
            None if spec.get("file_path") is None else str(spec["file_path"]),
        )
        return [(DEFINITIONS, row)]

    job, session, attempt = record.get("job"), record.get("session"), record.get("attempt")
    if not (isinstance(job, str) and bool(job)):
        raise _invalid(record, "job must be non-empty text")
    if not (isinstance(session, str) and bool(session)):
        raise _invalid(record, "session must be non-empty text")
    if not (_is_int(attempt) and attempt >= 0):
        raise _invalid(record, "attempt must be a non-negative integer")
    text = dumps(payload)
    event = (
        rid,
        job,
        session,
        attempt,
        kind,
        t,
        text if len(text) <= EVENT_PAYLOAD_LIMIT else None,
    )
    rows: list[tuple[Table, tuple]] = [(EVENTS, event)]

    if kind == JOB_CREATED:
        def_sha = _optional_text(record, payload, "def")
        exec_path = _optional_text(record, payload, "exec_path")
        runs = payload.get("runs")
        if not (runs is None or isinstance(runs, list) and all(isinstance(r, str) for r in runs)):
            raise _invalid(record, "runs must be a list of job ids")
        parent = payload.get("parent") or {}
        if not (isinstance(parent, dict) and all(isinstance(v, str) for v in parent.values())):
            raise _invalid(record, "parent must name a session and a job")
        row = (job, session, attempt, t, rid, def_sha, exec_path, dumps(runs) if runs else None)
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
        # Written before actions: ``replace`` was a flag.
        action = payload.get("action", REPLACE if payload.get("replace") else SET)
        if action not in MEASUREMENT_ACTIONS:
            raise UnknownKind(f"unknown measurement action {action!r}")
        if action == OVERRULED:
            return rows
        replace = 1 if action == REPLACE else 0
        value = dumps(payload["value"])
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
            dumps(payload.get("record")),
        )
        rows.append((RECORDS, row))
    elif kind == JOB_ALLOCATION:
        rows.append((ALLOCATIONS, (job, session, attempt, t, rid, dumps(payload.get("resources")))))
    return rows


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
