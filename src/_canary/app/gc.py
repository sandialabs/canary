# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""Remove the files of superseded runs."""

import contextlib
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from typing import NamedTuple

from ..core.jobspec import Artifact
from ..core.note import CANARY
from ..core.note import make_note
from ..core.status import Status
from ..workspace import inuse
from ..workspace.workspace import Workspace
from .query_helpers import row_exec_dir

LOCK = "testcase.lock"


class Garbage(NamedTuple):
    """The removable files of one superseded run, with their sizes."""

    run: dict[str, Any]
    files: dict[Path, int]

    @property
    def size(self) -> int:
        return sum(self.files.values())

    def __str__(self) -> str:
        n = len(self.files)
        return f"{n} file{'s' if n != 1 else ''} ({format_size(self.size)})"


def find_garbage(workspace: Workspace) -> Iterator[Garbage]:
    """The removable files of each superseded run."""
    for run in workspace.db.superseded_runs():
        if not (row_exec_dir(workspace, run["latest"]) / LOCK).exists():
            continue  # the latest run's files are not here: --exec-prefix did not copy them back
        directory = row_exec_dir(workspace, run)
        if files := removable_files(directory):
            yield Garbage(run, files)


def collect_garbage(workspace: Workspace) -> Iterator[Garbage]:
    """Remove what :func:`find_garbage` finds, and note it on each job.

    Raises:
        WorkspaceInUseError: If a canary command or server is using the workspace.
    """
    with inuse.removing(workspace.root, what="collect garbage"), workspace.operation("gc") as op:
        op["jobs"] = 0
        for garbage in find_garbage(workspace):
            remove(garbage.files)
            run, text = garbage.run, f"canary gc removed {garbage}"
            where = {"session": run["session"], "attempt": run["attempt"]}
            workspace.db.put_note(make_note("job", run["id"], text, CANARY, **where))
            op["jobs"] += 1
            yield garbage


def removable_files(directory: Path) -> dict[Path, int]:
    """The files of the run in *directory* other than its inputs, lock, environment, logs
    and artifacts."""
    top = os.path.realpath(directory)
    try:
        lock = json.loads((directory / LOCK).read_text())
        logs = [log for log in (lock["spec"]["stdout"], lock["spec"]["stderr"]) if log]
        inputs = {
            Path(os.path.normpath(item["dest"]))
            for item in lock["measurements"]["inputs"]
            if item["kind"] != "baseline"  # a file the job writes
        }
        status = Status.from_dict({k: lock["status"][k] for k in ("category", "outcome")})
        artifacts = {
            Path(rel)
            for a in lock["spec"]["artifacts"]
            if Artifact(a["pattern"], a["when"]).active(status)
            for path in directory.rglob(a["pattern"])
            # An artifact may be a link to another output: keep both.
            for rel in (path.relative_to(directory), os.path.relpath(os.path.realpath(path), top))
        }
    except (OSError, ValueError, KeyError, NotImplementedError):  # rglob: absolute pattern
        return {}  # what to keep is unknown
    keep = {Path(name) for name in (LOCK, "env.json", *logs)} | inputs | artifacts

    def kept(path: Path) -> bool:
        rel = path.relative_to(directory)
        # Rerunning in place renames the old log: canary-out.txt.1
        return not keep.isdisjoint([rel, *rel.parents]) or rel.with_suffix("") in map(Path, logs)

    files: dict[Path, int] = {}
    for root, dirs, names in os.walk(directory):
        parent = Path(root)
        if not os.access(parent, os.W_OK | os.X_OK):
            continue
        links = [d for d in dirs if (parent / d).is_symlink()]
        # Another job may run in a directory inside this one.
        dirs[:] = [d for d in dirs if d not in links and not (parent / d / LOCK).exists()]
        for path in (parent / name for name in [*names, *links]):
            if not kept(path):
                files[path] = path.lstat().st_size
    return files


def remove(files: dict[Path, int]) -> None:
    """Remove *files* and any directory left empty."""
    for path in files:
        path.unlink()
        with contextlib.suppress(OSError):
            os.removedirs(path.parent)  # up to the first that is not empty: the lock is kept


def format_size(size: float) -> str:
    """*size* in decimal units, as in ``1.5 GB``."""
    for unit in ("bytes", "kB", "MB", "GB"):
        if size < 1000:
            return f"{size:.0f} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1000
    return f"{size:.1f} TB"
