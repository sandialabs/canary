# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Directory-scoped plugins from ``canaryconf.py`` files.

A ``canaryconf.py`` is a plugin module, like pytest's ``conftest.py``, that applies only
to jobs whose file is in its directory or below.  It needs no ``-p`` and no unique
name: each file is imported by path and registered as ``canaryconf:<path>``.

Every hookimpl taking a ``case`` argument is wrapped so it does nothing for jobs
outside that subtree; sibling trees never see each other's hooks.  Other hookimpls
(``canary_session_finish`` and the like) apply to the whole session once the file is
loaded.  Hooks that fire before jobs exist (``canary_addoption``, ``canary_configure``,
collection hooks) are never seen from a ``canaryconf.py``.

A ``canaryconf.py`` is imported as a standalone module; its directory is not put on
``sys.path``.  Helpers it imports must be importable the usual way (installed, or on
``PYTHONPATH``), so imports resolve the same in every process and for every command.

What a file changes in ``os.environ``, the working directory or ``sys.path`` while it is
imported is undone, with a warning: the session's canary imports the files of all its
jobs, and every job's process inherits those from it.  Changes meant for a file's jobs
belong in a hook that takes the job.

A file that fails to import is reported once and skipped; jobs it governs still run, and
the job executor adds the import error to their status (see :func:`load_for_spec`).

Files are found when a :class:`~_canary.core.job.Job` is built and again when one
starts in a worker, walking from the job's directory up to its workspace, or to its
``file_root`` if that is higher (:func:`find_canaryconf_files`).  That
covers fresh runs, reruns, ``runhook``, ``rebaseline``, reports and batch children,
none of which need collection to have run in the same process.
"""

from __future__ import annotations

import contextlib
import functools
import importlib.util
import inspect
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from typing import Any
from typing import Callable
from typing import Generator
from typing import Iterable

from ..util import logging
from ..workspace import locator
from . import hookspec

if TYPE_CHECKING:
    import pluggy

    from ..core.jobspec import JobSpec

logger = logging.get_logger(__name__)

CANARYCONF_FILENAME = "canaryconf.py"
PLUGIN_PREFIX = "canaryconf:"

#: Import errors of the canaryconf.py files that failed to load in this process, by path.
_load_errors: dict[Path, str] = {}

#: Functions the setup/teardown jobs of 2026.10.01 called; warned about, not run.
REMOVED_FUNCTIONS = ("canary_setup", "canary_teardown")


def load_for_spec(pm: "pluggy.PluginManager", spec: "JobSpec", *, warn: bool = True) -> list[str]:
    """Register every ``canaryconf.py`` governing *spec* that *pm* has not seen.

    *warn* is false in a job's own process, which imports files the session's canary
    imported, and warned about, first.

    Returns the import errors of the governing files that failed to load, now or earlier.
    """
    errors: list[str] = []
    directory, root = where_now(spec)
    for path in find_canaryconf_files(directory, root):
        name = f"{PLUGIN_PREFIX}{path}"
        # A file that failed to import is blocked so the error is reported once.
        if pm.is_blocked(name):
            if path in _load_errors:
                errors.append(_load_errors[path])
            continue
        if pm.has_plugin(name):
            continue
        try:
            module = import_canaryconf(path, warn=warn)
        except Exception as e:
            error = f"{path} failed to load: {e.__class__.__name__}: {e}"
            logger.error(error)
            _load_errors[path] = error
            errors.append(error)
            pm.set_blocked(name)
            continue
        pm.register(scoped_plugin(module, path.parent), name=name)
    return errors


#: What :func:`_placer` keys on: the current directory, ``CANARY_DIR`` and the
#: ``paths:remap`` rules, which decide the workspace and where its paths go.
_Key = tuple[Path, str | None, str]
#: Where each recorded directory looked for is on this machine (``None``: not found).
_located: dict[tuple[_Key, Path], Path | None] = {}
#: The placer of each key (``None``: no workspace, or one that cannot be read).
_placers: dict[_Key, Callable[[Path], Path] | None] = {}
#: The keys whose placer was built again for a directory it did not place.
_refreshed: set[_Key] = set()


def where_now(spec: "JobSpec") -> tuple[Path, Path]:
    """The directory of *spec*'s file and the root to search from, where they are on this
    machine.

    A spec is recorded with the paths of the machine that added it.  When its directory is
    not here (a workspace used from hosts that mount it at different paths, or moved), it is
    placed as ``canary reindex --ids`` places it (:func:`_here`), and so is its
    ``file_root``; a root placed elsewhere than above the directory gives way to the
    workspace around the directory: a ``paths:remap`` rule that moves the job's directory
    but not its test root loses the ``canaryconf.py`` files between them, so a rule should
    map the whole tree.  A directory not found either way is searched as recorded, which
    finds nothing (see :func:`not_found`).
    """
    directory, root = Path(spec.file.parent), Path(spec.file_root)
    if (here := _here(directory)) is None:
        return directory, root
    if here == directory:
        return directory, root
    root = _here(root) or root
    if not here.is_relative_to(root):
        root = locator.find_anchor(start=here) or here
    return here, root


def not_found(specs: "Iterable[JobSpec]") -> dict[Path, int]:
    """The recorded directories of *specs* not found on this machine, with how many of the
    specs are in each: their ``canaryconf.py`` files cannot load, so their hooks do not run
    (see :func:`where_now`)."""
    missing: dict[Path, int] = {}
    for spec in specs:
        directory = Path(spec.file.parent)
        if _here(directory) is None:
            missing[directory] = missing.get(directory, 0) + 1
    return missing


def _here(path: Path) -> Path | None:
    """Where the directory *path*, as recorded, is on this machine: *path*, or where the
    workspace's :func:`_placer` puts it; ``None`` if neither is a directory.  Found
    directories, and those not found, are remembered: the hooks of every ``canaryconf.py``
    ask for each job."""
    key = (_key(), path)
    if key in _located:
        return _located[key]
    found: Path | None = None
    if path.is_dir():
        found = path
    else:
        for fresh in (False, True):
            # A placer built earlier may not know the root of a session added since.
            if (place := _placer(fresh=fresh)) is not None and place(path).is_dir():
                found = place(path)
                break
    _located[key] = found
    return found


def _key() -> _Key:
    from .. import config

    return (Path.cwd(), os.environ.get("CANARY_DIR"), repr(config.get("paths:remap") or []))


def _placer(*, fresh: bool = False) -> Callable[[Path], Path] | None:
    """Where a path recorded in the workspace around the current directory is now
    (:meth:`~_canary.persistence.database.WorkspaceDatabase.placer`, with the
    ``paths:remap`` rules), or ``None`` if there is no workspace or it cannot be read.
    Built once per :data:`_Key`; with *fresh*, built once more."""
    from .. import config
    from ..workspace.workspace import Workspace

    key = _key()
    if key in _placers and not (fresh and key not in _refreshed):
        return _placers[key]
    if fresh:
        _refreshed.add(key)
    place: Callable[[Path], Path] | None = None
    try:
        rules = [(rule["from"], rule["to"]) for rule in config.get("paths:remap") or []]
        workspace = Workspace.load()
        place = workspace.db.placer(workspace.root.parent, rules)
    except Exception as e:  # relocating is a fallback; a workspace it cannot read has none
        logger.debug(f"no placer for recorded paths: {e}")
    _placers[key] = place
    return place


#: The files found for each directory and root, when :func:`remember_finds` is on.
_found: dict[tuple[Path, Path], list[Path]] | None = None


def remember_finds() -> None:
    """Remember what :func:`find_canaryconf_files` finds, for the life of this process.

    For a session's workers: each looks up a job's files before it forks the job's process,
    which inherits the answer, so the jobs of one directory walk the tree once per worker
    rather than once each.  A long-lived process must not: it would miss a file added later.
    """
    global _found
    _found = {}


def find_canaryconf_files(directory: Path, root: Path) -> list[Path]:
    """``canaryconf.py`` files above and in *directory*, outermost first.

    The search stops at the workspace holding *directory* (the directory containing
    ``.canary``) when that is at or above the test *root*, else at *root*.  So
    ``canary run study/baseline`` still finds ``study/canaryconf.py`` in a workspace that
    holds ``study``, and nothing above the workspace is ever loaded.
    """
    directory, root = Path(directory).absolute(), Path(root).absolute()
    if _found is None:
        return _find_canaryconf_files(directory, root)
    if (directory, root) not in _found:
        _found[(directory, root)] = _find_canaryconf_files(directory, root)
    return list(_found[(directory, root)])


def _find_canaryconf_files(directory: Path, root: Path) -> list[Path]:
    if not directory.is_relative_to(root):
        return []
    anchor = locator.find_anchor(start=directory)
    if anchor is not None and root.is_relative_to(anchor):
        root = anchor.absolute()
    found: list[Path] = []
    current = directory
    while True:
        if (candidate := current / CANARYCONF_FILENAME).is_file():
            found.append(candidate)
        if current == root:
            break
        current = current.parent
    return found[::-1]


@contextlib.contextmanager
def _process_state_kept(path: Path, warn: bool) -> Generator[None, None, None]:
    """Undo what importing *path* did to ``os.environ``, the cwd and ``sys.path``.

    The session's canary imports the ``canaryconf.py`` of every job it builds, and the
    processes that run jobs inherit those three from it, so a change made at import would
    reach jobs outside the file's directory.
    """
    env, cwd, path_list = dict(os.environ), os.getcwd(), list(sys.path)
    try:
        yield
    finally:
        changed: list[str] = []
        if dict(os.environ) != env:
            names = sorted(
                k for k in env.keys() | os.environ.keys() if env.get(k) != os.environ.get(k)
            )
            changed.append(f"environment variables {', '.join(names)}")
            os.environ.clear()
            os.environ.update(env)
        if os.getcwd() != cwd:
            changed.append("the working directory")
            os.chdir(cwd)
        if sys.path != path_list:
            changed.append("sys.path")
            sys.path[:] = path_list
        if changed and warn:
            logger.warning(
                f"{path}: changes to {' and '.join(changed)} made when it was imported were "
                "undone; they would reach jobs outside its directory.  Make them in a hook "
                "that takes the job (canary_runtest_start)"
            )


def import_canaryconf(path: Path, *, warn: bool = True) -> Any:
    name = f"_canaryconf_{abs(hash(str(path)))}"
    spec = importlib.util.spec_from_file_location(name, str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot import {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        with _process_state_kept(path, warn):
            spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    if removed := [f for f in REMOVED_FUNCTIONS if callable(getattr(module, f, None))]:
        logger.warning(
            f"{path}: {', '.join(removed)} no longer run; make the setup a job and have "
            "the other jobs depend on it"
        )
    return module


def scoped_plugin(module: Any, scope: Path) -> SimpleNamespace:
    """The hookimpls of *module*, those taking ``case`` limited to jobs under *scope*."""
    marker = f"{hookspec.project_name}_impl"
    plugin = SimpleNamespace(__file__=module.__file__)
    for attr in dir(module):
        func = getattr(module, attr)
        if not callable(func) or not hasattr(func, marker):
            continue
        params = list(inspect.signature(func).parameters)
        if "case" in params:
            func = _limit_to_scope(func, params.index("case"), scope)
        setattr(plugin, attr, func)
    return plugin


def _limit_to_scope(func: Callable[..., Any], index: int, scope: Path) -> Callable[..., Any]:
    # pluggy passes hook arguments positionally, in the order of func's signature.
    def in_scope(args: tuple[Any, ...]) -> bool:
        case = args[index]
        file = getattr(case, "file", None)
        # A batch's submit.sh is under the workspace, but no canaryconf.py applies to a batch.
        if file is None or case.spec.launches:
            return False
        file = Path(file).absolute()
        if file.is_relative_to(scope):
            return True
        # A job recorded on another machine: its directory where it is here.
        here = _here(file.parent)
        return here is not None and here.is_relative_to(scope)

    if inspect.isgeneratorfunction(func):

        @functools.wraps(func)
        def wrapper(*args: Any) -> Any:
            if not in_scope(args):
                return (yield)
            return (yield from func(*args))

        return wrapper

    @functools.wraps(func)
    def scoped(*args: Any) -> Any:
        return func(*args) if in_scope(args) else None

    return scoped
