# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The index: job state folded from the journal into SQLite tables.

The journal is canonical and the index is a cache of it.  :meth:`JournalIndex.catch_up`
reads the journal lines written since the last call, folds them in Python
(``core.jobrecords.Fold``) and upserts the folded rows in SQL, whose merge rule is the same
fold; ``journal_watermarks`` holds how many bytes of each file have been applied.
:meth:`JournalIndex.reindex` drops the tables and applies the whole journal again.  An
index whose projection version differs from :data:`PROJECTION_VERSION` is rebuilt rather
than migrated.

A file in ``completed/`` never changes, so once it has been read there its watermark is
marked done.  Every write to the journal creates a file in ``inflight/`` or moves one into
a month of ``completed/``, and either changes that directory's mtime.  The index records
the mtime of each month it has read in full, and catch-up passes a month whose mtime is
unchanged without listing it: a clean index costs a ``stat`` per month and the listing of
``inflight/``.  An mtime within :data:`RACY_NS` of the server's clock is not recorded, since
another change in the same clock tick would leave it unchanged; the server's clock is read
from a file touched in the journal, never this host's, which may be skewed from it.

The index tables live beside the workspace's other tables; their names start with
``job_`` and ``journal_`` so they do not collide with ``results`` and its ``records`` view.
"""

import dataclasses
import hashlib
import json
import os
import shutil
import sqlite3
from collections.abc import Callable
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..core import jobrecords
from ..core.jobrecords import Table
from ..util import journal
from ..util import logging
from .database import WRITE_CACHE_KIB
from .database import _configure_connection

logger = logging.get_logger(__name__)

#: Bump when a table, a column or a fold rule changes; an index of another version is
#: rebuilt from the journal.
PROJECTION_VERSION = 23

# Table and column names in the SQL below come from the ``core.jobrecords`` tables, never from
# input, which is why its f-strings are marked ``nosec``.
_INTEGER = frozenset(
    (
        "attempt",
        "rank",
        "authority",
        "exit_code",
        "replace",
        "offset",
        "launches",
        "returncode",
        "annotation",
        "removed",
    )
)
_REAL = frozenset(("t", "submitted", "staged", "started", "stopped", "finished"))

_SECONDARY_INDEXES = (
    "CREATE INDEX IF NOT EXISTS ix_job_latest_session ON job_latest (session)",
    "CREATE INDEX IF NOT EXISTS ix_job_records_job ON job_records (spec_id, session)",
    "CREATE INDEX IF NOT EXISTS ix_job_events_job ON job_events (spec_id, session)",
    "CREATE INDEX IF NOT EXISTS ix_job_runs_parent ON job_runs (parent_session, parent_job)",
    # Names of jobs that have not run, for ``WorkspaceDatabase.spec_id_for_name``.
    "CREATE INDEX IF NOT EXISTS ix_specs_family ON spec_rows (json_extract(data, '$.family'))",
    # Batches are few: a query of them (``launches = 1``) reads them without a scan of every run.
    "CREATE INDEX IF NOT EXISTS ix_job_runs_launches ON job_runs (spec_id, session, attempt) "
    "WHERE launches = 1",
)

#: Tables kept from fold tables by triggers rather than folded: a spec's dependency edges
#: from ``spec_meta_rows.deps`` and a tag's members from ``tags.members``.  A tag replaced or
#: deleted leaves no rows of its old members behind.
_DERIVED_DDL = (
    """CREATE TABLE IF NOT EXISTS spec_deps (
  spec_id TEXT NOT NULL, dep_id TEXT NOT NULL, PRIMARY KEY (spec_id, dep_id)) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS ix_spec_deps_dep_id ON spec_deps (dep_id)",
    """CREATE TABLE IF NOT EXISTS selections (
  tag TEXT NOT NULL, spec_id TEXT NOT NULL, PRIMARY KEY (tag, spec_id)) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS ix_specs_meta_source ON spec_meta_rows (source)",
    "CREATE INDEX IF NOT EXISTS ix_specs_meta_view ON spec_meta_rows (view)",
    *(
        f"CREATE TRIGGER IF NOT EXISTS trg_spec_deps_{event} AFTER {event} ON spec_meta_rows BEGIN "
        "DELETE FROM spec_deps WHERE spec_id = NEW.spec_id; "  # nosec B608
        "INSERT OR IGNORE INTO spec_deps (spec_id, dep_id) "
        "SELECT NEW.spec_id, value FROM json_each(NEW.deps); END"
        for event in ("INSERT", "UPDATE")
    ),
    *(
        f"CREATE TRIGGER IF NOT EXISTS trg_selections_{event} AFTER {event} ON tags BEGIN "
        "DELETE FROM selections WHERE tag = NEW.tag; "  # nosec B608
        "INSERT OR IGNORE INTO selections (tag, spec_id) "
        "SELECT NEW.tag, value FROM json_each(NEW.members) WHERE NEW.members IS NOT NULL; END"
        for event in ("INSERT", "UPDATE")
    ),
)
_DERIVED_TABLES = ("spec_deps", "selections")

#: The specs stored: the folded rows less those of dropped specs.
_SPEC_VIEWS_DDL = (
    "CREATE VIEW IF NOT EXISTS specs AS SELECT * FROM spec_rows WHERE data IS NOT NULL",
    "CREATE VIEW IF NOT EXISTS specs_meta AS SELECT * FROM spec_meta_rows WHERE deps IS NOT NULL",
)


def in_removed_session(alias: str) -> str:
    """SQL: whether the run *alias* (a ``job_latest`` row) is in a removed session."""
    return (
        "EXISTS (SELECT 1 FROM session_removals AS v "
        f"WHERE v.session = {alias}.session AND v.removed = 1)"  # nosec B608 - alias is ours
    )


#: The rows of ``results``, by the same column names, from the index.  Times are printed to
#: the microsecond: some SQLite builds render a REAL in JSON with 15 digits.  A submission
#: time that is its run's attempt (``attempt_of``) is printed from the attempt, in integers,
#: so that ``attempt_of`` of the job read back is that attempt: printed from the REAL, a time
#: on a half microsecond can round the other way.
RESULTS_SELECT = """SELECT
  l.spec_id AS spec_id,
  json_extract(r.payload, '$.name') AS spec_name,
  json_extract(r.payload, '$.fullname') AS spec_fullname,
  json_extract(r.payload, '$.file_root') AS file_root,
  json_extract(r.payload, '$.file_path') AS file_path,
  l.session AS session,
  r.exec_path AS workspace,
  l.phase AS job_state,
  l.category AS status_category,
  l.status AS status_outcome,
  COALESCE(l.reason, '') AS status_reason,
  l.exit_code AS status_code,
  json_object(
    '_submitted', json(CASE
      WHEN l.attempt > 0 AND abs(l.submitted * 1000000.0 - l.attempt) < 1.0
      THEN printf('%d.%06d', l.attempt / 1000000, l.attempt % 1000000)
      ELSE printf('%.6f', COALESCE(l.submitted, -1.0)) END),
    '_staged', json(printf('%.6f', COALESCE(l.staged, -1.0))),
    '_started', json(printf('%.6f', COALESCE(l.started, -1.0))),
    '_stopped', json(printf('%.6f', COALESCE(l.stopped, -1.0))),
    '_finished', json(printf('%.6f', COALESCE(l.finished, -1.0))),
    '__type__', '_canary.core.timekeeper::Timekeeper'
  ) AS timekeeper,
  json_set((SELECT json_group_object(m.name, json(m.value)) FROM (
     SELECT name, value FROM job_measurements
     WHERE spec_id = l.spec_id AND session = l.session AND attempt = l.attempt
     ORDER BY t, rid) AS m), '$.__type__', '_canary.core.job::Measurements') AS measurements,
  (SELECT json_group_array(json_object(
     'id', x.rid, 'author', x.author, 'date', x.date, 'kind', x.kind, 'record', json(x.body)))
   FROM (
     SELECT rid, author, date, kind, body FROM job_records
     WHERE spec_id = l.spec_id AND session = l.session AND attempt = l.attempt
     ORDER BY t, rid) AS x) AS records,
  l.attempt AS attempt,
  r.launches AS launches,
  r.parent_session AS parent_session,
  r.parent_job AS parent_job
FROM job_latest AS l
LEFT JOIN job_runs AS r
  ON r.spec_id = l.spec_id AND r.session = l.session AND r.attempt = l.attempt"""
#: One row per job and session.
_RESULTS_VIEW_DDL = "CREATE VIEW IF NOT EXISTS job_results AS\n" + RESULTS_SELECT  # nosec B608
#: Each job's latest run over every session: its highest attempt, then its latest state.  A
#: correlated test on the key rather than a window, so a filter on ``spec_id`` uses the index.
#: A launching job (a batch) is not listed: the jobs it ran are.
#: Whether a row of :data:`RESULTS_SELECT` is its job's latest run.  A run in a removed
#: session is none, and a later one does not hide an earlier: the job falls back to its
#: latest run elsewhere, or to none.
LATEST_RUN = (
    f"NOT {in_removed_session('l')} AND NOT EXISTS (\n"  # nosec B608 - aliases are ours
    "  SELECT 1 FROM job_latest AS o\n"
    "  WHERE o.spec_id = l.spec_id AND (o.attempt > l.attempt OR o.attempt = l.attempt AND o.t > l.t)\n"
    f"  AND NOT {in_removed_session('o')})"
)
_LATEST_RESULTS_VIEW_DDL = (
    "CREATE VIEW IF NOT EXISTS job_latest_results AS\n"  # nosec B608
    f"{RESULTS_SELECT}\nWHERE launches IS NOT 1 AND {LATEST_RUN}"
)
_META_DDL = "CREATE TABLE IF NOT EXISTS journal_meta (key TEXT PRIMARY KEY, value TEXT)"
#: The ``journal_meta`` key of the months of ``completed/`` read in full: a JSON object of
#: each month's directory mtime, in nanoseconds.
_MONTHS = "months"
_SET_META = """INSERT INTO journal_meta (key, value) VALUES (?, ?)
ON CONFLICT (key) DO UPDATE SET value = excluded.value"""
#: How much older than the server's clock a month's mtime must be to be recorded: more than
#: a tick of the clock that sets mtimes, so that no later change leaves the mtime as it was.
RACY_NS = 1_000_000_000
#: The file in the journal touched to read the server's clock.
_CLOCK = ".clock"
_WATERMARKS_DDL = """CREATE TABLE IF NOT EXISTS journal_watermarks (
  segment TEXT PRIMARY KEY, offset INTEGER NOT NULL, done INTEGER NOT NULL) WITHOUT ROWID"""
_MARK_SQL = """INSERT INTO journal_watermarks (segment, offset, done) VALUES (?, ?, ?)
ON CONFLICT (segment) DO UPDATE SET offset = excluded.offset, done = excluded.done"""
#: Deletes the watermarks of one session: keys from ``session/`` up to ``session0``, ``0``
#: being the character after ``/``.
_DELETE_MARK = "DELETE FROM journal_watermarks WHERE segment = ?"
_DELETE_SESSION_MARKS = (
    "DELETE FROM journal_watermarks WHERE segment >= ? || '/' AND segment < ? || '0'"
)


def _column_type(column: str) -> str:
    if column in _INTEGER:
        return "INTEGER"
    if column in _REAL:
        return "REAL"
    return "TEXT"


def table_ddl(table: Table) -> str:
    required = set(table.key) | set(table.version) | ({"t", "rid", "replace"} & set(table.columns))
    columns = [
        f"{c} {_column_type(c)}{' NOT NULL' if c in required else ''}" for c in table.columns
    ]
    columns.append(f"PRIMARY KEY ({', '.join(table.key)})")
    suffix = "" if table.rowid else " WITHOUT ROWID"
    return f"CREATE TABLE IF NOT EXISTS {table.name} (\n  {', '.join(columns)}){suffix}"


def upsert_sql(table: Table) -> str:
    """The SQL form of the table's merge rule (``core.jobrecords.wins``)."""
    columns = ", ".join(table.columns)
    values = ", ".join("?" for _ in table.columns)
    if table.rule == "set":
        return f"INSERT OR IGNORE INTO {table.name} ({columns}) VALUES ({values})"
    updates = ", ".join(f"{c} = excluded.{c}" for c in table.columns if c not in table.key)
    head = (
        f"INSERT INTO {table.name} ({columns}) VALUES ({values})\n"  # nosec B608
        f"ON CONFLICT ({', '.join(table.key)}) DO UPDATE SET {updates}\n"
    )
    if table.rule == "max":
        new = ", ".join(f"excluded.{c}" for c in table.version)
        old = ", ".join(f"{table.name}.{c}" for c in table.version)
        return head + f"WHERE ({new}) > ({old})"
    if table.rule == "measurement":
        n = table.name
        return head + (
            f"WHERE excluded.replace > {n}.replace\n"
            f"   OR excluded.replace = 1 AND {n}.replace = 1\n"
            f"      AND (excluded.t, excluded.rid) > ({n}.t, {n}.rid)\n"
            f"   OR excluded.replace = 0 AND {n}.replace = 0\n"
            f"      AND (excluded.t, excluded.rid) < ({n}.t, {n}.rid)"
        )
    raise ValueError(f"unknown merge rule {table.rule!r}")


UPSERTS: dict[str, str] = {table.name: upsert_sql(table) for table in jobrecords.TABLES}


@dataclasses.dataclass
class CatchUp:
    """What a catch-up or reindex applied."""

    records: int = 0
    segments: int = 0
    #: Records skipped because this version of canary does not fold their kind, by kind.
    unknown: dict[str, int] = dataclasses.field(default_factory=dict)
    #: Malformed records and lines, with the reason.
    invalid: list[str] = dataclasses.field(default_factory=list)
    #: Segments shorter than the bytes already applied from them.  A segment is only ever
    #: appended to, so this means it was replaced or truncated; ``reindex`` repairs it.
    shrunk: list[str] = dataclasses.field(default_factory=list)
    rebuilt: bool = False


def ensure_schema(conn: sqlite3.Connection) -> bool:
    """Create the tables, or rebuild them empty if their projection version is not
    :data:`PROJECTION_VERSION`.  Returns whether existing tables were dropped."""
    conn.execute(_META_DDL)
    row = conn.execute("SELECT value FROM journal_meta WHERE key = 'projection'").fetchone()
    if row is not None and row[0] == str(PROJECTION_VERSION):
        # An index added since the tables were built is created here, without a rebuild.
        for ddl in _SECONDARY_INDEXES:
            conn.execute(ddl)
        return False
    _create_schema(conn, drop=row is not None)
    return row is not None


def _create_schema(conn: sqlite3.Connection, *, drop: bool) -> None:
    if drop:
        conn.execute("DROP VIEW IF EXISTS job_latest_results")
        conn.execute("DROP VIEW IF EXISTS job_results")
        for name in ("specs", "specs_meta"):  # tables before spec.drop, views since
            row = conn.execute("SELECT type FROM sqlite_master WHERE name = ?", (name,))
            if (found := row.fetchone()) is not None:
                conn.execute(f'DROP {found[0]} "{name}"')
        for name in (*(table.name for table in jobrecords.TABLES), *_DERIVED_TABLES):
            conn.execute(f"DROP TABLE IF EXISTS {name}")
        conn.execute("DROP TABLE IF EXISTS journal_watermarks")
    conn.execute(_META_DDL)
    if drop:
        conn.execute("DELETE FROM journal_meta WHERE key = ?", (_MONTHS,))
    for table in jobrecords.TABLES:
        conn.execute(table_ddl(table))
    for ddl in (*_SECONDARY_INDEXES, *_DERIVED_DDL, *_SPEC_VIEWS_DDL):
        conn.execute(ddl)
    conn.execute(_WATERMARKS_DDL)
    conn.execute(_RESULTS_VIEW_DDL)
    conn.execute(_LATEST_RESULTS_VIEW_DDL)
    conn.execute(
        "INSERT INTO journal_meta (key, value) VALUES ('projection', ?)\n"
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (str(PROJECTION_VERSION),),
    )


class JournalIndex:
    """The index at *path* (an SQLite file) of the journal in the directory *journal_dir*."""

    def __init__(
        self,
        path: str | Path,
        journal_dir: str | Path,
        *,
        timeout: float = 60.0,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        self.path = Path(path)
        self.journal_dir = Path(journal_dir)
        #: How long to wait for another writer's lock.
        self.timeout = timeout
        #: A connection to use in place of opening *path*: a copy of the index in memory.
        self.conn = conn

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=self.timeout, isolation_level=None)
        _configure_connection(conn)
        return conn

    @contextmanager
    def _connected(self) -> Generator[sqlite3.Connection]:
        if self.conn is not None:
            yield self.conn
            return
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _transaction(self) -> Generator[sqlite3.Connection]:
        with self._connected() as conn:
            # A transaction whose dirty pages outgrow the cache (2 MiB by default) writes
            # them to the file and its rollback journal before it commits, which on NFS made
            # a reindex 1.6 times slower.  The cache only grows as pages are touched.
            conn.execute(f"PRAGMA cache_size = -{WRITE_CACHE_KIB}")
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    def catch_up(self) -> CatchUp:
        """Apply the journal lines written since the last catch-up."""
        result = CatchUp()
        if self._current():
            return result
        with self._transaction() as conn:
            result.rebuilt = ensure_schema(conn)
            self._apply(conn, result)
        self._report(result)
        return result

    def write_through(self, span: journal.Span) -> CatchUp:
        """Apply the records this process has just written at *span*, without reading the
        file back: a collect of a large suite writes tens of megabytes.  The records are
        parsed from the bytes written, so they fold as a reader of the file would fold them.

        Done only if nothing in the file before *span* is unapplied, so that moving its
        watermark past *span* skips no other record; otherwise this is a catch-up.  A reader
        that applied *span* first changes nothing: upserts are idempotent.
        """
        result = CatchUp()
        key = journal.key(journal.INFLIGHT, span.path)
        with self._transaction() as conn:
            result.rebuilt = ensure_schema(conn)
            row = conn.execute(
                "SELECT offset FROM journal_watermarks WHERE segment = ?", (key,)
            ).fetchone()
            offset = row[0] if row else 0
            if result.rebuilt or offset not in (span.start, span.end):
                self._apply(conn, result)
            elif offset == span.start:
                chunk = journal.parse_segment(span.data, span.start)
                result.invalid.extend(f"{key}: not a JSON object: {line}" for line in chunk.invalid)
                fold = jobrecords.Fold()
                for record in chunk.records:
                    result.records += fold.add(record)
                result.invalid.extend(f"{key}: {reason}" for reason in fold.invalid)
                for table in jobrecords.TABLES:
                    if rows := list(fold.tables[table.name].values()):
                        conn.executemany(UPSERTS[table.name], rows)
                conn.execute(_MARK_SQL, (key, span.end, 0))
                result.segments = 1
        self._report(result)
        return result

    def reindex(self) -> CatchUp:
        """Drop the index tables and fold the whole journal into them again."""
        result = CatchUp(rebuilt=True)
        with self._transaction() as conn:
            _create_schema(conn, drop=True)
            self._apply(conn, result)
        self._report(result)
        return result

    def upgrade(
        self, conn: sqlite3.Connection, version: int, setup: Callable[[sqlite3.Connection], None]
    ) -> bool:
        """Replace a database whose schema is older than *version* by one folded from the
        journal, in one transaction on *conn*: drop all it holds, create the index, let
        *setup* add the rest and record the version, and apply the whole journal.  Returns
        whether it did: another process may have, while this one waited for the lock."""
        result = CatchUp(rebuilt=True)
        conn.execute("BEGIN IMMEDIATE")
        try:
            done = conn.execute("PRAGMA user_version").fetchone()[0] >= version
            if not done:
                # Views first, and tables with their indexes and triggers.
                rows = conn.execute(
                    "SELECT type, name FROM sqlite_master WHERE type IN ('view', 'table') "
                    "AND name NOT LIKE 'sqlite_%' ORDER BY type DESC"
                ).fetchall()
                for kind, name in rows:
                    conn.execute(f'DROP {kind} "{name}"')
                _create_schema(conn, drop=False)
                setup(conn)
                self._apply(conn, result)
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        self._report(result)
        return not done

    def finish_session(self, session: str, *, other_hosts: bool = False) -> journal.Pack | None:
        """Merge the completed files of *session* into one pack and apply it.

        With *other_hosts*, files of writers on other hosts are taken to be finished too
        (see :func:`journal.complete_inflight`).  The watermarks of the merged files are
        replaced by the pack's: at its end if every merged file was applied to its end, so
        the pack holds nothing new, else at its start, so it is read again, which changes
        nothing already applied.
        """
        journal.complete_inflight(self.journal_dir, session, other_hosts=other_hosts)
        pack = journal.pack(self.journal_dir, session)
        result = CatchUp()
        with self._transaction() as conn:
            result.rebuilt = ensure_schema(conn)
            if pack is not None:
                folder = journal.completed_dir(self.journal_dir, session)
                marks = _watermarks(conn, [f"{session}/"])
                merged = {
                    journal.key(journal.COMPLETED, folder / k): n for k, n in pack.merged.items()
                }
                applied = all(marks.get(k, (0, False))[0] == n for k, n in merged.items())
                conn.executemany(_DELETE_MARK, [(k,) for k in merged])
                if applied:
                    path = folder / pack.name
                    conn.execute(_MARK_SQL, (journal.key(journal.COMPLETED, path), pack.size, 1))
                months = _months(conn)
                months.pop(journal.shard(session), None)
                conn.execute(_SET_META, (_MONTHS, json.dumps(months)))
            self._apply(conn, result)
        self._report(result)
        return pack

    def remove_session(self, session: str) -> int:
        """Remove the journal of *session* and what the index holds of it; return how many
        jobs the index held of it."""
        shutil.rmtree(self.journal_dir / journal.INFLIGHT / session, ignore_errors=True)
        for path in journal.files(self.journal_dir, journal.COMPLETED, session):
            path.unlink(missing_ok=True)
        with self._transaction() as conn:
            ensure_schema(conn)
            jobs = 0
            for table in jobrecords.TABLES:
                if "session" in table.columns:
                    sql = f"DELETE FROM {table.name} WHERE session = ?"  # nosec B608
                    deleted = conn.execute(sql, (session,)).rowcount
                    if table is jobrecords.LATEST:
                        jobs = deleted
            # Definitions are shared by content; keep those another session's runs still use.
            conn.execute(
                "DELETE FROM job_definitions WHERE sha NOT IN (SELECT def_sha FROM job_runs)"
            )
            conn.execute(_DELETE_SESSION_MARKS, (session, session))
        return jobs

    def _apply(self, conn: sqlite3.Connection, result: CatchUp) -> None:
        """Read what is new in the journal, fold it, and upsert the folded rows; upserting
        rows folded first gives the same tables as upserting every record's rows.

        A month is recorded as read only if its mtime was more than :data:`RACY_NS` older
        than the server's clock before it was listed, so a later change gives it another
        mtime, and only if every file listed in it was read to its end.
        """
        now = self._server_now()
        entries, applied, listed = self._scan(conn)
        fold = jobrecords.Fold()
        marks: list[tuple[str, int, bool]] = []
        unread: set[str] = set()
        for key, path, completed in entries:
            offset, done = applied.get(key, (0, False))
            if done:
                continue
            try:
                size = path.stat().st_size
                chunk = journal.read_segment(path, offset) if size > offset else None
            except FileNotFoundError:
                if completed:
                    unread.add(path.parent.name)  # packed since it was listed
                continue
            if size < offset:
                result.shrunk.append(key)
                if completed:
                    unread.add(path.parent.name)
                continue
            if chunk is not None and chunk.end > offset:
                result.segments += 1
                result.invalid.extend(f"{key}: not a JSON object: {line}" for line in chunk.invalid)
                n = len(fold.invalid)
                for record in chunk.records:
                    result.records += fold.add(record)
                result.invalid.extend(f"{key}: {reason}" for reason in fold.invalid[n:])
                offset = chunk.end
            elif not completed:
                continue
            # A file moved while this pass listed it is listed in both states: the completed
            # entry, after the inflight one, reads on from where that one stopped.
            applied[key] = (offset, completed)
            marks.append((key, offset, completed))
        result.unknown = fold.unknown
        for table in jobrecords.TABLES:
            if rows := list(fold.tables[table.name].values()):
                conn.executemany(UPSERTS[table.name], rows)
        conn.executemany(_MARK_SQL, marks)
        if now is not None and (
            read := {m: t for m, t in listed.items() if m not in unread and t + RACY_NS <= now}
        ):
            conn.execute(_SET_META, (_MONTHS, json.dumps({**_months(conn), **read})))

    def _current(self) -> bool:
        """Whether the index holds the whole journal, found without the write lock that
        applying takes, so that a reader of an index already current waits on no writer.
        A month whose mtime changed is not current: applying records it."""
        with self._connected() as conn:
            try:
                row = conn.execute(
                    "SELECT value FROM journal_meta WHERE key = 'projection'"
                ).fetchone()
                if row is None or row[0] != str(PROJECTION_VERSION):
                    return False
                entries, applied, listed = self._scan(conn)
            except sqlite3.OperationalError:
                return False  # no index yet
        if listed:
            return False
        for key, path, _ in entries:
            offset, done = applied.get(key, (0, False))
            try:
                if not done and path.stat().st_size != offset:
                    return False
            except FileNotFoundError:
                return False
        return True

    def _scan(
        self, conn: sqlite3.Connection
    ) -> tuple[list[tuple[str, Path, bool]], dict[str, tuple[int, bool]], dict[str, int]]:
        """The files to read (each one's watermark key, path, and whether it is completed),
        their watermarks, and the mtime of each month of ``completed/`` listed.

        Inflight is listed first: a file moves only from inflight to completed, so it may
        be listed twice but is never missed.  A month whose mtime is the one recorded is not
        listed.  Its mtime is read through an open directory, which revalidates what NFS
        has cached as a listing does, and before the month is listed, so a change during
        the listing shows at the next scan.
        """
        recorded = _months(conn)
        inflight = journal.sessions(self.journal_dir, journal.INFLIGHT)
        entries = [
            (journal.key(journal.INFLIGHT, path), path, False)
            for session in inflight
            for path in journal.files(self.journal_dir, journal.INFLIGHT, session)
        ]
        listed: dict[str, int] = {}
        completed = self.journal_dir / journal.COMPLETED
        for month in sorted(journal.listdir(completed)):
            try:
                mtime = _dir_mtime(completed / month)
            except (FileNotFoundError, NotADirectoryError):
                continue
            if recorded.get(month) == mtime:
                continue
            listed[month] = mtime
            entries.extend(
                (journal.key(journal.COMPLETED, path), path, True)
                for path in journal.files_in(completed / month)
            )
        prefixes = [f"{session}/" for session in inflight] + list(listed)
        return entries, _watermarks(conn, prefixes), listed

    def _server_now(self) -> int | None:
        """The clock of the server the journal is on, as the mtime it gives a file touched
        with no time (NFS sends ``SET_TO_SERVER_TIME``), or ``None`` if the journal cannot
        be written."""
        path = self.journal_dir / _CLOCK
        try:
            path.touch()
            return path.stat().st_mtime_ns
        except OSError:
            return None

    def rows(self, table: Table) -> list[tuple]:
        """The rows of *table*, ordered by key."""
        with self._connected() as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table.name,)
            ).fetchone()
            if not exists:
                return []
            sql = f"SELECT {', '.join(table.columns)} FROM {table.name} ORDER BY {', '.join(table.key)}"  # nosec B608
            return [tuple(row) for row in conn.execute(sql)]

    def verify(self) -> dict[str, Any]:
        """Check the journal against itself and the index, after catching up: every file
        whole (a completed file ends with a newline, a pack matches the hash in its name),
        every line a record this canary folds, each index table equal to a fold of the whole
        journal, and each sealed session's jobs as they were when it was sealed.

        Returns the ``problems`` found, ``notes`` (records of kinds this canary does not
        know, annotations made after a seal, finished sessions with no seal, interrupted
        operations), and how many ``files`` and ``records`` were read.
        """
        self.catch_up()
        problems: list[str] = []
        notes: list[str] = []
        fold = jobrecords.Fold()
        paths = journal.segments(self.journal_dir)
        records = 0
        for path in paths:
            where = path.relative_to(self.journal_dir)
            data = path.read_bytes()
            if path.parent.parent.name == journal.COMPLETED and not data.endswith(b"\n"):
                problems.append(f"{where}: its last line is torn")
            sha = journal.pack_sha(path)
            if sha is not None and hashlib.sha256(data).hexdigest() != sha:
                problems.append(f"{where}: does not match the hash in its name")
            chunk = journal.parse_segment(data)
            problems.extend(f"{where}: not a record: {line[:80]}" for line in chunk.invalid)
            for record in chunk.records:
                fold.add(record)
            records += len(chunk.records)
        problems.extend(fold.invalid)
        notes.extend(f"{n} record(s) skipped: {label}" for label, n in fold.unknown.items())
        for table in jobrecords.TABLES:
            if self.rows(table) != fold.rows(table):
                problems.append(f"the index's {table.name} differs from the journal")
        problems.extend(_seal_problems(fold, notes))
        return {"problems": problems, "notes": notes, "files": len(paths), "records": records}

    def _report(self, result: CatchUp) -> None:
        for kind, n in result.unknown.items():
            logger.warning("Journal: skipped %d record(s) of unknown kind %s", n, kind)
        for reason in result.invalid[:10]:
            logger.warning("Journal: skipped %s", reason)
        if len(result.invalid) > 10:
            logger.warning("Journal: skipped %d more malformed records", len(result.invalid) - 10)
        for name in result.shrunk:
            logger.warning(
                "Journal file %s is shorter than the part already indexed; run 'canary reindex'",
                name,
            )


def _watermarks(conn: sqlite3.Connection, prefixes: list[str]) -> dict[str, tuple[int, bool]]:
    """The watermarks of the files whose keys start with one of *prefixes*: only the
    sessions and months listed, so that a scan does not grow with what it passes."""
    found: dict[str, tuple[int, bool]] = {}
    for prefix in prefixes:
        rows = conn.execute(
            "SELECT segment, offset, done FROM journal_watermarks WHERE segment >= ? AND segment < ?",
            (prefix, prefix[:-1] + chr(ord(prefix[-1]) + 1)),
        )
        found.update((key, (offset, bool(done))) for key, offset, done in rows)
    return found


def _months(conn: sqlite3.Connection) -> dict[str, int]:
    row = conn.execute("SELECT value FROM journal_meta WHERE key = ?", (_MONTHS,)).fetchone()
    return json.loads(row[0]) if row else {}


def _dir_mtime(path: Path) -> int:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        return os.fstat(fd).st_mtime_ns
    finally:
        os.close(fd)


def _seal_problems(fold: jobrecords.Fold, notes: list[str]) -> list[str]:
    """The sealed sessions of *fold* whose jobs changed since; notes the annotations made
    after a seal, the finished sessions with no seal and the interrupted operations."""
    tables = (jobrecords.LATEST, jobrecords.RUNS, jobrecords.EVENTS)
    of: dict[str, tuple[list[tuple], ...]] = {}
    for i, table in enumerate(tables):
        column = table.columns.index("session")
        for row in fold.rows(table):
            of.setdefault(row[column], ([], [], []))[i].append(row)
    t, annotation = (jobrecords.EVENTS.columns.index(c) for c in ("t", "annotation"))
    problems = []
    seals = {row[0]: row for row in fold.rows(jobrecords.SESSION_SEALS)}
    for session, (_, sealed_at, _, value) in seals.items():
        latest, runs, events = of.get(session, ([], [], []))
        if jobrecords.seal(jobrecords.seal_jobs(latest, runs, events)) != value:
            problems.append(f"session {session}: its jobs changed after it was sealed")
        if later := sum(1 for row in events if row[annotation] and row[t] > sealed_at):
            notes.append(f"session {session}: {later} annotation(s) made after its seal")
    phase = jobrecords.SESSION_LATEST.columns.index("phase")
    for row in fold.rows(jobrecords.SESSION_LATEST):
        if row[phase] == "finished" and row[0] not in seals:
            notes.append(f"session {row[0]}: finished, but not sealed")
    rank, returncode = (jobrecords.OPERATIONS.columns.index(c) for c in ("rank", "returncode"))
    for row in fold.rows(jobrecords.OPERATIONS):
        if row[rank] == 1 and row[returncode] is None:
            notes.append(f"operation {row[0]}: interrupted")
    return problems
