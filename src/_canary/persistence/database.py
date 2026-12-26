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

Nothing is written here but through the journal: specs and tags are journaled as ``spec``
and ``tag`` records and written through to the index, and every other process appends to
the journal and readers catch the index up before they read.  So every table is folded
from the journal, or kept from those tables by triggers, and ``canary reindex`` rebuilds
the whole database.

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
from typing import Callable
from typing import Collection
from typing import Generator
from typing import Sequence

from ..core import jobjournal
from ..core import jobrecords
from ..core import jobspec
from ..core.epic import Epic
from ..core.job import JobPhase
from ..core.job import JobState
from ..core.jobspec import JobSpec
from ..core.jobspec_graph import make_spec_graph
from ..core.meta_job import META_PATH
from ..core.meta_job import MetaJob
from ..core.status import RESULT_TAGS
from ..core.status import Status
from ..util import json_helper as json
from ..util import layout
from ..util import logging
from ..util.filesystem import file_lock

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
        self._dry_run = False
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
        """Open the SQLite connection and create the schema, or bring it up to date.

        A database an earlier canary made is rebuilt from the journal, which holds all that
        the database does (:meth:`JournalIndex.upgrade`).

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
        from .journal_index import JournalIndex
        from .journal_index import ensure_schema

        def add_views(conn: sqlite3.Connection) -> None:
            conn.execute(RESULTS_VIEW_DDL)
            conn.execute(RECORDS_VIEW_DDL)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

        if version:
            logger.info("[bold]Updating[/] the workspace's database from an earlier canary")
            index = JournalIndex(self.path, self.journal_dir, conn=conn)
            index.upgrade(conn, SCHEMA_VERSION, add_views)
        else:
            with self.transaction(immediate=True):
                ensure_schema(conn)
                add_views(conn)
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
        default = conn.execute("PRAGMA cache_size").fetchone()[0]
        conn.execute(f"PRAGMA cache_size = -{WRITE_CACHE_KIB}")
        try:
            conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            try:
                yield conn
            except BaseException:
                if conn.in_transaction:
                    conn.rollback()
                raise
            else:
                conn.commit()
        finally:
            conn.execute(f"PRAGMA cache_size = {default}")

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
        """Store *specs*, journaling those whose blob differs from the stored one.

        Collecting an unchanged suite writes nothing, which matters on network filesystems,
        where writing ~26k blobs took seconds.  Each changed spec is a ``spec`` record in the
        journal of the current operation, written through to ``specs`` and ``specs_meta``
        (whose triggers keep ``spec_deps``).

        Args:
            specs: The specs to store.
        """
        self.catch_up()
        rows: dict[str, tuple[JobSpec, str, str]] = {}
        for spec in specs:
            rows[spec.id] = _stored(spec)
        with self._temp_ids(rows) as conn:
            stored = dict(
                conn.execute(
                    "SELECT m.spec_id, m.digest FROM specs_meta m JOIN _ids i ON i.id = m.spec_id"
                ).fetchall()
            )
        changed = [row for id, row in rows.items() if stored.get(id) != row[2]]
        if changed:
            self._journal(lambda op: [_spec_record(op, *row) for row in changed])

    @contextlib.contextmanager
    def dry_run(self) -> Generator[None, None, None]:
        """Store nothing while in the context: what would be journaled (specs, tags) is
        dropped, so a ``canary run --dry-run`` collects and selects as a run would and
        leaves the workspace as it was."""
        before, self._dry_run = self._dry_run, True
        try:
            yield
        finally:
            self._dry_run = before

    def _journal(self, make: Callable[[str], list[dict[str, Any]]]) -> None:
        """Journal the records *make* gives for the current operation, or for an operation
        of their own outside one, and write them through to the index.  Raises if they
        cannot be journaled: a change only the index held would be lost by a reindex."""
        from ..util import journal
        from .journal_index import JournalIndex

        if self._dry_run:
            return

        op = jobjournal.current_operation(self.journal_dir)
        own = op is None
        if own:
            now = datetime.datetime.now().isoformat(timespec="microseconds")
            op = f"{now.replace(':', '-')}{journal.OP_SEP}store"
        records = make(op)
        out = jobjournal.writer(self.journal_dir)
        assert out is not None  # given a directory
        (span,) = jobjournal.extend(out, records)
        try:
            JournalIndex(self.path, self.journal_dir, conn=self.connection).write_through(span)
        finally:
            if own:
                jobjournal.close(op)

    def resolve_spec_id(self, id: str) -> str | None:
        """Expand an id prefix to the id of the one collected spec, or failing that the one
        job of the index (a job canary made, such as a batch), it starts.

        A leading ``/`` sigil is stripped.  An ID a job had before ``canary reindex --ids``
        (a ``spec.alias``) is looked up only when no spec or job starts with *id*: a prefix of
        a job's ID names that job, even if it also begins an old ID.  Returns ``None`` if
        nothing matches.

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
        if not rows:
            # An ID a job had before ``canary reindex --ids`` still names it.
            alias = "SELECT DISTINCT new FROM spec_aliases WHERE old >= ? AND old < ? LIMIT 2"
            rows = self.connection.execute(alias, args).fetchall()
        if len(rows) > 1:
            raise ValueError(
                f"{id}: ambiguous ID prefix; give more of it, or all with a pattern ('{id}*')"
            )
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
                raise ValueError(
                    f"{id}: ambiguous ID prefix; give more of it, or all with a pattern ('{id}*')"
                )
            ids[i] = row[0]

    def load_specs(
        self, ids: list[str] | None = None, include_upstreams: bool = False
    ) -> list[JobSpec]:
        """Load and deserialise :class:`~_canary.core.jobspec.JobSpec` objects from the database.

        Args:
            ids: Spec IDs to load.  ``None`` loads all specs, and an empty list none.  Short prefixes
                are expanded via :meth:`resolve_spec_ids`.
            include_upstreams: If ``True``, upstream prerequisite specs are
                included in the returned list even if they are not in *ids*.

        Returns:
            Specs in topological order (dependencies before dependants).
        """
        if ids is None:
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
        from .journal_index import in_removed_session

        # A job whose only runs were removed has not run.
        sql = (
            "SELECT * FROM specs WHERE spec_id NOT IN "  # nosec B608
            f"(SELECT spec_id FROM job_latest AS l WHERE NOT {in_removed_session('l')})"
        )
        if ids is None:
            rows = self.connection.execute(sql).fetchall()
        else:
            with self._temp_ids(ids):
                sql += " AND spec_id IN (SELECT id FROM _ids)"
                rows = self.connection.execute(sql).fetchall()
        specs = [json.loads(row[-1]) for row in rows]
        return [spec for spec in specs if not isinstance(spec, MetaJob)]

    def count_specs(self) -> int:
        """The number of collected specs."""
        n = self.connection.execute("SELECT COUNT(*) FROM specs").fetchone()[0]
        return n - len(self.meta_ids())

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

    def meta_ids(self) -> set[str]:
        """The IDs of the meta jobs (:class:`~_canary.core.meta_job.MetaJob`)."""
        path = str(META_PATH)
        rows = self.connection.execute(
            "SELECT spec_id FROM specs_meta WHERE file_path = ?", (path,)
        )
        return {row[0] for row in rows}

    @contextlib.contextmanager
    def meta_lock(self) -> Generator[None, None, None]:
        """The lock to hold while changing any meta job (not reentrant).  One for them all: a
        change to one is checked against the others."""
        with file_lock(self.root / layout.RUN / "meta"):
            self.catch_up()  # a process that stopped may have journaled what it did not index
            yield

    @contextlib.contextmanager
    def edit_meta_job(self, id: str) -> Generator[MetaJob, None, None]:
        """The meta job *id*, stored again when the block ends."""
        with self.meta_lock():
            job = next(iter(self.load_specs([id])), None)  # none if it was removed meanwhile
            if not isinstance(job, MetaJob):
                name = job.name if job else jobspec.short_id(id)
                raise ValueError(f"{name!r} is not a meta job")
            yield job
            self.put_specs([job])

    def _journal_tag(
        self,
        tag: str,
        specs: list[JobSpec],
        new: str,
        records: Callable[[str], list[dict[str, Any]]],
    ) -> None:
        """Journal the *records* that change *tag* and, in the same write, each meta job that
        depends on it, with *specs*, of the tag *new*, in place of the jobs it brought."""
        with self.meta_lock():
            changed = []
            for job in self.load_specs(list(self.meta_ids())):
                assert isinstance(job, MetaJob)
                held = job.brought_by(f"tag={tag}")
                if held and (tag != new or {s.id for s in held} != {s.id for s in specs}):
                    job.remove(f"tag={tag}", held)
                    job.add(f"tag={new}", specs)
                    changed.append(job)
            self._journal(
                lambda op: records(op) + [_spec_record(op, *_stored(job)) for job in changed]
            )
        for job in changed:
            logger.info(f"[bold]Updated[/] meta job {job.name}")

    def _refuse_meta_name(self, tag: str) -> None:
        if any(spec.name == tag for spec in self.load_specs(list(self.meta_ids()))):
            raise ValueError(f"{tag!r} is a meta job: give the tag another name")

    def dependents(self, id: str) -> set[str]:
        """The IDs of the specs that depend on *id* itself."""
        self.catch_up()
        rows = self.connection.execute("SELECT spec_id FROM spec_deps WHERE dep_id = ?", (id,))
        return {row[0] for row in rows}

    def drop_meta_job(
        self, id: str, renamed_to: JobSpec | None = None, changed: Sequence[JobSpec] = ()
    ) -> None:
        """Stop storing the meta job *id*, storing *changed* (the meta jobs above it) in the
        same write.  With *renamed_to*, store it too, and its ID, and every old ID that
        named it, name *renamed_to* from now on.

        Raises:
            ValueError: If *id* is not a meta job.
        """
        if id not in self.meta_ids():
            raise ValueError(f"{jobspec.short_id(id)}: not a meta job")
        stored = [_stored(spec) for spec in (*changed, *([renamed_to] if renamed_to else []))]
        olds = [id]
        if renamed_to is not None:
            rows = self.connection.execute("SELECT old FROM spec_aliases WHERE new = ?", (id,))
            olds.extend(row[0] for row in rows if row[0] != renamed_to.id)

        def records(op: str) -> list[dict[str, Any]]:
            out = [_spec_record(op, *row) for row in stored]
            out.append(jobrecords.spec_drop(id, op=op))
            if renamed_to is not None:
                out.extend(jobrecords.spec_alias(old, renamed_to.id, op=op) for old in olds)
            return out

        self._journal(records)

    def jobs_below(self, ids: Collection[str]) -> set[str]:
        """*ids*, each meta job replaced by the jobs below it."""
        meta = self.meta_ids()
        unread = set(meta)
        found = set(ids)
        while above := found & unread:
            unread -= above
            for id in above:
                rows = self.connection.execute(
                    "SELECT dep_id FROM spec_deps WHERE spec_id = ?", (id,)
                )
                found.update(row[0] for row in rows)
        return found - meta

    def spec_exec_paths(self) -> dict[str, list[tuple[str, Path]]]:
        """Maps each stored spec's :attr:`~_canary.core.jobspec.JobSpec.exec_dir` to the ID
        and source file of each stored spec that has it."""
        rows = self.connection.execute("SELECT spec_id, exec_dir, source FROM specs_meta")
        paths: dict[str, list[tuple[str, Path]]] = {}
        for id, exec_dir, source in rows:
            if exec_dir:
                paths.setdefault(exec_dir, []).append((id, Path(source)))
        return paths

    def placer(self, here: Path, rules: list[tuple[str, str]]) -> Callable[[Path], Path]:
        """Where a file recorded in the workspace is in it now, the workspace's directory
        being *here*: moved by the first of *rules* (``paths:remap``'s ``(from, to)``) that
        matches, or from under the longest root a session recorded for the workspace to
        under *here*.  A file under none is where it was."""
        self.catch_up()
        roots = {str(here)}
        roots.update(row[0] for row in self.connection.execute("SELECT root FROM sessions"))
        by_length = sorted((root.rstrip("/") for root in roots if root), key=len, reverse=True)

        def place(path: Path) -> Path:
            text = str(path)
            for old, to in rules:
                if text == old or text.startswith(old.rstrip("/") + "/"):
                    return Path(to + text[len(old) :])
            for root in by_length:
                if text.startswith(root + "/"):
                    return here / text[len(root) + 1 :]
            return path

        return place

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
        """The id of the one job run under the name or full name *name*, or collected
        without parameters under the name *name*, if any.

        Raises:
            ValueError: If *name* names more than one job.
        """
        self.catch_up()
        rows = self.connection.execute(
            "SELECT spec_id, MIN(spec_fullname), MIN(file_root), MIN(file_path) "
            "FROM job_results WHERE spec_name = ? OR spec_fullname = ? GROUP BY spec_id",
            (name, name),
        ).fetchall()
        if "/" not in name:
            # A job that has not run is looked up by its family, which is its name when it
            # has no parameters.  Such a name may look like an ID prefix (``c``), so it
            # must be found here, before the name is tried as one.
            found = {row[0]: row for row in rows}
            for id, root, path in self.connection.execute(
                "SELECT s.spec_id, m.file_root, m.file_path FROM specs s "
                "JOIN specs_meta m ON m.spec_id = s.spec_id "
                "WHERE json_extract(s.data, '$.family') = ? "
                "AND json_extract(s.data, '$.parameters') = '{}'",
                (name,),
            ):
                found.setdefault(id, (id, (Path(path).parent / name).as_posix(), root, path))
            rows = list(found.values())
        if exact := [row for row in rows if row[1] == name]:
            rows = exact  # a full name is a job's own
        if len(rows) > 1:
            # A moved file leaves its old job behind, masked: the name is the live job's.
            gone = self._stale_ids([row[0] for row in rows])
            rows = [row for row in rows if row[0] not in gone] or rows
        if len(rows) > 1:
            jobs = [(id, fullname, Path(root) / path) for id, fullname, root, path in rows]
            raise ValueError(jobspec.ambiguous(name, sorted(jobs, key=lambda j: (j[1], j[0]))))
        return rows[0][0] if rows else None

    def _stale_ids(self, ids: list[str]) -> set[str]:
        """The *ids* whose spec is masked because its file no longer exists."""
        marks = ",".join("?" * len(ids))
        rows = self.connection.execute(
            f"SELECT spec_id FROM specs WHERE spec_id IN ({marks}) "  # nosec B608
            "AND json_extract(data, '$.mask.reason') LIKE ?",
            (*ids, f"{jobspec.STALE_REASON}:%"),
        )
        return {row[0] for row in rows}

    def match_job_ids(self, pattern: str) -> list[str]:
        """The ids of the jobs with a result whose id, name or full name matches the glob
        *pattern* (``*``, ``?``, ``[...]``, case-sensitive), ordered by full name."""
        self.catch_up()
        rows = self.connection.execute(
            "SELECT spec_id, MIN(spec_fullname) FROM job_results "
            "WHERE spec_id GLOB ?1 OR spec_name GLOB ?1 OR spec_fullname GLOB ?1 "
            "GROUP BY spec_id ORDER BY 2, 1",
            (pattern,),
        ).fetchall()
        return [row[0] for row in rows]

    def load_specs_by_tagname(self, tag: str) -> list["JobSpec"]:
        """Load specs that belong to the named selection *tag*.

        Args:
            tag: Selection tag name.

        Returns:
            Specs in topological order.

        Raises:
            NotASelection: If *tag* does not exist in the database.
        """
        return self.load_specs(list(self._tag_members(tag)))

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
            ids: Restrict results to these spec IDs.  ``None`` returns all edges, and an
                empty list none.
        """
        if ids is None:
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

        Without *ids*, a launching job (a batch) is not listed: the jobs it ran are.  A job
        *ids* names is listed whatever it is.

        Args:
            ids: Restrict results to these spec IDs.  ``None`` returns all specs, and an
                empty list none.
            include_upstreams: Also include upstream prerequisite specs.
            summary: Leave out ``measurements`` and ``records``, the bulk of each row
                (most of the cost for large workspaces).

        Returns:
            Mapping of spec_id → result dict (see :meth:`_reconstruct_results`
            for the dict schema).
        """
        rows: list[tuple[str, ...]]
        cols = ", ".join(_SUMMARY_RESULT_COLUMNS if summary else RESULTS_COLUMNS)
        self.catch_up()
        if ids is None:
            sql = f"SELECT {cols} FROM job_latest_results"  # nosec B608
            rows = self.connection.execute(sql).fetchall()
        else:
            from .journal_index import LATEST_RUN
            from .journal_index import RESULTS_SELECT

            sql = f"SELECT {cols} FROM ({RESULTS_SELECT}\nWHERE {LATEST_RUN})"  # nosec B608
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

        Each is a result dict (see :meth:`_reconstruct_results`) with ``launches``: whether the
        job is a launching job (:attr:`JobSpec.launches`).
        """
        if not id:
            return []
        self.catch_up()
        rows = self.connection.execute(
            f"SELECT {', '.join(RESULTS_COLUMNS)}, launches FROM job_results "  # nosec B608
            "WHERE spec_id >= ? AND spec_id < ? ORDER BY session ASC",
            (id, prefix_upper_bound(id)),
        ).fetchall()
        return [self._reconstruct_results(row[:-1]) | {"launches": row[-1] == 1} for row in rows]

    def get_session_jobs(self, session: str) -> list[dict[str, Any]]:
        """The jobs that ran in *session* itself, ordered by spec name, each a result dict
        (see :meth:`_reconstruct_results`) with ``launches``: whether it is a launching job (a batch)
        that ran others in sessions of its own (:meth:`get_launched_results`)."""
        self.catch_up()
        rows = self.connection.execute(
            f"SELECT {', '.join(RESULTS_COLUMNS)}, launches FROM job_results "  # nosec B608
            "WHERE session = ? AND parent_session IS NOT ?",
            (session, session),
        ).fetchall()
        results = [self._reconstruct_results(row[:-1]) | {"launches": row[-1] == 1} for row in rows]
        return sorted(results, key=lambda r: (r["spec_name"], r["id"]))

    def get_results_for_session(self, session: str) -> list[dict[str, Any]]:
        """Return all result records for *session*, ordered by spec name.

        A launching job (a batch) is listed as the jobs of the sessions it launched, or as itself
        if those hold none (as ``engine.jobs.expand_launching`` reports it).

        Args:
            session: The session identifier.

        Returns:
            List of result dicts (see :meth:`_reconstruct_results` for the dict
            schema), ordered by ``spec_name``.
        """
        launched = self.get_launched_results(session)  # catches up
        parents = {result["parent"]["job"] for result in launched}
        results = []
        for result in self.get_session_jobs(session):
            if not result.pop("launches") or result["id"] not in parents:
                results.append(result)
        return sorted(results + launched, key=lambda r: r["spec_name"])

    def get_launched_results(self, session: str, job: str | None = None) -> list[dict[str, Any]]:
        """The latest run of each job that *job* of *session*, or any job of it, launched,
        with the launching job as ``parent``: runs in the sessions it launched, and those it
        never started, recorded in *session*.  A job run again by a session its launcher
        started later (a scheduler requeued a batch) gives its later run."""
        self.catch_up()
        sql = (
            f"SELECT {', '.join(RESULTS_COLUMNS)}, parent_job FROM job_results "  # nosec B608
            "WHERE parent_session = ? AND launches IS NOT 1"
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

    def removed_sessions(self) -> set[str]:
        """The sessions removed (``canary rm -s``) and not restored."""
        self.catch_up()
        rows = self.connection.execute("SELECT session FROM session_removals WHERE removed = 1")
        return {row[0] for row in rows}

    def run_order(self, id: str) -> list[tuple[str, int, float]]:
        """Each run of the job *id* outside removed sessions, as ``(session, attempt, t)``:
        the latest of a job's runs is the one with the greatest ``(attempt, t)``."""
        self.catch_up()
        from .journal_index import in_removed_session

        rows = self.connection.execute(
            f"SELECT session, attempt, t FROM job_latest AS l "  # nosec B608 - alias is ours
            f"WHERE spec_id = ? AND NOT {in_removed_session('l')}",
            (id,),
        )
        return [(row[0], row[1], row[2]) for row in rows]

    def latest_session(self) -> str | None:
        """The session that finished last and is not removed, or ``None`` if none has."""
        self.catch_up()
        row = self.connection.execute(
            "SELECT session FROM session_latest WHERE finished_on IS NOT NULL "
            "AND session NOT IN (SELECT session FROM session_removals WHERE removed = 1) "
            "ORDER BY finished_on DESC, session DESC LIMIT 1"
        ).fetchone()
        return None if row is None else row[0]

    def run_attempt(self, spec_id: str, session: str) -> int | None:
        """The attempt of *spec_id*'s run in *session*, as the journal records it, or ``None``.

        Read it here rather than recomputing it from a run's ``timekeeper``: the times in a
        result row are printed to the microsecond, and a submission time on a half
        microsecond rounds there away from the attempt :func:`~_canary.core.job.attempt_of`
        gave it.
        """
        self.catch_up()
        row = self.connection.execute(
            "SELECT attempt FROM job_results WHERE spec_id = ? AND session = ?", (spec_id, session)
        ).fetchone()
        return None if row is None else int(row[0])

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
                 WHERE r.parent_session = ? AND r.launches IS NOT 1)
               SELECT status, COUNT(*) FROM (
                 SELECT l.status FROM job_latest AS l LEFT JOIN job_runs AS r
                   ON r.spec_id = l.spec_id AND r.session = l.session AND r.attempt = l.attempt
                 WHERE l.session = ? AND r.parent_session IS NOT l.session
                   AND (r.launches IS NOT 1 OR l.spec_id NOT IN (SELECT parent_job FROM launched))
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
        """Store the tag *tag* as *specs*, replacing any tag of that name.

        Args:
            tag: Selection name.
            specs: Specs to include in the selection.
            **meta: How the specs were chosen, returned by :meth:`get_selection_metadata`.
        """
        self._refuse_meta_name(tag)
        specs = [spec for spec in specs if not isinstance(spec, MetaJob)]
        members = [spec.id for spec in specs]
        meta = jobjournal.plain(meta)
        self._journal_tag(
            tag, specs, tag, lambda op: [jobrecords.tag_record(op, tag, members, meta)]
        )

    def rename_selection(self, old: str, new: str) -> None:
        """Rename the tag *old* to *new*: delete *old* and give *new* its members and record, and
        its place in the epics that hold it."""
        row = self._tag_row(old)
        if row is None:
            raise NotASelection(old)
        if new == old:
            # Journaling a delete and a re-add of one tag would leave the fold to pick
            # between two records that may share a timestamp.
            return
        self._refuse_meta_name(new)
        members, meta = json.loads(row[0]), json.loads(row[1])
        with self.epic_lock():
            epics = [epic for epic in self.epics().values() if ("tag", old) in epic.members]
            for epic in epics:
                members_now = [("tag", new) if m == ("tag", old) else m for m in epic.members]
                epic.members = list(dict.fromkeys(members_now))  # new may be a deleted tag it had
            self._journal_tag(
                old,
                self.load_specs(members),
                new,
                lambda op: [
                    jobrecords.tag_record(op, old, None),
                    jobrecords.tag_record(op, new, members, meta),
                    *(jobrecords.epic_record(op, epic) for epic in epics),
                ],
            )

    def epic_lock(self) -> contextlib.AbstractContextManager[None]:
        """The lock to hold from reading an epic to storing it (not reentrant)."""
        return file_lock(self.root / layout.RUN / "epics")

    def epics(self) -> dict[str, Epic]:
        """The epics by ID, oldest first."""
        self.catch_up()
        rows = self.connection.execute(
            "SELECT epic, title, description, members, created, edited FROM epics "
            "WHERE members IS NOT NULL ORDER BY created, epic"
        )
        return {
            id: Epic(id, title, description, [(k, n) for k, n in json.loads(members)], *dates)
            for id, title, description, members, *dates in rows
        }

    def epic_id_used(self, id: str) -> bool:
        """Whether *id* is, or was, an epic's."""
        self.catch_up()
        return bool(self.connection.execute("SELECT 1 FROM epics WHERE epic = ?", (id,)).fetchone())

    def put_epic(
        self, epic: Epic, comments: Sequence[dict[str, Any]] = (), *, deleted: bool = False
    ) -> None:
        """Store *epic* as it is now, or mark it deleted, and add *comments* in the same write."""
        self._journal(
            lambda op: [
                jobrecords.epic_record(op, epic, deleted=deleted),
                *(jobrecords.epic_comment(op, epic.id, comment) for comment in comments),
            ]
        )

    def add_epic_comments(self, id: str, comments: list[dict[str, Any]]) -> None:
        """Add *comments* (:func:`_canary.core.job.make_record`) to the epic *id*."""
        self._journal(lambda op: [jobrecords.epic_comment(op, id, c) for c in comments])

    def epic_comments(self, id: str) -> list[dict[str, Any]]:
        """The comments on the epic *id*, oldest first."""
        self.catch_up()
        rows = self.connection.execute(
            "SELECT rid, author, date, kind, body FROM epic_comments WHERE epic = ? "
            "ORDER BY t, rid",
            (id,),
        )
        return [
            {
                "id": rid,
                "author": author,
                "date": date,
                "kind": kind,
                "record": json.loads(body),
            }
            for rid, author, date, kind, body in rows
        ]

    def get_selection_metadata(self, tag: str) -> dict[str, Any]:
        """Return how the tag *tag* was made, with ``created_on`` and ``tag``.

        Raises:
            NotASelection: If *tag* does not exist.
        """
        row = self.connection.execute(
            "SELECT payload, t FROM tags WHERE tag = ? AND members IS NOT NULL", (tag,)
        ).fetchone()
        if row is None:
            raise NotASelection(tag)
        meta = json.loads(row[0])
        meta.setdefault("created_on", datetime.datetime.fromtimestamp(row[1]).isoformat())
        meta["tag"] = tag
        return meta

    def _tag_row(self, tag: str) -> tuple[str, str] | None:
        return self.connection.execute(
            "SELECT members, payload FROM tags WHERE tag = ? AND members IS NOT NULL", (tag,)
        ).fetchone()

    @property
    def tags(self) -> list[str]:
        """List of all selection tag names, sorted alphabetically."""
        rows = self.connection.execute(
            "SELECT tag FROM tags WHERE members IS NOT NULL ORDER BY tag"
        ).fetchall()
        return [row[0] for row in rows]

    def tag_counts(self) -> dict[str, int]:
        """The number of specs in each selection, by tag name (sorted)."""
        rows = self.connection.execute(
            "SELECT tag, json_array_length(members) FROM tags WHERE members IS NOT NULL "
            "ORDER BY tag"
        ).fetchall()
        return {row[0]: row[1] for row in rows}

    def tag_members(self, tag: str) -> list[str]:
        """The IDs of the specs tagged *tag*; none if there is no such tag."""
        self.catch_up()
        rows = self.connection.execute("SELECT spec_id FROM selections WHERE tag = ?", (tag,))
        return [row[0] for row in rows]

    def _tag_members(self, tag: str) -> set[str]:
        if tag == "STALE":
            return {id for id, _ in self.stale_runs()}
        if tag in RESULT_TAGS:
            sql = "SELECT spec_id FROM job_latest_results WHERE status_outcome = ?"
        elif self.is_selection(tag):
            sql = "SELECT spec_id FROM selections WHERE tag = ?"
        else:
            raise NotASelection(tag)
        return {row[0] for row in self.connection.execute(sql, (tag,))}

    def tag_spec_ids(self, expression: str) -> set[str]:
        """The IDs of the specs the tag, or tag expression, *expression* names.

        ``nightly or aria and not long`` is the specs tagged nightly, and those tagged aria
        but not long (``and`` binds tighter than ``or``, as in ``-k``).  ``not long`` is
        every spec in the workspace not tagged long.  Names may be
        :data:`~_canary.core.status.RESULT_TAGS`.

        Raises:
            NotASelection: If a name in *expression* is not a tag.
        """
        from ..core.expression import Expression
        from ..core.expression import identifiers

        self.catch_up()
        names = [expression] if self.is_selection(expression) else identifiers(expression)
        members = {tag: self._tag_members(tag) for tag in names}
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
        return self._tag_row(tag) is not None

    def delete_selection(self, tag: str) -> bool:
        """Delete the tag *tag*.

        Returns:
            Always ``True`` (the deletion is unconditional).
        """
        self._journal_tag(tag, [], tag, lambda op: [jobrecords.tag_record(op, tag, None)])
        return True

    def delete_session(self, session: str) -> int:
        """Remove *session*'s journal and its runs from the index; return how many runs.

        A job's latest result is its newest remaining run, so the jobs *session* ran fall
        back to their previous results.
        """
        from .journal_index import JournalIndex

        self.catch_up()
        return JournalIndex(self.path, self.journal_dir).remove_session(session)

    def reindex(self) -> "CatchUp":
        """Drop the index and fold the whole journal into it again."""
        from .journal_index import JournalIndex

        return JournalIndex(self.path, self.journal_dir).reindex()

    def stale_runs(self) -> set[tuple[str, str]]:
        """The last run, as ``(spec_id, session)``, of each job that has an upstream job,
        direct or not, that ran again after it."""
        from .journal_index import LATEST_RUN

        self.catch_up()
        sql = f"""
            WITH RECURSIVE
            ran AS (
              SELECT spec_id, session, attempt FROM job_latest AS l
              WHERE {LATEST_RUN} AND l.category IS NOT 'NOTRUN'
            ),
            stale(id) AS (
              SELECT d.spec_id FROM spec_deps e
              JOIN ran d ON d.spec_id = e.spec_id JOIN ran u ON u.spec_id = e.dep_id
              WHERE u.attempt > d.attempt
              UNION
              SELECT e.spec_id FROM spec_deps e JOIN stale s ON e.dep_id = s.id
            )
            SELECT spec_id, session FROM ran JOIN stale ON id = spec_id
        """  # nosec B608
        return set(self.connection.execute(sql))

    def get_downstream_ids(self, seeds: Collection[str]) -> set[str]:
        """Return all transitive dependants of *seeds* (specs that depend on them), without
        the meta jobs, which do not run.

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
        return {r[0] for r in rows} - self.meta_ids()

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

    def get_partial_specs(self) -> list["PartialSpec"]:
        """Return lightweight :class:`PartialSpec` summaries for all specs.

        Joins ``specs``, ``specs_meta``, and the latest ``results`` row for each
        spec into a single query.  Used by rerun strategies to decide which specs
        to re-execute without deserialising full ``JobSpec`` blobs.
        """
        self.catch_up()
        sql = """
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
        """
        rows = self.connection.execute(sql).fetchall()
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
            prefix = prefix.removeprefix("./")  # the view itself is "."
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


def _stored(spec: JobSpec) -> tuple[JobSpec, str, str]:
    """*spec*, its blob and the blob's digest, as :func:`_spec_record` takes them."""
    blob = json.dumps_min(spec)
    return spec, blob, hashlib.sha256(blob.encode()).hexdigest()[:32]


def _spec_record(op: str, spec: JobSpec, blob: str, digest: str) -> dict[str, Any]:
    """The ``spec`` record of *spec*, whose blob is *blob* and its digest *digest*."""
    return jobrecords.spec_record(
        op,
        spec.id,
        blob,
        [dep.spec.id for dep in spec.dependencies],
        digest=digest,
        file_root=spec.file_root.as_posix(),
        file_path=spec.file_path.as_posix(),
        exec_dir=spec.exec_dir.as_posix(),
        options=json.dumps_min(spec.options) if spec.options else None,
        stdout=spec.stdout,
        assets=json.dumps_min(spec.assets) if spec.assets else None,
        source=spec.file.as_posix(),
        view=(spec.exec_dir / spec.file.name).as_posix(),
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
#: setup on open.  A change to a table, index, view or trigger bumps this, and a database at
#: an earlier version is rebuilt from the journal when it is next opened.
SCHEMA_VERSION = 8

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
    "FROM job_results WHERE launches IS NOT 1"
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


#: The page size of a new database.  Each page is a write of its own, a round trip on a
#: network filesystem, and a large suite's specs fill tens of thousands of 4 KiB pages.
PAGE_SIZE = 16384
#: The page cache of a write transaction, in KiB.  SQLite's default (2 MiB) spills dirty
#: pages to the file before the commit, a small write each.  It only grows as pages are
#: touched, and is given back when the transaction ends.
WRITE_CACHE_KIB = 512 * 1024


def _configure_connection(conn: sqlite3.Connection) -> None:
    """Apply durability/integrity pragmas to a freshly opened connection.

    The previous configuration (``journal_mode=MEMORY`` + ``synchronous=OFF``)
    could corrupt the database if canary was killed while a write transaction
    was in progress -- a routine event under batch schedulers and CI.  We now
    use a durable journal (WAL locally, DELETE on network filesystems) with
    ``synchronous=NORMAL`` (WAL) / ``FULL`` (rollback journal).
    """
    path = Path(conn.execute("PRAGMA database_list").fetchone()[2] or ".")
    # Before the journal mode, which writes the header of a new file and so fixes its page
    # size; a no-op on an existing database.
    conn.execute(f"PRAGMA page_size = {PAGE_SIZE}")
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
