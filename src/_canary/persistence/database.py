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
import os
import shutil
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
from ..util import logging

if TYPE_CHECKING:
    from ..core.job import Job


logger = logging.get_logger(__name__)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class WorkspaceDatabase:
    """SQLite wrapper for the canary workspace database.

    Manages schema creation, spec/result/selection CRUD, dependency graph
    queries, and backward-compatibility migrations.

    The database file lives at ``<workspace_root>/workspace.sqlite3``.  Use
    :meth:`create` to initialise a new database or :meth:`load` to attach to
    an existing one.

    Attributes:
        root: Root directory of the workspace.
        path: Absolute path to the SQLite database file.
    """

    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = root / "workspace.sqlite3"
        self.journal_dir = self.root / "journal"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection: sqlite3.Connection | None = None
        self._ready: bool = False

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
        """Open the SQLite connection and create or migrate the schema.

        This method is idempotent — calling it multiple times has no effect if
        the connection is already open.  The schema is created with
        ``CREATE TABLE IF NOT EXISTS`` guards so it is safe to call on an
        existing database.  Schema creation and any legacy migrations run in a
        single ``BEGIN IMMEDIATE`` transaction and the schema version is
        recorded in ``PRAGMA user_version``.

        Raises:
            DatabaseVersionError: If the database was written by a newer canary
                with a schema version this release does not understand.
        """
        if self._connection is not None and self._ready:
            return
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
        if version == SCHEMA_VERSION and not _has_object(conn, "index", "ix_results_id"):
            # Already current: skip the setup transaction, whose write lock would make every
            # reader wait on a running session and whose migration probes scan ``results``.
            self._ready = True
            return
        with self.transaction(immediate=True):
            sql = "CREATE TABLE IF NOT EXISTS specs (spec_id TEXT PRIMARY KEY, data TEXT NOT NULL)"
            conn.execute(sql)

            sql = """CREATE TABLE IF NOT EXISTS specs_meta (
              spec_id TEXT PRIMARY KEY,
              source TEXT NOT NULL,
              view TEXT NOT NULL
            )"""
            conn.execute(sql)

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

            conn.execute(SELECTIONS_DDL.format(name="selections"))

            sql = """CREATE TABLE IF NOT EXISTS selection_meta (
              tag TEXT PRIMARY KEY,
              data TEXT
            )"""
            conn.execute(sql)
            # Must precede the trigger DDL below: the rebuild drops the triggers on selections.
            _migrate_selections_self_fk(conn)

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
            if _has_object(conn, "table", "results"):
                # A ``results`` table of an earlier canary: bring it to the current layout,
                # journal the runs it holds of sessions with no journal, and replace it with
                # the view.  One transaction: after a crash the table is still there, and the next
                # connect journals the sessions this one did not move into the journal.
                _migrate_results_table(conn)
                _migrate_status_category_skip_to_notrun(conn)
                _migrate_status_category_cancel_to_aborted(conn)
                _migrate_results_add_records(conn)
                self._journal_results()
                conn.execute("DROP VIEW IF EXISTS records")
                conn.execute("DROP TABLE results")
            for name, ddl in (("results", RESULTS_VIEW_DDL), ("records", RECORDS_VIEW_DDL)):
                _create_view(conn, name, ddl)
            if _get_user_version(conn) != SCHEMA_VERSION:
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
        tables catch-up creates or rebuilds.
        """
        from .journal_index import JournalIndex

        if self._connection is not None and self._connection.in_transaction:
            return
        try:
            JournalIndex(self.path, self.journal_dir, timeout=2.0).catch_up()
        except sqlite3.OperationalError as e:
            # Locked by another catch-up or a running session's write: read the index as
            # it is rather than wait.
            logger.debug("Journal not indexed: %s", e)
        except Exception:
            logger.warning("Failed to index the journal", exc_info=True)

    def _journal_results(self) -> None:
        """Journal the runs the legacy ``results`` table holds of sessions that have no
        journal: those a canary that kept none ran.  A session with a journal is left alone:
        its runs are journaled already, or it is running and will be.

        The runs are written under ``.migrating`` and each session's file moved into the
        journal only once all are written, so a migration that fails or is killed leaves no
        session half journaled, which the next one would take for journaled.
        """
        from ..core import jobrecords
        from ..util import journal

        conn = self.connection
        cols = ", ".join(f"r.{c}" for c in RESULTS_COLUMNS)
        journaled = {
            session
            for state in (journal.INFLIGHT, journal.COMPLETED)
            for session in journal.sessions(self.journal_dir, state)
        }
        rows, invalid = [], 0
        for row in conn.execute(f"SELECT {cols} FROM results AS r"):  # nosec B608
            if not journal.valid_session(row[5]):
                invalid += 1
            elif row[5] not in journaled:
                rows.append(row)
        if invalid:
            logger.warning("Dropping %d result(s) whose session cannot name a directory", invalid)
        staging = self.journal_dir / ".migrating"
        shutil.rmtree(staging, ignore_errors=True)  # left by a migration that did not finish
        with journal.JournalWriter(staging) as out:
            for row in rows:
                result = self._reconstruct_results(row)
                session = result["session"]
                # A legacy row's timekeeper and measurements may be plain objects.
                tk = (
                    vars(result["timekeeper"])
                    if not isinstance(result["timekeeper"], dict)
                    else result["timekeeper"]
                )
                measurements = getattr(result["measurements"], "data", result["measurements"])
                attempt = jobjournal.attempt_of(float(tk.get("_submitted", -1.0)))
                spec_id, status = result["id"], result["status"]
                created = jobrecords.job_created(
                    spec_id,
                    session,
                    attempt,
                    def_sha="",
                    exec_path=result["workspace"],
                    name=result["spec_name"],
                    fullname=result["spec_fullname"],
                    file_root=result["file_root"],
                    file_path=result["file_path"],
                )
                out.append(created)
                times = {
                    name: jobjournal.time_or_none(float(tk.get(f"_{name}", -1.0)))
                    for name in jobjournal.TIMES
                }
                state = jobrecords.job_state(
                    spec_id,
                    session,
                    attempt,
                    authority=jobrecords.MIGRATED,
                    phase=result["state"].phase.value,
                    category=status.category.value,
                    status=status.outcome.name,
                    reason=status.reason or None,
                    exit_code=status.code,
                    **times,
                )
                out.append(state)
                for name, value in measurements.items():
                    if name == "__type__":
                        continue
                    value = jobjournal.plain(value)
                    out.append(jobrecords.job_measurement(spec_id, session, attempt, name, value))
                for record in result["records"]:
                    out.append(jobrecords.job_record(spec_id, session, attempt, record))
        if journal.sessions(staging, journal.INFLIGHT):
            raise OSError(f"failed to close the journal files in {staging}")
        for session in journal.sessions(staging, journal.COMPLETED):
            completed = self.journal_dir / journal.COMPLETED / session
            completed.mkdir(parents=True, exist_ok=True)
            for path in journal.files(staging, journal.COMPLETED, session):
                os.replace(path, completed / path.name)
        shutil.rmtree(staging, ignore_errors=True)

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
        """Upsert *specs* into the database, replacing any previous blobs.

        Also updates ``specs_meta`` (source file path and view path) and
        rebuilds the ``spec_deps`` edges for the given specs.

        Args:
            specs: The specs to store.
        """

        def process_one_spec(spec: JobSpec) -> tuple[str, str, str, str, list[str]]:
            blob = json.dumps_min(spec)
            view = spec.exec_dir / spec.file.name
            source = spec.file
            dep_ids = [dep.spec.id for dep in spec.dependencies]
            return spec.id, blob, source.as_posix(), view.as_posix(), dep_ids

        # Not a thread pool: serialisation holds the GIL, so threads only add overhead (3x).
        data = [process_one_spec(spec) for spec in specs]

        with self._temp_ids([row[0] for row in data]):
            # 2. Bulk insert/update specs
            self.connection.executemany(
                """
                INSERT INTO specs (spec_id, data)
                VALUES (?, ?)
                ON CONFLICT(spec_id) DO UPDATE SET data=excluded.data
                """,
                ((row[0], row[1]) for row in data),
            )

            self.connection.execute("DROP TABLE IF EXISTS temp._meta")
            self.connection.execute("CREATE TEMP TABLE _meta(spec_id TEXT, source TEXT, view TEXT)")

            self.connection.executemany(
                """
                INSERT INTO _meta(spec_id, source, view)
                VALUES (?, ?, ?)
                """,
                ((row[0], row[2], row[3]) for row in data),
            )

            self.connection.execute(
                """
                INSERT OR REPLACE INTO specs_meta(spec_id, source, view)
                SELECT spec_id, source, view
                FROM _meta
                """
            )
            self.connection.execute("DROP TABLE _meta")

            # 3. Bulk delete old dependencies for these specs
            self.connection.execute("DELETE FROM spec_deps WHERE spec_id IN (SELECT id FROM _ids)")

            # 4. Bulk insert new dependencies using generator (minimal memory)
            if graph := [(row[0], dep_id) for row in data for dep_id in row[-1]]:
                self.connection.executemany(
                    "INSERT INTO spec_deps(spec_id, dep_id) VALUES (?, ?)", graph
                )

    def resolve_spec_id(self, id: str) -> str | None:
        """Expand a short spec ID prefix to its full 64-character ID.

        Args:
            id: A hex prefix (any length up to 64 chars).  A leading ``@``
                sigil is stripped before lookup.

        Returns:
            The full spec ID if exactly one spec matches, or ``None`` if no
            match is found.

        Raises:
            ValueError: If the prefix is ambiguous (matches more than one spec).
        """
        if id.startswith(jobspec.select_sygil):
            id = id[1:]
        try:
            hi = increment_hex_prefix(id)
        except ValueError:
            return None
        if hi is None:
            return None
        sql = "SELECT spec_id FROM specs WHERE spec_id >= ? AND spec_id < ? LIMIT 2"
        rows = self.connection.execute(sql, (id, hi)).fetchall()
        if len(rows) == 0:
            return None
        elif len(rows) > 1:
            raise ValueError(f"Ambiguous spec ID {id!r}")
        return rows[0][0]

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
            hi = increment_hex_prefix(id)
            assert hi is not None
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
                "SELECT * FROM specs where spec_id IN (SELECT id FROM _ids)"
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
        sql = "SELECT DISTINCT json_extract(data, '$.file_root') FROM specs"
        return sorted(row[0] for row in self.connection.execute(sql).fetchall() if row[0])

    def spec_files(self, ids: "Collection[str]") -> dict[str, tuple[Path, Path]]:
        """``(file_root, file_path)`` of the stored specs among *ids*, without loading them."""
        with self._temp_ids(ids) as conn:
            rows = conn.execute(
                "SELECT spec_id, json_extract(data, '$.file_root'), json_extract(data, '$.file_path') "
                "FROM specs WHERE spec_id IN (SELECT id FROM _ids)"
            ).fetchall()
        return {id: (Path(root), Path(path)) for id, root, path in rows if root and path}

    def spec_exec_paths(self) -> dict[str, tuple[str, Path]]:
        """Maps each stored spec's :attr:`~_canary.core.jobspec.JobSpec.exec_dir` to its ID and source file."""
        from ..core.jobspec import options_dirname

        rows = self.connection.execute(
            "SELECT s.spec_id, json_extract(s.data, '$.exec_path'), "
            "json_extract(s.data, '$.options'), m.source "
            "FROM specs s JOIN specs_meta m ON m.spec_id = s.spec_id"
        ).fetchall()
        paths: dict[str, tuple[str, Path]] = {}
        for id, exec_path, options, source in rows:
            if not exec_path:
                continue
            if variant := options_dirname(json.loads(options) if options else None):
                exec_path = str(Path(variant) / exec_path)
            paths[exec_path] = (id, Path(source))
        return paths

    def spec_options(self, spec_ids: list[str] | None = None) -> dict[str, list[str]]:
        """The ``-o`` options of each stored spec that has any, by ID (of *spec_ids*, or all)."""
        if spec_ids is None:
            rows = self.connection.execute(
                "SELECT spec_id, json_extract(data, '$.options') FROM specs "
                "WHERE json_extract(data, '$.options') IS NOT NULL"
            ).fetchall()
        else:
            with self._temp_ids(spec_ids):
                rows = self.connection.execute(
                    "SELECT spec_id, json_extract(data, '$.options') FROM specs "
                    "WHERE json_extract(data, '$.options') IS NOT NULL "
                    "AND spec_id IN (SELECT id FROM _ids)"
                ).fetchall()
        return {id: json.loads(options) for id, options in rows if options}

    def spec_stdout(self, spec_id: str) -> str | None:
        """The name of the file spec *spec_id* writes its output to, without loading it."""
        row = self.connection.execute(
            "SELECT json_extract(data, '$.stdout') FROM specs WHERE spec_id = ?", (spec_id,)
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

        Handles both the current compact format (``dep.spec`` is a plain
        ``{"id": "..."}`` stub written by the new serializer) and the legacy
        format (``dep.spec`` is a full deserialized ``JobSpec`` object written
        by older canary versions).  The stub format is preferred — it eliminates
        redundant full-spec blobs embedded inside parent spec blobs.
        """
        spec: JobSpec
        specs: dict[str, JobSpec] = {}
        imap: dict[str, dict[str, int]] = {}
        for row in rows:
            spec = json.loads(row[-1])
            specs[spec.id] = spec
            # dep.spec may be either a full JobSpec object (legacy blobs written
            # by canary < this change) or a plain dict {"id": "..."} (current
            # compact format).  Extract the ID from either form.
            imap[spec.id] = {
                (dep.spec.id if isinstance(dep.spec, JobSpec) else dep.spec["id"]): i
                for i, dep in enumerate(spec.dependencies)
            }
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
    ) -> dict[str, dict[str, Any]]:
        """Return the latest result record for each spec as a plain dict.

        Args:
            ids: Restrict results to these spec IDs.  ``None`` returns all specs.
            include_upstreams: Also include upstream prerequisite specs.
            summary: Leave out ``measurements`` and ``records``, the bulk of each row
                (most of the cost for large workspaces).

        Returns:
            Mapping of spec_id → result dict (see :meth:`_reconstruct_results`
            for the dict schema).
        """
        rows: list[tuple[str, ...]]
        cols = ", ".join(_SUMMARY_RESULT_COLUMNS if summary else RESULTS_COLUMNS)
        sql = f"SELECT {cols} FROM job_latest_results"  # nosec B608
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
        """Return all historical result records for *id* in ascending session order.

        Args:
            id: Full or prefix spec ID.

        Returns:
            List of result dicts (see :meth:`_reconstruct_results`), oldest first.
        """
        self.catch_up()
        rows = self.connection.execute(
            f"SELECT {', '.join(RESULTS_COLUMNS)} FROM job_results "  # nosec B608
            "WHERE spec_id LIKE ? ESCAPE '\\' ORDER BY session ASC",
            (_escape_like(id) + "%",),
        ).fetchall()
        data: list[dict] = []
        for row in rows:
            d = self._reconstruct_results(row)
            data.append(d)
        return data

    def get_results_for_session(self, session: str) -> list[dict[str, Any]]:
        """Return all result records for *session*, ordered by spec name.

        A job that ran others (``runs``) is listed as their runs, and also as itself if some
        of them have no run.

        Args:
            session: The session identifier.

        Returns:
            List of result dicts (see :meth:`_reconstruct_results` for the dict
            schema), ordered by ``spec_name``.
        """
        launched = self.get_launched_results(session)  # catches up
        rows = self.connection.execute(
            f"SELECT {', '.join(RESULTS_COLUMNS)}, runs FROM job_results "  # nosec B608
            "WHERE session = ? AND parent_session IS NOT ?",
            (session, session),
        ).fetchall()
        started = collections.Counter(result["parent"]["job"] for result in launched)
        results = [
            self._reconstruct_results(row[:-1])
            for row in rows
            if row[-1] is None or started[row[0]] < len(json.loads(row[-1]))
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
            "WHERE parent_session = ? AND runs IS NULL"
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

    def get_outcome_counts_for_session(self, session: str) -> dict[str, int]:
        """Return ``{status_outcome: count}`` for all results in *session*, counted as
        :meth:`get_results_for_session` lists them.

        The keys are the raw ``status_outcome`` values as stored in the
        ``results`` table; callers are responsible for mapping them to
        human-readable outcome names.
        """
        self.catch_up()
        rows = self.connection.execute(
            """WITH own AS (
                 SELECT l.spec_id, l.status, r.runs FROM job_latest AS l LEFT JOIN job_runs AS r
                   ON r.spec_id = l.spec_id AND r.session = l.session AND r.attempt = l.attempt
                 WHERE l.session = ? AND r.parent_session IS NOT l.session),
               launched AS (
                 SELECT l.spec_id, l.session, l.attempt, l.status, r.parent_job
                 FROM job_runs AS r JOIN job_latest AS l
                   ON l.spec_id = r.spec_id AND l.session = r.session AND l.attempt = r.attempt
                 WHERE r.parent_session = ? AND r.runs IS NULL),
               latest AS (
                 SELECT * FROM launched AS a WHERE NOT EXISTS (
                   SELECT 1 FROM launched AS b WHERE b.spec_id = a.spec_id
                     AND (b.attempt > a.attempt OR b.attempt = a.attempt AND b.session > a.session)))
               SELECT status, COUNT(*) FROM (
                 SELECT status FROM own WHERE runs IS NULL
                 UNION ALL
                 SELECT status FROM latest
                 UNION ALL
                 SELECT o.status FROM own AS o WHERE o.runs IS NOT NULL AND json_array_length(o.runs)
                   > (SELECT COUNT(*) FROM latest WHERE parent_job = o.spec_id))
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

        Replaces any existing selection with the same name.  The reserved tag
        ``':all:'`` is rejected with ``ValueError``.

        Args:
            tag: Selection name.
            specs: Specs to include in the selection.
            **meta: Additional metadata key/value pairs stored in
                ``selection_meta``.
        """
        if tag == ":all:":
            raise ValueError("Tag name :all: is reserved")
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

    def get_selection_metadata(self, tag: str) -> dict[str, Any]:
        """Return the metadata dict for selection *tag*.

        Raises:
            NotASelection: If *tag* does not exist.
        """
        if not self.is_selection(tag):
            raise NotASelection(f"{tag} is not a selection")
        text = self.connection.execute(
            "SELECT data FROM selection_meta WHERE tag = ? LIMIT 1", (tag,)
        ).fetchone()
        meta = json.loads(text[0])
        meta["tag"] = tag
        return meta

    @property
    def tags(self) -> list[str]:
        """List of all selection tag names, sorted alphabetically."""
        rows = self.connection.execute(
            "SELECT DISTINCT tag FROM selections ORDER BY tag"
        ).fetchall()
        return [row[0] for row in rows]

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

    def delete_session(self, session: str) -> int:
        """Remove *session*'s journal and its runs from the index; return how many runs.

        A job's latest result is its newest remaining run, so the jobs *session* ran fall
        back to their previous results.
        """
        from .journal_index import JournalIndex

        self.catch_up()
        return JournalIndex(self.path, self.journal_dir).remove_session(session)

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
                The special value ``':all:'`` is normalised to ``None``.
        """
        if tag == ":all:":
            tag = None

        params: list[str] = []
        join = ""
        if tag is not None:
            join = "JOIN selections ss ON ss.spec_id = s.spec_id AND ss.tag = ?"
            params = [tag]
        self.catch_up()
        sql = f"""
        WITH latest_results AS (
          SELECT spec_id, timekeeper, status_category, status_outcome, status_reason,
            status_code
          FROM job_latest_results
        )
        SELECT
          s.spec_id,
          sm.source,
          sm.view,
          lr.timekeeper,
          lr.status_category,
          lr.status_outcome,
          lr.status_reason,
          lr.status_code,
          json_extract(s.data, '$.assets')
        FROM specs s
        JOIN specs_meta sm
          ON sm.spec_id = s.spec_id
        LEFT JOIN latest_results lr
          ON lr.spec_id = s.spec_id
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


def increment_hex_prefix(prefix: str) -> str | None:
    """Return the next hex string after *prefix* for range queries.

    Used to build ``WHERE spec_id >= prefix AND spec_id < upper`` range
    queries that efficiently expand short prefixes to full IDs.

    Args:
        prefix: A non-empty hex string.

    Returns:
        A hex string of the same length that is numerically one greater than
        *prefix*, or ``None`` if *prefix* is already the maximum value for
        its length (all ``f``\\s).

    Raises:
        ValueError: If *prefix* contains non-hex characters.
    """
    try:
        value = int(prefix, 16)
    except ValueError:
        raise ValueError(f"Invalid hex prefix: {prefix!r}") from None
    max_value = (1 << (4 * len(prefix))) - 1
    if value == max_value:
        logger.warning("No valid upper bound - prefix overflow")
        return None
    return f"{value + 1:0{len(prefix)}x}"


def is_operation_error(e: BaseException) -> bool:
    """Return ``True`` if *e* is a :class:`sqlite3.OperationalError`."""
    return isinstance(e, sqlite3.OperationalError)


class NotASelection(Exception):
    """Raised when a tag name is not found in the ``selections`` table."""

    def __init__(self, tag):
        super().__init__(f"No selection for tag {tag!r} found")


# Connection configuration


#: Schema version stored in ``PRAGMA user_version``.  Bump this and add a step to
#: :func:`_migrate_results_table` (or a new migration) whenever the on-disk
#: layout changes, including any new table, index, view or trigger: a database
#: already at this version skips schema setup on open.  Version 0 means
#: "unversioned" (any database written before versioning was introduced); such
#: databases are migrated in place on open.
SCHEMA_VERSION = 3

SELECTIONS_DDL = """CREATE TABLE IF NOT EXISTS {name} (
  tag TEXT,
  spec_id TEXT,
  PRIMARY KEY (tag, spec_id),
  FOREIGN KEY (spec_id) REFERENCES specs(spec_id) ON DELETE CASCADE
)"""

#: Current column layout of the ``results`` table.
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

#: The view of ``results`` an earlier canary kept as a table, for SQL across jobs and
#: sessions: one row per run in each session.
RESULTS_VIEW_DDL = (
    f"CREATE VIEW IF NOT EXISTS results AS SELECT {', '.join(RESULTS_COLUMNS)} "  # nosec B608
    "FROM job_results WHERE runs IS NULL"
)

#: The leading ``results`` columns that ``get_results(summary=True)`` reads.
_SUMMARY_RESULT_COLUMNS = RESULTS_COLUMNS[: RESULTS_COLUMNS.index("measurements")]

RESULTS_DDL = """CREATE TABLE IF NOT EXISTS {name} (
            spec_id TEXT,
            spec_name TEXT,
            spec_fullname TEXT,
            file_root TEXT,
            file_path TEXT,
            session TEXT,
            workspace TEXT,
            job_state TEXT,
            status_category TEXT,
            status_outcome TEXT,
            status_reason TEXT,
            status_code INTEGER,
            timekeeper TEXT,
            measurements TEXT,
            records TEXT NOT NULL DEFAULT '[]',
            PRIMARY KEY (spec_id, session)
            )"""


#: One row per record of each result (``Job.add_record``), for SQL across jobs and
#: sessions.  ``record`` is JSON: ``json_extract(record, '$.version')``.
RECORDS_VIEW_DDL = """CREATE VIEW IF NOT EXISTS records AS
  SELECT r.spec_id, r.spec_name, r.session, x.rid AS id, x.author, x.date, x.kind,
    json_extract(x.body, '$') AS record
  FROM job_results AS r JOIN job_records AS x
    ON x.spec_id = r.spec_id AND x.session = r.session AND x.attempt = r.attempt
  ORDER BY r.spec_id, r.session, x.t, x.rid"""


def _create_view(conn: sqlite3.Connection, name: str, ddl: str) -> None:
    """Make the view *name* with *ddl*, replacing a view of that name an earlier canary made
    differently."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'view' AND name = ?", (name,))
    if (found := row.fetchone()) and found[0] != ddl.replace(" IF NOT EXISTS", "", 1):
        conn.execute(f"DROP VIEW {name}")
    conn.execute(ddl)


class DatabaseVersionError(RuntimeError):
    """Raised when a workspace database was written by a newer, incompatible canary."""


def _get_user_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _has_object(conn: sqlite3.Connection, type: str, name: str) -> bool:
    sql = "SELECT 1 FROM sqlite_master WHERE type = ? AND name = ?"
    return conn.execute(sql, (type, name)).fetchone() is not None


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


# Backward compatibility


#: Legacy ``status_state`` values mapped to :class:`JobPhase` values.
_LEGACY_STATE_SQL = """CASE {col}
                WHEN 'COMPLETE' THEN 'DONE'
                WHEN 'NOTRUN'   THEN 'DONE'
                WHEN 'DONE'     THEN 'DONE'
                WHEN 'READY'    THEN 'PENDING'
                WHEN 'PENDING'  THEN 'PENDING'
                WHEN 'STAGING'  THEN 'STAGING'
                WHEN 'RUNNING'  THEN 'RUNNING'
                WHEN 'FINISHING' THEN 'FINISHING'
                ELSE 'PENDING'
              END"""


def _iso_to_epoch(value: Any) -> float:
    """Convert a legacy ISO-8601 (or numeric) timestamp to a Unix epoch float."""
    if value is None:
        return -1.0
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else -1.0
    text = str(value).strip()
    if not text or text.upper() == "NA":
        return -1.0
    try:
        return float(text)
    except ValueError:
        pass
    try:
        return datetime.datetime.fromisoformat(text).timestamp()
    except ValueError:
        return -1.0


def _legacy_timekeeper(submitted: Any, started: Any, finished: Any, duration: Any = None) -> str:
    """Build a serialized :class:`Timekeeper` from legacy start/finish columns."""
    from ..core.timekeeper import Timekeeper

    sub = _iso_to_epoch(submitted)
    start = _iso_to_epoch(started)
    fin = _iso_to_epoch(finished)
    if fin < 0 and start > 0 and duration not in (None, "", "NA"):
        try:
            d = float(duration)
            if d >= 0:
                fin = start + d
        except (TypeError, ValueError):
            pass
    tk = Timekeeper()
    if sub > 0:
        tk.open(at=sub)
    if start > 0:
        tk.start(at=start)
    if fin > 0:
        tk.stop(at=fin)
        tk.close(at=fin)
    return json.dumps_min(tk)


def _migrate_results_table(conn: sqlite3.Connection) -> None:
    """Rebuild a legacy ``results`` table into the current layout.

    Several historical layouts exist in the wild:

    * ``status_state``/``status_status`` + ``started_on``/``finished_on``/``duration`` (ISO text)
    * the same with an additional ``submitted_on``
    * ``status_state``/``status_status`` + ``submitted``/``started``/``finished`` (REAL)
    * ``job_state``/``status_outcome`` + ``submitted``/``started``/``finished`` (REAL)
    * current: ``job_state``/``status_outcome`` + ``timekeeper`` (JSON)

    Detection is by column set (never by row count), and the rebuild is done
    with the current DDL so the result is always readable by
    :meth:`WorkspaceDatabase._reconstruct_results`.  Must be called inside a
    transaction; a failure part-way through rolls back to the original table.
    Safe to call on an already-current database (no-op).
    """
    assert conn.in_transaction, "_migrate_results_table must run inside a transaction"
    info = conn.execute("PRAGMA table_info(results)").fetchall()
    cols = [r[1] for r in info]
    colset = set(cols)
    current = set(RESULTS_COLUMNS) - {"records"}  # added by _migrate_results_add_records
    if not cols or (colset >= current and "status_state" not in colset):
        return

    def pick(*names: str) -> str | None:
        for name in names:
            if name in colset:
                return name
        return None

    state_col = pick("job_state", "status_state")
    outcome_col = pick("status_outcome", "status_status")
    if state_col is None:
        raise sqlite3.DatabaseError(f"Unrecognized legacy results schema: {cols}")
    logger.info("DB migration: rebuilding legacy results table (%s)", ", ".join(cols))

    def col(name: str, default: str = "NULL") -> str:
        return name if name in colset else default

    state_expr = _LEGACY_STATE_SQL.format(col=state_col)
    outcome_expr = outcome_col or "'NONE'"
    has_tk = "timekeeper" in colset
    sub_col = pick("submitted", "submitted_on")
    start_col = pick("started", "started_on")
    fin_col = pick("finished", "finished_on")
    dur_col = pick("duration")

    select_cols = [
        "spec_id",
        col("spec_name", "''"),
        col("spec_fullname", "''"),
        col("file_root", "''"),
        col("file_path", "''"),
        "session",
        col("workspace", "''"),
        state_expr,
        col("status_category", "'NONE'"),
        outcome_expr,
        col("status_reason", "''"),
        col("status_code", "-1"),
        "timekeeper" if has_tk else "NULL",
        col("measurements", "'{}'"),
        "'[]'",
        sub_col or "NULL",
        start_col or "NULL",
        fin_col or "NULL",
        dur_col or "NULL",
    ]
    rows = conn.execute(f"SELECT {', '.join(select_cols)} FROM results").fetchall()  # nosec B608

    conn.execute("DROP TABLE IF EXISTS results_new")
    conn.execute(RESULTS_DDL.format(name="results_new"))
    placeholders = ", ".join("?" for _ in RESULTS_COLUMNS)
    insert = (
        f"INSERT OR REPLACE INTO results_new ({', '.join(RESULTS_COLUMNS)}) VALUES ({placeholders})"  # nosec B608
    )

    def convert(row: tuple[Any, ...]) -> tuple[Any, ...]:
        base = list(row[:15])
        if not base[12]:
            base[12] = _legacy_timekeeper(row[15], row[16], row[17], row[18])
        if not base[13]:
            base[13] = "{}"
        if base[11] is None:
            base[11] = -1
        return tuple(base)

    conn.executemany(insert, (convert(r) for r in rows))
    conn.execute("DROP TABLE results")
    conn.execute("ALTER TABLE results_new RENAME TO results")


def _migrate_results_add_records(conn: sqlite3.Connection) -> None:
    """Add the ``records`` column (schema version 2) to a version-1 ``results`` table."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(results)").fetchall()}
    if "records" not in cols:
        conn.execute("ALTER TABLE results ADD COLUMN records TEXT NOT NULL DEFAULT '[]'")


def _migrate_status_category_skip_to_notrun(conn: sqlite3.Connection) -> None:
    """One-time migration: rename the ``status_category`` value ``'SKIP'`` to ``'NOTRUN'``.

    Databases written before the ``Category.SKIP`` → ``Category.NOTRUN`` rename
    store the string ``'SKIP'`` in ``results.status_category``.  Safe to call on
    already-migrated databases (no-op when no ``'SKIP'`` rows remain).
    """
    row = conn.execute("SELECT 1 FROM results WHERE status_category = 'SKIP' LIMIT 1").fetchone()
    if row is None:
        return
    logger.info("DB migration: results.status_category 'SKIP' -> 'NOTRUN'")
    conn.execute("UPDATE results SET status_category = 'NOTRUN' WHERE status_category = 'SKIP'")


def _migrate_status_category_cancel_to_aborted(conn: sqlite3.Connection) -> None:
    """One-time migration: rename the ``status_category`` value ``'CANCEL'`` to ``'ABORTED'``.

    Safe to call on already-migrated databases (no-op when no ``'CANCEL'`` rows remain).
    """
    row = conn.execute("SELECT 1 FROM results WHERE status_category = 'CANCEL' LIMIT 1").fetchone()
    if row is None:
        return
    logger.info("DB migration: results.status_category 'CANCEL' -> 'ABORTED'")
    conn.execute("UPDATE results SET status_category = 'ABORTED' WHERE status_category = 'CANCEL'")


def _migrate_selections_self_fk(conn: sqlite3.Connection) -> None:
    """One-time migration: rebuild ``selections`` without its malformed self-referential FK.

    Databases created between 8093dda2 and 87f0d30a declare
    ``FOREIGN KEY (tag) REFERENCES selections(spec_id)``.  ``spec_id`` is not unique, so
    once foreign keys are enforced every write to ``selections`` fails with
    ``foreign key mismatch - "selections" referencing "selections"``.  Those databases also
    lack the ``spec_id -> specs`` constraint, so rows naming unknown specs are dropped.
    The old table is only read and dropped, never written, so this works with
    ``foreign_keys=ON``.  Dropping the table drops its triggers; the caller recreates them.
    Safe to call on already-migrated databases (no-op without a self-referential FK).
    """
    fks = conn.execute("PRAGMA foreign_key_list(selections)").fetchall()
    if not any(fk[2] == "selections" for fk in fks):
        return
    logger.info("DB migration: rebuilding selections without self-referential foreign key")
    conn.execute("DROP TABLE IF EXISTS selections_new")
    conn.execute(SELECTIONS_DDL.format(name="selections_new"))
    conn.execute(
        "INSERT INTO selections_new (tag, spec_id) SELECT tag, spec_id FROM selections "
        "WHERE spec_id IN (SELECT spec_id FROM specs)"
    )
    conn.execute("DROP TABLE selections")
    conn.execute("ALTER TABLE selections_new RENAME TO selections")
    conn.execute(
        "DELETE FROM selection_meta WHERE tag NOT IN (SELECT DISTINCT tag FROM selections)"
    )
