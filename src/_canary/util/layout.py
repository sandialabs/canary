# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT

"""Where each part of a workspace lives, relative to the workspace directory (``.canary``).

The layout follows the Linux filesystem hierarchy: ``etc`` holds the configuration,
``var/lib`` state that cannot be rebuilt, ``var/cache`` what may be deleted at the cost of
recomputing it, ``var/log`` the logs and ``run`` the locks of live processes.  ``sessions``
stays at the top: it holds the job directories people open.
"""

from pathlib import Path

#: The workspace directory, in the directory it belongs to (the workspace root).
DIRECTORY = ".canary"
#: The file that marks :data:`DIRECTORY` as a workspace.
TAG = "WORKSPACE.TAG"
#: The file that marks a directory as a results view.
VIEW_TAG = ".canary-view.json"

#: The layout's version, in the workspace's ``VERSION`` file.  A workspace of an earlier major
#: version is brought to this one when it is opened, if ``workspace.migration`` has the steps;
#: one of another version is not read.
VERSION = (5, 0, 0)

ETC = "etc"
VAR = "var"
LIB = f"{VAR}/lib"
CONFIG = f"{ETC}/config.json"
#: The database is beside the journal, where a process that knows only the journal finds it.
DATABASE = f"{LIB}/workspace.sqlite3"
JOURNAL = f"{LIB}/journal"
VIEW = f"{LIB}/view.json"
CACHE = f"{VAR}/cache"
LOGS = f"{VAR}/log"
RUN = "run"
SESSIONS = "sessions"
TMP = "tmp"
#: The directories a new workspace is made with.
DIRECTORIES = (ETC, LIB, CACHE, LOGS, RUN, SESSIONS, TMP)


class IncompatibleWorkspaceError(Exception):
    """Raised on opening a workspace laid out by a canary of another major version."""


def major_version(root: Path) -> int | None:
    """The major version of the layout of the workspace at *root*, ``None`` if unknown."""
    try:
        return int((root / "VERSION").read_text().strip().split(".")[0])
    except (FileNotFoundError, ValueError):
        return None


def check(root: Path) -> None:
    """Raise :class:`IncompatibleWorkspaceError` unless the workspace at *root* has this
    layout's major version."""
    major = major_version(root)
    text = "unknown" if major is None else (root / "VERSION").read_text().strip()
    if major != VERSION[0]:
        other = "a later" if major is not None and major > VERSION[0] else "an earlier"
        raise IncompatibleWorkspaceError(
            f"the workspace at {root.parent} has layout {text}, which this canary (layout "
            f"{'.'.join(map(str, VERSION))}) cannot read; use {other} canary to continue "
            "using it, or start a new workspace ('canary run -w')"
        )
