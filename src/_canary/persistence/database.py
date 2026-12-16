# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""SQLite-backed workspace database for spec storage, result persistence, and selections.

The :class:`WorkspaceDatabase` manages a single ``workspace.sqlite3`` file at
the workspace root.  It stores four main collections:

* **specs** — serialised :class:`~_canary.core.jobspec.JobSpec` blobs indexed by
  content-independent spec ID.
* **spec_deps** — dependency edges between specs.
* **results** — a view of per-job results keyed by ``(spec_id, session)``, over the
  index of the journal (:mod:`~_canary.persistence.journal_index`).
* **selections** — named tag → spec_id membership sets (used for ``canary tag``).

Results are not written here: every process appends to the journal and readers catch
the index up before they read.

:class:`PartialSpec` is a lightweight projection of the spec + latest-result
data returned by :meth:`WorkspaceDatabase.get_partial_specs`.  It is used by
rerun strategies to decide which specs to re-execute without loading full
``JobSpec`` objects.
"""

import collections
import contextlib
import dataclasses
import datetime
import hashlib
import os
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Collection
from typing import Generator

from ..core import jobjournal
from ..core import jobspec
from ..core.job import JobPhase
from ..core.job import JobState
from ..core.jobspec import JobSpec
from ..core.jobspec_graph import make_spec_graph
from ..core.status import Status
from ..util import json_helper as json
from ..util import layout
from ..util import logging

if TYPE_CHECKING:
    from ..core.job import Job
    from .journal_index import CatchUp


logger = logging.get_logger(__name__)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class WorkspaceDatabase:
    """SQLite wrapper for the canary workspace database.

    Manages schema creation, spec/result/selection CRUD, dependency graph
    queries.

    The database file lives at ``<workspace_root>/var/lib/workspace.sqlite3``.  Use
    :meth:`create` to initialise a new database or :meth:`load` to attach to
    an existing one.

    Attributes:
        root: Root directory of the workspace.
        path: Absolute path to the SQLite database file.
    """

    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = root / layout.DATABASE
        self.journal_dir = self.root / layout.JOURNAL
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection: sqlite3.Connection | None = None
        self._ready: bool = False
        #: Whether the database is a copy in memory of one this process cannot write.
        self.in_memory = False
        self._noted_behind = False
        #: Each session's parent and root, which never change once journaled.
        self._session_keys: dict[str, tuple[dict[str, str] | None, str | None]] = {}

    @property
    def connection(self) -> sqlite3.Connection:
        """Return the active SQLite connection, lazily opening it if necessary."""
        if self._connection is None:
            self.connect()
        assert self._connection is not None
        return self._connection

    def interrupt(self) -> None:
        """Abort the statement running on this connection, if any (safe from any thread)."""
        if self._connection is not None:
            self._connection.interrupt()

    def close(self) -> None:
        """Close the SQLite connection if it is open."""
        if self._connection is not None:
            self._connection.close()
            self._connection = None
        self._ready = False
        self.in_memory = False
        self._session_keys.clear()

    @classmethod
    def create(cls, path: Path) -> "WorkspaceDatabase":
        """Create a new workspace database at *path* and return it.

        Calls :meth:`connect` immediately, which creates the schema tables if
        they do not yet exist.
        """
        self = cls(path)
        self.connect()
        return self

    @classmethod
    def load(cls, path: Path) -> "WorkspaceDatabase":
        """Attach to an existing workspace database at *path*.

        The connection is not opened until the first query; use
        :meth:`connect` to open it eagerly.
        """
        self = cls(path)
        return self

    def connect(self) -> None:
        """Open the SQLite connection and create the schema.

        The schema is created once, in one ``BEGIN IMMEDIATE`` transaction that records
        ``SCHEMA_VERSION`` in ``PRAGMA user_version``; a database at that version skips it.
        Two processes opening a new workspace at once both see version 0, so the second
        runs the setup again after the first commits, and every ``CREATE`` must tolerate
        an existing object.

        Raises:
            DatabaseVersionError: If the database was written by a newer canary
                with a schema version this release does not understand.
        """
        if self._connection is not None and self._ready:
            return
        if self._connection is None and not _writable(self.path):
            self._connection = _copy_in_memory(self.path)
            self.in_memory = True
        if self._connection is None:
            conn = sqlite3.connect(self.path, timeout=30.0, isolation_level=None)
            try:
                _configure_connection(conn)
            except BaseException:
                conn.close()
                raise
            self._connection = conn
        conn = self._connection
        version = _get_user_version(conn)
        if version > SCHEMA_VERSION:
            raise DatabaseVersionError(
                f"{self.path} has schema version {version}, but this version of canary only "
                f"understands up to version {SCHEMA_VERSION}.  Upgrade canary to use this workspace."
            )
        if version == SCHEMA_VERSION:
            # Already current: skip the setup transaction, whose write lock would make every
            # reader wait on a running session.
            self._ready = True
            return
        with self.transaction(immediate=True):
            sql = "CREATE TABLE IF NOT EXISTS specs (spec_id TEXT PRIMARY KEY, data TEXT NOT NULL)"
            conn.execute(sql)

            conn.execute(SPECS_META_DDL)

            sql = "CREATE INDEX IF NOT EXISTS ix_spec_meta_src ON specs_meta (source)"
            conn.execute(sql)

            sql = "CREATE INDEX IF NOT EXISTS ix_spec_meta_view ON specs_meta (view)"
            conn.execute(sql)

            sql = """CREATE TABLE IF NOT EXISTS spec_deps (
              spec_id TEXT NOT NULL,
              dep_id TEXT NOT NULL,
              PRIMARY KEY (spec_id, dep_id),
              FOREIGN KEY (spec_id) REFERENCES specs(spec_id) ON DELETE CASCADE,
              FOREIGN KEY (dep_id)  REFERENCES specs(spec_id)
            )"""
            conn.execute(sql)

            sql = "CREATE INDEX IF NOT EXISTS ix_spec_deps_spec_id ON spec_deps (spec_id)"
            conn.execute(sql)

            sql = "CREATE INDEX IF NOT EXISTS ix_spec_deps_dep_id ON spec_deps (dep_id)"
            conn.execute(sql)

            conn.execute(SELECTIONS_DDL)

            sql = """CREATE TABLE IF NOT EXISTS selection_meta (
              tag TEXT PRIMARY KEY,
              data TEXT
            )"""
            conn.execute(sql)

            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS trg_selection_meta_delete
                AFTER DELETE ON selections
                WHEN NOT EXISTS (
                  SELECT 1 FROM selections WHERE tag = OLD.tag
                )
                BEGIN
                  DELETE FROM selection_meta WHERE tag = OLD.tag;
                END;
                """
            )

            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS trg_selection_meta_rename
                AFTER UPDATE ON selections
                BEGIN
                  UPDATE selection_meta SET tag = NEW.tag WHERE tag = OLD.tag;
                END;
                """
            )

            from .journal_index import ensure_schema

            ensure_schema(conn)
            conn.execute(RESULTS_VIEW_DDL)
            conn.execute(RECORDS_VIEW_DDL)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self._ready = True
        return

    @contextlib.contextmanager
    def transaction(self, immediate: bool = False) -> Generator[sqlite3.Connection, None, None]:
        """Run the enclosed statements atomically.

        The connection is opened in autocommit mode (``isolation_level=None``),
        where Python's ``with conn:`` does **not** start a transaction.  This
        helper issues an explicit ``BEGIN`` and commits on success or rolls back
        on *any* exception (including :class:`KeyboardInterrupt`), so partially
        applied writes are never persisted.

        Nested use is supported: inner blocks join the outermost transaction.

        Args:
            immediate: Acquire the write lock up front (``BEGIN IMMEDIATE``).  Use
                for read-modify-write sequences to avoid ``SQLITE_BUSY`` upgrades.
        """
        conn = self._connection
        if conn is None:
            self.connect()
            conn = self._connection
        assert conn is not None
        if conn.in_transaction:
            yield conn
            return
        conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
        try:
            yield conn
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
        else:
            conn.commit()

    def catch_up(self) -> None:
        """Apply what the journal holds that the index does not yet, before reading results.

        Skipped inside a transaction: catch-up writes through a connection of its own, which
        would wait on this one's lock.  ``SCHEMA_VERSION`` does not cover the index, whose
        tables catch-up creates or rebuilds.  A database copied in memory is caught up in
        place.
        """
        from .journal_index import JournalIndex

        if self._connection is not None and self._connection.in_transaction:
            return
        conn = self.connection  # opened first: connect() decides whether it is a copy
        try:
            index = JournalIndex(
                self.path, self.journal_dir, timeout=2.0, conn=conn if self.in_memory else None
            )
            index.catch_up()
        except sqlite3.OperationalError as e:
            # Locked by another catch-up or a running session's write: read the index as
            # it is rather than wait.
            if "locked" not in str(e):
                logger.warning("Failed to index the journal: %s", e)
            elif not self._noted_behind:
                self._noted_behind = True
                logger.warning(
                    "Another canary process is writing the workspace's index; "
                    "what is shown may be a few seconds behind"
                )
        except Exception:
            logger.warning("Failed to index the journal", exc_info=True)

    @contextlib.contextmanager
    def _temp_ids(self, ids: "Collection[str]") -> Generator[sqlite3.Connection, None, None]:
        """Populate a temporary ``_ids`` table inside a transaction; always dropped."""
        with self.transaction() as conn:
            conn.execute("DROP TABLE IF EXISTS temp._ids")
            conn.execute("CREATE TEMP TABLE _ids (id TEXT PRIMARY KEY)")
            try:
                conn.executemany("INSERT OR IGNORE INTO _ids(id) VALUES (?)", ((_,) for _ in ids))
                yield conn
            finally:
                conn.execute("DROP TABLE IF EXISTS temp._ids")

    def put_specs(self, specs: list[JobSpec]) -> None:
        """Store *specs*, writing only those that differ from what is stored.

        A spec's row in ``specs`` (its blob), ``specs_meta`` (the fields read without
        loading it) and its ``spec_deps`` edges are rewritten when the digest of its blob
        differs from the stored one.  Collecting an unchanged suite writes nothing, which
        matters on network filesystems, where rewriting ~26k blobs took seconds.

        Args:
            specs: The specs to store.
        """
        rows: dict[str, tuple[JobSpec, str, str]] = {}
        for spec in specs:
            blob = json.dumps_min(spec)
            digest = hashlib.blake2b(blob.encode(), digest_size=16).hexdigest()
            rows[spec.id] = (spec, blob, digest)
        with self._temp_ids(rows) as conn:
            stored = dict(
                conn.execute(
                    "SELECT m.spec_id, m.digest FROM specs_meta m JOIN _ids i ON i.id = m.spec_id"
                ).fetchall()
            )
            changed = [row for id, row in rows.items() if stored.get(id) != row[2]]
            if not changed:
                return
            # An upsert, not INSERT OR REPLACE: replacing deletes the row first, and the
            # cascade would drop the spec's selections and dependency edges.
            conn.executemany(
                "INSERT INTO specs (spec_id, data) VALUES (?, ?) "
                "ON CONFLICT(spec_id) DO UPDATE SET data=excluded.data",
                ((spec.id, blob) for spec, blob, _ in changed),
            )
            conn.executemany(
                f"INSERT OR REPLACE INTO specs_meta ({', '.join(SPECS_META_COLUMNS)}) "  # nosec B608
                f"VALUES ({', '.join('?' * len(SPECS_META_COLUMNS))})",
                (_spec_meta_row(spec, digest) for spec, _, digest in changed),
            )
            conn.executemany(
                "DELETE FROM spec_deps WHERE spec_id = ?", ((spec.id,) for spec, _, _ in changed)
            )
            if graph := [(s.id, dep.spec.id) for s, _, _ in changed for dep in s.dependencies]:
                conn.executemany("INSERT INTO spec_deps(spec_id, dep_id) VALUES (?, ?)", graph)

    def resolve_spec_id(self, id: str) -> str | None:
        """Expand an id prefix to the id of the one collected spec, or failing that the one
        job of the index (a job canary made, such as a batch), it starts.

        A leading ``/`` sigil is stripped.  Returns ``None`` if nothing matches.

        Raises:
            ValueError: If the prefix is ambiguous.
        """
        if id.startswith(jobspec.select_sygil):
            id = id[1:]
        if not id:
            return None
        args = (id, prefix_upper_bound(id))
        rows = self.connection.execute(
            "SELECT spec_id FROM specs WHERE spec_id >= ? AND spec_id < ? LIMIT 2", args
        ).fetchall()
        sql = "SELECT DISTINCT spec_id FROM job_runs WHERE spec_id >= ? AND spec_id < ? LIMIT 2"
        if not rows:
            # A name is no id: look in what the index holds before folding the journal into it.
            try:
                rows = self.connection.execute(sql, args).fetchall()
            except sqlite3.OperationalError:  # no index yet
                pass
        if not rows:
            self.catch_up()
            rows = self.connection.execute(sql, args).fetchall()
        if len(rows) > 1:
            raise ValueError(f"Ambiguous spec ID {id!r}")
        return rows[0][0] if rows else None

    def has_spec(self, id: str) -> bool:
        """Whether the spec *id* is collected."""
        sql = "SELECT 1 FROM specs WHERE spec_id = ?"
        return self.connection.execute(sql, (id,)).fetchone() is not None

    def resolve_spec_ids(self, ids: list[str]):
        """Expand short spec ID prefixes in *ids* to their full 64-char IDs in-place.

        Args:
            ids: List of spec IDs (partial or full).  Modified in place; full
                IDs are left unchanged.

        Raises:
            ValueError: If any prefix matches no specs or matches more than one.
        """
        for i, id in enumerate(ids):
            if id.startswith(jobspec.select_sygil):
                id = id[1:]
            if len(id) >= 64:
                continue
            if not id:
                raise ValueError("Empty spec ID")
            hi = prefix_upper_bound(id)
            cur = self.connection.execute(
                """
                SELECT spec_id
                FROM specs
                WHERE spec_id >= ? AND spec_id < ?
                ORDER BY spec_id LIMIT 2
                """,
                (id, hi),
            )
            row = cur.fetchone()
            if row is None:
                raise ValueError(f"No match for spec ID {id!r}")
            if cur.fetchone():
                raise ValueError(f"Ambiguous spec ID {id!r}")
            ids[i] = row[0]

    def load_specs(
        self, ids: list[str] | None = None, include_upstreams: bool = False
    ) -> list[JobSpec]:
        """Load and deserialise :class:`~_canary.core.jobspec.JobSpec` objects from the database.

        Args:
            ids: Spec IDs to load.  ``None`` loads all specs.  Short prefixes
                are expanded via :meth:`resolve_spec_ids`.
            include_upstreams: If ``True``, upstream prerequisite specs are
                included in the returned list even if they are not in *ids*.

        Returns:
            Specs in topological order (dependencies before dependants).
        """
        if not ids:
            rows = self.connection.execute("SELECT * FROM specs").fetchall()
            return self._reconstruct_specs(rows)
        self.resolve_spec_ids(ids)
        upstream = self.get_upstream_ids(ids)
        load_ids = upstream.union(ids)
        with self._temp_ids(load_ids):
            rows = self.connection.execute(
                "SELECT s.spec_id, s.data FROM specs s JOIN _ids i ON i.id = s.spec_id"
            ).fetchall()
        specs = self._reconstruct_specs(rows)
        if include_upstreams:
            return specs
        wanted = set(ids)
        return [spec for spec in specs if spec.id in wanted]

    def specs_without_results(self, ids: list[str] | None = None) -> list[JobSpec]:
        """The specs (of *ids*, or all) that have no result yet, collected but never run.

        Their dependency links are not rehydrated: the specs are for listing, not running.
        """
        self.catch_up()
        sql = "SELECT * FROM specs WHERE spec_id NOT IN (SELECT spec_id FROM job_latest)"
        if not ids:
            rows = self.connection.execute(sql).fetchall()
        else:
            with self._temp_ids(ids):
                sql += " AND spec_id IN (SELECT id FROM _ids)"
                rows = self.connection.execute(sql).fetchall()
        return [json.loads(row[-1]) for row in rows]

    def count_specs(self) -> int:
        """The number of collected specs."""
        return self.connection.execute("SELECT COUNT(*) FROM specs").fetchone()[0]

    def spec_roots(self) -> list[str]:
        """The distinct generator roots of the collected specs, sorted."""
        sql = "SELECT DISTINCT file_root FROM specs_meta"
        return sorted(row[0] for row in self.connection.execute(sql).fetchall() if row[0])

    def spec_files(self, ids: "Collection[str]") -> dict[str, tuple[Path, Path]]:
        """``(file_root, file_path)`` of the stored specs among *ids*, without loading them."""
        with self._temp_ids(ids) as conn:
            rows = conn.execute(
                "SELECT m.spec_id, m.file_root, m.file_path "
                "FROM specs_meta m JOIN _ids i ON i.id = m.spec_id"
            ).fetchall()
        return {id: (Path(root), Path(path)) for id, root, path in rows if root and path}

    def spec_sources(self) -> list[tuple[str, Path, Path]]:
        """``(id, file_root, file_path)`` of every stored spec, without loading them."""
        rows = self.connection.execute("SELECT spec_id, file_root, file_path FROM specs_meta")
        return [(id, Path(root), Path(path)) for id, root, path in rows if root and path]

    def spec_exec_paths(self) -> dict[str, tuple[str, Path]]:
        """Maps each stored spec's :attr:`~_canary.core.jobspec.JobSpec.exec_dir` to its ID and source file."""
        rows = self.connection.execute("SELECT spec_id, exec_dir, source FROM specs_meta")
        return {exec_dir: (id, Path(source)) for id, exec_dir, source in rows if exec_dir}

    def spec_options(self, spec_ids: list[str] | None = None) -> dict[str, list[str]]:
        """The ``-o`` options of each stored spec that has any, by ID (of *spec_ids*, or all)."""
        sql = "SELECT m.spec_id, m.options FROM specs_meta m"
        if spec_ids is None:
            rows = self.connection.execute(sql + " WHERE m.options IS NOT NULL").fetchall()
        else:
            with self._temp_ids(spec_ids) as conn:
                sql += " JOIN _ids i ON i.id = m.spec_id WHERE m.options IS NOT NULL"
                rows = conn.execute(sql).fetchall()
        return {id: json.loads(options) for id, options in rows if options}

    def spec_stdout(self, spec_id: str) -> str | None:
        """The name of the file spec *spec_id* writes its output to, without loading it."""
        row = self.connection.execute(
            "SELECT stdout FROM specs_meta WHERE spec_id = ?", (spec_id,)
        ).fetchone()
        return None if row is None else row[0]

    def spec_id_for_name(self, name: str) -> str | None:
        """The id of the job last run under the name or full name *name*, if any."""
        self.catch_up()
        row = self.connection.execute(
            "SELECT spec_id FROM job_results WHERE spec_name = ? OR spec_fullname = ? "
            "ORDER BY attempt DESC LIMIT 1",
            (name, name),
        ).fetchone()
        return None if row is None else row[0]

    def load_specs_by_tagname(self, tag: str) -> list["JobSpec"]:
        """Load specs that belong to the named selection *tag*.

        Args:
            tag: Selection tag name.

        Returns:
            Specs in topological order.

        Raises:
            NotASelection: If *tag* does not exist in the database.
        """
        rows = self.connection.execute(
            """
            SELECT s.spec_id, s.data
            FROM specs s
            JOIN selections ss ON ss.spec_id = s.spec_id
            WHERE ss.tag = ?
            """,
            (tag,),
        ).fetchall()
        if not rows:
            raise NotASelection(tag)
        return self._reconstruct_specs(rows)

    def _reconstruct_specs(self, rows: list[tuple[str, bytes]]) -> list[JobSpec]:
        """Deserialise spec rows and rehydrate dependency references.

        Dependency links stored in ``spec_deps`` are reconnected so each spec's
        ``spec.dependencies[i].spec`` points to the actual ``JobSpec`` object.

        A stored dependency holds only an ``{"id": ...}`` stub
        (:meth:`~_canary.core.jobspec.SpecDependency.__serialize__`).
        """
        spec: JobSpec
        specs: dict[str, JobSpec] = {}
        imap: dict[str, dict[str, int]] = {}
        for row in rows:
            spec = json.loads(row[-1])
            specs[spec.id] = spec
            imap[spec.id] = {dep.spec["id"]: i for i, dep in enumerate(spec.dependencies)}
        ids = [spec.id for spec in specs.values()]
        edges = self.get_edges(ids)
        for spec_id, dep_id in edges:
            specs[spec_id].dependencies[imap[spec_id][dep_id]].spec = specs[dep_id]
        graph = make_spec_graph(list(specs.values()))
        return list(graph.topo_order())

    def get_edges(self, ids: list[str] | None = None) -> list[tuple[str, str]]:
        """Return ``(spec_id, dep_id)`` pairs from the ``spec_deps`` table.

        Args:
            ids: Restrict results to these spec IDs.  ``None`` returns all edges.
        """
        if not ids:
            return self.connection.execute("SELECT spec_id, dep_id FROM spec_deps").fetchall()
        rows: list[tuple[str, str]]
        with self._temp_ids(ids):
            rows = self.connection.execute(
                "SELECT spec_id, dep_id FROM spec_deps WHERE spec_id IN (SELECT id FROM _ids)"
            ).fetchall()
        return rows

    def put_results(self, *jobs: "Job") -> None:
        """Journal what changed in *jobs* since this process last wrote them."""
        for job in jobs:
            jobjournal.record_job(job, self.journal_dir)

    def reconcile_running_jobs(
        self,
        session: str,
        *,
        outcome: str = "BROKEN",
        reason: str = "Job did not finish before the session ended",
    ) -> int:
        """Close the runs of *session* the index holds unfinished as *outcome*, with a
        ``RECONCILER`` state that any state their own writers left outranks.  Returns how
        many.

        A run is left unfinished when its session ends first: the run was killed, a worker
        died, or a batch never reported back.  Unlike a read, this waits for the index.
        """
        from .journal_index import JournalIndex

        JournalIndex(self.path, self.journal_dir).catch_up()
        rows = self.connection.execute(
            f"SELECT spec_id, attempt, {', '.join(jobjournal.TIMES)} FROM job_latest "  # nosec B608
            "WHERE session = ? AND phase != ?",
            (session, JobPhase.DONE.value),
        ).fetchall()
        records = [
            jobjournal.reconciled_state(
                spec_id,
                session,
                attempt,
                dict(zip(jobjournal.TIMES, times)),
                outcome=outcome,
                reason=reason,
            )
            for spec_id, attempt, *times in rows
        ]
        jobjournal.append(jobjournal.writer(self.journal_dir), records)
        return len(records)

    def get_results(
        self,
        ids: list[str] | None = None,
        include_upstreams: bool = False,
        *,
        summary: bool = False,
        meta: bool = False,
    ) -> dict[str, dict[str, Any]]:
        """Return the latest result record for each spec as a plain dict.

        Args:
            ids: Restrict results to these spec IDs.  ``None`` returns all specs.
            include_upstreams: Also include upstream prerequisite specs.
            summary: Leave out ``measurements`` and ``records``, the bulk of each row
                (most of the cost for large workspaces).
            meta: Return the meta jobs (batches) in place of the jobs.

        Returns:
            Mapping of spec_id → result dict (see :meth:`_reconstruct_results`
            for the dict schema).
        """
        rows: list[tuple[str, ...]]
        cols = ", ".join(_SUMMARY_RESULT_COLUMNS if summary else RESULTS_COLUMNS)
        if meta:
            from .journal_index import LATEST_RUN
            from .journal_index import RESULTS_SELECT

            source = f"({RESULTS_SELECT}\nWHERE meta = 1 AND {LATEST_RUN})"
        else:
            source = "job_latest_results"
        sql = f"SELECT {cols} FROM {source}"  # nosec B608
        self.catch_up()
        if not ids:
            rows = self.connection.execute(sql).fetchall()
        else:
            self.resolve_spec_ids(ids)
            upstream = self.get_upstream_ids(ids) if include_upstreams else set()
            with self._temp_ids(upstream.union(ids)):
                where = " WHERE spec_id IN (SELECT id FROM _ids)"
                rows = self.connection.execute(sql + where).fetchall()  # nosec B608
        return {row[0]: self._reconstruct_results(row) for row in rows}

    def get_result_measurement(
        self, name: str, keys: "Collection[tuple[str, str]]"
    ) -> dict[tuple[str, str], Any]:
        """The measurement *name* of each result *keys* names (``(spec_id, session)``) that
        has one, read without loading the rest of the result."""
        wanted = set(keys)
        if not wanted:
            return {}
        self.catch_up()
        with self._temp_ids({spec_id for spec_id, _ in wanted}) as conn:
            rows = conn.execute(
                "SELECT m.spec_id, m.session, m.value FROM job_measurements AS m "
                "JOIN job_latest AS l "
                "  ON l.spec_id = m.spec_id AND l.session = m.session AND l.attempt = m.attempt "
                "WHERE m.name = ? AND m.spec_id IN (SELECT id FROM _ids)",
                (name,),
            ).fetchall()
        return {
            (spec_id, session): json.loads(value)
            for spec_id, session, value in rows
            if (spec_id, session) in wanted
        }

    def get_result(self, spec_id: str, session: str) -> dict[str, Any] | None:
        """The result of the job *spec_id* (a full id) in *session*, if it ran there."""
        self.catch_up()
        row = self.connection.execute(
            f"SELECT {', '.join(RESULTS_COLUMNS)} FROM job_results "  # nosec B608
            "WHERE spec_id = ? AND session = ?",
            (spec_id, session),
        ).fetchone()
        return None if row is None else self._reconstruct_results(row)

    def get_result_history(self, id: str) -> list:
        """Return every run of each job whose id starts with *id*, in ascending session order.

        Each is a result dict (see :meth:`_reconstruct_results`) with ``meta``: whether the
        job is a meta job (:attr:`JobSpec.meta`).
        """
        if not id:
            return []
        self.catch_up()
        rows = self.connection.execute(
            f"SELECT {', '.join(RESULTS_COLUMNS)}, meta FROM job_results "  # nosec B608
            "WHERE spec_id >= ? AND spec_id < ? ORDER BY session ASC",
            (id, prefix_upper_bound(id)),
        ).fetchall()
        return [self._reconstruct_results(row[:-1]) | {"meta": row[-1] == 1} for row in rows]

    def get_results_for_session(self, session: str) -> list[dict[str, Any]]:
        """Return all result records for *session*, ordered by spec name.

        A meta job (a batch) is listed as the jobs of the sessions it launched, or as itself
        if those hold none (as ``engine.jobs.expand_meta`` reports it).

        Args:
            session: The session identifier.

        Returns:
            List of result dicts (see :meth:`_reconstruct_results` for the dict
            schema), ordered by ``spec_name``.
        """
        launched = self.get_launched_results(session)  # catches up
        rows = self.connection.execute(
            f"SELECT {', '.join(RESULTS_COLUMNS)}, meta FROM job_results "  # nosec B608
            "WHERE session = ? AND parent_session IS NOT ?",
            (session, session),
        ).fetchall()
        parents = {result["parent"]["job"] for result in launched}
        results = [
            self._reconstruct_results(row[:-1])
            for row in rows
            if row[-1] != 1 or row[0] not in parents
        ]
        return sorted(results + launched, key=lambda r: r["spec_name"])

    def get_launched_results(self, session: str, job: str | None = None) -> list[dict[str, Any]]:
        """The latest run of each job that *job* of *session*, or any job of it, launched,
        with the launching job as ``parent``: runs in the sessions it launched, and those it
        never started, recorded in *session*.  A job run again by a session its launcher
        started later (a scheduler requeued a batch) gives its later run."""
        self.catch_up()
        sql = (
            f"SELECT {', '.join(RESULTS_COLUMNS)}, parent_job FROM job_results "  # nosec B608
            "WHERE parent_session = ? AND meta IS NOT 1"
        )
        args: tuple[str, ...] = (session,)
        if job is not None:
            sql += " AND parent_job = ?"
            args += (job,)
        latest: dict[str, dict[str, Any]] = {}
        for row in self.connection.execute(sql + " ORDER BY attempt, session", args):
            result = self._reconstruct_results(row[:-1])
            result["parent"] = {"session": session, "job": row[-1]}
            latest[result["id"]] = result
        return list(latest.values())

    def get_session(self, name: str) -> dict[str, Any] | None:
        """The payloads of the ``session.created`` and latest ``session.state`` records of the
        session *name*, as ``created`` and ``state`` (empty if missing), or ``None`` if the
        index holds neither."""
        self.catch_up()
        found = {}
        for key, table in (("created", "sessions"), ("state", "session_latest")):
            sql = f"SELECT payload FROM {table} WHERE session = ?"  # nosec B608
            row = self.connection.execute(sql, (name,)).fetchone()
            found[key] = json.loads(row[0]) if row is not None else None
        if found["created"] is None and found["state"] is None:
            return None
        return {key: value or {} for key, value in found.items()}

    def get_sessions(self) -> list[dict[str, Any]]:
        """Every session the index holds, by name: its ``parent``, ``root_at_creation``,
        ``argv``, the ``environment`` it ran in (``host``, ``user``, ...), and the ``state``,
        times, ``returncode`` and ``error`` of its latest state (``state`` is ``running`` for
        one with none yet)."""
        self.catch_up()
        rows = self.connection.execute(
            "SELECT s.session, s.parent_session, s.parent_job, s.op, s.root, s.payload, l.phase, "
            "l.started_on, l.finished_on, l.returncode, l.error "
            "FROM sessions AS s LEFT JOIN session_latest AS l ON l.session = s.session "
            "ORDER BY s.session"
        ).fetchall()
        sessions = []
        for name, psession, pjob, op, root, payload, *latest in rows:
            created = json.loads(payload)
            phase, started, finished, returncode, error = latest
            sessions.append(
                {
                    "name": name,
                    "parent": {"session": psession, "job": pjob} if psession else None,
                    "op": op,
                    "root_at_creation": root,
                    "argv": created.get("argv") or [],
                    "environment": created.get("environment") or {},
                    "state": phase or "running",
                    "started_on": started,
                    "finished_on": finished,
                    "returncode": returncode,
                    "error": error,
                }
            )
        return sessions

    def session_hosts(self, names: Collection[str]) -> dict[str, str | None]:
        """The host each of the sessions *names* ran on."""
        self.catch_up()
        names = list(names)
        marks = ",".join("?" * len(names))
        sql = (
            "SELECT session, json_extract(payload, '$.environment.host') FROM sessions "
            f"WHERE session IN ({marks})"  # nosec B608
        )
        return dict(self.connection.execute(sql, names).fetchall())

    def get_operations(self, op: str | None = None) -> list[dict[str, Any]]:
        """Every operation the index holds, or the one *op*, in the order they started: the
        payload of its latest record with its ``op`` and its ``state``.

        ``state`` is ``running`` until the operation ends, then ``finished``, or
        ``interrupted`` if it was found ended with no return code.  The sessions an operation
        prepared name it (:meth:`get_sessions`).
        """
        self.catch_up()
        sql = "SELECT op, rank, returncode, payload FROM operations"
        where, args = (" WHERE op = ?", (op,)) if op is not None else ("", ())
        rows = self.connection.execute(f"{sql}{where} ORDER BY started_on, op", args)  # nosec B608
        return [
            {
                **json.loads(payload),
                "op": name,
                "state": "running" if not ended else "interrupted" if rc is None else "finished",
            }
            for name, ended, rc, payload in rows
        ]

    def session_seal(self, name: str) -> str:
        """The seal of the session *name* as the index holds it, without catching up
        (:func:`~_canary.core.jobrecords.seal`).  Each job is read by its own key, so the
        cost follows the session's jobs, not the workspace's."""
        from ..core import jobrecords

        rows = self.connection.execute(
            "SELECT l.spec_id, r.def_sha, l.rid, l.status, "
            "(SELECT COUNT(*) FROM job_events AS e "
            "WHERE e.spec_id = l.spec_id AND e.session = l.session AND e.annotation = 0) "
            "FROM job_latest AS l LEFT JOIN job_runs AS r "
            "ON r.spec_id = l.spec_id AND r.session = l.session AND r.attempt = l.attempt "
            "WHERE l.session = ?",
            (name,),
        )
        return jobrecords.seal(rows)

    def latest_session(self) -> str | None:
        """The session that finished last, or ``None`` if none has finished."""
        self.catch_up()
        row = self.connection.execute(
            "SELECT session FROM session_latest WHERE finished_on IS NOT NULL "
            "ORDER BY finished_on DESC, session DESC LIMIT 1"
        ).fetchone()
        return None if row is None else row[0]

    def session_parent(self, name: str) -> dict[str, str] | None:
        """The job that launched the session *name*, as ``{"session", "job"}``, if one did."""
        return self._session_key(name)[0]

    def session_root(self, name: str) -> str | None:
        """The directory that held the workspace when the session *name* was made."""
        return self._session_key(name)[1]

    def _session_key(self, name: str) -> tuple[dict[str, str] | None, str | None]:
        # Read for every session at once: a listing asks of each of its rows' sessions.
        if name not in self._session_keys:
            self.catch_up()
            rows = self.connection.execute(
                "SELECT session, parent_session, parent_job, root FROM sessions"
            ).fetchall()
            for session, psession, pjob, root in rows:
                parent = {"session": psession, "job": pjob} if psession else None
                self._session_keys[session] = (parent, root)
            self._session_keys.setdefault(name, (None, None))
        return self._session_keys[name]

    def get_outcome_counts_for_session(self, session: str) -> dict[str, int]:
        """Return ``{status_outcome: count}`` for all results in *session*, counted as
        :meth:`get_results_for_session` lists them.

        The keys are the raw ``status_outcome`` values as stored in the
        ``results`` table; callers are responsible for mapping them to
        human-readable outcome names.
        """
        self.catch_up()
        rows = self.connection.execute(
            """WITH launched AS (
                 SELECT l.spec_id, l.session, l.attempt, l.status, r.parent_job
                 FROM job_runs AS r JOIN job_latest AS l
                   ON l.spec_id = r.spec_id AND l.session = r.session AND l.attempt = r.attempt
                 WHERE r.parent_session = ? AND r.meta IS NOT 1)
               SELECT status, COUNT(*) FROM (
                 SELECT l.status FROM job_latest AS l LEFT JOIN job_runs AS r
                   ON r.spec_id = l.spec_id AND r.session = l.session AND r.attempt = l.attempt
                 WHERE l.session = ? AND r.parent_session IS NOT l.session
                   AND (r.meta IS NOT 1 OR l.spec_id NOT IN (SELECT parent_job FROM launched))
                 UNION ALL
                 SELECT status FROM launched AS a WHERE NOT EXISTS (
                   SELECT 1 FROM launched AS b WHERE b.spec_id = a.spec_id
                     AND (b.attempt > a.attempt OR b.attempt = a.attempt AND b.session > a.session)))
               GROUP BY status""",
            (session, session),
        ).fetchall()
        return {outcome: count for outcome, count in rows}

    def get_schema(self) -> dict[str, str]:
        """Return a mapping of table or view name → its ``CREATE`` DDL."""
        rows = self.connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type IN ('table', 'view') ORDER BY name"
        ).fetchall()
        return {name: ddl for name, ddl in rows}

    def get_columns(self) -> dict[str, list[dict[str, Any]]]:
        """Return a mapping of table or view name → its columns (``name``, ``type``, ``notnull``, ``pk``)."""
        tables = self.connection.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') ORDER BY name"
        ).fetchall()
        columns: dict[str, list[dict[str, Any]]] = {}
        for (table,) in tables:
            rows = self.connection.execute(
                'SELECT name, type, "notnull", pk FROM pragma_table_info(?)', (table,)
            ).fetchall()
            columns[table] = [
                {"name": n, "type": t, "notnull": bool(nn), "pk": pk} for n, t, nn, pk in rows
            ]
        return columns

    def get_stats(self) -> dict[str, Any]:
        """Return summary statistics about the workspace database.

        Returns:
            A dict with keys ``spec_count``, ``result_count``,
            ``session_count``, ``latest_session``, and ``outcomes`` (a mapping
            of raw ``status_outcome`` → count for the latest result of each
            spec).
        """
        self.catch_up()
        conn = self.connection
        total = conn.execute("SELECT COUNT(*) FROM job_latest").fetchone()[0]
        outcome_rows = conn.execute(
            "SELECT status_outcome, COUNT(*) FROM job_latest_results "
            "GROUP BY status_outcome ORDER BY COUNT(*) DESC"
        ).fetchall()
        session_count = conn.execute("SELECT COUNT(DISTINCT session) FROM job_latest").fetchone()[0]
        latest_row = conn.execute(
            "SELECT session FROM job_latest ORDER BY attempt DESC LIMIT 1"
        ).fetchone()
        latest = None if latest_row is None else latest_row[0]
        spec_count = conn.execute("SELECT COUNT(*) FROM specs").fetchone()[0]
        return {
            "spec_count": spec_count,
            "result_count": total,
            "session_count": session_count,
            "latest_session": latest,
            "outcomes": {outcome: count for outcome, count in outcome_rows},
        }

    def select(
        self, sql: str, params: tuple[Any, ...] = (), *, limit: int | None = None
    ) -> list[dict[str, Any]]:
        """Execute a read-only ``SELECT`` statement and return rows as dicts.

        Only ``SELECT`` statements are permitted; any other statement raises
        :class:`ValueError`.  Rows are returned as dictionaries keyed by column
        name.

        Args:
            sql: A single ``SELECT`` statement.
            params: Optional bound parameters for the statement.
            limit: Return at most this many rows (the rest are never fetched).

        Raises:
            ValueError: If *sql* is not a ``SELECT`` statement.
            sqlite3.Error: If the statement fails to execute.
        """
        if not sql.strip().lower().startswith("select"):
            raise ValueError("only SELECT statements are permitted")
        self.catch_up()
        cursor = self.connection.execute(sql, params)
        columns = [c[0] for c in cursor.description]
        rows = cursor.fetchall() if limit is None else cursor.fetchmany(limit)
        return [dict(zip(columns, row)) for row in rows]

    def _reconstruct_results(self, row: tuple[Any, ...]) -> dict[str, Any]:
        """Convert a raw ``results`` table row into a structured result dict.

        Returns a dict with keys: ``id``, ``spec_name``, ``spec_fullname``,
        ``file_root``, ``file_path``, ``session``, ``workspace``, ``state``
        (:class:`~_canary.core.job.JobState`), ``status``
        (:class:`~_canary.core.status.Status`), ``timekeeper``
        (:class:`~_canary.core.timekeeper.Timekeeper`), ``measurements`` and ``records``
        (absent if *row* holds only the :data:`_SUMMARY_RESULT_COLUMNS`).
        """
        d: dict[str, Any] = {}
        d["id"] = row[0]
        d["spec_name"] = row[1]
        d["spec_fullname"] = row[2]
        d["file_root"] = row[3]
        d["file_path"] = row[4]
        d["session"] = row[5]
        d["workspace"] = row[6]
        d["state"] = JobState(phase=JobPhase(row[7]))
        d["status"] = Status.from_dict(
            {"category": row[8], "outcome": row[9], "reason": row[10], "code": row[11]}
        )
        d["timekeeper"] = json.loads(row[12])
        if len(row) > len(_SUMMARY_RESULT_COLUMNS):
            d["measurements"] = json.loads(row[13])
            d["records"] = json.loads(row[14] or "[]")
        return d

    def put_selection(self, tag: str, specs: list["JobSpec"], **meta: Any) -> None:
        """Store a named selection (tag) mapping *tag* → spec IDs.

        Replaces any existing selection with the same name.

        Args:
            tag: Selection name.
            specs: Specs to include in the selection.
            **meta: Additional metadata key/value pairs stored in
                ``selection_meta``.
        """
        with self.transaction():
            self.connection.execute("DELETE FROM selections WHERE tag = ?", (tag,))
            self.connection.execute("DELETE FROM selection_meta WHERE tag = ?", (tag,))
            self.connection.executemany(
                """
                INSERT INTO selections (tag, spec_id)
                VALUES (?, ?)
                """,
                ((tag, spec.id) for spec in specs),
            )
            meta["created_on"] = datetime.datetime.now().isoformat()
            self.connection.execute(
                """
                INSERT INTO selection_meta (tag, data)
                VALUES (?, ?)
                """,
                (tag, json.dumps_min(meta, sort_keys=True)),
            )

    def rename_selection(self, old: str, new: str) -> None:
        """Rename selection *old* to *new* (updates both ``selections`` and ``selection_meta``)."""
        with self.transaction():
            self.connection.execute("UPDATE selections SET tag = ? WHERE tag = ?", (new, old))
            self.connection.execute("UPDATE selection_meta SET tag = ? WHERE tag = ?", (new, old))

    def get_selection_metadata(self, tag: str) -> dict[str, Any]:
        """Return the metadata dict for selection *tag*.

        Raises:
            NotASelection: If *tag* does not exist.
        """
        if not self.is_selection(tag):
            raise NotASelection(tag)
        text = self.connection.execute(
            "SELECT data FROM selection_meta WHERE tag = ? LIMIT 1", (tag,)
        ).fetchone()
        meta = json.loads(text[0]) if text and text[0] else {}  # renamed before meta moved
        meta["tag"] = tag
        return meta

    @property
    def tags(self) -> list[str]:
        """List of all selection tag names, sorted alphabetically."""
        rows = self.connection.execute(
            "SELECT DISTINCT tag FROM selections ORDER BY tag"
        ).fetchall()
        return [row[0] for row in rows]

    def tag_counts(self) -> dict[str, int]:
        """The number of specs in each selection, by tag name (sorted)."""
        rows = self.connection.execute(
            "SELECT tag, COUNT(*) FROM selections GROUP BY tag ORDER BY tag"
        ).fetchall()
        return {row[0]: row[1] for row in rows}

    def tag_spec_ids(self, expression: str) -> set[str]:
        """The IDs of the specs the tag, or tag expression, *expression* names.

        ``nightly or aria and not long`` is the specs tagged nightly, and those tagged aria
        but not long (``and`` binds tighter than ``or``, as in ``-k``).  ``not long`` is
        every spec in the workspace not tagged long.

        Raises:
            NotASelection: If a name in *expression* is not a tag.
        """
        from ..core.expression import Expression
        from ..core.expression import identifiers

        names = [expression] if self.is_selection(expression) else identifiers(expression)
        members: dict[str, set[str]] = {}
        for tag in names:
            if not self.is_selection(tag):
                raise NotASelection(tag)
            rows = self.connection.execute(
                "SELECT spec_id FROM selections WHERE tag = ?", (tag,)
            ).fetchall()
            members[tag] = {row[0] for row in rows}
        if len(names) == 1 and names[0] == expression:
            return members[expression]
        compiled = Expression.compile(expression)
        if compiled.evaluate(lambda _: False):  # true of an untagged spec: ask every spec
            candidates = {row[0] for row in self.connection.execute("SELECT spec_id FROM specs")}
        else:
            candidates = set().union(*members.values())
        return {
            spec_id
            for spec_id in candidates
            if compiled.evaluate(lambda tag: spec_id in members.get(tag, ()))
        }

    def is_selection(self, tag: str) -> bool:
        """Return ``True`` if *tag* names an existing selection."""
        cur = self.connection.execute("SELECT 1 FROM selections WHERE tag = ? LIMIT 1", (tag,))
        return cur.fetchone() is not None

    def delete_selection(self, tag: str) -> bool:
        """Delete the selection *tag* from the database.

        Returns:
            Always ``True`` (the deletion is unconditional).
        """
        with self.transaction():
            self.connection.execute("DELETE FROM selections WHERE tag = ?", (tag,))
        return True

    def reindex(self) -> "CatchUp":
        """Drop the index and fold the whole journal into it again."""
        from .journal_index import JournalIndex

        return JournalIndex(self.path, self.journal_dir).reindex()

    def get_updownstream_ids(self, seeds: list[str] | None = None) -> tuple[set[str], set[str]]:
        """Return both the upstream prerequisites and downstream dependants of *seeds*.

        Args:
            seeds: Seed spec IDs.

        Returns:
            A ``(upstream, downstream)`` tuple of spec ID sets.  ``upstream``
            contains all prerequisites of the full reachable set (seeds +
            downstream); ``downstream`` contains all transitive dependants.
        """
        if seeds is None:
            return set(), set()
        downstream = self.get_downstream_ids(seeds)
        upstream = self.get_upstream_ids(downstream.union(seeds))
        return upstream, downstream

    def get_downstream_ids(self, seeds: Collection[str]) -> set[str]:
        """Return all transitive dependants of *seeds* (specs that depend on them).

        Uses a recursive CTE to traverse ``spec_deps`` in the forward direction.
        """
        if not seeds:
            return set()
        with self._temp_ids(seeds):
            sql = """
                WITH RECURSIVE
                downstream(id) AS (
                  SELECT spec_id
                  FROM spec_deps
                  WHERE dep_id IN (SELECT id FROM _ids)
                  UNION
                  SELECT d.spec_id
                  FROM spec_deps d
                  JOIN downstream dn ON d.dep_id = dn.id
                )
                SELECT DISTINCT id FROM downstream
            """
            rows = self.connection.execute(sql).fetchall()
        return {r[0] for r in rows}

    def get_upstream_ids(self, seeds: Collection[str]) -> set[str]:
        """Return all transitive prerequisites of *seeds* (specs they depend on).

        Uses a recursive CTE to traverse ``spec_deps`` in the reverse direction.
        """
        if not seeds:
            return set()
        with self._temp_ids(seeds):
            sql = """
                WITH RECURSIVE
                upstream(id) AS (
                  SELECT dep_id
                  FROM spec_deps
                  WHERE spec_id IN (SELECT id FROM _ids)
                  UNION
                  SELECT d.dep_id
                  FROM spec_deps d
                  JOIN upstream u ON d.spec_id = u.id
                )
                SELECT DISTINCT id FROM upstream
            """
            rows = self.connection.execute(sql).fetchall()
        return {r[0] for r in rows}

    def get_dependency_graph(self) -> dict[str, list[str]]:
        """
        Return the entire dependency graph, including disconnected nodes.
        Every spec appears, standalone nodes have dep_id=None (empty list).
        """
        graph: dict[str, list[str]] = collections.defaultdict(list)
        rows = self.connection.execute("SELECT spec_id FROM specs").fetchall()
        for (spec_id,) in rows:
            graph[spec_id] = []
        rows = self.connection.execute("SELECT spec_id, dep_id FROM spec_deps").fetchall()
        for spec_id, dep_id in rows:
            graph[spec_id].append(dep_id)
        return graph

    def get_partial_specs(self, *, tag: str | None = None) -> list["PartialSpec"]:
        """Return lightweight :class:`PartialSpec` summaries for all (or tagged) specs.

        Joins ``specs``, ``specs_meta``, and the latest ``results`` row for each
        spec into a single query.  Used by rerun strategies to decide which specs
        to re-execute without deserialising full ``JobSpec`` blobs.

        Args:
            tag: If given, restrict to specs that belong to this selection.
        """

        params: list[str] = []
        join = ""
        if tag is not None:
            join = "JOIN selections ss ON ss.spec_id = sm.spec_id AND ss.tag = ?"
            params = [tag]
        self.catch_up()
        sql = f"""
        WITH latest_results AS (
          SELECT spec_id, timekeeper, status_category, status_outcome, status_reason,
            status_code
          FROM job_latest_results
        )
        SELECT
          sm.spec_id,
          sm.source,
          sm.view,
          lr.timekeeper,
          lr.status_category,
          lr.status_outcome,
          lr.status_reason,
          lr.status_code,
          sm.assets
        FROM specs_meta sm
        LEFT JOIN latest_results lr
          ON lr.spec_id = sm.spec_id
        {join}
        """  # nosec B608
        rows = self.connection.execute(sql, params).fetchall()
        candidates: list[PartialSpec] = []
        for row in rows:
            start: float = self._timekeeper_started_at(row[3])
            c = PartialSpec(
                id=row[0],
                file=Path(row[1]),
                view=row[2],
                started_at=start,
                result_category=row[4],
                result_outcome=row[5],
                resources=_asset_sources(row[8]),
            )
            candidates.append(c)
        return candidates

    def select_from_view(self, prefixes: list[str]) -> list[str]:
        """
        Return spec IDs whose view matches ANY of the provided glob patterns.

        `view` is stored as a TestResults-relative path, e.g.:
          foo/bar/test_case.py

        """
        if not prefixes:
            return []
        escaped_prefixes = []
        clauses = []
        for prefix in prefixes:
            if prefix.endswith("%"):
                # Only the trailing % is a wildcard; % and _ inside the prefix are literal.
                escaped_prefixes.append(_escape_like(prefix[:-1]) + "%")
                clauses.append("view LIKE ? ESCAPE '\\'")
            else:
                escaped_prefixes.append(prefix)
                clauses.append("view = ?")
        sql = f"""
            SELECT DISTINCT spec_id
            FROM specs_meta
            WHERE {" OR ".join(clauses)}
        """  # nosec B608
        rows = self.connection.execute(sql, escaped_prefixes).fetchall()
        return [row[0] for row in rows]

    def _timekeeper_started_at(self, text: str | None) -> float:
        """Extract the earliest meaningful timestamp from a serialised :class:`Timekeeper`.

        Returns the first positive value among ``_started``, ``_submitted``, and
        ``_finished``, or ``-1.0`` if the text is absent or unparsable.
        """
        if not text:
            return -1.0
        try:
            tk = json.loads(text)
        except Exception:
            return -1.0
        for name in ("_started", "_submitted", "_finished"):
            value = getattr(tk, name, -1.0)
            try:
                value = float(value)
            except Exception:
                value = -1.0
            if value > 0:
                return value
        return -1.0


@dataclasses.dataclass
class PartialSpec:
    """Lightweight summary of a spec plus its latest result, used by rerun strategies.

    Attributes:
        id: Full 64-char spec ID.
        file: Absolute path to the test source file.
        view: View-relative path string (e.g. ``'foo/bar/test_case.py'``).
        result_category: String ``Category`` name of the latest result, or
            ``None`` if the spec has never run.
        result_outcome: String ``Outcome`` name of the latest result, or
            ``None`` if the spec has never run.
        started_at: Unix timestamp of the latest execution start (or submission
            / finish if start was not recorded), or ``-1.0`` if never run.
        resources: Source paths of the spec's copied/linked assets (test
            resource files and directories).
    """

    id: str
    file: Path
    view: str
    result_category: str
    result_outcome: str
    started_at: float
    resources: list[Path] = dataclasses.field(default_factory=list)


def _spec_meta_row(spec: JobSpec, digest: str) -> tuple[Any, ...]:
    """*spec*'s row of ``specs_meta``, in the order of :data:`SPECS_META_COLUMNS`."""
    return (
        spec.id,
        digest,
        spec.file_root.as_posix(),
        spec.file_path.as_posix(),
        spec.exec_dir.as_posix(),
        json.dumps_min(spec.options) if spec.options else None,
        spec.stdout,
        json.dumps_min(spec.assets) if spec.assets else None,
        spec.file.as_posix(),
        (spec.exec_dir / spec.file.name).as_posix(),
    )


def _asset_sources(assets_json: str | None) -> list[Path]:
    """Return the ``src`` paths from a spec's serialized ``assets`` array."""
    if not assets_json:
        return []
    try:
        assets = json.loads(assets_json)
    except ValueError:
        return []
    sources: list[Path] = []
    for asset in assets:
        src = asset.get("src") if isinstance(asset, dict) else getattr(asset, "src", None)
        if src:
            sources.append(Path(src))
    return sources


def prefix_upper_bound(prefix: str) -> str:
    """The least string above every string that starts with *prefix* (not empty), for
    ``WHERE id >= prefix AND id < bound``."""
    return prefix[:-1] + chr(ord(prefix[-1]) + 1)


def is_operation_error(e: BaseException) -> bool:
    """Return ``True`` if *e* is a :class:`sqlite3.OperationalError`."""
    return isinstance(e, sqlite3.OperationalError)


class NotASelection(Exception):
    """Raised when a tag name is not found in the ``selections`` table."""

    def __init__(self, tag):
        super().__init__(f"No selection for tag {tag!r} found")


# Connection configuration


#: Schema version stored in ``PRAGMA user_version``; a database at this version skips schema
#: setup on open.  No database is migrated: a change to a table, index, view or trigger
#: bumps this and the major version of ``util.layout``, whose check refuses the older
#: workspace.
SCHEMA_VERSION = 4

#: The columns of ``specs_meta``: what is read of a stored spec without loading its blob.
#: ``digest`` is that of the blob in ``specs``; ``options`` and ``assets`` are JSON.
SPECS_META_COLUMNS = (
    "spec_id",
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

SPECS_META_DDL = """CREATE TABLE IF NOT EXISTS specs_meta (
  spec_id TEXT PRIMARY KEY,
  digest TEXT NOT NULL,
  file_root TEXT NOT NULL,
  file_path TEXT NOT NULL,
  exec_dir TEXT NOT NULL,
  options TEXT,
  stdout TEXT,
  assets TEXT,
  source TEXT NOT NULL,
  view TEXT NOT NULL
)"""

SELECTIONS_DDL = """CREATE TABLE IF NOT EXISTS selections (
  tag TEXT,
  spec_id TEXT,
  PRIMARY KEY (tag, spec_id),
  FOREIGN KEY (spec_id) REFERENCES specs(spec_id) ON DELETE CASCADE
)"""

#: The columns of the ``results`` view.
RESULTS_COLUMNS = (
    "spec_id",
    "spec_name",
    "spec_fullname",
    "file_root",
    "file_path",
    "session",
    "workspace",
    "job_state",
    "status_category",
    "status_outcome",
    "status_reason",
    "status_code",
    "timekeeper",
    "measurements",
    "records",
)

#: ``results``, for SQL across jobs and sessions: one row per run in each session.
RESULTS_VIEW_DDL = (
    f"CREATE VIEW IF NOT EXISTS results AS SELECT {', '.join(RESULTS_COLUMNS)} "  # nosec B608
    "FROM job_results WHERE meta IS NOT 1"
)

#: The leading ``results`` columns that ``get_results(summary=True)`` reads.
_SUMMARY_RESULT_COLUMNS = RESULTS_COLUMNS[: RESULTS_COLUMNS.index("measurements")]

#: One row per record of each result (``Job.add_record``), for SQL across jobs and
#: sessions.  ``record`` is JSON: ``json_extract(record, '$.version')``.
RECORDS_VIEW_DDL = """CREATE VIEW IF NOT EXISTS records AS
  SELECT r.spec_id, r.spec_name, r.session, x.rid AS id, x.author, x.date, x.kind,
    json_extract(x.body, '$') AS record
  FROM job_results AS r JOIN job_records AS x
    ON x.spec_id = r.spec_id AND x.session = r.session AND x.attempt = r.attempt
  ORDER BY r.spec_id, r.session, x.t, x.rid"""


class DatabaseVersionError(RuntimeError):
    """Raised when a workspace database was written by a newer, incompatible canary."""


def _writable(path: Path) -> bool:
    """Whether this process may write the database at *path*: SQLite also creates files
    beside it (its rollback journal, or WAL files)."""
    return os.access(path.parent, os.W_OK) and (not path.exists() or os.access(path, os.W_OK))


def _copy_in_memory(path: Path) -> sqlite3.Connection:
    """A connection to a copy in memory of the database at *path* (empty if it is absent)."""
    conn = sqlite3.connect(":memory:", isolation_level=None)
    if not path.exists():
        return conn
    try:
        _backup(path, "mode=ro", conn)
    except sqlite3.OperationalError:
        with open(path, "rb") as fh:
            wal = fh.read(20)[18:20] == b"\x02\x02"  # the header's read and write versions
        if not wal:
            raise
        # A database in WAL mode opens read-only only where its -shm file can be written.
        # Read the main file as it stands: its watermarks are of the same image, so
        # catch-up folds from the journal what that image lacks.
        _backup(path, "immutable=1", conn)
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _backup(path: Path, query: str, into: sqlite3.Connection) -> None:
    source = sqlite3.connect(f"{path.as_uri()}?{query}", uri=True, timeout=30.0)
    try:
        source.backup(into)
    finally:
        source.close()


def _get_user_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


#: Filesystem types on which SQLite's WAL mode is unsafe (no shared-memory
#: coherence across clients).  On these we fall back to a rollback journal.
_NETWORK_FS_TYPES = frozenset(
    ("nfs", "nfs4", "lustre", "gpfs", "cifs", "smbfs", "smb3", "fuse.sshfs", "beegfs", "panfs")
)


def _filesystem_type(path: Path) -> str | None:
    """Best-effort lookup of the filesystem type containing *path* (Linux only)."""
    try:
        target = os.path.realpath(path)
        best: tuple[int, str] | None = None
        with open("/proc/mounts") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 3:
                    continue
                mnt = parts[1].replace("\\040", " ")
                if target == mnt or target.startswith(mnt.rstrip("/") + "/"):
                    if best is None or len(mnt) > best[0]:
                        best = (len(mnt), parts[2])
        return best[1] if best else None
    except OSError:
        return None


def _journal_mode_for(path: Path) -> str:
    """Pick a crash-safe journal mode for the database at *path*.

    ``CANARY_DB_JOURNAL_MODE`` overrides the choice (e.g. ``WAL``, ``DELETE``,
    ``TRUNCATE``).  Otherwise WAL is used on local filesystems and a
    ``DELETE`` rollback journal on network/parallel filesystems, where WAL's
    shared-memory index is not supported.  ``MEMORY`` and ``OFF`` are never
    chosen automatically because a crash mid-transaction can corrupt the file.
    """
    if mode := os.getenv("CANARY_DB_JOURNAL_MODE"):
        return mode.upper()
    fstype = _filesystem_type(path.parent if path.parent.exists() else Path.cwd())
    if fstype is not None and fstype.lower() in _NETWORK_FS_TYPES:
        return "DELETE"
    return "WAL"


def _configure_connection(conn: sqlite3.Connection) -> None:
    """Apply durability/integrity pragmas to a freshly opened connection.

    The previous configuration (``journal_mode=MEMORY`` + ``synchronous=OFF``)
    could corrupt the database if canary was killed while a write transaction
    was in progress -- a routine event under batch schedulers and CI.  We now
    use a durable journal (WAL locally, DELETE on network filesystems) with
    ``synchronous=NORMAL`` (WAL) / ``FULL`` (rollback journal).
    """
    path = Path(conn.execute("PRAGMA database_list").fetchone()[2] or ".")
    requested = _journal_mode_for(path)
    try:
        mode = str(conn.execute(f"PRAGMA journal_mode={requested};").fetchone()[0]).upper()
    except sqlite3.OperationalError as e:
        # Switching modes needs an exclusive lock; if another process holds the
        # database open, keep whatever (persistent) mode is already in effect.
        logger.debug("Could not set journal_mode=%s: %s", requested, e)
        mode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).upper()
    if mode == "WAL":
        conn.execute("PRAGMA synchronous=NORMAL;")
    else:
        if mode in ("MEMORY", "OFF"):
            # Never accept a non-durable journal (e.g. a stale override).
            mode = str(conn.execute("PRAGMA journal_mode=DELETE;").fetchone()[0]).upper()
        conn.execute("PRAGMA synchronous=FULL;")
    conn.execute("PRAGMA foreign_keys=ON;")
