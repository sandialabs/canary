# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
from typing import Callable

from .. import config
from ..workspace.workspace import Workspace
from .failure_analysis import list_existing_logs

if TYPE_CHECKING:
    from ..core.job import Job
    from ..core.jobspec import JobSpec


def remap_path(path: str | Path, *, root_at_creation: str | None, current_root: str | Path) -> str:
    """*path* moved from under *root_at_creation* to under *current_root*, if it was there."""
    if not root_at_creation:
        return str(path)
    return rebase(path, root_at_creation, current_root) or str(path)


def rebase(path: str | Path, old: str | Path, new: str | Path) -> str | None:
    """*path* under *new* instead of *old*, or None if *path* is not *old* or below it."""
    text, old_text = str(path), str(Path(old))
    if text == old_text:
        return str(Path(new))
    if text.startswith(old_text.rstrip("/") + "/"):
        return str(Path(new) / text[len(old_text.rstrip("/")) + 1 :])
    return None


def source_remapper(workspace: Workspace) -> Callable[[str | Path, str | None], str]:
    """A function giving where a source path recorded by a session is now.

    The ``paths:remap`` rules (``[{from: OLD, to: NEW}]``) are tried first.  Otherwise a path
    under the directory that held the workspace when the session ran (``root_at_creation``)
    is moved with it: a workspace inside its source tree that moved with the tree.  Other
    paths are returned as recorded.
    """
    rules = [(rule["from"], rule["to"]) for rule in config.get("paths:remap") or []]
    anchor = workspace.root.parent

    def remap(path: str | Path, session: str | None) -> str:
        for old, new in rules:
            if (moved := rebase(path, old, new)) is not None:
                return moved
        if session and (root := workspace.db.session_root(session)) and Path(root) != anchor:
            if (moved := rebase(path, root, anchor)) is not None:
                return moved
        return str(path)

    return remap


def locate(
    testspecs: list[str],
    *,
    show_input: bool = False,
    show_source_dir: bool = False,
    show_log: bool = False,
    remap: bool = True,
    session: str | None = None,
    start: Path | str | None = None,
) -> list[dict[str, str]]:
    """Return ``{"id", "path"}`` for each of *testspecs* in the current workspace.

    The path is the job's view entry if it exists, else its session directory, or with
    *session* (a name, unique prefix, or ``latest``) its directory in that session's run;
    with *show_log* its first log file; with *show_input* / *show_source_dir* the
    spec's input file or its directory, where it is now (see :func:`source_remapper`)
    unless *remap* is false.  *start* is the workspace root or a path in it (default:
    the current directory).
    """
    from .query_helpers import job_row
    from .query_helpers import row_exec_dir

    workspace = Workspace.load(start) if start else Workspace.load()
    to_current = source_remapper(workspace)
    items = []
    for testspec in testspecs:
        f: Path | str
        run = job_row(workspace, testspec, session) if session is not None else None
        if show_input or show_source_dir:
            spec: JobSpec = workspace.find(spec=testspec)
            f = spec.file if show_input else spec.file.parent
            if remap:
                row = run or workspace.db.get_results([spec.id]).get(spec.id)
                f = to_current(f, row["session"] if row else workspace.latest_session())
            items.append({"id": spec.id, "path": str(f)})
        else:
            job: Job = workspace.find(job=testspec)
            if run is not None:
                exec_dir = row_exec_dir(workspace, run)
                f = exec_dir / job.stdout if show_log else exec_dir
            elif show_log:
                logs = list_existing_logs(job)
                f = Path(logs[0]["path"]) if logs else job.workspace.joinpath(job.stdout)
            else:
                if (view := workspace.latest_view()) and (view.dir / job.view_path).exists():
                    f = view.dir / job.view_path
                else:
                    f = job.workspace.dir
            items.append({"id": job.id, "path": str(f)})
    return items


def locate_session(session: str, start: Path | str | None = None) -> dict[str, str]:
    """``{"session", "path"}``: the full name and directory of *session* (a name, unique
    prefix, or ``latest``) in the workspace at *start* (default: the current directory).

    Raises:
        ValueError: If no session, or more than one, matches.
    """
    from .query_helpers import resolve_session_dir

    workspace = Workspace.load(start) if start else Workspace.load()
    path = resolve_session_dir(workspace, session)
    return {"session": path.name, "path": str(path)}
