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
marked done and catch-up passes it by its name alone, without a ``stat``.

The index tables live beside the workspace's other tables; their names start with
``job_`` and ``journal_`` so they do not collide with ``results`` and its ``records`` view.
"""

import dataclasses
import shutil
import sqlite3
from collections.abc import Generator
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..core import jobrecords
from ..core.jobrecords import Table
from ..util import journal
from ..util import logging
from .database import _configure_connection

logger = logging.get_logger(__name__)

#: Bump when a table, a column or a fold rule changes; an index of another version is
#: rebuilt from the journal.
PROJECTION_VERSION = 13

# Table and column names in the SQL below come from the ``core.jobrecords`` tables, never from
# input, which is why its f-strings are marked ``nosec``.
_INTEGER = frozenset(("attempt", "rank", "authority", "exit_code", "replace", "offset", "meta"))
_REAL = frozenset(("t", "submitted", "staged", "started", "stopped", "finished"))

_SECONDARY_INDEXES = (
    "CREATE INDEX IF NOT EXISTS ix_job_latest_session ON job_latest (session)",
    "CREATE INDEX IF NOT EXISTS ix_job_records_job ON job_records (spec_id, session)",
    "CREATE INDEX IF NOT EXISTS ix_job_events_job ON job_events (spec_id, session)",
    "CREATE INDEX IF NOT EXISTS ix_job_runs_parent ON job_runs (parent_session, parent_job)",
)

#: The rows of ``results``, by the same column names, from the index.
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
    '_submitted', COALESCE(l.submitted, -1.0), '_staged', COALESCE(l.staged, -1.0),
    '_started', COALESCE(l.started, -1.0), '_stopped', COALESCE(l.stopped, -1.0),
    '_finished', COALESCE(l.finished, -1.0), '__type__', '_canary.core.timekeeper::Timekeeper'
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
  r.meta AS meta,
  r.parent_session AS parent_session,
  r.parent_job AS parent_job
FROM job_latest AS l
LEFT JOIN job_runs AS r
  ON r.spec_id = l.spec_id AND r.session = l.session AND r.attempt = l.attempt"""
#: One row per job and session.
_RESULTS_VIEW_DDL = "CREATE VIEW IF NOT EXISTS job_results AS\n" + RESULTS_SELECT  # nosec B608
#: Each job's latest run over every session: its highest attempt, then its latest state.  A
#: correlated test on the key rather than a window, so a filter on ``spec_id`` uses the index.
#: A meta job (a batch) is not listed: the jobs it ran are.
#: Whether a row of :data:`RESULTS_SELECT` is its job's latest run.
LATEST_RUN = """NOT EXISTS (
  SELECT 1 FROM job_latest AS o
  WHERE o.spec_id = l.spec_id AND (o.attempt > l.attempt OR o.attempt = l.attempt AND o.t > l.t))"""
_LATEST_RESULTS_VIEW_DDL = (
    "CREATE VIEW IF NOT EXISTS job_latest_results AS\n"  # nosec B608
    f"{RESULTS_SELECT}\nWHERE meta IS NOT 1 AND {LATEST_RUN}"
)
_META_DDL = "CREATE TABLE IF NOT EXISTS journal_meta (key TEXT PRIMARY KEY, value TEXT)"
_WATERMARKS_DDL = """CREATE TABLE IF NOT EXISTS journal_watermarks (
  segment TEXT PRIMARY KEY, offset INTEGER NOT NULL, done INTEGER NOT NULL) WITHOUT ROWID"""
_MARK_SQL = """INSERT INTO journal_watermarks (segment, offset, done) VALUES (?, ?, ?)
ON CONFLICT (segment) DO UPDATE SET offset = excluded.offset, done = excluded.done"""
#: Deletes the watermarks of one session: keys from ``session/`` up to ``session0``, ``0``
#: being the character after ``/``.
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
    return f"CREATE TABLE IF NOT EXISTS {table.name} (\n  {', '.join(columns)}) WITHOUT ROWID"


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
        return False
    _create_schema(conn, drop=row is not None)
    return row is not None


def _create_schema(conn: sqlite3.Connection, *, drop: bool) -> None:
    if drop:
        conn.execute("DROP VIEW IF EXISTS job_latest_results")
        conn.execute("DROP VIEW IF EXISTS job_results")
        for table in jobrecords.TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {table.name}")
        conn.execute("DROP TABLE IF EXISTS journal_watermarks")
    conn.execute(_META_DDL)
    for table in jobrecords.TABLES:
        conn.execute(table_ddl(table))
    for ddl in _SECONDARY_INDEXES:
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

    def __init__(self, path: str | Path, journal_dir: str | Path, *, timeout: float = 60.0) -> None:
        self.path = Path(path)
        self.journal_dir = Path(journal_dir)
        #: How long to wait for another writer's lock.
        self.timeout = timeout

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=self.timeout, isolation_level=None)
        _configure_connection(conn)
        return conn

    @contextmanager
    def _transaction(self) -> Generator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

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

    def reindex(self) -> CatchUp:
        """Drop the index tables and fold the whole journal into them again."""
        result = CatchUp(rebuilt=True)
        with self._transaction() as conn:
            _create_schema(conn, drop=True)
            self._apply(conn, result)
        self._report(result)
        return result

    def finish_session(self, session: str, *, other_hosts: bool = False) -> journal.Pack | None:
        """Merge the completed files of *session* into one pack and apply it.

        With *other_hosts*, files of writers on other hosts are taken to be finished too
        (see :func:`journal.complete_inflight`).  The session's watermarks are dropped and
        the pack read from the start, which changes nothing already applied.
        """
        journal.complete_inflight(self.journal_dir, session, other_hosts=other_hosts)
        pack = journal.pack(self.journal_dir, session)
        result = CatchUp()
        with self._transaction() as conn:
            result.rebuilt = ensure_schema(conn)
            conn.execute(_DELETE_SESSION_MARKS, (session, session))
            self._apply(conn, result)
        self._report(result)
        return pack

    def remove_session(self, session: str) -> int:
        """Remove the journal of *session* and what the index holds of it; return how many
        jobs the index held of it."""
        for state in (journal.INFLIGHT, journal.COMPLETED):
            shutil.rmtree(self.journal_dir / state / session, ignore_errors=True)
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
        rows folded first gives the same tables as upserting every record's rows."""
        applied = {
            key: (offset, done)
            for key, offset, done in conn.execute(
                "SELECT segment, offset, done FROM journal_watermarks"
            )
        }
        fold = jobrecords.Fold()
        marks: list[tuple[str, int, bool]] = []
        for key, path, completed in self._files():
            offset, done = applied.get(key, (0, False))
            if done:
                continue
            applied[key] = (offset, True)  # read once a pass, though listed twice when moved
            try:
                size = path.stat().st_size
                chunk = journal.read_segment(path, offset) if size > offset else None
            except FileNotFoundError:
                continue  # moved or packed since it was listed; the next pass reads it
            if size < offset:
                result.shrunk.append(key)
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
            marks.append((key, offset, completed))
        result.unknown = fold.unknown
        for table in jobrecords.TABLES:
            if rows := list(fold.tables[table.name].values()):
                conn.executemany(UPSERTS[table.name], rows)
        conn.executemany(_MARK_SQL, marks)

    def _current(self) -> bool:
        """Whether the index holds the whole journal, found without the write lock that
        applying takes, so that a reader of an index already current waits on no writer."""
        conn = self.connect()
        try:
            row = conn.execute("SELECT value FROM journal_meta WHERE key = 'projection'").fetchone()
            if row is None or row[0] != str(PROJECTION_VERSION):
                return False
            applied = {
                key: (offset, done)
                for key, offset, done in conn.execute(
                    "SELECT segment, offset, done FROM journal_watermarks"
                )
            }
        except sqlite3.OperationalError:
            return False  # no index yet
        finally:
            conn.close()
        for key, path, completed in self._files():
            offset, done = applied.get(key, (0, False))
            if done:
                continue
            try:
                if completed or path.stat().st_size != offset:
                    return False
            except FileNotFoundError:
                return False
        return True

    def _files(self) -> Iterator[tuple[str, Path, bool]]:
        """Each journal file's watermark key and path, and whether it is completed.  Inflight
        is listed first: a file moves only from inflight to completed, so it may be listed
        twice, which is harmless, but never missed."""
        for state in (journal.INFLIGHT, journal.COMPLETED):
            for session in journal.sessions(self.journal_dir, state):
                for path in journal.files(self.journal_dir, state, session):
                    yield f"{session}/{path.name}", path, state == journal.COMPLETED

    def rows(self, table: Table) -> list[tuple]:
        """The rows of *table*, ordered by key."""
        conn = self.connect()
        try:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table.name,)
            ).fetchone()
            if not exists:
                return []
            sql = f"SELECT {', '.join(table.columns)} FROM {table.name} ORDER BY {', '.join(table.key)}"  # nosec B608
            return [tuple(row) for row in conn.execute(sql)]
        finally:
            conn.close()

    def _report(self, result: CatchUp) -> None:
        for kind, n in result.unknown.items():
            logger.warning("Journal: skipped %d record(s) of unknown kind %s", n, kind)
        for reason in result.invalid[:10]:
            logger.warning("Journal: skipped %s", reason)
        if len(result.invalid) > 10:
            logger.warning("Journal: skipped %d more malformed records", len(result.invalid) - 10)
        for name in result.shrunk:
            logger.warning(
                "Journal segment %s is shorter than the part already indexed; rebuild the index",
                name,
            )
