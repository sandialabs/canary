# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""The index: job state folded from the journal into SQLite tables.

The journal is canonical and the index is a cache of it.  :meth:`JournalIndex.catch_up`
applies the journal lines written since the last call, as SQL upserts over the candidate
rows of ``core.jobrecords``, and records in ``journal_watermarks`` how many bytes of each
segment have been applied.  :meth:`JournalIndex.reindex` drops the tables and folds the
whole journal again, in Python.  Both give the same rows (the equivalence is tested), so
an index whose projection version differs from :data:`PROJECTION_VERSION` is rebuilt
rather than migrated.

The index tables live beside the workspace's other tables; their names start with
``job_`` and ``journal_`` so they do not collide with ``results`` and its ``records`` view.
"""

import dataclasses
import sqlite3
from pathlib import Path

from ..core import jobrecords
from ..core.jobrecords import Table
from ..util import journal
from ..util import logging
from .database import _configure_connection

logger = logging.get_logger(__name__)

#: Bump when a table, a column or a fold rule changes; an index of another version is
#: rebuilt from the journal.
PROJECTION_VERSION = 1

# Table and column names in the SQL below come from the ``core.jobrecords`` tables, never from
# input, which is why its f-strings are marked ``nosec``.
_INTEGER = frozenset(("attempt", "rank", "authority", "exit_code", "replace", "offset"))
_REAL = frozenset(("t", "submitted", "staged", "started", "stopped", "finished"))

_SECONDARY_INDEXES = (
    "CREATE INDEX IF NOT EXISTS ix_job_latest_session ON job_latest (session)",
    "CREATE INDEX IF NOT EXISTS ix_job_records_job ON job_records (spec_id, session)",
    "CREATE INDEX IF NOT EXISTS ix_job_events_job ON job_events (spec_id, session)",
)

_META_DDL = "CREATE TABLE IF NOT EXISTS journal_meta (key TEXT PRIMARY KEY, value TEXT)"
_WATERMARKS_DDL = """CREATE TABLE IF NOT EXISTS journal_watermarks (
  segment TEXT PRIMARY KEY, offset INTEGER NOT NULL) WITHOUT ROWID"""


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


class JournalIndex:
    """The index at *path* (an SQLite file) of the journal in the directory *journal_dir*."""

    def __init__(self, path: str | Path, journal_dir: str | Path) -> None:
        self.path = Path(path)
        self.journal_dir = Path(journal_dir)

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=60.0, isolation_level=None)
        _configure_connection(conn)
        return conn

    def catch_up(self) -> CatchUp:
        """Apply the journal lines written since the last catch-up."""
        result = CatchUp()
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            result.rebuilt = self._ensure_schema(conn)
            applied = dict(conn.execute("SELECT segment, offset FROM journal_watermarks"))
            batches: dict[str, list[tuple]] = {table.name: [] for table in jobrecords.TABLES}
            marks: list[tuple[str, int]] = []
            for path in journal.segments(self.journal_dir):
                offset = applied.get(path.name, 0)
                size = path.stat().st_size
                if size < offset:
                    result.shrunk.append(path.name)
                    continue
                if size == offset:
                    continue
                chunk = journal.read_segment(path, offset)
                if chunk.end == offset:
                    continue
                result.segments += 1
                result.invalid.extend(
                    f"{path.name}: not a JSON object: {line}" for line in chunk.invalid
                )
                for record in chunk.records:
                    try:
                        candidates = jobrecords.candidate_rows(record)
                    except jobrecords.UnknownKind:
                        label = jobrecords.unknown_label(record)
                        result.unknown[label] = result.unknown.get(label, 0) + 1
                        continue
                    except jobrecords.InvalidRecord as e:
                        result.invalid.append(f"{path.name}: {e}")
                        continue
                    result.records += 1
                    for table, row in candidates:
                        batches[table.name].append(row)
                marks.append((path.name, chunk.end))
            for name, rows in batches.items():
                if rows:
                    conn.executemany(UPSERTS[name], rows)
            conn.executemany(
                "INSERT INTO journal_watermarks (segment, offset) VALUES (?, ?)\n"
                "ON CONFLICT (segment) DO UPDATE SET offset = excluded.offset",
                marks,
            )
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
        self._report(result)
        return result

    def reindex(self) -> CatchUp:
        """Drop the index tables and fold the whole journal into them again."""
        result = CatchUp(rebuilt=True)
        fold = jobrecords.Fold()
        marks: list[tuple[str, int]] = []
        for path in journal.segments(self.journal_dir):
            chunk = journal.read_segment(path)
            result.segments += 1
            result.invalid.extend(
                f"{path.name}: not a JSON object: {line}" for line in chunk.invalid
            )
            for record in chunk.records:
                result.records += fold.add(record)
            marks.append((path.name, chunk.end))
        result.unknown = dict(fold.unknown)
        result.invalid.extend(fold.invalid)
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._create_schema(conn, drop=True)
            for table in jobrecords.TABLES:
                rows = list(fold.tables[table.name].values())
                if rows:
                    values = ", ".join("?" for _ in table.columns)
                    conn.executemany(
                        f"INSERT INTO {table.name} ({', '.join(table.columns)}) VALUES ({values})",  # nosec B608
                        rows,
                    )
            conn.executemany(
                "INSERT INTO journal_watermarks (segment, offset) VALUES (?, ?)", marks
            )
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
        self._report(result)
        return result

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

    def _ensure_schema(self, conn: sqlite3.Connection) -> bool:
        """Create the tables, or rebuild them empty if their projection version is not
        :data:`PROJECTION_VERSION`.  Returns whether existing tables were dropped."""
        conn.execute(_META_DDL)
        row = conn.execute("SELECT value FROM journal_meta WHERE key = 'projection'").fetchone()
        if row is not None and row[0] == str(PROJECTION_VERSION):
            return False
        self._create_schema(conn, drop=row is not None)
        return row is not None

    def _create_schema(self, conn: sqlite3.Connection, *, drop: bool) -> None:
        if drop:
            for table in jobrecords.TABLES:
                conn.execute(f"DROP TABLE IF EXISTS {table.name}")
            conn.execute("DROP TABLE IF EXISTS journal_watermarks")
        conn.execute(_META_DDL)
        for table in jobrecords.TABLES:
            conn.execute(table_ddl(table))
        for ddl in _SECONDARY_INDEXES:
            conn.execute(ddl)
        conn.execute(_WATERMARKS_DDL)
        conn.execute(
            "INSERT INTO journal_meta (key, value) VALUES ('projection', ?)\n"
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (str(PROJECTION_VERSION),),
        )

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
