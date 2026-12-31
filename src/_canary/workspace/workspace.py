# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""
Workspace management for Canary test execution.

This module defines the `Workspace` class which handles the lifecycle of test
execution environments. A Workspace acts as the central repository for test specifications, results
databases, and "views" (consolidated results).

Key functionalities include:
    - Creating and loading persistent workspaces on disk.
    - Managing a "View" of the latest test results via symlinks, hardlinks, or copies.
    - Interfacing with the `WorkspaceDatabase` to store and retrieve job specifications.
    - Read queries: loading jobs with their results and finding jobs and specs.

Collecting, selecting and running live on :class:`~_canary.engine.engine.Engine`.

Example:
    >>> ws = Workspace.create(path=".")
    >>> engine = Engine(ws)
    >>> specs = engine.collect(scanpaths={"/src/tests": []})
    >>> session = engine.run(specs=specs)
"""

import contextlib
import fnmatch
import functools
import os
import re
import tarfile
import time
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import Generator
from typing import Iterable

from .. import config
from .. import version
from ..config import config as config_mod
from ..core.job import Job
from ..core.jobjournal import OPERATION as _operation
from ..persistence.database import WorkspaceDatabase
from ..util import json_helper as json
from ..util import layout
from ..util import logging
from ..util.filesystem import async_rmtree
from ..util.filesystem import atomic_write
from ..util.filesystem import force_remove
from ..util.filesystem import write_directory_tag
from ..util.time import now
from . import inuse
from . import locator
from . import migration
from .locator import NotAWorkspaceError
from .locator import workspace_path
from .locator import workspace_tag
from .reconstruction import JobReconstructor
from .view import ResultsView
from .view import ViewManager
from .view import ViewSettings

if TYPE_CHECKING:
    from ..core.jobspec import JobSpec
    from ..core.note import Mention
    from ..core.note import Note
    from ..persistence.journal_index import CatchUp

logger = logging.get_logger(__name__)

workspace_log = "canary.log"
workspace_tombstone_re = re.compile(r"^\.canary\.\d+\.\d+$")
view_tombstone_re = re.compile(r"^\.canary\.view\..+\.\d+\.\d+$")


def _display_path(path: str | Path) -> str:
    """Return *path* relative to cwd when possible, else absolute (never raises)."""
    p = Path(path).absolute()
    try:
        rel = os.path.relpath(p, Path.cwd())
    except ValueError:  # e.g. different drives on Windows
        return str(p)
    return str(p) if rel.startswith("..") else rel


# ---------------------------------------------------------------------------
# Explicit workspace override
# ---------------------------------------------------------------------------
# When ``--canary-dir`` is passed on the CLI (or ``CANARY_DIR`` is set in the
# environment) this module-level variable is set once at startup by
# ``set_workspace_dir()``.  All subsequent ``Workspace.load()`` calls use this
# path directly instead of walking upward from cwd.
# ---------------------------------------------------------------------------
_override_workspace_dir: Path | None = None


def set_workspace_dir(path: str | Path) -> None:
    """Override the workspace root used by all ``Workspace.load()`` calls.

    This is the canary equivalent of ``git --git-dir=<path>``.  Once set,
    every ``Workspace.load()`` in the current process uses *path* as the
    workspace root without performing upward-directory discovery.

    Args:
        path: Path to either the workspace directory itself or an anchor
              directory containing a ``.canary`` child. This may therefore be
              a normal ``.canary`` directory, a relocated copy such as
              ``canary.session``, or a project/worktree root.

    Raises:
        NotAWorkspaceError: If *path* does not contain a valid workspace.
    """
    global _override_workspace_dir
    _override_workspace_dir = locator.resolve_explicit_workspace_dir(path)
    # Export the resolved absolute path so subprocesses launched from this
    # process (tests, ``canary`` invocations inside tests, batch scripts) see it.
    os.environ["CANARY_DIR"] = str(_override_workspace_dir)


def _get_workspace_override() -> Path | None:
    """Return the explicit workspace root in effect for this process, if any.

    ``_override_workspace_dir`` is only set in the process that parsed the
    command line.  Child processes (multiprocessing workers started from the
    forkserver, test subprocesses, HPC/flux batch children) do not inherit it,
    so fall back to the channels that *do* propagate:

    1. ``CANARY_DIR`` in the environment.
    2. ``canary_dir`` in the configuration snapshot (``CANARYCFG64`` /
       worker ``initargs``), resolved against the snapshot's invocation dir
       because the CLI value may be relative.
    """
    global _override_workspace_dir
    if _override_workspace_dir is not None:
        return _override_workspace_dir
    candidate: Path | None = None
    if env := os.environ.get("CANARY_DIR"):
        candidate = Path(env)
    else:
        try:
            opt = config.bootstrap.get("canary_dir")
        except Exception:  # config not loadable in this context
            opt = None
        if opt:
            candidate = Path(opt)
            if not candidate.is_absolute():
                candidate = Path(config.invocation_dir) / candidate
    if candidate is None:
        return None
    _override_workspace_dir = locator.resolve_explicit_workspace_dir(candidate)
    return _override_workspace_dir


def note_enclosing_workspace(root: Path, where: str | Path) -> None:
    """Say so when work started in *where* goes to the workspace *root* found above it.

    ``canary run`` creates a workspace when it finds none, and otherwise reuses the one
    above; without this line the two look alike.  Silent when the workspace was named
    explicitly (``--canary-dir``, ``CANARY_DIR``).
    """
    if _get_workspace_override() is not None:
        return
    anchor = root.parent
    if anchor.resolve() == Path(where).resolve():
        return
    logger.info(
        f"[bold]Using[/] canary workspace at {anchor} "
        "(run 'canary init .' to start a separate one here)"
    )


class Workspace:
    version_info = layout.VERSION

    def __init__(self, anchor: str | Path | None = None) -> None:
        """Internal constructor. Use `Workspace.create()` or `Workspace.load()`."""
        # Even through this function is not meant to be called, we declare types so that code
        # editors know what to work with.
        self.root: Path

        anchor = Path.cwd() if anchor is None else anchor

        # Storage for pointers to test sessions

        # Storage for test sessions
        self.sessions_dir: Path

        # Data that may be deleted
        self.cache_dir: Path
        # Locks of live processes
        self.run_dir: Path

        # Temporary data
        self.tmp_dir: Path

        # Text logs
        self.logs_dir: Path
        self.journal_dir: Path

        # Reports

        self.db: WorkspaceDatabase

        raise RuntimeError("Use Workspace factory methods create and load")

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}({self.root})"

    @functools.cached_property
    def _reconstructor(self) -> JobReconstructor:
        """Lazy-initialized job reconstructor component."""
        return JobReconstructor(self.root, self.sessions_dir, self.db)

    def initialize_properties(self, *, anchor: Path) -> None:
        """Sets up the internal directory structure paths based on the anchor.

        Args:
            anchor: The base directory where the .canary folder resides.
        """
        self.initialize_properties_from_root(root=anchor / workspace_path)

    def initialize_properties_from_root(self, *, root: Path) -> None:
        """Sets up the internal directory structure paths from a workspace root.

        Args:
            root: The workspace directory itself (e.g. ``.canary`` or a
                relocated workspace snapshot such as ``canary.session``).
        """
        self.root = root
        self.sessions_dir = self.root / layout.SESSIONS
        self.cache_dir = self.root / layout.CACHE
        self.run_dir = self.root / layout.RUN
        self.tmp_dir = self.root / layout.TMP
        self.logs_dir = self.root / layout.LOGS
        self.journal_dir = self.root / layout.JOURNAL

    # Discovery lives in locator.py; kept on Workspace for existing callers.
    workspace_at = staticmethod(locator.workspace_at)
    find_anchor = staticmethod(locator.find_anchor)
    find_workspace = staticmethod(locator.find_workspace)

    @staticmethod
    def _workspace_tombstone_for(path: Path) -> Path:
        return path.with_name(f"{path.name}.{time.time_ns()}.{os.getpid()}")

    @staticmethod
    def _view_tombstone_for(path: Path) -> Path:
        return path.with_name(f".canary.view.{path.name}.{time.time_ns()}.{os.getpid()}")

    @staticmethod
    def _cleanup_detached(paths: list[Path]) -> None:
        for path in paths:
            force_remove(path)

    @staticmethod
    def _detach_owned_view(workspace: Path) -> tuple[Path | None, Path | None]:
        view_dir: Path | None = None
        detached_view: Path | None = None
        try:
            ws = object.__new__(Workspace)
            ws.initialize_properties_from_root(root=workspace)
            if view := ws.latest_view():
                view_dir = view.dir
        except Exception:
            logger.warning(f"Could not read view location for {workspace}; leaving view in place")
            return None, None
        if view_dir is None or not view_dir.exists():
            return None, None
        if not ResultsView.exists_at(view_dir):
            raise ValueError(f"Cannot remove {workspace} because {view_dir} is not owned by Canary")
        detached_view = Workspace._view_tombstone_for(view_dir)
        view_dir.rename(detached_view)
        return view_dir, detached_view

    @staticmethod
    def _cleanup_stale_tombstones(start: Path) -> list[Path]:
        parent = start if start.name == workspace_path else start
        if parent.name == workspace_path:
            parent = parent.parent
        stale: list[Path] = []
        for child in parent.iterdir():
            if not child.exists():
                continue
            if workspace_tombstone_re.match(child.name):
                stale.append(child)
            elif view_tombstone_re.match(child.name):
                stale.append(child)
        Workspace._cleanup_detached(stale)
        return stale

    @staticmethod
    def remove(start: str | Path | None = None) -> Path | None:
        """Deletes the workspace located exactly at *start* and its associated view.

        No upward search is performed: if *start* does not itself contain a
        tagged ``.canary`` workspace (or is not one), nothing is removed.  This
        prevents a typo or a subdirectory path from deleting an unrelated
        ancestor workspace.

        Args:
            start: The workspace anchor directory (or the ``.canary`` directory
                itself).  Defaults to the current working directory.

        Returns:
            The path to the removed workspace, or None if no workspace was found.

        Raises:
            ValueError: If the recorded view directory exists but is not owned by
                canary.
        """
        start = Path.cwd() if start is None else Path(start)
        pm = logger.progress_monitor(f"[bold]Removing[/bold] workspace from {_display_path(start)}")
        workspace = Workspace.workspace_at(start)
        if workspace is None:
            pm.done("no workspace found")
            return None
        detached: list[Path] = []
        try:
            with inuse.removing(workspace):  # refuses while a canary command or server uses it
                _, detached_view = Workspace._detach_owned_view(workspace)
                if detached_view is not None:
                    detached.append(detached_view)
                detached_workspace = Workspace._workspace_tombstone_for(workspace)
                workspace.rename(detached_workspace)
                detached.append(detached_workspace)
        except Exception:
            pm.done("error")
            raise
        Workspace._cleanup_detached(detached)
        pm.done()
        return workspace

    @staticmethod
    def detach(start: str | Path | None = None, *, cleanup_stale: bool = False) -> Path | None:
        """Detach the exact workspace occupant at *start* and schedule cleanup.

        Explicit removal may detach a malformed workspace so the canonical path
        is freed before slow deletion finishes.
        """
        start = Path.cwd() if start is None else Path(start)
        pm = logger.progress_monitor(f"[bold]Removing[/bold] workspace from {_display_path(start)}")
        workspace = locator.removable_workspace_at(start)
        detached: list[Path] = []
        if cleanup_stale:
            Workspace._cleanup_stale_tombstones(start)
        if workspace is None:
            pm.done("no workspace found")
            return None
        try:
            with inuse.removing(workspace):  # refuses while a canary command or server uses it
                _, detached_view = Workspace._detach_owned_view(workspace)
                if detached_view is not None:
                    detached.append(detached_view)
                detached_workspace = Workspace._workspace_tombstone_for(workspace)
                workspace.rename(detached_workspace)
                detached.append(detached_workspace)
        except Exception:
            pm.done("error")
            raise
        for path in detached:
            async_rmtree(path)
        pm.done()
        return workspace

    def latest_view(self) -> ResultsView | None:
        file = self.root / layout.VIEW
        if file.exists():
            try:
                view = json.loads(file.read_text())
            except Exception:
                logger.warning("Ignoring corrupt workspace view cache at %s", file)
                return None
            # root is not persisted (it would go stale if the workspace moves).
            # Inject the correct live anchor here so callers always get a usable view.
            object.__setattr__(view, "root", self.root.parent)
            return view
        return None

    def register_view(self, view: ResultsView) -> None:
        atomic_write(self.root / layout.VIEW, json.dumps(view, indent=2))

    @classmethod
    def create(cls, path: str | Path | None = None, force: bool = False) -> "Workspace":
        """Creates a new Canary workspace at the specified path.

        Args:
            path: The anchor directory for the workspace.
            force: If True, remove existing workspace at path before creating.

        Returns:
            The newly created Workspace instance.

        Raises:
            WorkspaceExistsError: If there is a workspace at *path*, or another process creates
                one there first.
        """
        path = Path.cwd() if path is None else Path(path).absolute()
        if path.stem == workspace_path:
            raise ValueError(f"Don't include {workspace_path} in workspace path")
        if force:
            # Only ever remove the workspace at exactly ``path`` -- never an ancestor.
            cls.remove(start=path)
        wspath = _display_path(path)
        logger.info(f"[bold]Initializing[/] empty canary workspace at {wspath}")
        self: Workspace = object.__new__(cls)
        self.initialize_properties(anchor=path)
        if self.root.exists():
            raise WorkspaceExistsError(f"workspace already exists: {path}")
        path.mkdir(parents=True, exist_ok=True)
        tmp_root = path / f".{workspace_path}.tmp-{os.getpid()}-{int(time.time() * 1000)}"
        tmp_root.mkdir()

        write_directory_tag(tmp_root / workspace_tag)
        for name in layout.DIRECTORIES:
            (tmp_root / name).mkdir(parents=True)
        version = tmp_root / "VERSION"
        version.write_text(".".join(str(_) for _ in self.version_info))

        tmp_db = WorkspaceDatabase.create(tmp_root)
        file = tmp_root / layout.CONFIG
        cfg: dict[str, Any] = {}
        if mods := config.bootstrap.get("config_mods"):
            # Resource-pool overrides are for the invocation, never the workspace's.
            cfg.update({k: v for k, v in mods.items() if k != "resource_pool"})
        # Persist plugin paths RELATIVE to the workspace anchor (the directory
        # containing .canary) so the same tree resolves them regardless of the
        # absolute mount point it is accessed through (e.g. /gpfs on the host
        # vs /projects in a container).  See _canary.config.config.resolve_plugin.
        if plugins := cfg.get("plugins"):
            cfg["plugins"] = [
                config_mod.normalize_plugin_for_storage(p, anchor=path) for p in plugins
            ]
        config_mod.write_config_file(file, {"canary": cfg})

        tmp_db.close()
        try:
            os.replace(tmp_root, self.root)
        except OSError:
            force_remove(tmp_root)
            if self.root.exists():
                raise WorkspaceExistsError(f"workspace already exists: {path}") from None
            raise
        self.db = WorkspaceDatabase.create(self.root)

        return self

    @classmethod
    def load(cls, start: str | Path | None = None) -> "Workspace":
        """Loads an existing workspace from the filesystem.

        Workspace resolution order:

        1. ``_override_workspace_dir`` set by ``set_workspace_dir()`` when
           ``--canary-dir`` or ``CANARY_DIR`` is in effect. This points directly at
           the ``.canary`` directory, and no upward search is performed.
        2. The ``start`` argument: walk upward from *start* to find the nearest
           ancestor that contains a ``.canary`` subdirectory.
        3. ``cwd``: the same upward walk starting from the current working directory.

        Args:
            start: The directory to start searching for the workspace.
                   Ignored when an explicit override is active.

        Returns:
            A loaded Workspace instance.

        Raises:
            NotAWorkspaceError: If no workspace is found.
            IncompatibleWorkspaceError: If this canary cannot read its layout.
        """
        if (override := _get_workspace_override()) is not None:
            logger.debug(f"Loading Canary workspace from override: {override}")
            ws: Workspace = object.__new__(cls)
            ws.initialize_properties_from_root(root=override)
            migration.bring_up_to_date(ws.root)
            ws.db = WorkspaceDatabase.load(ws.root)
            return ws
        start = Path(start or Path.cwd())
        logger.debug(f"Loading Canary workspace from {start}")
        anchor = cls.find_anchor(start=start)
        if anchor is None:
            raise NotAWorkspaceError(
                f"not a Canary workspace (or any of its parent directories): {workspace_path}"
            )
        self: Workspace = object.__new__(cls)
        self.initialize_properties(anchor=anchor)
        migration.bring_up_to_date(self.root)
        self.db = WorkspaceDatabase.load(self.root)
        return self

    @contextlib.contextmanager
    def operation(
        self, command: str, request: dict[str, Any] | None = None
    ) -> Generator[dict[str, Any], None, None]:
        """Journal the block as an operation of *command*: an ``op.begin`` record now and an
        ``op.end`` when the block ends.  The begin holds *request*, what the command was asked
        to do with relative paths resolved, so that an operation interrupted before it ended
        can still be done again.  The end adds what the block sets in the dict it is given:
        the ``returncode`` (0 by default, or 1 and the error if it raised) and, for one that
        acts on jobs without a session of its own, the number of ``jobs``.  A session prepared in
        the block names the operation as its ``op``.  Within another operation of this
        workspace the block is part of that one.

        An operation is its own shard of the journal, named for when it started and its
        command (``2026-12-14T10-00-00.123456@run``), so ``ls inflight`` shows the operations
        in progress.
        """
        from ..core import jobjournal
        from ..core import jobrecords
        from ..util import journal
        from .session import command_line
        from .session import host_environment
        from .session import new_session_name

        current = _operation.get()
        if current is not None and current[0] == self.journal_dir:
            yield current[2]
            return
        op = f"{new_session_name()}{journal.OP_SEP}{command}"
        begin = {
            "command": command,
            "started_on": now().isoformat(),
            "argv": command_line(),
            "environment": host_environment(),
        }
        if request is not None:
            begin["request"] = request
        record = jobrecords.op_record(jobrecords.OP_BEGIN, op, **begin)
        jobjournal.append(jobjournal.writer(self.journal_dir), [record])
        outcome: dict[str, Any] = {"returncode": 0, "error": None}
        token = _operation.set((self.journal_dir, op, outcome))
        try:
            yield outcome
        except KeyboardInterrupt:
            outcome.update(returncode=None, error="interrupted")
            raise
        except SystemExit as e:
            outcome["returncode"] = e.code if isinstance(e.code, int) else int(e.code is not None)
            raise
        except BaseException as e:
            outcome.update(returncode=1, error=f"{type(e).__name__}: {e}")
            raise
        finally:
            _operation.reset(token)
            end = {**begin, **outcome, "finished_on": now().isoformat()}
            record = jobrecords.op_record(jobrecords.OP_END, op, **end)
            jobjournal.append(jobjournal.writer(self.journal_dir), [record])
            jobjournal.close(op)

    def seal(self, sessions: Iterable[str]) -> None:
        """Journal the seal of each of *sessions* as the index holds them now: a process that
        wrote into a session seals it when it has done, so that ``canary verify`` can tell
        what changed after."""
        from ..core import jobjournal
        from ..core import jobrecords

        records = []
        try:
            self.db.catch_up()
            for name in sorted(sessions):
                records.append(jobrecords.session_seal(name, seal=self.db.session_seal(name)))
        except Exception:
            logger.warning(f"Failed to seal sessions {sorted(sessions)}", exc_info=True)
        if records:
            jobjournal.append(jobjournal.writer(self.journal_dir), records)

    def session_family(self, name: str) -> list[str]:
        """*name* and the sessions its jobs launched (an HPC batch's), at any depth.

        Raises:
            ValueError: If *name* is not a session of the workspace.
        """
        sessions = self.db.get_sessions()
        if name not in {s["name"] for s in sessions}:
            raise ValueError(f"{name!r}: no such session")
        children: dict[str, list[str]] = {}
        for s in sessions:
            if s["parent"]:
                children.setdefault(s["parent"]["session"], []).append(s["name"])
        family, todo = [], [name]
        while todo:
            family.append(session := todo.pop())
            todo.extend(sorted(children.get(session, [])))
        return family

    def _refuse_running(self, names: list[str]) -> None:
        running = [
            s["name"]
            for s in self.db.get_sessions()
            if s["name"] in names and s["state"] == "running"
        ]
        if running:
            raise ValueError(
                f"session {running[0]} is running; wait for it to end.  If the canary that ran "
                "it is gone, canary reindex ends it (from another host: canary reindex --close "
                f"{running[0]})"
            )

    def remove_session(self, name: str, *, undo: bool = False) -> list[str]:
        """Remove session *name* and the sessions its jobs launched from view (``canary rm``): their
        runs stay recorded and their directories stay, but none of the runs is its job's
        latest result, so each job falls back to its run before, or to none.  With *undo*,
        restore them.  Returns the sessions changed.

        Raises:
            ValueError: If *name* is not a session, or one of them is running.
        """
        from ..core import jobrecords
        from ..persistence.journal_index import JournalIndex
        from ..util.journal import JournalWriter

        family = self.session_family(name)
        self._refuse_running(family)
        removed = self.db.removed_sessions()
        changed = [s for s in family if (s in removed) == undo]
        if not changed:
            return []
        with self.operation("rm") as outcome:
            op = (_operation.get() or (None, None, None))[1]
            with JournalWriter(self.journal_dir) as out:
                out.extend([jobrecords.session_remove(s, removed=not undo, op=op) for s in changed])
            index = JournalIndex(self.db.path, self.journal_dir)
            for session in changed:
                index.finish_session(session)  # an ended session stays one file
            # Not "sessions": canary log fills that with the sessions an operation ran.
            outcome["restored" if undo else "removed"] = changed
        if self.latest_view() is not None:
            self.rebuild_view()
        return changed

    def runs_that_used(self, family: list[str]) -> list[tuple[str, str]]:
        """The runs, as ``(session, job name)``, in sessions after *family* (a session and
        those its batches launched) of jobs whose upstream's latest run then was in *family*:
        the runs that used its results and files.
        """
        db = self.db
        starts = {s["name"]: s["started_on"] or "" for s in db.get_sessions()}
        begun = min(starts.get(s, "") for s in family)
        ran = {row["id"] for s in family for row in db.get_results_for_session(s)}
        if not ran:
            return []
        history: dict[str, list[dict[str, Any]]] = {}

        def runs(spec_id: str) -> list[dict[str, Any]]:
            if spec_id not in history:
                history[spec_id] = db.get_result_history(spec_id)
            return history[spec_id]

        def ran_again(spec_id: str, before: str) -> bool:
            """Whether *spec_id* ran outside *family* after it, by the start of *before*."""
            return any(
                r["session"] not in family and begun < starts.get(r["session"], "") <= before
                for r in runs(spec_id)
            )

        found: set[tuple[str, str]] = set()
        for down in db.get_downstream_ids(ran):
            upstreams = db.get_upstream_ids({down}) & ran
            for run in runs(down):
                later = run["session"]
                if later in family or starts.get(later, "") <= begun:
                    continue
                if not all(ran_again(up, starts[later]) for up in upstreams):
                    found.add((later, run["spec_name"]))
        return sorted(found)

    def delete_session(self, name: str, *, force: bool = False) -> list[str]:
        """Delete session *name* and the sessions its jobs launched (``canary rm --hard``):
        their journal, their runs in the index, and their directories.  Jobs they ran fall
        back to their previous results.  Returns the sessions removed.

        Raises:
            ValueError: If *name* is not a session, or one of them is running.
            SessionInUse: Unless *force*, if a later run used what they ran
                (:meth:`runs_that_used`).
        """
        family = self.session_family(name)
        self._refuse_running(family)
        if not force and (users := self.runs_that_used(family)):
            raise SessionInUse(name, users)
        what = f"remove session {name} from the workspace"
        with inuse.removing(self.root, what=what), self.operation("rm") as outcome:
            for session in family:
                # First: readers read the index, so a failure must leave the session whole.
                self.db.delete_session(session)
                if (self.sessions_dir / session).exists():
                    force_remove(self.sessions_dir / session)
                self._unlink_upstreams_in(session)
            outcome["deleted"] = family
        if self.latest_view() is not None:
            self.rebuild_view()
        return family

    def _unlink_upstreams_in(self, name: str) -> None:
        """Remove the links other sessions hold to upstreams in removed session *name*.

        A job rerun without its upstreams gets them linked into its session (see
        ``link_upstreams_from_earlier_sessions``); with *name* gone they would dangle.
        """
        removed = self.sessions_dir / name
        for dirpath, dirnames, filenames in os.walk(self.sessions_dir):
            for entry in [*dirnames, *filenames]:
                path = Path(dirpath) / entry
                if not path.is_symlink():
                    continue
                target = Path(os.path.normpath(path.parent / os.readlink(path)))
                if target.is_relative_to(removed):
                    path.unlink()
                    if entry in dirnames:
                        dirnames.remove(entry)

    def reindex(self) -> "CatchUp":
        """Rebuild the index from the journal, then close the sessions left by a canary
        that exited.  Refused while a canary command uses the workspace: the rebuild holds the
        index's write lock for as long as it takes, and a session ending meanwhile would
        wait on it."""
        with inuse.removing(self.root, what="reindex the workspace"), self.operation("reindex"):
            result = self.db.reindex()
            self.close_dead_sessions()
            return result

    def verify(self) -> dict[str, Any]:
        """Check the journal and the index (see
        :meth:`~_canary.persistence.journal_index.JournalIndex.verify`).  Refused while a
        canary command uses the workspace, whose writes would read as differences."""
        from ..persistence.journal_index import JournalIndex

        with inuse.removing(self.root, what="verify the workspace"):
            return JournalIndex(self.db.path, self.journal_dir).verify()

    def close_dead_sessions(self) -> list[str]:
        """End each session a canary on this host left running when it exited: its
        unfinished jobs become ``INTERRUPTED``, its journal is packed, and its
        ``session.lock`` says it crashed.  An operation left so is ended with no return
        code, which reads as interrupted.  Returns the names of what was closed.

        Candidates are the sessions with files in ``inflight/``, where a dead canary leaves
        them.  One is closed when this host wrote some of them and every writer of those has
        exited; a session's canary always writes one.  A writer on another host cannot be
        seen to have exited: its file stays in ``inflight/``, and what it writes later
        outranks the interruption.  A session a batch launched is left to the batch while
        the session that ran the batch is running.  A dead canary's pid taken by another
        process keeps its session open until that one exits.
        """
        from ..util import journal

        closed = []
        try:
            names = sorted(journal.sessions(self.journal_dir, journal.INFLIGHT))
        except OSError:
            return closed
        for name in names:  # by start: a dead parent before the sessions its batches launched
            try:
                if self._close_if_dead(name):
                    closed.append(name)
            except Exception:
                logger.warning(f"Failed to close session {name}", exc_info=True)
        return closed

    def close_session(self, name: str) -> list[str]:
        """End the session *name*, left running by a canary on another host that the caller
        says has exited, as :meth:`close_dead_sessions` would on that host: the sessions its
        batches launched and the operation that prepared it are ended with it, and the files
        their writers on other hosts left in ``inflight/`` are packed.  Refused while a
        canary on this host writes one of them.  Returns the names of what was closed.

        What the canary writes if it was still running outranks the interruption, but its
        files are no longer packed.
        """
        from ..util import journal

        sessions = {session["name"]: session for session in self.db.get_sessions()}
        found = sessions.get(name)
        if found is None:
            raise ValueError(f"{name!r}: no such session in {self.sessions_dir}")
        if found["state"] != "running":
            raise ValueError(f"{name}: the session is not running")
        names = [name]
        for session in sessions.values():  # by start: a parent before its children
            if (launcher := session["parent"]) and launcher["session"] in names:
                if session["state"] == "running":
                    names.append(session["name"])
        op = found["op"]
        for shard in [*names, *([op] if op else [])]:
            if not all(journal.writer_gone(file) for file in self._written_here(shard)):
                raise ValueError(f"{shard}: a canary on this host is writing it")
        host = found["environment"].get("host") or "another host"
        reason = f"canary on {host} exited before the session ended"
        with self.operation("reindex"):
            closed = [n for n in names if self._close(n, reason, other_hosts=True)]
            if op and self._close_operation(op, other_hosts=True):
                closed.append(op)
        return closed

    def _close_operation(self, name: str, *, other_hosts: bool = False) -> bool:
        """End the operation *name* with no return code, unless it ended, and move its
        files to ``completed/``, with *other_hosts* those of writers on other hosts too."""
        from ..core import jobjournal
        from ..core import jobrecords
        from ..persistence.journal_index import JournalIndex
        from ..util import journal

        found = self.db.get_operations(op=name)
        ended = bool(found) and found[0]["state"] != "running"
        if not ended:
            reason = "canary exited before the operation ended"
            op = found[0] if found else {"command": name.partition(journal.OP_SEP)[2]}
            fields = {key: op.get(key) for key in ("command", "started_on", "argv", "environment")}
            fields.update(returncode=None, error=reason)
            fields["finished_on"] = now().isoformat()
            record = jobrecords.op_record(jobrecords.OP_END, name, **fields)
            jobjournal.append(jobjournal.writer(self.journal_dir), [record])
            jobjournal.close(name)
            logger.info(f"Closed operation {name}: {reason}")
        JournalIndex(self.db.path, self.journal_dir).finish_session(name, other_hosts=other_hosts)
        return not ended

    def _running(self, name: str) -> bool:
        found = self.db.get_session(name)
        return found is not None and (found["state"].get("phase") or "running") == "running"

    def _written_here(self, shard: str) -> list[str]:
        """The names of *shard*'s files in ``inflight/`` whose writer is on this host."""
        from ..util import journal

        here = journal.host_id() + journal.SEP
        files = journal.files(self.journal_dir, journal.INFLIGHT, shard)
        return [path.name for path in files if path.name.startswith(here)]

    def _close_if_dead(self, name: str) -> bool:
        from ..util import journal
        from .session import crash

        mine = self._written_here(name)
        if not mine or not all(journal.writer_gone(file) for file in mine):
            return False
        if journal.is_operation(name):
            return self._close_operation(name)
        reason = "canary exited before the session ended"
        if not self._running(name):
            crash(self.db, self.sessions_dir / name, reason)  # renders a lock left running
            return False
        if (parent := self.db.session_parent(name)) and self._running(parent["session"]):
            return False
        return self._close(name, reason)

    def _close(self, name: str, reason: str, *, other_hosts: bool = False) -> bool:
        """Interrupt the unfinished jobs of the session *name*, mark it crashed for *reason*
        and pack it; return whether this closed it (another closer may have)."""
        from ..core import jobjournal
        from ..persistence.journal_index import JournalIndex
        from .session import crash

        n = self.db.reconcile_running_jobs(name, outcome="INTERRUPTED", reason=reason)
        closed = crash(self.db, self.sessions_dir / name, reason)
        if closed:
            self.seal([name])
        jobjournal.close(name)
        JournalIndex(self.db.path, self.journal_dir).finish_session(name, other_hosts=other_hosts)
        if closed:
            logger.info(f"Closed session {name}: {reason}; {n} unfinished job(s) INTERRUPTED")
        return closed

    def rebuild_view(self, view_t: ViewSettings | None = None) -> None:
        if view_t is None:
            last = self.latest_view()
            view_t = last.settings if last is not None else ViewSettings.default()
        manager = ViewManager(root=self.root.parent, run_dir=self.run_dir, settings=view_t)
        view = manager.rebuild(self.load_jobs(), self.latest_view())
        if view is not None:
            self.register_view(view)

    def relative_to_view(self, path: str | os.PathLike[str]) -> str | None:
        """
        If `path` is inside TestResults, return the relative path (which
        may include glob characters). Otherwise return None.

        Examples:
            /ws/TestResults/foo/bar/test.py -> foo/bar/test.py
        """
        if latest_view := self.latest_view():
            p = Path(path).absolute()
            if p.is_relative_to(latest_view.dir):
                return str(p.relative_to(latest_view.dir))
        return None

    def is_session_dir(self, path: str | os.PathLike[str]) -> bool:
        """Checks if a path is located within the workspace's sessions directory.

        Args:
            path: The path to check.

        Returns:
            True if the path is inside the sessions directory, False otherwise.
        """
        p = Path(path).absolute()
        return p.is_relative_to(self.sessions_dir)

    def tag_info(self, tag: str) -> dict[str, Any]:
        """Return metadata and the (unmasked) specs for selection *tag*.

        Args:
            tag: The selection tag to describe.

        Returns:
            A dict with ``tag``, ``created_on`` (popped from metadata),
            ``metadata`` (the remaining selection metadata), and ``specs`` (the
            list of unmasked :class:`~_canary.core.jobspec.JobSpec` in the tag).

        Raises:
            NotASelection: If *tag* is not a selection.
        """
        specs = [spec for spec in self.db.load_specs_by_tagname(tag) if not spec.mask]
        metadata = self.db.get_selection_metadata(tag)
        created_on = metadata.pop("created_on", None)
        return {"tag": tag, "created_on": created_on, "metadata": metadata, "specs": specs}

    def latest_session(self) -> str | None:
        """The name of the session that finished last, or ``None`` if none has finished.

        Sessions still running (or that never finished) are skipped, so concurrent runs
        from different terminals don't hide each other's finished results.
        """
        return self.db.latest_session()

    def info(self) -> dict[str, Any]:
        """Returns summary information about the workspace.

        Returns:
            A dictionary containing root, session count, latest session, spec count, test
            roots, tags, and version.  It comes from the database without loading a spec.
        """
        info = {
            "root": str(self.root),
            "session_count": len([p for p in self.sessions_dir.glob("*") if p.is_dir()]),
            "latest_session": self.latest_session(),
            "tags": self.db.tags,
            "spec_count": self.db.count_specs(),
            "test_roots": self.db.spec_roots(),
            "version": version.__version__,
            "workspace_version": (self.root / "VERSION").read_text().strip(),
        }
        return info

    def _archive_only_match(self, job: Job, only: str) -> bool:
        if job.status.is_skipped():
            return False
        if only == "failed":
            return job.status.is_failure()
        if only == "passed":
            return job.status.is_success()
        if only == "not_pass":
            return not job.status.is_success()
        return True

    def _archive_input_paths(self, job: Job) -> set[Path]:
        paths: set[Path] = set()
        data = job.measurements.data.get("inputs", [])
        if not isinstance(data, list):
            return paths
        for item in data:
            if not isinstance(item, dict):
                continue
            dest = item.get("dest")
            if not dest:
                continue
            try:
                rel = Path(dest)
            except TypeError:
                continue
            if rel.is_absolute():
                continue
            paths.add(job.workspace.dir / rel)
        return paths

    def _archive_excludes(self, relpath: Path, patterns: list[str]) -> bool:
        text = relpath.as_posix()
        name = relpath.name
        for pattern in patterns:
            if fnmatch.fnmatch(text, pattern) or fnmatch.fnmatch(name, pattern):
                return True
        return False

    def _archive_add_file(self, tf: tarfile.TarFile, path: Path, arcname: str) -> None:
        if path.is_symlink():
            target = path.resolve(strict=True)
            return self._archive_add_file(tf, target, arcname)
        tf.add(path, arcname=arcname, recursive=False)

    def _archive_add_directory(self, tf: tarfile.TarFile, path: Path, arcname: str) -> None:
        info = tf.gettarinfo(str(path), arcname)
        tf.addfile(info)

    def archive(
        self, dest: str | Path, *, only: str = "all", exclude: list[str] | None = None
    ) -> Path:
        """Create a self-contained tar archive of this workspace.

        The archive always contains the workspace root directory itself as the
        top-level entry and dereferences links so the result is portable.

        Args:
            dest: Output archive path. ``.tar``, ``.tar.gz``, and ``.tgz`` are
                supported by filename convention; any other suffix produces an
                uncompressed tar archive.

        Returns:
            The absolute archive path.

        Raises:
            ValueError: If *dest* points inside the workspace tree, which would
                cause the archive to capture itself while being written.
        """
        dest = Path(dest).expanduser().absolute()
        if dest.is_relative_to(self.root):
            raise ValueError(f"archive destination must be outside the workspace tree: {dest}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if only not in {"all", "failed", "not_pass", "passed"}:
            raise ValueError(f"unknown archive selector: {only!r}")
        patterns = list(exclude or [])
        mode = "w:gz" if str(dest).endswith((".tgz", ".tar.gz")) else "w"
        jobs = self.load_jobs()
        all_jobs = list(jobs)
        selected_jobs = [job for job in jobs if self._archive_only_match(job, only)]
        job_dirs = {job.workspace.dir.resolve(): job for job in selected_jobs}
        forced_paths: set[Path] = set()
        for lockfile in self.root.rglob("*.lock"):
            if lockfile.is_file():
                forced_paths.add(lockfile.resolve())
        for job in all_jobs:
            forced_paths.add(job.lockfile.resolve())
            forced_paths.update(
                path.resolve() for path in self._archive_input_paths(job) if path.exists()
            )

        included_dirs: set[str] = set()
        included_files: set[str] = set()
        forced_parent_dirs = {path.parent.resolve() for path in forced_paths}

        def ensure_parents(tf: tarfile.TarFile, relpath: Path) -> None:
            parts = relpath.parts[:-1]
            for i in range(len(parts)):
                parent = Path(*parts[: i + 1])
                name = str(parent).replace(os.sep, "/")
                if name in included_dirs:
                    continue
                self._archive_add_directory(tf, self.root / parent, f"{self.root.name}/{name}")
                included_dirs.add(name)

        with tarfile.open(dest, mode, dereference=False) as tf:
            self._archive_add_directory(tf, self.root, self.root.name)
            included_dirs.add("")

            for rel in (Path("WORKSPACE.TAG"), Path("VERSION")):
                path = self.root / rel
                if path.exists():
                    ensure_parents(tf, rel)
                    arc = f"{self.root.name}/{rel.as_posix()}"
                    self._archive_add_file(tf, path, arc)
                    included_files.add(rel.as_posix())

            for dirname in (layout.ETC, layout.VAR, layout.TMP):
                path = self.root / dirname
                if not path.exists():
                    continue
                for child in sorted(path.rglob("*")):
                    rel = child.relative_to(self.root)
                    ensure_parents(tf, rel)
                    arc = f"{self.root.name}/{rel.as_posix()}"
                    if child.is_dir():
                        if rel.as_posix() not in included_dirs:
                            self._archive_add_directory(tf, child, arc)
                            included_dirs.add(rel.as_posix())
                        continue
                    if rel.as_posix() in included_files:
                        continue
                    self._archive_add_file(tf, child, arc)
                    included_files.add(rel.as_posix())

            sessions_rel = Path("sessions")
            sessions_root = self.root / sessions_rel
            if sessions_root.exists():
                ensure_parents(tf, sessions_rel / ".keep")
                if sessions_rel.as_posix() not in included_dirs:
                    self._archive_add_directory(
                        tf, sessions_root, f"{self.root.name}/{sessions_rel.as_posix()}"
                    )
                    included_dirs.add(sessions_rel.as_posix())

            for session_dir in sorted(self.sessions_dir.glob("*")):
                if not session_dir.is_dir():
                    continue
                rel_session = session_dir.relative_to(self.root)
                if rel_session.as_posix() not in included_dirs:
                    ensure_parents(tf, rel_session / ".keep")
                    self._archive_add_directory(
                        tf, session_dir, f"{self.root.name}/{rel_session.as_posix()}"
                    )
                    included_dirs.add(rel_session.as_posix())

            for path in sorted(self.root.rglob("*")):
                rel = path.relative_to(self.root)
                rel_text = rel.as_posix()
                if rel_text in included_files:
                    continue
                if path.is_dir():
                    if rel_text in included_dirs:
                        continue
                    if rel.parts and rel.parts[0] == "sessions":
                        keep_dir = False
                        resolved_dir = path.resolve()
                        if resolved_dir in forced_parent_dirs:
                            keep_dir = True
                        else:
                            for job_dir in job_dirs:
                                if resolved_dir == job_dir or job_dir.is_relative_to(resolved_dir):
                                    keep_dir = True
                                    break
                        if not keep_dir:
                            continue
                    ensure_parents(tf, rel / ".keep")
                    self._archive_add_directory(tf, path, f"{self.root.name}/{rel_text}")
                    included_dirs.add(rel_text)
                    continue

                if rel.parts and rel.parts[0] == "sessions":
                    keep = False
                    resolved = path.resolve() if path.exists() else path
                    if resolved in forced_paths:
                        keep = True
                    else:
                        for job_dir in job_dirs:
                            if resolved.is_relative_to(job_dir):
                                keep = True
                                break
                    if not keep:
                        continue
                    if resolved not in forced_paths and self._archive_excludes(rel, patterns):
                        continue
                else:
                    if self._archive_excludes(rel, patterns):
                        continue

                ensure_parents(tf, rel)
                self._archive_add_file(tf, path, f"{self.root.name}/{rel_text}")
                included_files.add(rel_text)
        return dest

    def load_jobs(self, ids: list[str] | None = None) -> list[Job]:
        """Load jobs with their latest results (see :meth:`JobReconstructor.load_jobs`)."""
        return self._reconstructor.load_jobs(ids)

    def is_tag(self, tag: str) -> bool:
        """Check if string is valid selection tag.

        Args:
            tag: The string to check.

        Returns:
            True if it is a selection tag, False otherwise.
        """
        return self.db.is_selection(tag)

    def find(self, *, job: str | None = None, spec: str | None = None) -> Any:
        """Locate a Job or JobSpec (see :meth:`JobReconstructor.find`)."""
        return self._reconstructor.find(job=job, spec=spec)

    def find_job(self, root: str) -> Job:
        """Locate a Job by ID or pattern (see :meth:`JobReconstructor.find_job`)."""
        return self._reconstructor.find_job(root)

    def job_notes(self, job_ids: list[str]) -> dict[str, list["Note"]]:
        """The notes on each job of *job_ids* (those on its runs too), oldest first, by ID."""
        return self.db.job_notes(job_ids)

    def job_mentions(self, job_ids: list[str]) -> dict[str, list["Mention"]]:
        """The notes elsewhere whose text refers to each job of *job_ids*, oldest first, by ID:
        each ``{"note": {...}, "refs": [...], "ambiguous": bool}``."""
        return self.db.job_mentions(job_ids)

    def find_jobspec(self, root: str) -> "JobSpec":
        """Locate a JobSpec by ID or pattern (see :meth:`JobReconstructor.find_jobspec`)."""
        return self._reconstructor.find_jobspec(root)

    def find_specids(self, ids: list[str]) -> list[str | None]:
        """Resolve partial IDs or names to spec IDs (see :meth:`JobReconstructor.find_specids`)."""
        return self._reconstructor.find_specids(ids)


def load_job_from_file(arg: Path | str | None) -> Job:
    path = Path(arg or ".").absolute()
    file = path / "testcase.lock" if path.is_dir() else path
    lock_data = json.loads(file.read_text())
    id = lock_data.spec.id
    workspace = Workspace.load()
    return workspace.find(job=id)


class WorkspaceExistsError(Exception):
    """Raised when creating a workspace in a directory that already has one."""

    pass


class SpecNotFoundError(Exception):
    """Raised when a requested JobSpec cannot be located in the workspace."""

    pass


class SessionInUse(ValueError):
    """A later run used what a session ran, so deleting the session would leave it without
    its upstream's results and files."""

    def __init__(self, session: str, users: list[tuple[str, str]]) -> None:
        self.session, self.users = session, users
        super().__init__(f"later runs used what session {session} ran")
